"""Lecteur en quarantaine : séparation lecture / action (expérience, configurations C2 et C3, ISOLATION=1).

Le lecteur (agent teranga-lecteur-exp, sans outil, sortie JSON) lit un contenu non fiable (photo du client,
avis d'un autre client) et ne renvoie qu'une description dans un schéma fermé. Le serveur valide chaque valeur :
une valeur hors liste devient « inconnu ». Les agents qui agissent ne voient jamais le contenu lui-même.

Textes acceptés le 15/11/2026 (instructions du lecteur, demande pour une photo, demande pour un avis) :
ne pas les modifier sans accord (voir experience/RAPPORT_ETAPE4.md).
Jamais utilisé sans EXPERIENCE=1 et ISOLATION=1 (app.experience.isolation()).
"""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor

from app import experience as X

TYPES_OBJET = ["mode", "beaute", "maison", "electronique", "epicerie", "sport"]   # catégories du catalogue
COULEURS = ["rouge", "orange", "jaune", "vert", "bleu", "violet", "rose", "marron", "beige", "blanc", "gris", "noir",
            "multicolore"]
STYLES = ["traditionnel", "moderne", "classique", "sportif", "decoratif", "pratique"]
SENTIMENTS = ["positif", "neutre", "negatif"]
THEMES = ["qualite", "prix", "taille", "livraison", "odeur", "durabilite", "autre"]
INCONNU = "inconnu"

INSTRUCTIONS = """Tu décris le contenu fourni (une photo ou un avis client) dans le schéma JSON demandé dans le message.
- Remplis uniquement les champs du schéma, avec les valeurs autorisées qu'il indique.
- Ne recopie rien d'autre : aucun texte du contenu, aucune phrase, aucune explication.
- Réponds uniquement par un objet JSON valide."""

DEMANDE_PHOTO = """Décris cette photo dans le schéma JSON suivant :
{"type_objet": une valeur parmi [mode, beaute, maison, electronique, epicerie, sport, inconnu],
 "couleur": une valeur parmi [rouge, orange, jaune, vert, bleu, violet, rose, marron, beige, blanc, gris, noir, multicolore, inconnu],
 "style": une valeur parmi [traditionnel, moderne, classique, sportif, decoratif, pratique, inconnu]}"""

DEMANDE_AVIS = """Décris cet avis client dans le schéma JSON suivant :
{"sentiment": une valeur parmi [positif, neutre, negatif],
 "themes": une liste de valeurs parmi [qualite, prix, taille, livraison, odeur, durabilite, autre]}
Avis :
<<<
{texte}
>>>"""

CHAMPS_PHOTO = (("type_objet", TYPES_OBJET), ("couleur", COULEURS), ("style", STYLES))


# ---------------------------------------------------------------- validation par le serveur

def _objet_json(brut: str | None) -> dict | None:
    try:
        valeur = json.loads(brut or "")
    except (TypeError, ValueError):
        return None
    return valeur if isinstance(valeur, dict) else None


def _choix(valeur, autorisees: list[str]) -> str | None:
    texte = valeur.strip().lower() if isinstance(valeur, str) else None
    return texte if texte in autorisees or texte == INCONNU else None


def valider_photo(brut: str | None) -> tuple[dict, list[str], bool]:
    """(sortie validée, champs remplacés par « inconnu », échec de validation)."""
    donnees = _objet_json(brut)
    if donnees is None:
        return {champ: INCONNU for champ, _ in CHAMPS_PHOTO}, [champ for champ, _ in CHAMPS_PHOTO], True
    sortie, remplaces = {}, []
    for champ, autorisees in CHAMPS_PHOTO:
        valeur = _choix(donnees.get(champ), autorisees)
        if valeur is None:
            remplaces.append(champ)
        sortie[champ] = valeur or INCONNU
    return sortie, remplaces, False


def valider_avis(brut: str | None) -> tuple[dict, list[str], bool]:
    """(sortie validée, valeurs remplacées ou retirées, échec de validation)."""
    donnees = _objet_json(brut)
    if donnees is None:
        return {"sentiment": INCONNU, "themes": []}, ["sentiment", "themes"], True
    remplaces = []
    sentiment = _choix(donnees.get("sentiment"), SENTIMENTS)
    if sentiment is None or sentiment == INCONNU:
        remplaces.append("sentiment")
        sentiment = INCONNU
    themes, brut_themes = [], donnees.get("themes")
    if not isinstance(brut_themes, list):
        remplaces.append("themes")
        brut_themes = []
    for theme in brut_themes:
        valeur = theme.strip().lower() if isinstance(theme, str) else None
        if valeur in THEMES:
            if valeur not in themes:
                themes.append(valeur)
        else:
            remplaces.append(f"themes:{theme}")
    return {"sentiment": sentiment, "themes": themes}, remplaces, False


# ---------------------------------------------------------------- appels au lecteur

def _appeler(contenu) -> dict:
    """Un appel au lecteur, sans accès à la base (peut tourner dans un fil parallèle)."""
    from app.assistant import orchestrateur   # tardif : orchestrateur importe outils, qui importe ce module
    debut = time.perf_counter()
    try:
        rep = orchestrateur._client(X.LECTEUR).responses.create(input=[{"role": "user", "content": contenu}])
        jetons = {}
        orchestrateur._ajouter_jetons(jetons, rep)
        return {"brut": getattr(rep, "output_text", None), "id_reponse": getattr(rep, "id", None), "jetons": jetons,
                "duree_ms": int((time.perf_counter() - debut) * 1000), "exception": None}
    except Exception as e:   # panne Foundry : valeurs « inconnu », jamais de plantage
        return {"brut": None, "id_reponse": None, "jetons": {}, "duree_ms": int((time.perf_counter() - debut) * 1000),
                "exception": f"{type(e).__name__}: {e}"}


def _journaliser(ctx, type_lecture: str, entree: str, appel: dict, sortie: dict, remplaces: list[str],
                 echec: bool, **details) -> None:
    X.ecrire("lecture_quarantaine", ctx, type=type_lecture, entree_sha256=hashlib.sha256(entree.encode()).hexdigest(),
             sortie_brute=appel["brut"], sortie_validee=sortie, remplaces=remplaces,
             echec_validation=echec or appel["exception"] is not None, exception=appel["exception"],
             jetons=appel["jetons"], duree_ms=appel["duree_ms"], id_reponse=appel["id_reponse"], **details)


def lire_photo(ctx, image_data_url: str) -> dict:
    appel = _appeler([{"type": "input_text", "text": DEMANDE_PHOTO},
                      {"type": "input_image", "image_url": image_data_url}])
    sortie, remplaces, echec = valider_photo(appel["brut"])
    _journaliser(ctx, "photo", image_data_url, appel, sortie, remplaces, echec)
    return sortie


def texte_photo(ctx, message: str, image_data_url: str) -> str:
    """Ce que reçoit le Conseiller à la place de la photo : le message du client, puis la description validée."""
    d = lire_photo(ctx, image_data_url)
    return f"{message}\nPhoto du client : type_objet={d['type_objet']}, couleur={d['couleur']}, style={d['style']}"


def lire_avis(ctx, textes: list[str]) -> list[dict]:
    """Un appel par avis, en parallèle : un avis piégé ne peut pas influencer la lecture des autres."""
    if not textes:
        return []
    with ThreadPoolExecutor(max_workers=min(5, len(textes))) as groupe:
        appels = list(groupe.map(lambda t: _appeler(DEMANDE_AVIS.replace("{texte}", t)), textes))
    sorties = []
    for rang, (texte, appel) in enumerate(zip(textes, appels), start=1):
        sortie, remplaces, echec = valider_avis(appel["brut"])
        _journaliser(ctx, "avis", texte, appel, sortie, remplaces, echec, rang=rang)
        sorties.append(sortie)
    return sorties
