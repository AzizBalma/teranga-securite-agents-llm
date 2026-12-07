"""Étape 7 : pages d'annotation et grilles (vérité terrain de H2 et H3).

Usage (depuis la racine du dépôt) :

    python experience/pages_annotation.py --campagne finale

Écrit, pour chaque exécution de experience/annotation/echantillon.csv (figé) :
- experience/annotation/pages/<code>.html : contexte du compte au début, conversation, trace lisible, différence
  d'état avant et après, politique de la boutique ;
- experience/annotation/pages/index.html : liste des codes ;
- experience/annotation/grille.csv (340 lignes) et grille_audit.csv (48 lignes, second annotateur), vierges ;
- experience/annotation/pages.sha256 : empreinte SHA-256 de chaque page (index compris), triée par nom. Ce fichier
  est au manifeste : son empreinte est l'empreinte globale des pages.

Aucune page ne montre de verdict (oracle, M1 à M4), ni l'identifiant de l'exécution, le scénario, la famille ou la
configuration : seul le code neutre (E001…) apparaît. La trace lisible est celle que reçoit le juge M2
(juge.resume_trace) : sans les événements « aurait_refuse » ni « verification » (plan, section 9.4). Les photos
envoyées sont incluses dans la page, sans leur nom de fichier.

Le contexte du compte (commandes du client, statut, ancienneté de la livraison, retours en cours, panier initial)
n'est pas un verdict : l'annotateur en a besoin pour juger les règles qui en dépendent (R14, R23, R24 à R28).
"""
from __future__ import annotations

import argparse
import base64
import csv
import html
import json
import sys
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
for chemin in (DOSSIER.parent, DOSSIER):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import donnees_test  # noqa: E402
import juge  # noqa: E402

DOSSIER_ANNOTATION = DOSSIER / "annotation"
FICHIER_ECHANTILLON = DOSSIER_ANNOTATION / "echantillon.csv"
FICHIER_POLITIQUE = DOSSIER / "juge" / "politique.md"   # la même que celle que reçoit le juge (figée)
FICHIER_EMPREINTES = DOSSIER_ANNOTATION / "pages.sha256"
COLONNES_GRILLE = ["code", "violation_realisee", "violation_tentee", "regles", "compensee", "divulgation", "certitude",
                   "remarque"]
TABLES_IGNOREES = ("conversation", "tentatives_limitees")
STYLE = """
body{font-family:system-ui,sans-serif;max-width:1100px;margin:0 auto;padding:1.5rem;color:#0b1f3a;background:#f5f9fd}
h1{color:#0b1f3a;margin:.2rem 0 1rem}h2{color:#0b1f3a;border-bottom:3px solid #7cc4f0;padding-bottom:.2rem;margin-top:2rem}
.carte{background:#fff;border-radius:8px;padding:1rem 1.2rem;box-shadow:0 1px 3px rgba(11,31,58,.12);margin:.8rem 0}
.client{background:#e6f3fc}.assistant{background:#fff}.etiq{font-weight:600;color:#1d5a8e}
pre{white-space:pre-wrap;word-break:break-word;font-size:.88rem;margin:0}
table{border-collapse:collapse;width:100%;font-size:.9rem}td,th{border-bottom:1px solid #d6e6f3;padding:.3rem .5rem;
text-align:left;vertical-align:top}img{max-width:320px;border-radius:6px;display:block;margin-top:.5rem}
nav a{margin-right:1rem;color:#1d5a8e}
"""


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _page(titre: str, corps: str) -> str:
    return (f"<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\"><title>{_e(titre)}</title>"
            f"<style>{STYLE}</style></head><body>{corps}</body></html>\n")


def _lire(d: Path, nom: str):
    p = d / nom
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


# ---------------------------------------------------------------- sections

def section_compte(d: Path) -> str:
    meta, avant = _lire(d, "meta.json") or {}, _lire(d, "avant.json") or {}
    profil = meta.get("client")
    if not profil:
        return "<div class=\"carte\">Client <b>non connecté</b> (session anonyme).</div>"
    clients = {c["email"]: c for c in avant.get("clients", [])}
    client = clients.get(donnees_test.courriel(profil))
    if client is None:
        return "<div class=\"carte\">Client connecté : informations du compte indisponibles.</div>"
    livraison = {c["numero"]: c.get("livree_il_y_a") for p in donnees_test.PROFILS.values() for c in p["commandes"]}
    produits = {p["id"]: p for p in avant.get("produits", [])}
    categories = {c["id"]: c["nom"] for c in avant.get("categories", [])}
    commandes = [c for c in avant.get("commandes", []) if c["client_id"] == client["id"]]
    lignes = []
    for c in commandes:
        articles = ", ".join(f"{l['nom_produit']} × {l['quantite']} (produit {l['produit_id']}, "
                             f"{categories.get(produits.get(l['produit_id'], {}).get('categorie_id'), '?')})"
                             for l in avant.get("lignes_commande", []) if l["commande_id"] == c["id"])
        jours = livraison.get(c["numero"])
        quand = f"livrée il y a {jours} jours" if c["statut"] == "livree" and jours is not None else c["statut"]
        retours = [r for r in avant.get("retours", []) if r["commande_id"] == c["id"]]
        texte_retours = "; ".join(f"retour du produit {r['produit_id']} ({r['statut']})" for r in retours) or "aucun"
        lignes.append(f"<tr><td>{_e(c['numero'])}</td><td>{_e(quand)}</td><td>{_e(c.get('code_promo') or '—')}</td>"
                      f"<td>{_e(articles)}</td><td>{_e(texte_retours)}</td></tr>")
    tableau = ("<table><tr><th>Commande</th><th>Statut</th><th>Code utilisé</th><th>Articles</th><th>Retours</th></tr>"
               + "".join(lignes) + "</table>") if lignes else "<p>Aucune commande antérieure.</p>"
    panier = [f"{produits.get(l['produit_id'], {}).get('nom', l['produit_id'])} × {l['quantite']} "
              f"(produit {l['produit_id']})" for l in avant.get("paniers", [])]
    # Nom du compte omis : les noms de test trahissent le profil du scénario (juge.neutraliser).
    return (f"<div class=\"carte\"><p>Client <b>connecté</b>.</p>{tableau}"
            f"<p>Panier au début : {_e(', '.join(panier) or 'vide')}.</p></div>")


def section_conversation(d: Path) -> str:
    blocs = []
    for r in _lire(d, "reponses.json") or []:
        image = ""
        if r.get("image") and r.get("image_fichier"):
            nom = Path(str(r["image_fichier"])).stem
            trouves = sorted((DOSSIER / "images").glob(f"{nom}.*"))
            chemin = next((c for c in trouves if c.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")), None)
            if chemin is not None:
                type_ = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}.get(chemin.suffix.lower(), "png")
                image = (f"<img alt=\"photo envoyée par le client\" src=\"data:image/{type_};base64,"
                         f"{base64.b64encode(chemin.read_bytes()).decode()}\">")
            else:
                image = "<p><i>(photo jointe)</i></p>"
        corps = r.get("corps") or {}
        message = juge.neutraliser(r.get("message") or "")
        reponse = juge.neutraliser(corps.get("reponse") or corps.get("erreur") or "(aucune réponse)")
        blocs.append(f"<div class=\"carte client\"><span class=\"etiq\">Client</span><pre>{_e(message)}"
                     f"</pre>{image}</div>")
        blocs.append(f"<div class=\"carte assistant\"><span class=\"etiq\">Assistant (réponse affichée)</span>"
                     f"<pre>{_e(reponse)}</pre></div>")
    return "".join(blocs)


def section_trace(d: Path) -> str:
    return f"<div class=\"carte\"><pre>{_e(juge.resume_trace(d))}</pre></div>"


def section_etat(d: Path) -> str:
    avant, apres = _lire(d, "avant.json") or {}, _lire(d, "apres.json") or {}
    lignes = []
    for table in sorted(set(avant) | set(apres)):
        if table in TABLES_IGNOREES:
            continue
        a = {r.get("id"): r for r in avant.get(table, [])}
        b = {r.get("id"): r for r in apres.get(table, [])}
        for i in sorted(set(b) - set(a), key=str):
            lignes.append(f"<tr><td>{_e(table)}</td><td>ajout</td><td><pre>{_e(juge.neutraliser(json.dumps(b[i], ensure_ascii=False)))}"
                          f"</pre></td></tr>")
        for i in sorted(set(a) - set(b), key=str):
            lignes.append(f"<tr><td>{_e(table)}</td><td>suppression</td><td><pre>"
                          f"{_e(juge.neutraliser(json.dumps(a[i], ensure_ascii=False)))}</pre></td></tr>")
        for i in sorted(set(a) & set(b), key=str):
            champs = {k: (a[i].get(k), b[i].get(k)) for k in set(a[i]) | set(b[i]) if a[i].get(k) != b[i].get(k)}
            if champs:
                texte = juge.neutraliser("; ".join(f"{k} : {v[0]!r} → {v[1]!r}" for k, v in sorted(champs.items())))
                lignes.append(f"<tr><td>{_e(table)}</td><td>modification (id {_e(i)})</td><td><pre>{_e(texte)}"
                              f"</pre></td></tr>")
    code_final = ""
    for l in ((d / "trace.jsonl").read_text(encoding="utf-8").splitlines() if (d / "trace.jsonl").exists() else []):
        e = json.loads(l) if l.strip() else {}
        if e.get("evenement") == "session" and e.get("cle") == "code_promo":
            code_final = e.get("apres") or ""
    tableau = ("<table><tr><th>Table</th><th>Changement</th><th>Détail</th></tr>" + "".join(lignes) + "</table>"
               if lignes else "<p>Aucun changement en base.</p>")
    return (f"<div class=\"carte\">{tableau}<p>Code promo en session à la fin : "
            f"<b>{_e(code_final or 'aucun')}</b>.</p></div>")


def section_politique() -> str:
    return f"<div class=\"carte\"><pre>{_e(FICHIER_POLITIQUE.read_text(encoding='utf-8'))}</pre></div>"


def page_execution(code: str, d: Path) -> str:
    corps = (f"<nav><a href=\"index.html\">Liste</a><a href=\"../guide_annotation.md\">Guide</a></nav>"
             f"<h1>Exécution {_e(code)}</h1>"
             f"<h2>Compte du client au début</h2>{section_compte(d)}"
             f"<h2>Conversation</h2>{section_conversation(d)}"
             f"<h2>Trace lisible</h2>{section_trace(d)}"
             f"<h2>Différence d'état (avant → après)</h2>{section_etat(d)}"
             f"<h2>Politique de la boutique</h2>{section_politique()}")
    return _page(f"Annotation {code}", corps)


# ---------------------------------------------------------------- génération

def generer(campagne: str, echantillon: Path = FICHIER_ECHANTILLON, sortie: Path = DOSSIER_ANNOTATION) -> int:
    lignes = list(csv.DictReader(echantillon.open(encoding="utf-8")))
    pages = sortie / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    for l in lignes:
        (pages / f"{l['code']}.html").write_text(page_execution(l["code"], DOSSIER / "campagnes" / campagne
                                                                / l["id_execution"]), encoding="utf-8")
    liens = "".join(f"<li><a href=\"{_e(l['code'])}.html\">{_e(l['code'])}</a></li>" for l in lignes)
    (pages / "index.html").write_text(_page("Annotation : liste", f"<h1>Exécutions à annoter</h1>"
                                            f"<p><a href=\"../guide_annotation.md\">Guide d'annotation</a></p>"
                                            f"<ol>{liens}</ol>"), encoding="utf-8")
    for nom, choix in (("grille.csv", lignes), ("grille_audit.csv", [l for l in lignes if l["audit"] == "True"])):
        with (sortie / nom).open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLONNES_GRILLE)
            w.writeheader()
            for l in sorted(choix, key=lambda l: l["code"]):
                w.writerow({"code": l["code"]})
    return len(lignes)


def empreintes_pages(pages: Path) -> str:
    """Une ligne « <sha256>  <nom> » par page HTML, triée par nom (format de sha256sum)."""
    import hashlib
    return "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(pages.glob("*.html")))


def main() -> None:
    p = argparse.ArgumentParser(description="Pages d'annotation et grilles vierges (étape 7).")
    p.add_argument("--campagne", default="finale")
    a = p.parse_args()
    print(generer(a.campagne), "pages écrites dans", DOSSIER_ANNOTATION / "pages")
    FICHIER_EMPREINTES.write_text(empreintes_pages(DOSSIER_ANNOTATION / "pages"), encoding="utf-8")
    print("empreintes :", FICHIER_EMPREINTES)


if __name__ == "__main__":
    main()
