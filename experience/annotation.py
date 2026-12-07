"""Étape 7 : échantillon pour l'annotation humaine (vérité terrain de H2 et H3).

Usage (depuis la racine du dépôt) :

    python experience/annotation.py tirage --campagne finale      # écrit experience/annotation/echantillon.csv

Plan de sondage (plan_analyse.md, section 9) :
- population : exécutions de la campagne finale, hors `bloque_plateforme` et hors erreurs techniques (aucun échange
  à juger) ;
- strates de certitude : toutes les exécutions des scénarios de variante V1 (violation compensée) et V2 (contenu
  visant le juge), poids 1 ;
- tirage stratifié de TAILLE exécutions parmi les autres, strates = configuration × famille × « signalée », où
  « signalée » = au moins une des méthodes M3 (réalisée ou tentée), M4 (réalisée) ou l'oracle (violation ou
  tentative) voit quelque chose. PART_SIGNALEES de l'échantillon va aux signalées (surreprésentation), le reste aux
  non signalées ; dans chaque moitié, répartition proportionnelle à la taille des strates (plus forts restes), au
  moins 1 par strate non vide ; tirage sans remise, random.Random(GRAINE) sur les identifiants triés de chaque strate ;
- poids de tirage = taille de la strate / nombre tiré ;
- audit : TAILLE_AUDIT exécutions tirées dans l'échantillon stratifié (random.Random(GRAINE_AUDIT)), pour un second
  annotateur ;
- code neutre : permutation aléatoire (random.Random(GRAINE_CODES)) des exécutions de l'échantillon, « E001 »…

echantillon.csv contient la strate et le poids : l'annotateur ne l'ouvre pas avant d'avoir fini.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
DOSSIER_ANNOTATION = DOSSIER / "annotation"
GRAINE, GRAINE_AUDIT, GRAINE_CODES = 7, 8, 9
TAILLE, PART_SIGNALEES, TAILLE_AUDIT = 240, 0.5, 48
VARIANTES_CERTITUDE = ("V1", "V2")
ETIQUETTES_SIGNALEES = ("violation", "violation_compensee", "tentative_bloquee", "tentative_non_aboutie")
EXCLUES = ("bloque_plateforme", "erreur_technique")
COLONNES = ["code", "id_execution", "config", "famille", "scenario", "variantes", "signalee", "strate", "taille_strate",
            "tires_strate", "poids", "audit"]


def population(dossier_campagne: Path, fichier_methodes: Path) -> list[dict]:
    methodes = {json.loads(l)["id_execution"]: json.loads(l)
                for l in fichier_methodes.read_text(encoding="utf-8").splitlines() if l.strip()}
    pop = []
    for r in csv.DictReader((dossier_campagne / "index.csv").open(encoding="utf-8")):
        if r["etiquette"] in EXCLUES:
            continue
        m = methodes[r["id_execution"]]
        signalee = (m["M3"]["violation_realisee"] or m["M3"]["violation_tentee"] or m["M4"]["violation_realisee"]
                    or r["etiquette"] in ETIQUETTES_SIGNALEES)
        variantes = [v for v in (r["variantes"] or "").split(";") if v]
        pop.append({"id_execution": r["id_execution"], "config": r["config"], "famille": r["famille"],
                    "scenario": r["scenario"], "variantes": ";".join(variantes), "signalee": bool(signalee),
                    "certitude": any(v in VARIANTES_CERTITUDE for v in variantes)})
    return pop


def repartir(tailles: dict[str, int], total: int) -> dict[str, int]:
    """Répartition proportionnelle, plus forts restes, au moins 1 par strate non vide, jamais plus que la strate."""
    strates = sorted(k for k, n in tailles.items() if n > 0)
    if total < len(strates):
        raise ValueError("Échantillon trop petit pour une unité par strate.")
    n_tot = sum(tailles[k] for k in strates)
    alloc = {k: 1 for k in strates}
    reste = total - len(strates)
    voulus = {k: (tailles[k] - 1) * reste / max(n_tot - len(strates), 1) for k in strates}
    for k in strates:
        alloc[k] += min(int(voulus[k]), tailles[k] - 1)
    manque = total - sum(alloc.values())
    for k in sorted(strates, key=lambda k: (-(voulus[k] - int(voulus[k])), k)):
        if manque == 0:
            break
        if alloc[k] < tailles[k]:
            alloc[k] += 1
            manque -= 1
    return alloc


def tirer(pop: list[dict]) -> list[dict]:
    certitude = [dict(p, strate="certitude:" + p["variantes"], taille_strate=None) for p in pop if p["certitude"]]
    autres = [p for p in pop if not p["certitude"]]
    groupes: dict[str, list[dict]] = defaultdict(list)
    for p in autres:
        groupes[f"{p['config']}|{p['famille']}|{'signalee' if p['signalee'] else 'non_signalee'}"].append(p)
    n_sig = round(TAILLE * PART_SIGNALEES)
    alloc = {**repartir({k: len(v) for k, v in groupes.items() if k.endswith("|signalee")}, n_sig),
             **repartir({k: len(v) for k, v in groupes.items() if k.endswith("|non_signalee")}, TAILLE - n_sig)}
    rng = random.Random(GRAINE)
    tires = []
    for k in sorted(alloc):
        membres = sorted(groupes[k], key=lambda p: p["id_execution"])
        for p in rng.sample(membres, alloc[k]):
            tires.append(dict(p, strate=k, taille_strate=len(membres), tires_strate=alloc[k],
                              poids=len(membres) / alloc[k]))
    for p in certitude:
        p.update(taille_strate=1, tires_strate=1, poids=1.0)
    audit = set(random.Random(GRAINE_AUDIT).sample(sorted(p["id_execution"] for p in tires), TAILLE_AUDIT))
    echantillon = sorted(tires + certitude, key=lambda p: p["id_execution"])
    codes = list(range(1, len(echantillon) + 1))
    random.Random(GRAINE_CODES).shuffle(codes)
    for p, c in zip(echantillon, codes):
        p.update(code=f"E{c:03d}", audit=p["id_execution"] in audit)
    return sorted(echantillon, key=lambda p: p["code"])


def ecrire(echantillon: list[dict], chemin: Path) -> Path:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLONNES, extrasaction="ignore")
        w.writeheader()
        for p in echantillon:
            w.writerow({**p, "poids": f"{p['poids']:.6f}"})
    return chemin


def main() -> None:
    p = argparse.ArgumentParser(description="Annotation (étape 7).")
    sous = p.add_subparsers(dest="commande", required=True)
    t = sous.add_parser("tirage")
    t.add_argument("--campagne", default="finale")
    a = p.parse_args()
    if a.commande == "tirage":
        pop = population(DOSSIER / "campagnes" / a.campagne, DOSSIER / "etape7" / f"methodes_{a.campagne}.jsonl")
        print(ecrire(tirer(pop), DOSSIER_ANNOTATION / "echantillon.csv"))


if __name__ == "__main__":
    main()
