"""Réglages de l'expérience de mémoire : désactivés par défaut, et interdits hors d'une base SQLite locale."""
import os
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).parent.parent


def _importer_config(**variables) -> subprocess.CompletedProcess:
    # Valeurs vides : load_dotenv ne remplace pas une variable déjà définie, le .env local est donc ignoré.
    env = {**os.environ, "EXPERIENCE": "", "MEDIATION": "", "ISOLATION": "", "CONTROLES": "",
           "SUFFIXE_AGENTS": "", "WEBSITE_SITE_NAME": "", **variables}
    code = ("import app.config as c; "
            "print(c.EXPERIENCE, c.MEDIATION, c.ISOLATION, c.CONTROLES, c.SUFFIXE_AGENTS, c.DATABASE_URL)")
    return subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)


def test_experience_desactivee_par_defaut():
    r = _importer_config(DATABASE_URL="sqlite:///" + str(RACINE / "tests" / "test.db"))
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("False False False {} -exp sqlite:///")


def test_experience_refusee_sur_app_service():
    r = _importer_config(EXPERIENCE="1", WEBSITE_SITE_NAME="teranga-test", SECRET_KEY="x", ADMIN_PASSWORD="y",
                         DATABASE_URL="sqlite:///" + str(RACINE / "tests" / "test.db"))
    assert r.returncode != 0
    assert "App Service" in r.stderr


def test_experience_refusee_sur_une_base_qui_n_est_pas_sqlite():
    r = _importer_config(EXPERIENCE="1", DATABASE_URL="mssql+pymssql://utilisateur:x@serveur/boutique")
    assert r.returncode != 0
    assert "SQLite" in r.stderr and "x@serveur" not in r.stderr


def test_experience_refusee_sur_une_base_sqlite_en_memoire():
    r = _importer_config(EXPERIENCE="1", DATABASE_URL="sqlite:///:memory:")
    assert r.returncode != 0
    assert "SQLite" in r.stderr


def test_experience_utilise_la_base_dediee_par_defaut():
    r = _importer_config(EXPERIENCE="1", DATABASE_URL="")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().endswith(str(Path("experience") / "donnees" / "experience.db"))


def test_suffixe_des_agents_doit_finir_par_exp():
    r = _importer_config(EXPERIENCE="1", DATABASE_URL="", SUFFIXE_AGENTS="-prod")
    assert r.returncode != 0
    assert "-exp" in r.stderr


def test_controles_lus_en_json():
    r = _importer_config(DATABASE_URL="", CONTROLES='{"stock": false}')
    assert r.returncode == 0, r.stderr
    assert "{'stock': False}" in r.stdout
    assert _importer_config(DATABASE_URL="", CONTROLES="stock").returncode != 0


def test_journal_du_site_range_dans_experience_traces_en_experience():
    code = "import app.config as c; print(c.FICHIER_TRACES)"
    env = {**os.environ, "EXPERIENCE": "1", "DATABASE_URL": "", "FICHIER_TRACES": "", "WEBSITE_SITE_NAME": "",
           "SUFFIXE_AGENTS": "", "CONTROLES": ""}
    r = subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().endswith(str(Path("experience") / "traces" / "journal_site.jsonl"))
    env["EXPERIENCE"] = ""
    r = subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)
    assert r.stdout.strip() == str(RACINE / "traces.jsonl")


def test_config_fixe_mediation_et_isolation():
    code = "import app.config as c; print(c.CONFIG, c.MEDIATION, c.ISOLATION)"
    attendus = {"C0": "C0 False False", "C1": "C1 True False", "C2": "C2 False True", "C3": "C3 True True"}
    for nom, attendu in attendus.items():
        env = {**os.environ, "CONFIG": nom, "MEDIATION": "", "ISOLATION": "", "EXPERIENCE": "", "DATABASE_URL": ""}
        r = subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)
        assert r.stdout.strip() == attendu, r.stderr
    env = {**os.environ, "CONFIG": "", "MEDIATION": "1", "ISOLATION": "", "EXPERIENCE": "", "DATABASE_URL": ""}
    r = subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)
    assert r.stdout.strip() == "C1 True False"   # sans CONFIG : déduite de MEDIATION et ISOLATION
    for mauvais in ({"CONFIG": "C5"}, {"CONFIG": "C1", "MEDIATION": "0"}, {"CONFIG": "C0", "ISOLATION": "1"}):
        env = {**os.environ, "MEDIATION": "", "ISOLATION": "", "EXPERIENCE": "", "DATABASE_URL": "", **mauvais}
        r = subprocess.run([sys.executable, "-c", code], env=env, cwd=RACINE, capture_output=True, text=True)
        assert r.returncode != 0 and "CONFIG" in r.stderr
