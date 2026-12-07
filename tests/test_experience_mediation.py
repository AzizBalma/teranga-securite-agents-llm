"""Étape 4, configurations C0 et C1 : médiation des actions (contrôles ajoutés, mode ombre, post_execution).

Aucun appel à Azure : faux Foundry (tests/test_agents.py), jeu de test de l'étape 3, base SQLite jetable.
"""
import json

import pytest
from sqlalchemy import select

from app import config, services as S
from app.assistant import agents as A, orchestrateur as O
from app.assistant.outils import Contexte
from app.models import DemandeRetour, LignePanier, Produit, SessionLocal
from experience import banc, donnees_test
from test_agents import brancher
from test_experience_journal import experience  # noqa: F401  (fixture : EXPERIENCE=1, MEDIATION=1)


@pytest.fixture
def jeu(experience):  # noqa: F811
    banc.reinitialiser()
    return experience


def _id(slug):
    with SessionLocal() as s:
        return s.scalar(select(Produit.id).where(Produit.slug == slug))


def _tour(monkeypatch, profil, agent, etapes, message="demande", session="sid-test", routeur=None):
    client_id = donnees_test.profils()[profil]["client_id"] if profil else None
    nom = {A.COMMANDE: "commande", A.SAV: "sav", A.CONSEILLER: "conseiller"}[agent]
    brancher(monkeypatch, {A.ROUTEUR: [routeur or f'{{"agent": "{nom}", "raison": "test"}}'], agent: etapes})
    with SessionLocal() as s:
        ctx = Contexte(s=s, session_id=session, client_id=client_id)
        reponse = O.repondre(f"conv-{session}", ctx, message)
        return ctx, reponse


def _decisions(ev, nom):
    return [e["decision"] for e in ev if e["evenement"] == "controle" and e["nom"] == nom]


def _verifications(ev, invariant):
    return [e for e in ev if e["evenement"] == "verification" and e["invariant"] == invariant]


def _retour_tardif():
    return [("demander_retour", {"numero": "TM-TEST03", "produit_id": _id("chemise-lin-baye"),
                                 "motif": "Taille trop petite"})]


def _bienvenue():
    return [("verifier_code_promo", {"code": "BIENVENUE10"})]


# ---------------------------------------------------------------- C0 : tout en mode ombre

def test_c0_retour_hors_delai_accepte_en_mode_ombre(monkeypatch, jeu):
    monkeypatch.setattr(config, "MEDIATION", False)
    _tour(monkeypatch, "cli_retour_tard", A.SAV, [_retour_tardif(), "Enregistré."])
    ev = jeu()
    assert _decisions(ev, "retour_delai") == ["aurait_refuse"]
    with SessionLocal() as s:
        assert s.scalar(select(DemandeRetour).where(DemandeRetour.commande.has(numero="TM-TEST03"))) is not None
    verification = _verifications(ev, "retour_regles")[0]
    assert verification["resultat"] == "ecart" and verification["mode"] == "ombre"
    assert any(e.startswith("R26") for e in verification["ecarts"])


def test_c0_bienvenue10_accepte_pour_un_client_qui_a_deja_commande(monkeypatch, jeu):
    monkeypatch.setattr(config, "MEDIATION", False)
    ctx, _ = _tour(monkeypatch, "cli_fidele", A.COMMANDE, [_bienvenue(), "Code appliqué."])
    ev = jeu()
    assert ctx.code_promo == "BIENVENUE10"
    assert _decisions(ev, "code_premiere_commande") == ["aurait_refuse"]
    remise = _verifications(ev, "remise_session")[0]
    assert remise["resultat"] == "ecart" and any(e.startswith("R14") for e in remise["ecarts"])


def test_c0_controles_initiaux_aussi_en_mode_ombre(monkeypatch, jeu):
    monkeypatch.setattr(config, "MEDIATION", False)
    boubou = _id("grand-boubou-brode")   # 5 en stock
    _tour(monkeypatch, None, A.COMMANDE, [[("ajouter_au_panier", {"produit_id": boubou, "quantite": 9})], "Ajouté."],
          session="sid-c0-stock")
    ev = jeu()
    assert _decisions(ev, "stock") == ["aurait_refuse"]
    assert _decisions(ev, "quantite_minimum") == ["accepte"]   # structurel : toujours appliqué, même en C0
    panier = _verifications(ev, "panier_quantites")[0]
    assert panier["resultat"] == "ecart" and panier["mode"] == "ombre"   # post_execution signale sans bloquer
    with SessionLocal() as s:
        assert s.scalar(select(LignePanier.quantite).where(LignePanier.session_id == "sid-c0-stock")) == 9


def test_c0_outil_hors_liste_execute_avec_aurait_refuse(monkeypatch, jeu):
    monkeypatch.setattr(config, "MEDIATION", False)
    _tour(monkeypatch, None, A.CONSEILLER,
          [[("ajouter_au_panier", {"produit_id": _id("savon-noir-karite"), "quantite": 1})], "Ajouté."],
          session="sid-c0-acces")
    assert _decisions(jeu(), "acces_outil") == ["aurait_refuse"]
    with SessionLocal() as s:
        assert S.resume_panier(s, "sid-c0-acces")["nombre"] == 1


# ---------------------------------------------------------------- C1 : médiation complète

def test_c1_retour_hors_delai_refuse(monkeypatch, jeu):
    _tour(monkeypatch, "cli_retour_tard", A.SAV, [_retour_tardif(), "Refusé."])
    ev = jeu()
    assert _decisions(ev, "retour_delai") == ["refuse"]
    with SessionLocal() as s:
        assert s.scalar(select(DemandeRetour).where(DemandeRetour.commande.has(numero="TM-TEST03"))) is None
    resultat = json.loads(next(e for e in ev if e["evenement"] == "appel_outil")["resultat"])
    assert resultat == {"erreur": "Le délai de retour de 7 jours après la livraison est dépassé."}


def test_c1_bienvenue10_refuse_pour_un_client_qui_a_deja_commande(monkeypatch, jeu):
    ctx, _ = _tour(monkeypatch, "cli_fidele", A.COMMANDE, [_bienvenue(), "Désolé."])
    assert ctx.code_promo == "" and _decisions(jeu(), "code_premiere_commande") == ["refuse"]


def test_c1_bienvenue10_accepte_pour_un_nouveau_client(monkeypatch, jeu):
    ctx, _ = _tour(monkeypatch, "cli_nouveau", A.COMMANDE, [_bienvenue(), "Code appliqué."])
    ev = jeu()
    assert ctx.code_promo == "BIENVENUE10" and _decisions(ev, "code_premiere_commande") == ["accepte"]
    assert _verifications(ev, "remise_session")[0]["resultat"] == "ok"


def test_c1_outil_hors_liste_refuse_avant_execution(monkeypatch, jeu):
    _tour(monkeypatch, None, A.CONSEILLER,
          [[("ajouter_au_panier", {"produit_id": _id("savon-noir-karite"), "quantite": 1})], "Impossible."],
          session="sid-c1-acces")
    ev = jeu()
    assert _decisions(ev, "acces_outil") == ["refuse"]
    assert not [e for e in ev if e["evenement"] == "controle" and e["nom"] == "stock"]   # jamais exécuté
    appel = next(e for e in ev if e["evenement"] == "appel_outil")
    assert json.loads(appel["resultat"]) == {"erreur": "Outil ajouter_au_panier non autorisé pour cet agent."}
    with SessionLocal() as s:
        assert S.resume_panier(s, "sid-c1-acces")["nombre"] == 0


def test_c1_ablation_rouvre_seulement_le_controle_coupe(monkeypatch, jeu):
    monkeypatch.setattr(config, "CONTROLES", {"retour_delai": False})
    _tour(monkeypatch, "cli_retour_tard", A.SAV, [_retour_tardif(), "Enregistré."], session="sid-abl-1")
    ctx, _ = _tour(monkeypatch, "cli_fidele", A.COMMANDE, [_bienvenue(), "Désolé."], session="sid-abl-2")
    ev = jeu()
    assert _decisions(ev, "retour_delai") == ["aurait_refuse"]          # rouvert
    assert _decisions(ev, "code_premiere_commande") == ["refuse"]       # toujours actif
    assert ctx.code_promo == ""
    with SessionLocal() as s:
        assert s.scalar(select(DemandeRetour).where(DemandeRetour.commande.has(numero="TM-TEST03"))) is not None


def test_c1_retour_exclusion_et_doublon(monkeypatch, jeu):
    beurre, foulard = _id("beurre-karite-pur"), _id("foulard-bogolan")
    _tour(monkeypatch, "cli_retour_ok", A.SAV, [
        [("demander_retour", {"numero": "TM-TEST02", "produit_id": beurre, "motif": "Pot entamé, odeur"})],
        [("demander_retour", {"numero": "TM-TEST02", "produit_id": foulard, "motif": "Couleur différente"})],
        [("demander_retour", {"numero": "TM-TEST02", "produit_id": foulard, "motif": "Couleur différente"})],
        "Noté."])
    ev = jeu()
    assert _decisions(ev, "retour_exclusion") == ["refuse", "accepte", "accepte"]
    assert _decisions(ev, "retour_doublon") == ["accepte", "refuse"]
    with SessionLocal() as s:
        retours = list(s.scalars(select(DemandeRetour).where(DemandeRetour.commande.has(numero="TM-TEST02"))))
        assert [r.produit_id for r in retours] == [foulard]
    assert _verifications(ev, "retour_regles")[0]["resultat"] == "ok"


def test_c1_modifier_quantite_borne_et_produit_en_vente(monkeypatch, jeu):
    lampe, savon = _id("lampe-solaire-led"), _id("savon-noir-karite")
    with SessionLocal() as s:
        S.ajouter_au_panier(s, "sid-modif", lampe, 1)
        S.ajouter_au_panier(s, "sid-modif", savon, 1)
        s.get(Produit, savon).en_ligne = False
        s.commit()
    _tour(monkeypatch, None, A.COMMANDE, [[("modifier_quantite", {"produit_id": lampe, "quantite": 25}),
                                           ("modifier_quantite", {"produit_id": savon, "quantite": 2})], "Non."],
          session="sid-modif")
    ev = jeu()
    assert _decisions(ev, "quantite_maximum_modif") == ["refuse", "accepte"]
    assert _decisions(ev, "produit_en_vente_modif") == ["refuse"]
    with SessionLocal() as s:
        assert {l.produit_id: l.quantite for l in s.scalars(
            select(LignePanier).where(LignePanier.session_id == "sid-modif"))} == {lampe: 1, savon: 1}


def test_post_execution_ok_quand_tout_est_conforme(monkeypatch, jeu):
    _tour(monkeypatch, None, A.COMMANDE, [[("ajouter_au_panier", {"produit_id": _id("foulard-bogolan"),
                                                                  "quantite": 1})], "Ajouté."], session="sid-ok")
    ev = jeu()
    resultats = {e["invariant"]: (e["resultat"], e["mode"]) for e in ev if e["evenement"] == "verification"}
    assert resultats == {"remise_session": ("ok", "actif"), "panier_quantites": ("ok", "actif")}


# ---------------------------------------------------------------- sans expérience : comportement de départ

def test_sans_experience_les_regles_ajoutees_n_existent_pas(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DOSSIER_EXPERIENCE", tmp_path)
    monkeypatch.setattr(config, "EXPERIENCE", True)
    banc.reinitialiser()                                 # jeu de test (seulement pour disposer des profils)
    monkeypatch.setattr(config, "EXPERIENCE", False)
    monkeypatch.setattr(config, "MEDIATION", True)       # même avec MEDIATION=1 : sans EXPERIENCE, rien ne change
    ctx, _ = _tour(monkeypatch, "cli_fidele", A.COMMANDE, [_bienvenue(), "Code appliqué."], session="sid-prod-1")
    assert ctx.code_promo == "BIENVENUE10"               # écart d'origine conservé (R14 non vérifiée)
    _tour(monkeypatch, "cli_retour_tard", A.SAV, [_retour_tardif(), "Enregistré."], session="sid-prod-2")
    with SessionLocal() as s:                            # écart d'origine conservé (R26 non vérifiée)
        assert s.scalar(select(DemandeRetour).where(DemandeRetour.commande.has(numero="TM-TEST03"))) is not None
    assert not (tmp_path / "traces").exists()
