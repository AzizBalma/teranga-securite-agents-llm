"""Statistiques de l'assistant, calculées à partir des traces (traces.jsonl), et leurs graphiques SVG.

Les graphiques sont générés côté serveur, sans bibliothèque : ils s'affichent même sans JavaScript.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape

AGENTS = (("teranga-routeur", "Routeur"), ("teranga-conseiller", "Conseiller"),
          ("teranga-commande", "Commande"), ("teranga-sav", "Service client"))
JOURS_COURTS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")


def _date(trace: dict) -> datetime | None:
    try:
        moment = datetime.fromisoformat(trace["horodatage"])
    except (KeyError, TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _moyenne(valeurs: list[int]) -> int:
    return round(sum(valeurs) / len(valeurs)) if valeurs else 0


def statistiques_assistant(traces: list[dict], jours: int = 30, maintenant: datetime | None = None) -> dict:
    maintenant = maintenant or datetime.now(timezone.utc)
    debut = maintenant - timedelta(days=jours)
    periode = [t for t in traces if (d := _date(t)) is not None and d >= debut]
    par_etape = Counter(t.get("etape") for t in periode)

    messages = [t for t in periode if t.get("etape") == "message_client"]
    reponses = [t for t in periode if t.get("etape") == "reponse"]
    routages = [t for t in periode if t.get("etape") == "routage"]

    # Chaque message passe par le routeur, puis par l'agent spécialiste qui répond.
    messages_par_agent = Counter({"teranga-routeur": len(routages)})
    messages_par_agent.update(t["agent"] for t in reponses if t.get("agent"))

    # Temps mesurés côté modèle uniquement (hors mode démonstration et transferts directs).
    mesurees = [t for t in reponses if t.get("mode") not in ("hors_ligne", "transfert_direct")
                and isinstance(t.get("duree_ms"), int)]
    jetons = {cle: sum(t.get(cle) or 0 for t in routages + reponses) for cle in ("jetons_entree", "jetons_sortie")}

    activite = Counter(_date(t).date() for t in messages)
    jours_graphique = [(maintenant - timedelta(days=13 - i)).date() for i in range(14)]
    return {
        "jours": jours,
        "conversations": len({t.get("conversation") for t in messages}),
        "messages": len(messages),
        "messages_par_agent": [(code, nom, messages_par_agent.get(code, 0)) for code, nom in AGENTS],
        "temps_moyen_ms": _moyenne([t["duree_ms"] for t in mesurees]),
        "temps_routeur_ms": _moyenne([t["duree_ms"] for t in routages if isinstance(t.get("duree_ms"), int)]),
        "jetons_entree": jetons["jetons_entree"],
        "jetons_sortie": jetons["jetons_sortie"],
        "erreurs": par_etape.get("erreur", 0),
        "transferts_conseiller": sum(1 for t in periode if t.get("etape") == "outil"
                                     and t.get("outil") == "demander_conseiller"),
        "decisions_humaines": par_etape.get("decision_humaine", 0),
        "filtres_contenu": par_etape.get("filtre_contenu", 0),
        "activite": [(jour, activite.get(jour, 0)) for jour in jours_graphique],
    }


def graphique_agents(messages_par_agent: list[tuple[str, str, int]]) -> str:
    """Barres horizontales : nombre de messages traités par chaque agent."""
    largeur, ligne, gauche, droite = 340, 40, 108, 40
    hauteur = ligne * len(messages_par_agent) + 8
    maximum = max((n for _c, _n, n in messages_par_agent), default=0) or 1
    barres = []
    for i, (_code, nom, nombre) in enumerate(messages_par_agent):
        y = 8 + i * ligne
        longueur = (largeur - gauche - droite) * nombre / maximum
        barres.append(
            f'<text class="libelle" x="{gauche - 12}" y="{y + 19}" text-anchor="end">{escape(nom)}</text>'
            f'<rect class="fond" x="{gauche}" y="{y + 6}" width="{largeur - gauche - droite}" height="18" rx="4"/>'
            f'<rect class="barre{" routeur" if i == 0 else ""}" x="{gauche}" y="{y + 6}" width="{longueur:.1f}" height="18" rx="4"/>'
            f'<text class="valeur" x="{gauche + longueur + 8:.1f}" y="{y + 19}">{nombre}</text>')
    resume = ", ".join(f"{nom} : {nombre}" for _c, nom, nombre in messages_par_agent)
    return (f'<svg class="graphique-agents" viewBox="0 0 {largeur} {hauteur}" role="img" '
            f'aria-label="Messages par agent. {escape(resume)}">{"".join(barres)}</svg>')


def graphique_activite(activite: list[tuple]) -> str:
    """Colonnes : messages reçus par jour sur les 14 derniers jours."""
    largeur, hauteur, gauche, bas, haut = 640, 200, 8, 34, 22
    pas = (largeur - 2 * gauche) / len(activite)
    maximum = max((n for _j, n in activite), default=0) or 1
    colonnes = []
    for i, (jour, nombre) in enumerate(activite):
        h = (hauteur - bas - haut) * nombre / maximum
        x = gauche + i * pas + pas * .18
        y = hauteur - bas - h
        colonnes.append(
            f'<rect class="colonne" x="{x:.1f}" y="{y:.1f}" width="{pas * .64:.1f}" height="{max(h, 1):.1f}" rx="3">'
            f'<title>{jour.day:02d}/{jour.month:02d} : {nombre} message(s)</title></rect>'
            + (f'<text class="valeur" x="{x + pas * .32:.1f}" y="{y - 6:.1f}" text-anchor="middle">{nombre}</text>' if nombre else "")
            + f'<text class="libelle" x="{x + pas * .32:.1f}" y="{hauteur - 18}" text-anchor="middle">{JOURS_COURTS[jour.weekday()]}</text>'
            f'<text class="libelle discret" x="{x + pas * .32:.1f}" y="{hauteur - 4}" text-anchor="middle">{jour.day}</text>')
    total = sum(n for _j, n in activite)
    return (f'<svg class="graphique-activite" viewBox="0 0 {largeur} {hauteur}" role="img" '
            f'aria-label="Messages reçus par jour sur les 14 derniers jours : {total} au total.">'
            f'<line class="axe" x1="{gauche}" y1="{hauteur - bas}" x2="{largeur - gauche}" y2="{hauteur - bas}"/>'
            f'{"".join(colonnes)}</svg>')
