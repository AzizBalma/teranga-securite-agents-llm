"""Tableau de bord de l'assistant : calculs à partir des traces, graphiques SVG, accès protégé."""
from datetime import datetime, timedelta, timezone

from app import statistiques, traces
from app.main import app
from tests.test_site import ClientTest

MAINTENANT = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)


def trace(etape, il_y_a_heures=1, **details):
    moment = (MAINTENANT - timedelta(hours=il_y_a_heures)).isoformat(timespec="seconds")
    return {"horodatage": moment, "conversation": details.pop("conversation", "c1"), "etape": etape, **details}


TRACES = [
    trace("message_client", conversation="c1"),
    trace("routage", conversation="c1", agent="teranga-conseiller", duree_ms=400, jetons_entree=100, jetons_sortie=10),
    trace("outil", conversation="c1", agent="teranga-conseiller", outil="rechercher_produits"),
    trace("reponse", conversation="c1", agent="teranga-conseiller", duree_ms=2000, jetons_entree=800, jetons_sortie=90),
    trace("message_client", conversation="c1"),
    trace("routage", conversation="c1", agent="teranga-commande", duree_ms=600, jetons_entree=120, jetons_sortie=12),
    trace("reponse", conversation="c1", agent="teranga-commande", duree_ms=4000, jetons_entree=900, jetons_sortie=60),
    trace("message_client", conversation="c2", il_y_a_heures=30),
    trace("routage", conversation="c2", agent="teranga-sav", duree_ms=500, il_y_a_heures=30),
    trace("outil", conversation="c2", agent="teranga-sav", outil="demander_conseiller", il_y_a_heures=30),
    trace("reponse", conversation="c2", agent="teranga-sav", duree_ms=0, mode="transfert_direct", il_y_a_heures=30),
    trace("erreur", conversation="c3", erreur="TimeoutError"),
    trace("decision_humaine", conversation="retour-4", decision="acceptee", par="Fatou"),
    trace("filtre_contenu", conversation="c1", agent="teranga-conseiller", decision="nouvel essai"),
    # Hors période : ignoré
    trace("message_client", conversation="ancienne", il_y_a_heures=24 * 40),
    trace("erreur", conversation="ancienne", il_y_a_heures=24 * 40),
]


def test_statistiques_calculees_depuis_les_traces():
    stats = statistiques.statistiques_assistant(TRACES, jours=30, maintenant=MAINTENANT)
    assert stats["conversations"] == 2 and stats["messages"] == 3
    assert stats["messages_par_agent"] == [("teranga-routeur", "Routeur", 3), ("teranga-conseiller", "Conseiller", 1),
                                           ("teranga-commande", "Commande", 1), ("teranga-sav", "Service client", 1)]
    assert stats["temps_moyen_ms"] == 3000          # le transfert direct n'est pas un temps de modèle
    assert stats["temps_routeur_ms"] == 500
    assert (stats["jetons_entree"], stats["jetons_sortie"]) == (1920, 172)
    assert stats["erreurs"] == 1                    # l'erreur ancienne est hors période
    assert stats["transferts_conseiller"] == 1 and stats["decisions_humaines"] == 1
    assert stats["filtres_contenu"] == 1
    assert len(stats["activite"]) == 14 and stats["activite"][-1] == (MAINTENANT.date(), 2)


def test_graphiques_svg_generes_cote_serveur():
    stats = statistiques.statistiques_assistant(TRACES, maintenant=MAINTENANT)
    agents = statistiques.graphique_agents(stats["messages_par_agent"])
    activite = statistiques.graphique_activite(stats["activite"])
    assert agents.startswith("<svg") and 'role="img"' in agents and "Routeur : 3" in agents
    assert activite.startswith("<svg") and agents.count("<rect") == 8 and activite.count('class="colonne"') == 14
    vide = statistiques.statistiques_assistant([], maintenant=MAINTENANT)
    assert "<svg" in statistiques.graphique_agents(vide["messages_par_agent"])    # pas de division par zéro


def test_tableau_de_bord_assistant_protege_et_affiche(monkeypatch, tmp_path):
    monkeypatch.setattr(traces, "FICHIER", tmp_path / "traces.jsonl")
    for t in TRACES[:7]:
        traces.ecrire(t["conversation"], t["etape"], **{k: v for k, v in t.items()
                                                       if k not in ("horodatage", "conversation", "etape")})
    c = ClientTest(app)
    assert c.get("/admin/assistant", follow_redirects=False).headers["location"] == "/admin/connexion"
    c.post("/admin/connexion", data={"mot_de_passe": "mauvais"})
    assert c.get("/admin/assistant", follow_redirects=False).status_code == 303
    c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
    page = c.get("/admin/assistant")
    assert page.status_code == 200
    for attendu in ("Conversations", "Messages", "Temps moyen de réponse", "Jetons consommés",
                    "1 920 en entrée", "172 en sortie", "Erreurs", "Revues humaines",
                    'class="graphique-agents"', 'class="graphique-activite"'):
        assert attendu in page.text, attendu
