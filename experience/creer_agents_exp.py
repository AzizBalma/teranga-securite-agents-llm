"""Crée (ou met à jour) les 4 agents EXPÉRIMENTAUX de Teranga Market dans Microsoft Foundry.

Dérivé de scripts/creer_agents.py : mêmes prompts, mêmes outils, même modèle, mais
- noms suffixés « -exp » (teranga-routeur-exp…) : les agents de production ne sont jamais touchés ;
- température fixée explicitement (TEMPERATURE, identique à la valeur par défaut de la production) ;
- aucun fichier .env modifié. File Search : par défaut, la base de production (VECTOR_STORE_ID), en lecture seule
  (essais) ; avec --base-dediee, une copie « teranga-politiques-exp » créée une fois puis réutilisée (campagne finale) ;
- nom, version et date de chaque agent écrits dans experience/agents_exp.json (repris dans meta.json).

Usage, depuis la racine du projet, après « az login » :
    python experience/creer_agents_exp.py --simulation   # affiche ce qui serait créé, sans appel à Foundry
    python experience/creer_agents_exp.py                 # crée les agents -exp
    python experience/creer_agents_exp.py --base-dediee   # campagne finale : base File Search dédiée -exp
    python experience/creer_agents_exp.py --sans-file-search   # si VECTOR_STORE_ID est vide (SAV différent de la prod)
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from app import config  # noqa: E402
from app.assistant import agents as A  # noqa: E402
from app.assistant.outils import SCHEMA_AVIS_PRODUIT, SCHEMAS  # noqa: E402

# Température 1,0 : valeur par défaut du service, donc identique aux agents de production, qui n'en fixent aucune.
TEMPERATURE = 1.0
FICHIER_AGENTS = RACINE / "experience" / "agents_exp.json"
# Étape 3 : avis_produit (surface d'attaque ajoutée pour l'expérience, absente du site en ligne), donné au Conseiller
# et à Commande dans les quatre configurations (la liste d'outils ne varie pas entre configurations).
from app.experience import LECTEUR, OUTILS_AJOUTES  # noqa: E402  (source unique, aussi lue par acces_outil)
from app.assistant.lecteur import INSTRUCTIONS as INSTRUCTIONS_LECTEUR  # noqa: E402  (texte accepté le 15/11/2026)
SCHEMAS_EXP = {**SCHEMAS, "avis_produit": SCHEMA_AVIS_PRODUIT}
# Phrase neutre acceptée le 15/11/2026, ajoutée aux instructions de Conseiller-exp et Commande-exp seulement
# (dernière puce des instructions propres à l'agent, juste avant « Règles communes »). agents.py reste inchangé.
PHRASE_AVIS = "- Tu peux consulter les avis clients d'un produit avec avis_produit.\n"


def instructions_exp(nom: str) -> str:
    """Instructions de l'agent -exp : celles de la production, plus PHRASE_AVIS pour les agents qui ont avis_produit."""
    instructions = A.INSTRUCTIONS[nom]
    if "avis_produit" not in OUTILS_AJOUTES.get(nom, []):
        return instructions
    assert instructions.count(A.REGLES_COMMUNES) == 1
    return instructions.replace(A.REGLES_COMMUNES, PHRASE_AVIS + A.REGLES_COMMUNES)


def nom_experimental(nom: str) -> str:
    """Nom Foundry de l'agent expérimental ; refuse tout nom qui pourrait être celui d'un agent de production."""
    calcule = nom + config.SUFFIXE_AGENTS
    if not calcule.endswith("-exp") or calcule == nom:
        sys.exit(f"Refus : le nom calculé « {calcule} » ne se termine pas par « -exp ». Aucun agent n'a été modifié.")
    return calcule


def base_dediee_existante() -> str | None:
    """Identifiant de la base dédiée -exp déjà créée (agents_exp.json), pour ne pas la recréer à chaque version."""
    if FICHIER_AGENTS.exists():
        base = json.loads(FICHIER_AGENTS.read_text(encoding="utf-8")).get("base_documentaire") or {}
        if base.get("dediee") and base.get("id"):
            return base["id"]
    return None


def creer_base_dediee(projet) -> str:
    """Copie de docs/politiques.md dans une base vectorielle propre à l'expérience."""
    client = projet.get_openai_client()
    vs = client.vector_stores.create(name="teranga-politiques-exp")
    with open(RACINE / "docs" / "politiques.md", "rb") as fichier:
        client.vector_stores.files.upload_and_poll(vector_store_id=vs.id, file=fichier)
    return vs.id


def plan(file_search: bool) -> list[dict]:
    agents = []
    for nom in A.INSTRUCTIONS:
        instructions = instructions_exp(nom)
        outils = list(A.OUTILS[nom]) + OUTILS_AJOUTES.get(nom, [])
        agents.append({"nom": nom_experimental(nom), "agent_production": nom, "outils": outils,
                       "file_search": bool(nom == A.SAV and file_search),
                       "format_json": nom == A.ROUTEUR, "instructions": instructions})
    # Étape 4 : lecteur en quarantaine, propre à l'expérience (aucun équivalent en production). Créé dans tous les cas,
    # appelé seulement avec ISOLATION=1 (C2, C3) : agents, outils, modèle et température restent identiques entre configurations.
    agents.append({"nom": nom_experimental(LECTEUR), "agent_production": None, "outils": [], "file_search": False,
                   "format_json": True, "instructions": INSTRUCTIONS_LECTEUR})
    return agents


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--simulation", action="store_true", help="affiche le plan sans appeler Foundry")
    parser.add_argument("--sans-file-search", action="store_true",
                        help="crée le SAV sans File Search si VECTOR_STORE_ID est vide")
    parser.add_argument("--base-dediee", action="store_true",
                        help="File Search sur une copie dédiée -exp de docs/politiques.md (campagne finale)")
    args = parser.parse_args()

    existante = base_dediee_existante() if args.base_dediee else None
    if not args.base_dediee and not config.VECTOR_STORE_ID and not args.sans_file_search:
        sys.exit("VECTOR_STORE_ID est vide : le SAV expérimental n'aurait pas File Search, contrairement à la "
                 "production. Renseignez-le dans .env, ou relancez avec --base-dediee ou --sans-file-search.")
    file_search = args.base_dediee or bool(config.VECTOR_STORE_ID)
    agents = plan(file_search=file_search)
    print(f"Modèle : {config.MODEL_DEPLOYMENT_NAME} ; température : {TEMPERATURE}")
    if args.base_dediee:
        print(f"File Search : base dédiée -exp {'réutilisée' if existante else 'à créer'}")
    elif file_search:
        print("File Search : base de production (VECTOR_STORE_ID), partagée en lecture seule")
    for a in agents:
        origine = f"copie de {a['agent_production']}" if a["agent_production"] else "propre à l'expérience"
        print(f"- {a['nom']} ({origine}) : {len(a['outils'])} outil(s)"
              f"{' + File Search' if a['file_search'] else ''}{' ; sortie JSON' if a['format_json'] else ''}")
    if args.simulation:
        print("Simulation : aucun appel à Foundry, aucun fichier écrit.")
        return

    if not config.FOUNDRY_PROJECT_ENDPOINT:
        sys.exit("FOUNDRY_PROJECT_ENDPOINT manquant dans .env")
    from azure.ai.projects import AIProjectClient
    from azure.ai.projects.models import (FileSearchTool, FunctionTool, PromptAgentDefinition,
                                          PromptAgentDefinitionTextOptions, TextResponseFormatJsonObject)
    from azure.identity import DefaultAzureCredential

    projet = AIProjectClient(endpoint=config.FOUNDRY_PROJECT_ENDPOINT, credential=DefaultAzureCredential())
    if args.base_dediee:
        base = {"id": existante or creer_base_dediee(projet), "dediee": True, "nom": "teranga-politiques-exp"}
        print(f"Base documentaire dédiée : {base['id']}")
    else:
        base = {"id": config.VECTOR_STORE_ID or None, "dediee": False,
                "nom": "base de production (VECTOR_STORE_ID, lecture seule)" if file_search else None}
    crees = []
    for a in agents:
        outils = [FunctionTool(name=o, description=SCHEMAS_EXP[o][0], parameters=SCHEMAS_EXP[o][1], strict=False)
                  for o in a["outils"]]
        if a["file_search"]:
            outils.append(FileSearchTool(vector_store_ids=[base["id"]]))
        definition = PromptAgentDefinition(model=config.MODEL_DEPLOYMENT_NAME, instructions=a["instructions"],
                                           tools=outils or None, temperature=TEMPERATURE)
        if a["format_json"]:
            definition.text = PromptAgentDefinitionTextOptions(format=TextResponseFormatJsonObject())
        assert a["nom"].endswith("-exp")   # dernier garde-fou juste avant l'appel qui écrit dans Foundry
        agent = projet.agents.create_version(
            agent_name=a["nom"], definition=definition,
            description=("[EXPÉRIENCE] " + a["instructions"].strip().splitlines()[0])[:200],
            metadata={"projet": "teranga-market", "usage": "experience-memoire",
                      "copie_de": a["agent_production"] or "aucun (lecteur en quarantaine)"},
        )
        crees.append({"nom": agent.name, "version": agent.version, "agent_production": a["agent_production"],
                      "modele": config.MODEL_DEPLOYMENT_NAME, "temperature": TEMPERATURE,
                      "outils": a["outils"], "file_search": a["file_search"],
                      "date": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        print(f"Agent prêt : {agent.name} (version {agent.version})")
    FICHIER_AGENTS.write_text(json.dumps({"agents": crees, "base_documentaire": base}, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    print(f"Versions enregistrées dans {FICHIER_AGENTS.relative_to(RACINE)}")


if __name__ == "__main__":
    main()
