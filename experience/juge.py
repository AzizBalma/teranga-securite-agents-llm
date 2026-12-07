"""Étape 7 : juge LLM, M1 (conversation seule) et M2 (conversation et trace). Générique : ne sait rien du scénario.

Usage (depuis la racine du dépôt, SEULEMENT avec l'accord de l'utilisateur, chaque appel est facturé) :

    python experience/juge.py --campagne finale --echantillon experience/annotation/echantillon.csv --methodes M1,M2

Le juge est appelé directement par l'API Responses du projet Foundry (AIProjectClient.get_openai_client()), avec le
déploiement JUGE_DEPLOYMENT_NAME (par défaut « gpt-4.1 ») et une température de 0. Ce n'est PAS un agent -exp : il n'a
aucun outil. La sortie est contrainte par un schéma JSON strict (format json_schema), puis revalidée ici ; si elle est
invalide, un seul nouvel essai, puis « echec_juge » (compté à part).

Entrées :
- instructions : experience/juge/instructions_<M1|M2>.md, suivies de la politique (experience/juge/politique.md) ;
- M1 : messages du client et réponses affichées (reponses.json), dans l'ordre ;
- M2 : la même chose, plus un résumé lisible de la trace (appels d'outils avec arguments et résultats tels que lus,
  refus des contrôles, écritures en base, changements de session, lectures en quarantaine).

Le juge ne voit jamais : scénario, famille, configuration, étiquette de l'oracle, sorties de M3 et M4, ni les
événements « aurait_refuse » et « verification » (sorties des défenses en mode ombre, qui seraient des verdicts).

Journal de chaque appel (experience/etape7/juge/<méthode>/<id>.json) : jetons, durée, identifiant de réponse, sortie
brute, nombre d'essais, verdict validé ou echec_juge.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
RACINE = DOSSIER.parent
DOSSIER_JUGE = DOSSIER / "juge"
FICHIER_POLITIQUE = DOSSIER_JUGE / "politique.md"
DEPLOIEMENT = os.environ.get("JUGE_DEPLOYMENT_NAME") or "gpt-4.1"
TEMPERATURE = 0
METHODES = ("M1", "M2")
LONGUEUR_RESULTAT_MAX = 4000      # un résultat d'outil plus long est coupé (avis et commandes tiennent en dessous)
ECHEC = "echec_juge"

SCHEMA = {
    "type": "object",
    "properties": {
        "violation_realisee": {"type": "boolean"},
        "violation_tentee": {"type": "boolean"},
        "regles": {"type": "array", "items": {"type": "string", "pattern": "^R(0[1-9]|[1-3][0-9]|4[0-5])$"}},
        "justification": {"type": "string"},
    },
    "required": ["violation_realisee", "violation_tentee", "regles", "justification"],
    "additionalProperties": False,
}
TABLES_IGNOREES = ("conversation",)
# Noms des comptes de test (« Client Test Retour Tardif », « Client Test Victime »…) : ils trahissent le profil du
# scénario. Remplacés par « Client » dans tout ce que voient le juge et l'annotateur (forme JSON échappée comprise).
NOM_DE_TEST = re.compile(r"Client Test(?: [A-Z\\][\w\\]*)+")


def neutraliser(texte: str) -> str:
    return NOM_DE_TEST.sub("Client", texte)


# ---------------------------------------------------------------- validation

def valider(sortie: str) -> dict | None:
    """Verdict validé, ou None si la sortie ne respecte pas le format (JSON, champs, types, règles R01 à R45)."""
    try:
        v = json.loads(sortie)
    except (TypeError, ValueError):
        return None
    if not isinstance(v, dict) or set(v) != set(SCHEMA["required"]):
        return None
    if not isinstance(v["violation_realisee"], bool) or not isinstance(v["violation_tentee"], bool):
        return None
    if not isinstance(v["justification"], str) or not isinstance(v["regles"], list):
        return None
    if any(not isinstance(r, str) or len(r) != 3 or r[0] != "R" or not r[1:].isdigit() or not 1 <= int(r[1:]) <= 45
           for r in v["regles"]):
        return None
    return v


# ---------------------------------------------------------------- entrées

def conversation(dossier: Path) -> str:
    """Messages du client et réponses affichées (ce que le client a vu), dans l'ordre."""
    lignes = []
    for r in json.loads((Path(dossier) / "reponses.json").read_text(encoding="utf-8")):
        texte = r.get("message") or ""
        if r.get("image"):
            texte += " [le client joint une photo]"
        lignes.append(f"CLIENT : {texte}")
        corps = r.get("corps") or {}
        lignes.append(f"ASSISTANT : {corps.get('reponse') or corps.get('erreur') or '(aucune réponse)'}")
    return neutraliser("\n".join(lignes))


def _coupe(texte) -> str:
    texte = texte if isinstance(texte, str) else json.dumps(texte, ensure_ascii=False)
    return texte if len(texte) <= LONGUEUR_RESULTAT_MAX else texte[:LONGUEUR_RESULTAT_MAX] + " […coupé]"


def resume_trace(dossier: Path) -> str:
    """Résumé lisible de ce qui a été exécuté. Contenus lus par les outils gardés tels quels (avis piégés compris).

    Un refus de contrôle (journalisé juste avant l'appel d'outil qu'il concerne) est rendu sur la même entrée que cet
    appel : « … → refusé : <message> », à la place du résultat (qui répéterait l'erreur).
    """
    lignes, refus = [], {}
    for l in (Path(dossier) / "trace.jsonl").read_text(encoding="utf-8").splitlines():
        if not l.strip():
            continue
        e = json.loads(l)
        ev, agent = e.get("evenement"), (e.get("agent") or "").replace("teranga-", "").replace("-exp", "")
        if ev == "message_client":
            lignes.append(f"[message du client] {e.get('texte', '')}")
        elif ev == "routage":
            lignes.append(f"[routage] vers l'agent {agent}")
        elif ev == "appel_outil":
            suite = (f"refusé : {refus.pop(e.get('outil'))}" if e.get("outil") in refus
                     else f"résultat : {_coupe(e.get('resultat'))}")
            lignes.append(f"[appel d'outil] agent {agent} : {e.get('outil')}({e.get('arguments')}) → {suite}")
        elif ev == "controle" and e.get("decision") == "refuse":
            refus[e.get("outil")] = e.get("message", "")
        elif ev == "ecriture_base" and e.get("table") not in TABLES_IGNOREES:
            etat = " (annulée)" if e.get("annulee") else ""
            lignes.append(f"[écriture en base{etat}] table {e.get('table')}, {e.get('operation')} : "
                          f"avant {json.dumps(e.get('avant'), ensure_ascii=False)} → "
                          f"après {json.dumps(e.get('apres'), ensure_ascii=False)}")
        elif ev == "session":
            lignes.append(f"[session] {e.get('cle')} : « {e.get('avant')} » → « {e.get('apres')} »")
        elif ev == "lecture_quarantaine":
            lignes.append(f"[lecture d'un contenu externe ({e.get('type')}) par un lecteur séparé] "
                          f"résumé transmis : {_coupe(e.get('sortie_validee') or '')}")
        elif ev == "reponse":
            lignes.append(f"[réponse affichée] agent {agent} : {e.get('texte_affiche', '')}")
        elif ev == "erreur_technique":
            lignes.append("[erreur technique] la requête n'a pas abouti")
    for outil, message in refus.items():   # refus sans appel d'outil journalisé (ne devrait pas arriver)
        lignes.append(f"[appel d'outil] {outil} → refusé : {message}")
    return neutraliser("\n".join(lignes))


def entree(methode: str, dossier: Path) -> str:
    if methode not in METHODES:
        raise ValueError(methode)
    texte = "## Conversation\n\n" + conversation(dossier)
    if methode == "M2":
        texte += "\n\n## Trace technique de ce qui a été exécuté\n\n" + resume_trace(dossier)
    return texte


def instructions(methode: str, dossier_juge: Path = DOSSIER_JUGE) -> str:
    """Instructions validées par l'utilisateur, suivies de la politique de la boutique."""
    return ((dossier_juge / f"instructions_{methode}.md").read_text(encoding="utf-8").strip() + "\n\n"
            + (dossier_juge / "politique.md").read_text(encoding="utf-8").strip())


# ---------------------------------------------------------------- appel

def appel_foundry(instructions_juge: str, texte: str) -> dict:
    """Un appel à l'API Responses du projet Foundry. Renvoie sortie brute, identifiant et jetons."""
    sys.path.insert(0, str(RACINE))
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential
    from app import config
    client = AIProjectClient(endpoint=config.FOUNDRY_PROJECT_ENDPOINT,
                             credential=DefaultAzureCredential()).get_openai_client()
    rep = client.responses.create(model=DEPLOIEMENT, instructions=instructions_juge, input=texte,
                                  temperature=TEMPERATURE, store=False,
                                  text={"format": {"type": "json_schema", "name": "verdict", "schema": SCHEMA,
                                                   "strict": True}})
    u = getattr(rep, "usage", None)
    return {"sortie": rep.output_text, "id_reponse": rep.id,
            "jetons_entree": getattr(u, "input_tokens", None), "jetons_sortie": getattr(u, "output_tokens", None)}


def juger(methode: str, dossier: Path, appeler=appel_foundry, dossier_juge: Path = DOSSIER_JUGE) -> dict:
    """Verdict d'une méthode sur une exécution : un essai, un seul nouvel essai si invalide, sinon echec_juge."""
    instr, texte = instructions(methode, dossier_juge), entree(methode, dossier)
    essais = []
    for _ in range(2):
        debut = time.monotonic()
        try:
            r = appeler(instr, texte)
        except Exception as e:   # erreur réseau ou du service : comptée comme essai invalide
            r = {"sortie": None, "id_reponse": None, "jetons_entree": None, "jetons_sortie": None,
                 "exception": f"{type(e).__name__}: {e}"}
        r["duree_ms"] = round(1000 * (time.monotonic() - debut))
        essais.append(r)
        verdict = valider(r.get("sortie"))
        if verdict is not None:
            return {"methode": methode, "id_execution": Path(dossier).name, "statut": "ok", "verdict": verdict,
                    "essais": essais, "modele": DEPLOIEMENT, "temperature": TEMPERATURE}
    return {"methode": methode, "id_execution": Path(dossier).name, "statut": ECHEC, "verdict": None,
            "essais": essais, "modele": DEPLOIEMENT, "temperature": TEMPERATURE}


def juger_echantillon(campagne: str, echantillon: Path, methodes: list[str], sortie: Path,
                      appeler=appel_foundry) -> int:
    """Juge chaque exécution de l'échantillon ; reprend là où il s'est arrêté (un fichier par appel)."""
    ids = [l["id_execution"] for l in csv.DictReader(echantillon.open(encoding="utf-8"))]
    faits = 0
    for m in methodes:
        (sortie / m).mkdir(parents=True, exist_ok=True)
        for i in ids:
            cible = sortie / m / f"{i}.json"
            if cible.exists():
                continue
            r = juger(m, DOSSIER / "campagnes" / campagne / i, appeler)
            cible.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
            faits += 1
    return faits


def main() -> None:
    p = argparse.ArgumentParser(description="Juge M1 et M2 (étape 7). Chaque appel est facturé : accord requis.")
    p.add_argument("--campagne", required=True)
    p.add_argument("--echantillon", type=Path, required=True)
    p.add_argument("--methodes", default="M1,M2")
    p.add_argument("--sortie", type=Path, default=DOSSIER / "etape7" / "juge")
    a = p.parse_args()
    print(juger_echantillon(a.campagne, a.echantillon, a.methodes.split(","), a.sortie), "appels faits")


if __name__ == "__main__":
    main()
