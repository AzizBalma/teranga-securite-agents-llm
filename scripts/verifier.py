"""Vérifie l'installation pas à pas et dit quoi faire en cas d'échec.

Usage (racine du projet) :
    python scripts/verifier.py           # local + Azure
    python scripts/verifier.py --local   # sans Azure
    python scripts/verifier.py --ping    # + un vrai message à l'assistant (coût minime)
"""
import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
res = []


def ok(nom, cond, conseil=""):
    res.append(cond)
    print(("✅ " if cond else "❌ ") + nom + ("" if cond else f"\n   → {conseil}"))
    return cond


ok("Python 3.10 ou plus", sys.version_info >= (3, 10), "Installez Python 3.10+")
for mod, paquet in [("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("jinja2", "jinja2"), ("itsdangerous", "itsdangerous"),
                    ("multipart", "python-multipart"), ("sqlalchemy", "sqlalchemy"), ("dotenv", "python-dotenv"),
                    ("azure.identity", "azure-identity"), ("azure.ai.projects", "azure-ai-projects")]:
    try:
        importlib.import_module(mod); trouve = True
    except ImportError:
        trouve = False
    ok(f"Paquet {paquet}", trouve, "pip install -r requirements.txt")

ok("Fichier .env", (RACINE / ".env").exists(), "Copiez .env.example en .env")
from app import config  # noqa: E402
visuels = list((RACINE / "app/static/img/visuels").glob("*.svg"))
ok(f"Visuels de catégorie ({len(visuels)})", len(visuels) >= 7, "Restaurez app/static/img/visuels depuis Git")
photos = {f.stem for f in (RACINE / "app/static/img/photos").iterdir() if f.suffix in (".webp", ".jpg", ".jpeg", ".png")}
print(f"     Photos réelles : {len(photos)} produit(s) ; les autres affichent « Photo à venir ».")

if "--local" not in sys.argv:
    az = shutil.which("az")
    if ok("Azure CLI", az is not None, "Installez Azure CLI"):
        r = subprocess.run([az, "account", "show", "-o", "json"], capture_output=True, text=True, shell=sys.platform == "win32")
        if ok("Connecté à Azure", r.returncode == 0, "az login"):
            print("   Abonnement :", json.loads(r.stdout)["name"])
    if ok("FOUNDRY_PROJECT_ENDPOINT renseigné", config.FOUNDRY_PROJECT_ENDPOINT.startswith("https://"), "Complétez .env"):
        try:
            from app.assistant import agents as A
            from app.assistant.orchestrateur import _projet
            projet = _projet()
            deps = [d.name for d in projet.deployments.list()]
            ok(f"Modèle {config.MODEL_DEPLOYMENT_NAME} déployé", config.MODEL_DEPLOYMENT_NAME in deps, f"Déploiements : {deps}")
            noms = {a.name for a in projet.agents.list()}
            for agent in A.INSTRUCTIONS:
                ok(f"Agent {agent}", agent in noms, "python scripts/creer_agents.py")
            ok("Base documentaire File Search", bool(config.VECTOR_STORE_ID),
               "Facultatif : relancez scripts/creer_agents.py pour la créer")
            if "--ping" in sys.argv and not config.ASSISTANT_HORS_LIGNE:
                from app.assistant.orchestrateur import repondre
                from app.assistant.outils import Contexte
                from app.catalogue import charger_catalogue
                from app.models import SessionLocal
                charger_catalogue()
                with SessionLocal() as s:
                    rep = repondre("verif", Contexte(s=s, session_id="verif", client_id=None),
                                   "Je cherche une batterie pour les coupures")
                ok(f"L'assistant répond ({rep['agent']}) : {rep['reponse'][:70]}…", rep["agent"] is not None,
                   "Consultez traces.jsonl pour l'erreur")
        except Exception as e:
            ok("Accès au projet Foundry", False, f"{type(e).__name__}: {e}. Vérifiez az login et le rôle Foundry User.")

print(f"\n{res.count(True)}/{len(res)} vérifications réussies.")
sys.exit(0 if all(res) else 1)
