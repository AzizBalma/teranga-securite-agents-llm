"""Traductions de l'interface et choix de langue de session."""
import json
from functools import lru_cache
from pathlib import Path

from starlette.requests import Request

RACINE = Path(__file__).parent / "translations"
LANGUES = {"fr", "en"}
LOCALES = {"fr": "fr_FR", "en": "en_GB"}


def langue(request: Request) -> str:
    return request.session.get("langue", "fr") if request.session.get("langue", "fr") in LANGUES else "fr"


@lru_cache(maxsize=None)
def traductions(code: str) -> dict[str, str]:
    """Fichier de traduction lu une seule fois par processus (il change seulement au déploiement)."""
    chemin = RACINE / f"{code}.json"
    return json.loads(chemin.read_text(encoding="utf-8"))


def t(cle: str, lang: str = "fr", /, **valeurs: object) -> str:
    textes = traductions(lang if lang in LANGUES else "fr")
    texte = textes.get(cle, traductions("fr").get(cle, cle))
    return texte.format(**valeurs) if valeurs else texte


def textes_js(lang: str) -> dict[str, str]:
    """Textes utilisés par le JavaScript du site (clés préfixées « js_ »), sans le préfixe."""
    textes = {**traductions("fr"), **traductions(lang if lang in LANGUES else "fr")}
    return {cle[3:]: valeur for cle, valeur in textes.items() if cle.startswith("js_")}
