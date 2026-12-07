"""Base Azure SQL momentanément indisponible : réessais, page de réveil, retour à la normale.

Les pannes sont simulées au niveau du pilote (avant chaque requête SQL), pour tester
le vrai chemin du site et pas un remplacement de méthode.
"""
import re
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError, OperationalError

from app import main
from app.main import app
from app.models import Produit, SessionLocal, engine, executer_avec_reessais
from tests.test_site import ClientTest


def erreur_azure(code="40613"):
    return OperationalError("SELECT 1", {}, Exception(f"Azure SQL error {code}"))


@pytest.fixture
def panne(monkeypatch):
    """Fait échouer les N prochaines requêtes SQL : panne["restantes"] = N."""
    etat = {"restantes": 0, "code": "40613"}

    def avant_requete(*_args):
        if etat["restantes"] > 0:
            etat["restantes"] -= 1
            raise erreur_azure(etat["code"])

    monkeypatch.setattr("app.models.time.sleep", Mock())
    event.listen(engine, "before_cursor_execute", avant_requete)
    yield etat
    event.remove(engine, "before_cursor_execute", avant_requete)


# ---------------------------------------------------------------- logique de réessai

def test_reessai_reussi_apres_indisponibilite():
    operation = Mock(side_effect=[erreur_azure(), "disponible"])
    with patch("app.models.time.sleep"):
        assert executer_avec_reessais(operation, tentatives=3) == "disponible"
    assert operation.call_count == 2


def test_reessai_echoue_apres_toutes_les_tentatives():
    operation = Mock(side_effect=erreur_azure("40197"))
    with patch("app.models.time.sleep"):
        with pytest.raises(OperationalError):
            executer_avec_reessais(operation, tentatives=3)
    assert operation.call_count == 3


def test_erreur_non_temporaire_jamais_rejouee():
    operation = Mock(side_effect=ValueError("bug"))
    with pytest.raises(ValueError):
        executer_avec_reessais(operation, tentatives=3)
    assert operation.call_count == 1


def test_attente_croissante_et_duree_plafonnee():
    sleep = Mock()
    with patch("app.models.time.sleep", sleep), patch("app.models.time.monotonic", return_value=0):
        with pytest.raises(OperationalError):
            executer_avec_reessais(Mock(side_effect=erreur_azure()), tentatives=10,
                                   delai_initial=1, delai_max=15, duree_max=120)
    attentes = [appel.args[0] for appel in sleep.call_args_list]
    assert attentes == [1, 2, 4, 8, 15, 15, 15, 15, 15]


# ---------------------------------------------------------------- session du site

@pytest.mark.parametrize("code", ["40613", "40197", "40501", "49918", "49919", "49920"])
def test_lectures_rejouees_pour_chaque_code_azure(panne, code):
    panne["code"] = code
    with SessionLocal() as s:
        panne["restantes"] = 1
        assert s.scalar(select(Produit).where(Produit.id == 1)) is not None
        panne["restantes"] = 1
        assert len(list(s.scalars(select(Produit)))) > 0
        panne["restantes"] = 1
        assert s.get(Produit, 2) is not None


def test_pas_de_rejeu_apres_une_ecriture(panne):
    """Rejouer après un flush perdrait l'écriture annulée : l'erreur doit remonter."""
    with SessionLocal() as s:
        produit = s.get(Produit, 1)
        produit.stock = 999
        s.flush()
        panne["restantes"] = 1
        with pytest.raises(OperationalError):
            s.scalar(select(Produit).where(Produit.id == 2))


# ---------------------------------------------------------------- pages du site

def test_site_repond_apres_courte_indisponibilite(panne):
    client = ClientTest(app)
    panne["restantes"] = 2
    response = client.get("/")
    assert response.status_code == 200
    assert "Teranga Market" in response.text


def test_page_de_reveil_puis_retour_a_la_normale(panne):
    client = ClientTest(app)
    panne["restantes"] = 1000
    response = client.get("/")
    assert response.status_code == 503
    assert "La boutique se réveille" in response.text
    assert 'http-equiv="refresh" content="15"' in response.text
    assert response.headers["retry-after"] == "15"

    panne["restantes"] = 0
    assert client.get("/").status_code == 200


def test_api_assistant_repond_en_json_pendant_le_reveil(panne):
    client = ClientTest(app)
    jeton = re.search(r'name="csrf-token" content="([^"]+)"', client.get("/").text).group(1)
    panne["restantes"] = 1000
    response = client.post("/api/assistant", json={"message": "bonjour"},
                           headers={"X-CSRF-Token": jeton})
    assert response.status_code == 503
    assert "se réveille" in response.json()["reponse"]


def test_autre_erreur_sql_pas_masquee_par_la_page_de_reveil(monkeypatch):
    erreur = IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
    monkeypatch.setattr(main.S, "categories", Mock(side_effect=erreur))
    r = ClientTest(app).get("/a-propos")
    assert r.status_code == 500
    assert "La boutique se réveille" not in r.text
    assert "Un incident technique" in r.text
    assert "UNIQUE" not in r.text and "IntegrityError" not in r.text


def test_sante_base_redevient_disponible(panne):
    panne["restantes"] = 1
    response = ClientTest(app).get("/api/sante/base")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "base": "disponible"}


def test_sante_base_indisponible(panne):
    panne["restantes"] = 1000
    response = ClientTest(app).get("/api/sante/base")
    assert response.status_code == 503
    assert response.json() == {"ok": False, "base": "indisponible"}


# ---------------------------------------------------------------- démarrage

def test_demarrage_ne_plante_pas_si_la_base_dort(panne, monkeypatch):
    monkeypatch.setattr(main, "_catalogue_pret", False)
    panne["restantes"] = 10_000
    with patch("app.models.time.monotonic", side_effect=range(0, 10_000, 30)):
        with ClientTest(app) as client:          # exécute le lifespan
            assert main._catalogue_pret is False
            panne["restantes"] = 0
            assert client.get("/").status_code == 200
    assert main._catalogue_pret is True          # chargé à la première requête


def test_demarrage_reussit_apres_quelques_echecs(panne, monkeypatch):
    monkeypatch.setattr(main, "_catalogue_pret", False)
    panne["restantes"] = 3
    with ClientTest(app):
        assert main._catalogue_pret is True


# ---------------------------------------------------------------- route de santé

def test_sante_detaille_chaque_composant():
    r = ClientTest(app).get("/api/sante")
    assert r.status_code == 200
    donnees = r.json()
    assert donnees["statut"] == "ok"
    assert set(donnees["composants"]) == {"base", "configuration", "assistant"}
    assert donnees["composants"]["base"]["statut"] == "ok"
    assert isinstance(donnees["composants"]["base"]["latence_ms"], int)
    assert donnees["composants"]["assistant"] == {"statut": "ok", "mode": "hors_ligne"}
    assert r.headers["cache-control"] == "no-store"


def test_sante_degradee_si_configuration_foundry_absente(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "ASSISTANT_HORS_LIGNE", False)
    monkeypatch.setattr(config, "FOUNDRY_PROJECT_ENDPOINT", "")
    r = ClientTest(app).get("/api/sante")
    assert r.status_code == 200                      # la boutique reste utilisable
    donnees = r.json()
    assert donnees["statut"] == "dégradé"
    assert donnees["composants"]["configuration"] == {"statut": "incomplete", "endpoint_foundry": False, "modele": True}
    assert donnees["composants"]["assistant"] == {"statut": "indisponible", "mode": "en_ligne"}


def test_sante_en_ligne_avec_configuration_complete(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "ASSISTANT_HORS_LIGNE", False)
    monkeypatch.setattr(config, "FOUNDRY_PROJECT_ENDPOINT", "https://exemple.services.ai.azure.com/api/projects/p")
    donnees = ClientTest(app).get("/api/sante").json()
    assert donnees["statut"] == "ok"
    assert donnees["composants"]["assistant"] == {"statut": "ok", "mode": "en_ligne"}


def test_sante_signale_une_base_indisponible(panne):
    panne["restantes"] = 1000
    r = ClientTest(app).get("/api/sante")
    assert r.status_code == 503
    donnees = r.json()
    assert donnees["statut"] == "dégradé"
    assert donnees["composants"]["base"] == {"statut": "indisponible"}
    assert "40613" not in r.text                     # aucun détail technique de l'erreur
    panne["restantes"] = 0
    assert ClientTest(app).get("/api/sante").json()["statut"] == "ok"


def test_sante_ne_revele_aucune_valeur_de_configuration(monkeypatch):
    from app import config
    secrets = {"FOUNDRY_PROJECT_ENDPOINT": "https://point-secret.services.ai.azure.com",
               "MODEL_DEPLOYMENT_NAME": "modele-secret", "SECRET_KEY": "cle-secrete",
               "ADMIN_PASSWORD": "mot-de-passe-secret", "VECTOR_STORE_ID": "vs_secret"}
    for nom, valeur in secrets.items():
        monkeypatch.setattr(config, nom, valeur)
    monkeypatch.setattr(config, "ASSISTANT_HORS_LIGNE", False)
    texte = ClientTest(app).get("/api/sante").text
    for valeur in [*secrets.values(), config.DATABASE_URL, "sqlite", "test.db"]:
        assert valeur not in texte, valeur
