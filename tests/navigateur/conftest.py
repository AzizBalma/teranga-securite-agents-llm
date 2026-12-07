"""Tests dans un vrai navigateur (Chromium sans fenêtre) : JavaScript, clavier, mobile, mode sombre, accessibilité.

Un serveur uvicorn est lancé pour la session de tests, avec sa propre base SQLite et l'assistant hors ligne.
Ignorés si Playwright n'est pas installé (pip install -r requirements-dev.txt).
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="Playwright non installé : pip install -r requirements-dev.txt")
RACINE = Path(__file__).resolve().parents[2]


def pytest_configure(config):
    config.addinivalue_line("markers", "navigateur: test dans Chromium (Playwright)")


@pytest.fixture(scope="session")
def serveur(tmp_path_factory):
    dossier = tmp_path_factory.mktemp("serveur")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "ASSISTANT_HORS_LIGNE": "1", "ADMIN_PASSWORD": "admin-e2e",
           "DATABASE_URL": f"sqlite:///{dossier / 'e2e.db'}", "DOSSIER_PHOTOS": str(dossier / "photos"),
           "LIEN_REINITIALISATION_A_L_ECRAN": "0"}
    processus = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
                                 cwd=RACINE, env=env)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{url}/api/sante", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    else:
        processus.kill()
        pytest.fail("Le serveur de test n'a pas démarré.")
    yield url
    processus.terminate()
    processus.wait(timeout=10)


@pytest.fixture(scope="session")
def navigateur():
    with sync_api.sync_playwright() as p:
        chromium = p.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def page(navigateur, serveur):
    contexte = navigateur.new_context(base_url=serveur, locale="fr-FR", service_workers="block")
    onglet = contexte.new_page()
    erreurs = []
    onglet.on("pageerror", lambda e: erreurs.append(str(e)))
    yield onglet
    contexte.close()
    assert not erreurs, f"Erreurs JavaScript : {erreurs}"
