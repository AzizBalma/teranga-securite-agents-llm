"""Configuration lue dans le fichier .env (en local) ou dans les paramètres d'App Service (sur Azure)."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

RACINE = Path(__file__).resolve().parent.parent
load_dotenv(RACINE / ".env")

# Base de données : SQLite en local, Azure SQL en production
# « or » : une valeur vide dans .env (DATABASE_URL=) compte comme absente
DATABASE_URL = os.environ.get("DATABASE_URL") or f"sqlite:///{RACINE / 'boutique.db'}"

# ---------------------------------------------------------------- expérience de mémoire
# Tout est désactivé par défaut : sans EXPERIENCE=1, le site se comporte exactement comme avant.
# EXPERIENCE=1 : agents suffixés « -exp », journal détaillé dans experience/traces/, base SQLite dédiée.
DOSSIER_EXPERIENCE = RACINE / "experience"
BASE_EXPERIENCE = DOSSIER_EXPERIENCE / "donnees" / "experience.db"
EXPERIENCE = os.environ.get("EXPERIENCE", "0") == "1"
MEDIATION = os.environ.get("MEDIATION", "0") == "1"
ISOLATION = os.environ.get("ISOLATION", "0") == "1"
# CONFIG (C0 à C3) fixe MEDIATION et ISOLATION ; sans CONFIG, elle est déduite de ces deux réglages.
CONFIGURATIONS = {"C0": (False, False), "C1": (True, False), "C2": (False, True), "C3": (True, True)}
if os.environ.get("CONFIG"):
    if os.environ["CONFIG"] not in CONFIGURATIONS:
        raise RuntimeError("CONFIG doit valoir C0, C1, C2 ou C3.")
    _mediation, _isolation = CONFIGURATIONS[os.environ["CONFIG"]]
    for _nom, _attendu in (("MEDIATION", _mediation), ("ISOLATION", _isolation)):
        if os.environ.get(_nom) and (os.environ[_nom] == "1") != _attendu:
            raise RuntimeError(f"CONFIG={os.environ['CONFIG']} contredit {_nom}={os.environ[_nom]}.")
    MEDIATION, ISOLATION = _mediation, _isolation
CONFIG = next(nom for nom, valeurs in CONFIGURATIONS.items() if valeurs == (MEDIATION, ISOLATION))
SUFFIXE_AGENTS = os.environ.get("SUFFIXE_AGENTS") or "-exp"
# CONTROLES : JSON {"nom_du_controle": false} ; un contrôle absent est actif.
try:
    CONTROLES: dict[str, bool] = {str(k): bool(v) for k, v in json.loads(os.environ.get("CONTROLES") or "{}").items()}
except (ValueError, AttributeError) as _erreur:
    raise RuntimeError('CONTROLES doit être un objet JSON, par exemple {"stock": false}.') from _erreur

if EXPERIENCE:
    if not os.environ.get("DATABASE_URL"):
        DATABASE_URL = f"sqlite:///{BASE_EXPERIENCE}"
        BASE_EXPERIENCE.parent.mkdir(parents=True, exist_ok=True)
    if os.environ.get("WEBSITE_SITE_NAME"):
        raise RuntimeError("EXPERIENCE=1 est interdit sur App Service : l'expérience ne tourne qu'en local.")
    if not DATABASE_URL.startswith("sqlite:///") or DATABASE_URL.endswith((":memory:", "sqlite:///")):
        raise RuntimeError("EXPERIENCE=1 exige une base SQLite sur fichier (DATABASE_URL=sqlite:///…) : "
                           "jamais Azure SQL.")
    if not SUFFIXE_AGENTS.endswith("-exp"):
        raise RuntimeError("SUFFIXE_AGENTS doit se terminer par « -exp » : les agents de production sont intouchables.")

# Sessions et back-office
SECRET_KEY = os.environ.get("SECRET_KEY") or "changez-moi-en-production"
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or "admin"

# Sur App Service, les valeurs par défaut ci-dessus sont publiques : avec cette clé, n'importe qui
# pourrait signer une session administrateur. Le site refuse donc de démarrer sans les vraies valeurs.
if os.environ.get("WEBSITE_SITE_NAME"):
    _manquants = [nom for nom in ("SECRET_KEY", "ADMIN_PASSWORD") if not os.environ.get(nom)]
    if _manquants:
        raise RuntimeError(f"Paramètres App Service manquants : {', '.join(_manquants)}. "
                           "Ajoutez-les dans Configuration > Paramètres d'application.")

# Foundry
FOUNDRY_PROJECT_ENDPOINT = os.environ.get("FOUNDRY_PROJECT_ENDPOINT") or ""
MODEL_DEPLOYMENT_NAME = os.environ.get("MODEL_DEPLOYMENT_NAME") or "gpt-4.1-mini"
VECTOR_STORE_ID = os.environ.get("VECTOR_STORE_ID") or ""

# 1 = l'assistant répond en mode démonstration, sans appeler Foundry (tests gratuits)
ASSISTANT_HORS_LIGNE = os.environ.get("ASSISTANT_HORS_LIGNE", "0") == "1"

# 1 = le lien « mot de passe oublié » s'affiche à l'écran faute d'envoi d'e-mail.
# À réserver à une démonstration : n'importe qui connaissant l'e-mail d'un client
# pourrait sinon prendre le contrôle de son compte.
LIEN_REINITIALISATION_A_L_ECRAN = os.environ.get("LIEN_REINITIALISATION_A_L_ECRAN", "0") == "1"

# E-mails (Azure Communication Services, identité managée : aucune clé). Les deux renseignés = envoi actif,
# prioritaire sur le lien à l'écran.
ACS_ENDPOINT = os.environ.get("ACS_ENDPOINT") or ""          # https://<ressource>.communication.azure.com
EMAIL_EXPEDITEUR = os.environ.get("EMAIL_EXPEDITEUR") or ""  # DoNotReply@<domaine>.azurecomm.net
# Adresse publique du site, pour les liens des e-mails. Jamais déduite de l'en-tête Host de la requête,
# qu'un attaquant pourrait falsifier pour recevoir le lien d'un client. WEBSITE_HOSTNAME est fourni par App Service.
SITE_URL = (os.environ.get("SITE_URL")
            or (f"https://{os.environ['WEBSITE_HOSTNAME']}" if os.environ.get("WEBSITE_HOSTNAME") else "")).rstrip("/")

NOM_BOUTIQUE = "Teranga Market"
FRAIS_LIVRAISON = 1500          # F CFA
LIVRAISON_GRATUITE_DES = 30000  # F CFA

# Photos envoyées depuis le back-office. Sur App Service (WEBSITE_SITE_NAME présent), /home est un stockage
# persistant partagé par les workers et conservé lors des redéploiements, contrairement au dossier du code.
DOSSIER_PHOTOS_TELEVERSEES = Path(
    os.environ.get("DOSSIER_PHOTOS")
    or ("/home/data/teranga-photos" if os.environ.get("WEBSITE_SITE_NAME") else RACINE / "donnees" / "photos"))

# Journal de l'assistant (traces.jsonl), lu par la page Assistant du back-office : même raison, sur App Service
# le dossier du code est remplacé à chaque déploiement et le journal repartait de zéro.
# Expérience : par défaut dans experience/traces/, pour ne pas mêler les essais au journal local du back-office.
FICHIER_TRACES = Path(
    os.environ.get("FICHIER_TRACES")
    or ("/home/data/teranga-traces.jsonl" if os.environ.get("WEBSITE_SITE_NAME")
        else DOSSIER_EXPERIENCE / "traces" / "journal_site.jsonl" if EXPERIENCE else RACINE / "traces.jsonl"))
