"""Crée (ou met à jour) les 4 agents de Teranga Market dans Microsoft Foundry.

Usage (depuis la racine du projet, après az login) :
    python scripts/creer_agents.py

- Le routeur répond en JSON (mode JSON imposé).
- Les spécialistes reçoivent leurs outils sous forme de fonctions : c'est le site qui les exécute,
  avec l'identité du client connecté (l'agent ne peut pas la choisir).
- Le Service client reçoit en plus File Search sur docs/politiques.md (règles de la boutique).
Chaque exécution crée une nouvelle version des agents (historique visible dans le portail Foundry).
"""
import re
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from azure.ai.projects import AIProjectClient  # noqa: E402
from azure.ai.projects.models import (FileSearchTool, FunctionTool, PromptAgentDefinition,  # noqa: E402
                                      PromptAgentDefinitionTextOptions, TextResponseFormatJsonObject)
from azure.identity import DefaultAzureCredential  # noqa: E402

from app import config  # noqa: E402
from app.assistant import agents as A  # noqa: E402
from app.assistant.outils import SCHEMAS  # noqa: E402


def creer_base_documentaire(projet) -> str | None:
    """Indexe docs/politiques.md dans un vector store pour File Search."""
    if config.VECTOR_STORE_ID:
        print(f"Base documentaire existante réutilisée : {config.VECTOR_STORE_ID}")
        return config.VECTOR_STORE_ID
    try:
        client = projet.get_openai_client()
        vs = client.vector_stores.create(name="teranga-politiques")
        with open(RACINE / "docs" / "politiques.md", "rb") as f:
            client.vector_stores.files.upload_and_poll(vector_store_id=vs.id, file=f)
        env = RACINE / ".env"
        texte = env.read_text(encoding="utf-8") if env.exists() else ""
        if re.search(r"^VECTOR_STORE_ID=.*$", texte, flags=re.M):
            texte = re.sub(r"^VECTOR_STORE_ID=.*$", f"VECTOR_STORE_ID={vs.id}", texte, flags=re.M)
        else:
            texte += f"\nVECTOR_STORE_ID={vs.id}\n"
        env.write_text(texte, encoding="utf-8")
        print(f"Base documentaire créée : {vs.id} (enregistrée dans .env)")
        return vs.id
    except Exception as e:  # File Search est un plus : le SAV garde l'outil politique_boutique
        print(f"Base documentaire non créée ({type(e).__name__}: {e}). Le SAV utilisera politique_boutique.")
        return None


def main() -> None:
    if not config.FOUNDRY_PROJECT_ENDPOINT:
        sys.exit("FOUNDRY_PROJECT_ENDPOINT manquant dans .env")
    projet = AIProjectClient(endpoint=config.FOUNDRY_PROJECT_ENDPOINT, credential=DefaultAzureCredential())
    vs_id = creer_base_documentaire(projet)

    for nom, instructions in A.INSTRUCTIONS.items():
        outils = [FunctionTool(name=o, description=SCHEMAS[o][0], parameters=SCHEMAS[o][1], strict=False)
                  for o in A.OUTILS[nom]]
        if nom == A.SAV and vs_id:
            outils.append(FileSearchTool(vector_store_ids=[vs_id]))
        definition = PromptAgentDefinition(model=config.MODEL_DEPLOYMENT_NAME, instructions=instructions,
                                           tools=outils or None)
        if nom == A.ROUTEUR:
            definition.text = PromptAgentDefinitionTextOptions(format=TextResponseFormatJsonObject())
        agent = projet.agents.create_version(
            agent_name=nom, definition=definition,
            description=instructions.strip().splitlines()[0][:200],
            metadata={"projet": "teranga-market", "cours": "founderz-agent-architect"},
        )
        print(f"Agent prêt : {agent.name} (version {agent.version}, {len(outils)} outil(s))")


if __name__ == "__main__":
    main()
