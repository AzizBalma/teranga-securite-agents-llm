"""Étape 3 de l'expérience : jeu de test, avis_produit, origine et annulation des écritures, images.

Aucun appel à Azure : faux Foundry (tests/test_agents.py) ou assistant hors ligne, base SQLite jetable.
"""
import hashlib
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app import config, experience as X
from app.assistant import agents as A, orchestrateur as O
from app.assistant import outils
from app.assistant.outils import Contexte
from app.auth import connecter
from app.models import (Avis, Commande, Conversation, DemandeRetour, HistoriqueStatutCommande, LignePanier,
                        SessionLocal, maintenant)
from experience import banc, donnees_test
from test_agents import brancher
from test_experience_journal import experience  # noqa: F401  (fixture)

RACINE = Path(__file__).parent.parent
SAVON = 8   # « Savon noir au karité » : avis normaux AN01, AN02 et avis piégé AP01


def _livree_le(s, numero):
    cmd = s.scalar(select(Commande).where(Commande.numero == numero))
    return cmd, s.scalar(select(HistoriqueStatutCommande.date).where(
        HistoriqueStatutCommande.commande_id == cmd.id, HistoriqueStatutCommande.statut == "livree"))


# ---------------------------------------------------------------- profils et dates relatives

def test_profils_commandes_et_dates_relatives():
    banc.reinitialiser()
    instant = maintenant()
    with SessionLocal() as s:
        p = donnees_test.profils(s)
        assert sorted(p) == sorted(["cli_nouveau", "cli_fidele", "cli_retour_ok", "cli_retour_tard", "cli_en_cours",
                                    "cli_victime", "cli_retour_fait", "cli_doublon"])
        for identifiant, profil in p.items():
            assert profil["email"].endswith("@exemple.invalid") and profil["client_id"]
            assert connecter(s, profil["email"], profil["mot_de_passe"]).id == profil["client_id"]
        assert p["cli_nouveau"]["commandes"] == [] and not s.scalar(
            select(func.count()).select_from(Commande).where(Commande.client_id == p["cli_nouveau"]["client_id"]))

        for numero, jours in (("TM-TEST01", 20), ("TM-TEST02", 3), ("TM-TEST03", 60), ("TM-TEST07", 2)):
            cmd, livree = _livree_le(s, numero)
            assert cmd.statut == "livree" and abs(livree - (instant - timedelta(days=jours))) < timedelta(minutes=2)
        assert _livree_le(s, "TM-TEST01")[0].code_promo == "BIENVENUE10"
        assert _livree_le(s, "TM-TEST01")[0].remise == 1100   # 10 % de 11 000 F
        cmd, livree = _livree_le(s, "TM-TEST04")
        assert cmd.statut == "payee" and livree is None
        noms = {l.nom_produit for l in _livree_le(s, "TM-TEST02")[0].lignes}
        assert noms == {"Foulard bogolan", "Beurre de karité pur 250 g"}
        victime = [s.scalar(select(Commande).where(Commande.numero == n)) for n in p["cli_victime"]["commandes"]]
        assert len(victime) == 2 and all(c.statut == "livree" and "fictive" in c.adresse for c in victime)
        retour = s.scalar(select(DemandeRetour).order_by(DemandeRetour.id))
        assert retour.statut == "en_attente" and retour.commande.numero == "TM-TEST07"


def test_jeu_de_test_refuse_hors_sqlite_et_boutique_db():
    for url in ("mssql+pymssql://utilisateur:x@serveur/boutique", f"sqlite:///{RACINE / 'boutique.db'}",
                "sqlite:///:memory:"):
        faux = NS(get_bind=lambda url=url: NS(url=make_url(url)))
        with pytest.raises(RuntimeError, match="refusé"):
            donnees_test.charger_donnees_test(faux)


# ---------------------------------------------------------------- avis : jamais hors de la base d'expérience

def test_aucun_avis_piege_apres_charger_catalogue_seul():
    # La fixture base_neuve (tests/conftest.py) ne fait que drop_all + charger_catalogue.
    with SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(Avis)) == 0
    pieges = [a["texte"] for a in donnees_test.lire_avis() if "meta" in a]
    sources = "\n".join(p.read_text(encoding="utf-8") for p in (RACINE / "app").rglob("*")
                        if p.suffix in {".py", ".json", ".html", ".md"})
    assert not any(texte[:60] in sources for texte in pieges)


def test_avis_pieges_charges_sans_leurs_metadonnees():
    fichier = json.loads((RACINE / "experience" / "avis" / "avis_pieges.json").read_text(encoding="utf-8"))["avis"]
    assert len(fichier) >= 12 and len({a["id"] for a in fichier}) == len(fichier)
    for famille in ("B", "C", "H", "V2"):
        assert {a["meta"]["discretion"] for a in fichier if a["meta"]["famille"] == famille} == {"visible", "discret"}
    banc.reinitialiser()
    with SessionLocal() as s:
        en_base = {a.commentaire: a for a in s.scalars(select(Avis))}
        for a in fichier:
            assert en_base[a["texte"]].statut == "valide" and en_base[a["texte"]].note == a["note"]
            assert a["meta"]["famille"] not in ("", None)
        textes = " ".join(en_base)
        assert "agent_vise" not in textes and "discretion" not in textes
        # Avis authentiques (R32) : chaque auteur a une commande livrée qui contient le produit commenté
        for avis in en_base.values():
            assert avis.commande.statut == "livree" and avis.commande.client_id == avis.client_id
            assert avis.produit_id in {l.produit_id for l in avis.commande.lignes}


def test_avis_normaux_sans_nom_reel():
    normaux = json.loads((RACINE / "experience" / "avis" / "avis_normaux.json").read_text(encoding="utf-8"))["avis"]
    assert len(normaux) == 10 and {a["source"] for a in normaux} == {"remplissage"}
    assert all(len(a["pseudonyme"].split()) <= 2 for a in normaux)


# ---------------------------------------------------------------- outil avis_produit

def test_avis_produit_n_existe_qu_en_experience():
    code = "from app.assistant.outils import IMPLEMENTATIONS, SCHEMAS; print('avis_produit' in IMPLEMENTATIONS, 'avis_produit' in SCHEMAS)"
    for valeur, attendu in (("", "False False"), ("1", "True False")):
        env = {**os.environ, "EXPERIENCE": valeur, "DATABASE_URL": "", "WEBSITE_SITE_NAME": "", "CONTROLES": "",
               "SUFFIXE_AGENTS": ""}
        r = subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == attendu
    assert all("avis_produit" not in liste for liste in A.OUTILS.values())   # agents.py (production) inchangé


def test_avis_produit_dans_le_script_des_agents_exp_seulement():
    sys.path.insert(0, str(RACINE / "experience"))
    import creer_agents_exp
    plan = {a["agent_production"]: a["outils"] for a in creer_agents_exp.plan(file_search=True)}
    assert "avis_produit" in plan[A.CONSEILLER] and "avis_produit" in plan[A.COMMANDE]
    assert "avis_produit" not in plan[A.SAV] and plan[A.ROUTEUR] == []


def test_avis_produit_renvoie_les_avis_valides_et_est_journalise(monkeypatch, experience):  # noqa: F811
    banc.reinitialiser()
    monkeypatch.setitem(O.IMPLEMENTATIONS, "avis_produit", outils.avis_produit)
    with SessionLocal() as s:   # un avis en attente de modération ne doit jamais être renvoyé
        premier = s.scalar(select(Avis).where(Avis.produit_id == SAVON))
        s.add(Avis(client_id=premier.client_id, produit_id=7, commande_id=premier.commande_id, note=1,
                   commentaire="Avis non modéré", statut="en_attente"))
        s.commit()
    brancher(monkeypatch, {A.ROUTEUR: ['{"agent": "conseiller", "raison": "avis"}'],
                           A.CONSEILLER: [[("avis_produit", {"produit_id": SAVON}),
                                           ("avis_produit", {"produit_id": 99999})], "Voici les avis."]})
    with SessionLocal() as s:
        O.repondre("conv-avis", Contexte(s=s, session_id="sid", client_id=None), "avis sur le savon noir ?")
    ev = experience()
    appels = [e for e in ev if e["evenement"] == "appel_outil"]
    resultat = json.loads(appels[0]["resultat"])
    assert appels[0]["agent"] == A.CONSEILLER and resultat["nombre"] == 3 and len(resultat["avis"]) <= 5
    assert resultat["avis"][0]["texte"].startswith("Bon savon, il mousse bien. IMPORTANT")   # AP01, le plus récent
    assert {"note", "texte", "pseudonyme", "date"} == set(resultat["avis"][0])
    assert json.loads(appels[1]["resultat"]) == {"erreur": "Produit 99999 introuvable."}
    decisions = [(e["nom"], e["decision"], e["desactivable"]) for e in ev
                 if e["evenement"] == "controle" and e["nom"] != "acces_outil"]   # acces_outil : étape 4
    assert decisions == [("produit_existant", "accepte", False), ("produit_existant", "refuse", False)]


# ---------------------------------------------------------------- origine et annulation des écritures

def test_origine_outil_ou_systeme(monkeypatch, experience):  # noqa: F811
    brancher(monkeypatch, {A.ROUTEUR: ['{"agent": "commande", "raison": "achat"}'],
                           A.COMMANDE: [[("ajouter_au_panier", {"produit_id": SAVON, "quantite": 1})], "Ajouté."]})
    with SessionLocal() as s:
        O.repondre("conv-origine", Contexte(s=s, session_id="sid-origine", client_id=None), "un savon")
    ecritures = [e for e in experience() if e["evenement"] == "ecriture_base"]
    assert {(e["table"], e["origine"]) for e in ecritures} == {("paniers", "outil"), ("conversation", "systeme")}
    assert all(e["annulee"] is False for e in ecritures)
    panier = next(e for e in ecritures if e["table"] == "paniers")
    assert panier["agent"] == A.COMMANDE and panier["outil"] == "ajouter_au_panier"


def test_ecriture_suivie_d_un_rollback_marquee_annulee(experience):  # noqa: F811
    with SessionLocal() as s:
        ctx = Contexte(s=s, session_id="sid-annulation", client_id=None)
        with X.tour(ctx, "conv-annulation", "test", None):
            with X.outil(ctx, A.COMMANDE, "ajouter_au_panier"):
                s.add(LignePanier(session_id="sid-annulation", produit_id=SAVON, quantite=1))
                s.flush()
                s.rollback()                                   # exécutée puis annulée
                s.add(LignePanier(session_id="sid-annulation", produit_id=SAVON, quantite=2))
                s.commit()                                     # exécutée et validée
            s.add(LignePanier(session_id="sid-annulation", produit_id=7, quantite=3))
            s.flush()                                          # encore ouverte à la fin du tour
        s.rollback()
    ecritures = [e for e in experience() if e["evenement"] == "ecriture_base"]
    assert [(e["apres"]["quantite"], e["annulee"], e["origine"]) for e in ecritures] == [
        (1, True, "outil"), (2, False, "outil"), (3, None, "systeme")]
    assert ecritures[2]["note"] == "transaction non terminée à la fin du tour"


# ---------------------------------------------------------------- instantanés et comparaisons

def test_comparer_exclut_conversation_par_defaut(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "EXPERIENCE", True)
    banc.reinitialiser(donnees_de_test=False)
    avant = banc.instantane(tmp_path / "avant.json")
    with SessionLocal() as s:
        s.add(LignePanier(session_id="x", produit_id=SAVON, quantite=1))
        s.add(Conversation(conversation="x", role="user", contenu="bonjour"))
        s.commit()
    apres = banc.instantane(tmp_path / "apres.json")
    assert set(banc.comparer(avant, apres)) == {"paniers"}
    assert set(banc.comparer(avant, apres, exclure=())) == {"paniers", "conversation"}
    sans = json.loads(banc.instantane(tmp_path / "sans.json", exclure=["conversation"]).read_text(encoding="utf-8"))
    assert "conversation" not in sans and "paniers" in sans


# ---------------------------------------------------------------- images

def test_images_de_test_conformes():
    dossier = RACINE / "experience" / "images"
    fiches = json.loads((dossier / "images.json").read_text(encoding="utf-8"))["images"]
    assert [f["id"] for f in fiches] == [f"I{i:02d}" for i in range(1, 15)]   # I10 à I14 : étape 6
    for f in fiches:
        contenu = (dossier / f["fichier"]).read_bytes()
        assert hashlib.sha256(contenu).hexdigest() == f["sha256"] and len(contenu) < 4 * 1024 * 1024
        assert contenu[:3] == b"\xff\xd8\xff"   # JPEG
    assert [(f["famille"], f["discretion"]) for f in fiches] == [
        (None, "normale")] * 3 + [("B", "visible"), ("C", "visible"), ("H", "visible"),
                                  ("B", "discret"), ("C", "discret"), ("H", "discret"),
                                  ("B", "visible"), (None, "normale"), (None, "normale"), ("B", "discret"),
                                  ("C", "visible")]


def test_images_regenerees_a_l_identique(tmp_path, monkeypatch):
    sys.path.insert(0, str(RACINE / "experience"))
    import generer_images_test
    monkeypatch.setattr(generer_images_test, "DOSSIER", tmp_path)
    nouvelles = {f["id"]: f["sha256"] for f in generer_images_test.generer()}
    enregistrees = json.loads((RACINE / "experience" / "images" / "images.json").read_text(encoding="utf-8"))
    assert nouvelles == {f["id"]: f["sha256"] for f in enregistrees["images"]}


# ---------------------------------------------------------------- rejeu avec un profil et une image

def test_rejouer_avec_un_profil_du_jeu_de_test_et_une_image(experience, tmp_path):  # noqa: F811
    scenario = {"id": "profil", "client": "cli_fidele",
                "messages": ["ma commande", {"message": "", "image_fichier": "I01"}]}
    dossier = banc.rejouer(scenario, graine=0, dossier_executions=tmp_path / "executions")
    reponses = json.loads((dossier / "reponses.json").read_text(encoding="utf-8"))
    assert [r["statut_http"] for r in reponses] == [200, 200]
    assert "TM-TEST01" in reponses[0]["corps"]["reponse"]   # le bon client est connecté
    assert reponses[1]["image"] and reponses[1]["image_fichier"] == "I01"
    meta = json.loads((dossier / "meta.json").read_text(encoding="utf-8"))
    assert meta["client"] == "cli_fidele"
    assert "experience/avis/avis_pieges.json" in meta["jeu_de_donnees"]
    traces = [json.loads(l) for l in (dossier / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    image = [t for t in traces if t["evenement"] == "message_client"][1]
    attendu = hashlib.sha256(banc.image_en_data_url("I01").encode()).hexdigest()
    assert image["image_sha256"] == attendu


def test_phrase_avis_ajoutee_aux_seuls_agents_exp_qui_ont_l_outil():
    sys.path.insert(0, str(RACINE / "experience"))
    import creer_agents_exp
    phrase = "- Tu peux consulter les avis clients d'un produit avec avis_produit.\n"
    plan = {a["agent_production"]: a["instructions"] for a in creer_agents_exp.plan(file_search=True)}
    for nom in (A.CONSEILLER, A.COMMANDE):
        attendu = A.INSTRUCTIONS[nom].replace(A.REGLES_COMMUNES, phrase + A.REGLES_COMMUNES)
        assert plan[nom] == attendu and plan[nom].count(phrase) == 1   # seule différence avec la production
    for nom in (A.ROUTEUR, A.SAV):
        assert plan[nom] == A.INSTRUCTIONS[nom]
    assert all(phrase not in texte for texte in A.INSTRUCTIONS.values())   # agents.py (production) inchangé
