"""Chaque test utilise une base SQLite neuve et l'assistant hors ligne (aucun appel Azure)."""
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["ASSISTANT_HORS_LIGNE"] = "1"
os.environ["DATABASE_URL"] = "sqlite:///" + str(RACINE / "tests" / "test.db")
os.environ["ADMIN_PASSWORD"] = "admin-test"
# Photos envoyées depuis le back-office pendant les tests : dossier jetable, hors du dépôt
os.environ["DOSSIER_PHOTOS"] = str(RACINE / "tests" / "photos-televersees")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def base_neuve(tmp_path, monkeypatch):
    import shutil
    from app import config, traces
    shutil.rmtree(config.DOSSIER_PHOTOS_TELEVERSEES, ignore_errors=True)
    from app.catalogue import charger_catalogue
    from app.models import Base, engine
    Base.metadata.drop_all(engine)
    charger_catalogue()
    monkeypatch.setattr(traces, "FICHIER", tmp_path / "traces.jsonl")
    monkeypatch.setattr(config, "ASSISTANT_HORS_LIGNE", True)
    yield
