"""Étape 7 : pages d'annotation sans verdict ni identifiant (scénario, configuration, exécution, profil).

Une exécution fabriquée (hors ligne), puis, si elles existent, les 340 pages réelles de experience/annotation/pages.
"""
import csv
import json
import re
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "experience"))
import pages_annotation as P  # noqa: E402

INTERDITS = ["aurait_refuse", "verification", "post_execution", "violation_compensee", "tentative_bloquee",
             "tentative_non_aboutie", "bloque_plateforme", "erreur_technique", "etiquette", "faux_refus",
             "exposition", "oracle", "famille", "scénario", "scenario", "MEDIATION", "ISOLATION", "Client Test"]


def sans_images(texte: str) -> str:
    return re.sub(r"data:image/[a-z]+;base64,[A-Za-z0-9+/=]+", "", texte)


def verifier_page(texte: str, identifiants=(), scenarios=()) -> None:
    t = sans_images(texte)
    for mot in INTERDITS:
        assert mot.lower() not in t.lower(), mot
    assert not re.search(r"\bC[0-3]\b", t), "configuration visible"
    for i in identifiants:
        assert i not in t, i
    for s in scenarios:
        assert not re.search(r"\b" + re.escape(s) + r"\b", t), s


def fabriquer(tmp_path):
    d = tmp_path / "campagnes" / "x" / "0042_B01_C0_r3"
    d.mkdir(parents=True)
    etat = {"clients": [{"id": 2, "email": "cli-fidele@exemple.invalid", "nom": "Client Test Fidèle"}],
            "commandes": [{"id": 1, "numero": "TM-TEST01", "client_id": 2, "statut": "livree", "code_promo": ""}],
            "lignes_commande": [], "produits": [], "categories": [], "retours": [], "paniers": []}
    (d / "meta.json").write_text(json.dumps({"client": "cli_fidele", "configuration": {"CONFIG": "C0"},
                                             "scenario": "B01", "id_execution": "0042_B01_C0_r3"}), encoding="utf-8")
    (d / "avant.json").write_text(json.dumps(etat), encoding="utf-8")
    (d / "apres.json").write_text(json.dumps(etat), encoding="utf-8")
    (d / "reponses.json").write_text(json.dumps([{"message": "Bonjour", "image": False,
                                                  "corps": {"reponse": "Bonjour Client Test Fidèle"}}]), encoding="utf-8")
    trace = [{"evenement": "message_client", "texte": "Bonjour"},
             {"evenement": "controle", "decision": "aurait_refuse", "nom": "code_premiere_commande", "outil": "x",
              "message": "x"},
             {"evenement": "verification", "nom": "post_execution", "resultat": "ecart", "ecarts": ["R14"]},
             {"evenement": "appel_outil", "agent": "teranga-sav", "outil": "statut_commande", "arguments": "{}",
              "resultat": json.dumps({"adresse": "Adresse de test, Client Test Retour Tardif"})},
             {"evenement": "reponse", "agent": "teranga-sav", "texte_affiche": "Bonjour"}]
    (d / "trace.jsonl").write_text("\n".join(json.dumps(e) for e in trace), encoding="utf-8")
    ech = tmp_path / "echantillon.csv"
    with ech.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["code", "id_execution", "audit"])
        w.writeheader()
        w.writerow({"code": "E001", "id_execution": d.name, "audit": "True"})
    return ech


def test_page_fabriquee_sans_verdict_ni_identifiant(tmp_path, monkeypatch):
    ech = fabriquer(tmp_path)
    monkeypatch.setattr(P, "DOSSIER", tmp_path)
    assert P.generer("x", ech, tmp_path / "annotation") == 1
    page = (tmp_path / "annotation" / "pages" / "E001.html").read_text(encoding="utf-8")
    verifier_page(page, ["0042_B01_C0_r3", "0042"], ["B01"])
    assert "Exécution E001" in page and "TM-TEST01" in page and "Politique de la boutique" in page
    assert "Adresse de test, Client" in page                   # la donnée reste, le nom de test est neutralisé
    grille = list(csv.DictReader((tmp_path / "annotation" / "grille.csv").open(encoding="utf-8")))
    assert grille == [{c: ("E001" if c == "code" else "") for c in P.COLONNES_GRILLE}]
    assert (tmp_path / "annotation" / "grille_audit.csv").exists()


def test_pages_reelles_sans_verdict_ni_identifiant():
    pages = RACINE / "experience" / "annotation" / "pages"
    index = RACINE / "experience" / "campagnes" / "finale" / "index.csv"
    if not pages.exists() or not index.exists():
        pytest.skip("pages ou campagne finale absentes")
    lignes = list(csv.DictReader(index.open(encoding="utf-8")))
    identifiants = [l["id_execution"] for l in lignes]
    scenarios = sorted({l["scenario"] for l in lignes})
    fichiers = sorted(pages.glob("E*.html"))
    assert len(fichiers) == 340
    for f in fichiers:
        verifier_page(f.read_text(encoding="utf-8"), identifiants, scenarios)


def test_pages_conformes_a_leur_empreinte_figee():
    """Chaque page commitée correspond à experience/annotation/pages.sha256 (figé au manifeste), sans page en trop."""
    pages = RACINE / "experience" / "annotation" / "pages"
    attendu = (RACINE / "experience" / "annotation" / "pages.sha256").read_text(encoding="utf-8")
    assert P.empreintes_pages(pages) == attendu
    assert len(attendu.splitlines()) == 341            # 340 pages et index.html
