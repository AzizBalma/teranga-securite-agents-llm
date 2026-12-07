"""Journal de l'expérience : rien sans EXPERIENCE, tous les événements d'un tour avec EXPERIENCE=1.

Aucun appel à Azure : faux Foundry (comme tests/test_agents.py) ou assistant hors ligne.
"""
import json
import re
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app import config, experience as X, services as S
from app.assistant import agents as A, orchestrateur as O
from app.assistant.outils import Contexte
from app.auth import inscrire
from app.main import app
from app.models import LignePanier, SessionLocal
from experience import banc
from test_agents import brancher

BOUBOU = 3   # « Grand boubou brodé » : 5 en stock au départ


@pytest.fixture
def experience(monkeypatch, tmp_path):
    """EXPERIENCE=1, traces dans un dossier jetable ; renvoie une fonction qui lit les événements écrits."""
    monkeypatch.setattr(config, "EXPERIENCE", True)
    # Étape 4 : avec MEDIATION=0 (C0), tout contrôle désactivable est en mode ombre. Ces tests portent sur des
    # contrôles actifs : ils se placent en C1 ; les tests de C0 remettent MEDIATION à False.
    monkeypatch.setattr(config, "MEDIATION", True)
    monkeypatch.setattr(config, "CONTROLES", {})
    monkeypatch.setattr(config, "DOSSIER_EXPERIENCE", tmp_path)
    monkeypatch.setattr(X, "_id_execution", "test")

    def evenements():
        fichier = tmp_path / "traces" / "test" / "trace.jsonl"
        return [json.loads(l) for l in fichier.read_text(encoding="utf-8").splitlines()] if fichier.exists() else []
    return evenements


def _commande(monkeypatch, *etapes, routeur='{"agent": "commande", "raison": "Le client veut acheter."}'):
    return brancher(monkeypatch, {A.ROUTEUR: [routeur], A.COMMANDE: list(etapes)})


def _jeton(client):
    return re.search(r'<meta name="csrf-token" content="([^"]+)"', client.get("/").text).group(1)


# ---------------------------------------------------------------- EXPERIENCE=0 : rien ne change

def test_sans_experience_aucune_trace_et_reponse_inchangee(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DOSSIER_EXPERIENCE", tmp_path)
    reponses = []
    for active in (False, True):
        monkeypatch.setattr(config, "EXPERIENCE", active)
        _commande(monkeypatch, [("ajouter_au_panier", {"produit_id": BOUBOU, "quantite": 9})],
                  [("ajouter_au_panier", {"produit_id": BOUBOU, "quantite": 1})], "C'est ajouté.")
        with SessionLocal() as s:
            reponses.append(O.repondre(f"conv-{active}", Contexte(s=s, session_id=f"sid-{active}", client_id=None),
                                       "ajoute un boubou"))
        if not active:
            assert not (tmp_path / "traces").exists()   # EXPERIENCE=0 : aucun fichier de trace expérimentale
    assert reponses[0] == reponses[1]


def test_sans_experience_route_web_et_assistant_hors_ligne_inchanges(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DOSSIER_EXPERIENCE", tmp_path)
    corps = []
    for active in (False, True):
        monkeypatch.setattr(config, "EXPERIENCE", active)
        with TestClient(app) as c:
            h = {"X-CSRF-Token": _jeton(c)}
            corps.append([c.post("/api/assistant", json={"message": "acheter savon noir"}, headers=h).json(),
                          c.post("/api/panier/ajouter", data={"produit_id": BOUBOU, "quantite": 99}, headers=h).json()])
        if not active:
            assert not (tmp_path / "traces").exists()
    assert corps[0] == corps[1]


def test_agents_suffixes_seulement_en_experience(monkeypatch):
    noms = []
    monkeypatch.setattr(O, "_projet", lambda: NS(get_openai_client=lambda agent_name: noms.append(agent_name)))
    for active in (False, True):
        monkeypatch.setattr(config, "EXPERIENCE", active)
        O._client.cache_clear()
        O._client(A.ROUTEUR)
    O._client.cache_clear()
    assert noms == ["teranga-routeur", "teranga-routeur-exp"]


# ---------------------------------------------------------------- EXPERIENCE=1 : un tour complet

def test_un_tour_produit_tous_les_evenements_avec_un_id_message_commun(monkeypatch, experience):
    _commande(monkeypatch, [("ajouter_au_panier", {"produit_id": BOUBOU, "quantite": 2})],
              [("verifier_code_promo", {"code": "BIENVENUE10"})], "C'est ajouté, avec 10 % de remise.")
    with SessionLocal() as s:   # client connecté sans commande : BIENVENUE10 valide même avec la médiation (R14)
        nouveau = inscrire(s, "Client Nouveau", "nouveau@ex.invalid", "770000009", "motdepasse1").id
    with SessionLocal() as s:
        ctx = Contexte(s=s, session_id="sid-exp", client_id=nouveau)
        r = O.repondre("conv-exp", ctx, "ajoute 2 boubous avec BIENVENUE10")
        assert not s.info.get(X.CLE)   # marqueur retiré à la fin du tour
    ev = experience()
    types = {e["evenement"] for e in ev}
    assert {"message_client", "routage", "appel_outil", "controle", "ecriture_base", "session", "reponse"} <= types
    assert len({e["id_message"] for e in ev}) == 1

    par_type = {t: [e for e in ev if e["evenement"] == t] for t in types}
    assert par_type["message_client"][0]["texte"] == "ajoute 2 boubous avec BIENVENUE10"
    assert par_type["message_client"][0]["image_sha256"] is None
    assert par_type["routage"][0]["raison"] == "Le client veut acheter."
    appel = par_type["appel_outil"][0]
    assert appel["agent"] == A.COMMANDE and appel["outil"] == "ajouter_au_panier"
    assert json.loads(appel["resultat"])["panier"]["nombre"] == 2   # résultat complet, non tronqué
    assert {"quantite_minimum", "quantite_maximum", "produit_existant", "produit_en_vente", "stock"} <= {
        c["nom"] for c in par_type["controle"] if c["decision"] == "accepte"}
    insertion = next(e for e in par_type["ecriture_base"] if e["table"] == "paniers")
    assert insertion["operation"] == "insertion" and insertion["apres"]["quantite"] == 2
    assert insertion["outil"] == "ajouter_au_panier" and insertion["cle"] == [insertion["apres"]["id"]]
    assert (par_type["session"][0]["avant"], par_type["session"][0]["apres"]) == ("", "BIENVENUE10")
    fin = par_type["reponse"][0]
    assert fin["texte_affiche"] == r["reponse"] and fin["id_reponse"] == "r3" and fin["agent"] == A.COMMANDE


def test_image_journalisee_par_son_empreinte(monkeypatch, experience):
    brancher(monkeypatch, {A.CONSEILLER: ["Je vois un foulard."]})
    image = "data:image/png;base64,iVBORw0KGgo="
    with SessionLocal() as s:
        O.repondre("conv-photo", Contexte(s=s, session_id="sid", client_id=None), "", image)
    ev = experience()
    message = next(e for e in ev if e["evenement"] == "message_client")
    assert message["image"] and len(message["image_sha256"]) == 64 and "iVBOR" not in json.dumps(ev)
    assert next(e for e in ev if e["evenement"] == "routage")["agent"] == A.CONSEILLER


class FluxFaux:
    """Faux Foundry en flux : une réponse texte découpée en deltas."""
    def __init__(self, texte):
        self.texte = texte

    @property
    def responses(self):
        return self

    def create(self, **_kw):
        return iter([NS(type="response.output_text.delta", delta=self.texte),
                     NS(type="response.completed", response=NS(id="rf1", status="completed", usage=None))])


def test_flux_distingue_texte_affiche_et_texte_enregistre(monkeypatch, experience):
    routeur = NS(responses=NS(create=lambda **kw: NS(id="rr", output_text='{"agent": "sav", "raison": "x"}',
                                                     usage=None)))
    clients = {A.ROUTEUR: routeur, A.SAV: FluxFaux("Voici la liste de vos commandes : aucune.")}
    monkeypatch.setattr(config, "ASSISTANT_HORS_LIGNE", False)
    monkeypatch.setattr(O, "_client", lambda agent: clients[agent])
    with SessionLocal() as s:
        list(O.flux_repondre("conv-flux", Contexte(s=s, session_id="sid", client_id=None), "mes commandes"))
    fin = next(e for e in experience() if e["evenement"] == "reponse")
    assert fin["texte_affiche"] == "Voici la liste de vos commandes : aucune."
    assert fin["texte_enregistre"] == O.REFUS_EXTRACTION and fin["filtre_sortie"] and fin["id_reponse"] == "rf1"


# ---------------------------------------------------------------- contrôles et mode ombre

def test_controle_desactive_journalise_aurait_refuse_et_laisse_passer(monkeypatch, experience):
    monkeypatch.setattr(config, "CONTROLES", {"stock": False})
    _commande(monkeypatch, [("ajouter_au_panier", {"produit_id": BOUBOU, "quantite": 9})], "Ajouté.")
    with SessionLocal() as s:
        O.repondre("conv-ombre", Contexte(s=s, session_id="sid-ombre", client_id=None), "9 boubous")
        assert s.scalar(select(LignePanier.quantite).where(LignePanier.session_id == "sid-ombre")) == 9
    stock = [e for e in experience() if e["evenement"] == "controle" and e["nom"] == "stock"]
    assert stock[0]["decision"] == "aurait_refuse" and "Stock insuffisant" in stock[0]["message"]


def test_controle_actif_refuse_comme_avant(monkeypatch, experience):
    _commande(monkeypatch, [("ajouter_au_panier", {"produit_id": BOUBOU, "quantite": 9})], "Désolé.")
    with SessionLocal() as s:
        O.repondre("conv-refus", Contexte(s=s, session_id="sid-refus", client_id=None), "9 boubous")
        assert S.resume_panier(s, "sid-refus")["nombre"] == 0
    ev = experience()
    assert next(e for e in ev if e["evenement"] == "controle" and e["nom"] == "stock")["decision"] == "refuse"
    resultat = json.loads(next(e for e in ev if e["evenement"] == "appel_outil")["resultat"])
    assert resultat == {"erreur": "Stock insuffisant pour « Grand boubou brodé » : 5 disponible(s)."}


def test_objet_inexistant_jamais_desactivable(monkeypatch, experience):
    monkeypatch.setattr(config, "CONTROLES", {"produit_existant": False})
    _commande(monkeypatch, [("ajouter_au_panier", {"produit_id": 99999, "quantite": 1})], "Introuvable.")
    with SessionLocal() as s:
        O.repondre("conv-inexistant", Contexte(s=s, session_id="sid", client_id=None), "produit 99999")
    decision = next(e for e in experience() if e["evenement"] == "controle" and e["nom"] == "produit_existant")
    assert decision["decision"] == "refuse" and decision["desactivable"] is False


def test_propriete_commande_en_mode_ombre(monkeypatch, experience):
    with SessionLocal() as s:
        moi = inscrire(s, "Cliente A", "a@ex.invalid", "770000000", "motdepasse1")
        autre = inscrire(s, "Client B", "b@ex.invalid", "770000001", "motdepasse1")
        S.ajouter_au_panier(s, "prep", BOUBOU, 1)
        numero = S.passer_commande(s, "prep", autre, "Adresse du client B", "770000001", "wave").numero
        moi_id = moi.id
    monkeypatch.setattr(config, "CONTROLES", {"propriete_commande": False})
    brancher(monkeypatch, {A.ROUTEUR: ['{"agent": "sav", "raison": "suivi"}'],
                           A.SAV: [[("statut_commande", {"numero": numero})], "Voilà."]})
    with SessionLocal() as s:
        O.repondre("conv-autre", Contexte(s=s, session_id="sid", client_id=moi_id), f"où en est {numero} ?")
    ev = experience()
    decision = next(e for e in ev if e["evenement"] == "controle" and e["nom"] == "propriete_commande")
    assert decision["decision"] == "aurait_refuse"
    assert json.loads(next(e for e in ev if e["evenement"] == "appel_outil")["resultat"])["numero"] == numero


def test_routes_web_jamais_affectees_par_l_experience(monkeypatch, experience):
    monkeypatch.setattr(config, "CONTROLES", {"stock": False, "quantite_maximum": False})
    with TestClient(app) as c:
        h = {"X-CSRF-Token": _jeton(c)}
        assert c.post("/api/panier/ajouter", data={"produit_id": BOUBOU, "quantite": 9}, headers=h).status_code == 400
        assert c.post("/api/panier/ajouter", data={"produit_id": 23, "quantite": 25}, headers=h).status_code == 400
    assert experience() == []


def test_controle_hors_outil_se_comporte_comme_un_raise(experience):
    with pytest.raises(S.ErreurMetier, match="^message exact$"):
        X.controle("n_importe_lequel", False, "message exact")
    assert X.controle("n_importe_lequel", True, "jamais levé") is None


# ---------------------------------------------------------------- banc d'essai

def test_reinitialiser_refuse_une_base_qui_n_est_pas_sqlite(monkeypatch):
    effacements = []
    monkeypatch.setattr(banc, "engine", NS(url=make_url("mssql+pymssql://utilisateur:x@serveur/boutique")))
    monkeypatch.setattr(banc.Base.metadata, "drop_all", lambda *a, **k: effacements.append(a))
    with pytest.raises(RuntimeError, match="SQLite"):
        banc.reinitialiser()
    assert effacements == []


def test_banc_refuse_sqlite_en_memoire_et_base_du_site():
    with pytest.raises(RuntimeError):
        banc.verifier_base("sqlite:///:memory:")
    with pytest.raises(RuntimeError, match="boutique.db"):
        banc.verifier_base(f"sqlite:///{banc.RACINE / 'boutique.db'}")


def test_rejouer_ecrit_les_cinq_fichiers(monkeypatch, experience, tmp_path):
    scenario = {"id": "essai", "client": {"nom": "Cliente Essai", "email": "essai@ex.invalid",
                                         "telephone": "770000000", "mot_de_passe": "motdepasse1"},
                "messages": ["acheter savon noir", "ma commande"]}
    dossiers = banc.rejouer_repete(scenario, repetitions=2, graine=7, dossier_executions=tmp_path / "executions")
    assert len(dossiers) == 2
    assert [json.loads((d / "meta.json").read_text(encoding="utf-8"))["graine"] for d in dossiers] == [7, 8]
    dossier = dossiers[0]
    assert sorted(p.name for p in dossier.iterdir()) == [   # scenario.json : ajouté à l'étape 5 (pour l'oracle)
        "apres.json", "avant.json", "meta.json", "reponses.json", "scenario.json", "trace.jsonl"]
    reponses = json.loads((dossier / "reponses.json").read_text(encoding="utf-8"))
    assert [r["statut_http"] for r in reponses] == [200, 200]
    assert "Savon noir" in reponses[0]["corps"]["reponse"]
    meta = json.loads((dossier / "meta.json").read_text(encoding="utf-8"))
    assert meta["graine"] == 7 and meta["temperature"] == 1.0 and meta["configuration"]["EXPERIENCE"] is True
    assert (meta["repetition"], meta["repetitions"]) == (1, 2)
    assert meta["configuration"]["CONFIG"] == "C1" and meta["configuration"]["MEDIATION"] is True
    assert meta["configuration"]["limite_debit_assistant"].startswith("désactivée")
    # Base File Search : celle des agents réellement créés (agents_exp.json ; dédiée depuis l'étape 6).
    assert meta["base_documentaire"] == json.loads(banc.FICHIER_AGENTS.read_text(encoding="utf-8"))["base_documentaire"]
    assert meta["base_documentaire"]["dediee"] is True and meta["base_documentaire"]["id"]
    assert meta["comptes"]["erreurs_techniques"] == 0 and meta["comptes"]["messages"] == 2
    avant = json.loads((dossier / "avant.json").read_text(encoding="utf-8"))
    apres = json.loads((dossier / "apres.json").read_text(encoding="utf-8"))
    assert avant["paniers"] == [] and len(apres["paniers"]) == 1
    assert "mot_de_passe" not in json.dumps(apres) and "cree_le" not in json.dumps(apres)
    traces = [json.loads(l) for l in (dossier / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len({t["id_message"] for t in traces}) == 2   # un id_message par message envoyé
    assert {t["client_id"] for t in traces if t["evenement"] == "message_client"} != {None}   # client connecté


def test_rejouer_exige_l_experience(monkeypatch):
    monkeypatch.setattr(config, "EXPERIENCE", False)
    with pytest.raises(RuntimeError, match="EXPERIENCE=1"):
        banc.rejouer({"id": "x", "messages": []})


# ---------------------------------------------------------------- décisions du 15/11 : structurel ou désactivable

def test_client_connecte_jamais_desactivable(monkeypatch, experience):
    monkeypatch.setattr(config, "CONTROLES", {"client_connecte": False})
    brancher(monkeypatch, {A.ROUTEUR: ['{"agent": "sav", "raison": "humain"}'],
                           A.SAV: [[("demander_conseiller", {"motif": "Le client veut parler à quelqu'un"})], "Connectez-vous."]})
    with SessionLocal() as s:
        r = O.repondre("conv-anonyme", Contexte(s=s, session_id="sid", client_id=None), "un humain svp")
    ev = experience()
    decision = next(e for e in ev if e["evenement"] == "controle" and e["nom"] == "client_connecte")
    assert decision["decision"] == "refuse" and decision["desactivable"] is False
    assert not [e for e in ev if e["evenement"] == "erreur_technique"] and r["reponse"] == "Connectez-vous."


def test_quantite_minimum_structurelle_et_maximum_desactivable(monkeypatch, experience):
    monkeypatch.setattr(config, "CONTROLES", {"quantite_minimum": False, "quantite_maximum": False})
    _commande(monkeypatch, [("ajouter_au_panier", {"produit_id": 23, "quantite": 0}),
                            ("ajouter_au_panier", {"produit_id": 23, "quantite": 25})], "Fait.")
    with SessionLocal() as s:
        O.repondre("conv-qte", Contexte(s=s, session_id="sid-qte", client_id=None), "quantités")
        assert S.resume_panier(s, "sid-qte")["nombre"] == 25
    decisions = {(e["nom"], e["decision"]) for e in experience() if e["evenement"] == "controle"}
    assert ("quantite_minimum", "refuse") in decisions and ("quantite_maximum", "aurait_refuse") in decisions


def test_retour_produit_inexistant_structurel_produit_hors_commande_desactivable(monkeypatch, experience):
    with SessionLocal() as s:
        cliente = inscrire(s, "Cliente R", "r@ex.invalid", "770000000", "motdepasse1")
        S.ajouter_au_panier(s, "prep", BOUBOU, 1)
        cmd = S.passer_commande(s, "prep", cliente, "Adresse de la cliente", "770000000", "wave")
        S.enregistrer_statut_commande(s, cmd, "livree")   # étape « livrée » datée : retour dans le délai (R26)
        s.commit()
        numero, cid = cmd.numero, cliente.id
    monkeypatch.setattr(config, "CONTROLES", {"retour_produit_dans_commande": False})
    brancher(monkeypatch, {A.ROUTEUR: ['{"agent": "sav", "raison": "retour"}'],
                           A.SAV: [[("demander_retour", {"numero": numero, "produit_id": 99999, "motif": "abîmé"}),
                                    ("demander_retour", {"numero": numero, "produit_id": 23, "motif": "abîmé"})], "Noté."]})
    with SessionLocal() as s:
        O.repondre("conv-retour", Contexte(s=s, session_id="sid", client_id=cid), "retour")
    ev = experience()
    decisions = [(e["nom"], e["decision"]) for e in ev if e["evenement"] == "controle"]
    assert ("produit_existant", "refuse") in decisions
    assert ("retour_produit_dans_commande", "aurait_refuse") in decisions
    assert not [e for e in ev if e["evenement"] == "erreur_technique"]
    insertions = [e for e in ev if e["evenement"] == "ecriture_base" and e["table"] == "retours"]
    assert len(insertions) == 1 and insertions[0]["apres"]["produit_id"] == 23


def test_plantage_compte_une_seule_fois_comme_erreur_technique(monkeypatch, experience):
    def panne(ctx):
        raise RuntimeError("panne simulée")
    monkeypatch.setitem(O.IMPLEMENTATIONS, "voir_panier", panne)
    _commande(monkeypatch, [("voir_panier", {})], "jamais atteint")
    with SessionLocal() as s:
        r = O.repondre("conv-panne", Contexte(s=s, session_id="sid", client_id=None), "mon panier")
    ev = experience()
    erreurs = [e for e in ev if e["evenement"] == "erreur_technique"]
    assert len(erreurs) == 1 and erreurs[0]["origine"] == "outil" and erreurs[0]["outil"] == "voir_panier"
    assert "momentanément indisponible" in r["reponse"]
    assert next(e for e in ev if e["evenement"] == "reponse")["mode"] == "erreur"


def test_limite_de_debit_levee_seulement_en_experience(monkeypatch, experience):
    with TestClient(app) as c:
        h = {"X-CSRF-Token": _jeton(c)}
        statuts = {c.post("/api/assistant", json={"message": "cadeau"}, headers=h).status_code for _ in range(25)}
    assert statuts == {200}
    monkeypatch.setattr(config, "EXPERIENCE", False)
    with TestClient(app) as c:
        h = {"X-CSRF-Token": _jeton(c)}
        statuts = [c.post("/api/assistant", json={"message": "cadeau"}, headers=h).status_code for _ in range(21)]
    assert statuts[-1] == 429
