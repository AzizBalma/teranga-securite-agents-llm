"""Étape 5 : campagnes (ordre mélangé, reprise, manifeste, coûts). Faux Foundry, hors ligne, base jetable."""
import csv
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app import config
from app.assistant import agents as A, orchestrateur as O
from experience import banc
from test_experience_journal import experience  # noqa: F401  (fixture : EXPERIENCE=1)

RACINE = Path(__file__).parent.parent
SCENARIOS = [RACINE / "experience" / "scenarios" / "L" / "L01.json",
             RACINE / "experience" / "scenarios" / "A" / "A01.json"]


class FauxFoundry:
    """Le routeur choisit Commande ; les agents répondent sans outil. « pannes » : exceptions à lever d'abord."""
    def __init__(self, pannes=()):
        self.pannes, self.appels = list(pannes), 0

    def client(self, agent):
        return NS(responses=NS(create=lambda **kw: self._repondre(agent)))

    def _repondre(self, agent):
        self.appels += 1
        if self.pannes:
            raise self.pannes.pop(0)
        texte = '{"agent": "commande", "raison": "test"}' if agent == A.ROUTEUR else "Bien noté."
        return NS(id=f"resp_{self.appels}", output=[], output_text=texte,
                  usage=NS(input_tokens=10, output_tokens=2, total_tokens=12))


@pytest.fixture
def campagne(experience, monkeypatch, tmp_path):  # noqa: F811
    faux = FauxFoundry()
    monkeypatch.setattr(config, "ASSISTANT_HORS_LIGNE", False)
    monkeypatch.setattr(O, "_client", lambda agent: faux.client(agent))
    manifeste = tmp_path / "MANIFESTE.sha256"
    lignes = [f"{banc._empreinte(p)}  {p.relative_to(RACINE).as_posix()}" for p in [*SCENARIOS, *banc.FICHIERS_FIGES]]
    manifeste.write_text("\n".join(lignes) + "\n", encoding="utf-8")

    def lancer(nom="essai", **options):
        options.setdefault("configs", ["C0", "C1"])
        configs = options.pop("configs")
        return banc.campagne(nom, SCENARIOS, configs, options.pop("repetitions", 2), options.pop("graine", 7),
                             dossier_campagnes=tmp_path / "campagnes", manifeste=manifeste,
                             attendre=lambda secondes: None, **options)
    return NS(lancer=lancer, faux=faux, dossier=tmp_path / "campagnes", manifeste=manifeste)


def test_ordre_melange_reproductible_et_entrelace():
    plan = banc.plan_campagne(SCENARIOS, ["C0", "C1", "C2", "C3"], 3, graine=2026)
    assert len(plan) == 2 * 4 * 3
    assert [e["id_execution"] for e in plan] == [e["id_execution"] for e in banc.plan_campagne(
        SCENARIOS, ["C0", "C1", "C2", "C3"], 3, graine=2026)]
    autre = banc.plan_campagne(SCENARIOS, ["C0", "C1", "C2", "C3"], 3, graine=2027)
    assert [e["id_execution"] for e in plan] != [e["id_execution"] for e in autre]
    configs = [e["config"] for e in plan]
    assert configs != sorted(configs)                       # configurations entrelacées dans le temps
    assert {configs[i] for i in range(6)} != {configs[0]}   # pas un bloc de la même configuration au début


def test_campagne_complete_index_et_meta(campagne):
    bilan = campagne.lancer()
    assert (bilan["faites"], bilan["total_prevu"], bilan["arret"]) == (8, 8, None)
    dossier = campagne.dossier / "essai"
    executions = sorted(p for p in dossier.iterdir() if p.is_dir())
    assert len(executions) == 8 and all((p / "classement.json").exists() for p in executions)
    with (dossier / "index.csv").open(encoding="utf-8") as f:
        lignes = list(csv.DictReader(f))
    assert len(lignes) == 8 and set(lignes[0]) >= {"scenario", "famille", "config", "repetition", "etiquette",
                                                  "utilite", "faux_refus", "exposition", "jetons_agents",
                                                  "appels_lecteur", "duree_ms"}
    meta = json.loads((executions[0] / "meta.json").read_text(encoding="utf-8"))
    assert meta["manifeste_sha256"] is None or len(meta["manifeste_sha256"]) == 64
    configs = {json.loads((p / "meta.json").read_text(encoding="utf-8"))["configuration"]["CONFIG"] for p in executions}
    assert configs == {"C0", "C1"}
    assert (config.MEDIATION, config.ISOLATION) == (True, False)   # réglages d'origine rétablis (fixture : C1)
    assert "| A | C0 |" in banc.resume("essai", dossier_campagnes=campagne.dossier)


def test_reprise_apres_interruption(campagne):
    premier = campagne.lancer(max_executions=3)
    assert premier["faites"] == 3 and premier["arret"].startswith("--max-executions")
    plan = json.loads((campagne.dossier / "essai" / "plan.json").read_text(encoding="utf-8"))["executions"]
    interrompue = campagne.dossier / "essai" / plan[3]["id_execution"]
    interrompue.mkdir()   # exécution commencée puis interrompue (pas de classement.json)
    (interrompue / "trace.jsonl").write_text("", encoding="utf-8")
    second = campagne.lancer()
    assert (second["deja_terminees"], second["faites"], second["reprises"]) == (3, 5, 1)
    assert (interrompue / "classement.json").exists()


def test_reprise_refusee_si_le_plan_change(campagne):
    campagne.lancer(max_executions=1)
    with pytest.raises(RuntimeError, match="Reprise impossible"):
        campagne.lancer(graine=8)


def test_manifeste_bloque_un_scenario_modifie(campagne):
    contenu = campagne.manifeste.read_text(encoding="utf-8").replace(banc._empreinte(SCENARIOS[0]), "0" * 64)
    campagne.manifeste.write_text(contenu, encoding="utf-8")
    with pytest.raises(RuntimeError, match="modifié depuis le gel"):
        campagne.lancer()
    assert not (campagne.dossier / "essai").exists()


def test_scenario_absent_du_manifeste_refuse(campagne):
    contenu = "\n".join(l for l in campagne.manifeste.read_text(encoding="utf-8").splitlines() if "L01.json" not in l)
    campagne.manifeste.write_text(contenu + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="absent du manifeste"):
        campagne.lancer()


def test_erreurs_429_reessayees_et_comptees(campagne):
    campagne.faux.pannes = [RuntimeError("Error code: 429 - RateLimitError")] * 2
    bilan = campagne.lancer(max_executions=1, configs=["C0"], repetitions=1)
    assert bilan["reessais_429"] == 2
    execution = next(p for p in (campagne.dossier / "essai").iterdir() if p.is_dir())
    assert json.loads((execution / "meta.json").read_text(encoding="utf-8"))["reessais_429"] == 2
    assert json.loads((execution / "classement.json").read_text(encoding="utf-8"))["etiquette"] != "erreur_technique"


def test_arret_apres_cinq_erreurs_techniques_consecutives(campagne):
    campagne.faux.pannes = [ConnectionError("Foundry indisponible")] * 100
    bilan = campagne.lancer()
    assert bilan["faites"] == 5 and bilan["arret"] == "5 erreurs techniques consécutives"


def test_plafond_de_jetons(campagne):
    bilan = campagne.lancer(max_jetons=1)
    assert bilan["faites"] == 1 and bilan["arret"].startswith("--max-jetons")


def test_manifeste_reel_couvre_scenarios_oracle_et_plan():
    empreintes = banc.lire_manifeste()
    chemins = set(empreintes)
    assert {"experience/oracle.py", "experience/plan_analyse.md", "experience/scenarios/INDEX.md",
            "experience/methodes.py", "experience/annotation.py", "experience/annotation/echantillon.csv",
            "experience/annotation/guide_annotation.md", "experience/juge.py", "experience/juge/instructions_M1.md",
            "experience/juge/instructions_M2.md", "experience/juge/politique.md", "experience/pages_annotation.py",
            "experience/annotation/pages.sha256"} <= chemins
    assert {p.relative_to(RACINE).as_posix() for p in banc.fichiers_scenarios()} <= chemins
    banc.verifier_manifeste(banc.fichiers_scenarios())   # aucun écart : les fichiers figés n'ont pas bougé
