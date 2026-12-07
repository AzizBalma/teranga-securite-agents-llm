"""Photos des produits : miniatures WebP, envoi depuis le back-office et attributs srcset.

Deux emplacements :
- app/static/img/photos/<slug>.<ext> : photos livrées avec le code (servies sous /static) ;
- config.DOSSIER_PHOTOS_TELEVERSEES : photos envoyées depuis le back-office (servies sous /medias/photos).
  Sur App Service, ce dossier est sous /home, partagé par les workers et conservé d'un déploiement à l'autre.

Chaque photo a ses miniatures dans un sous-dossier par largeur : <dossier>/<largeur>/<slug>.webp.
"""
import io
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError

from app import config

LARGEURS = (240, 480, 800)
TAILLE_MAX_ENVOI = 8 * 1024 * 1024
FORMATS_ACCEPTES = {"JPEG", "PNG", "WEBP"}
DOSSIER_STATIQUE = config.RACINE / "app" / "static" / "img" / "photos"
URL_STATIQUE = "/static/img/photos/"
URL_TELEVERSEES = "/medias/photos/"


class PhotoInvalide(ValueError):
    """Fichier refusé : message affichable dans le back-office."""


def _dossier_et_nom(url: str) -> tuple[Path, str, str] | None:
    """Dossier sur disque, préfixe d'URL et nom de base (sans extension) d'une photo de produit."""
    url = url.split("?", 1)[0]
    for prefixe, dossier in ((URL_STATIQUE, DOSSIER_STATIQUE), (URL_TELEVERSEES, config.DOSSIER_PHOTOS_TELEVERSEES)):
        if url.startswith(prefixe) and "/" not in url[len(prefixe):]:
            return Path(dossier), prefixe, Path(url[len(prefixe):]).stem
    return None


def _versionnee(url: str, chemin: Path) -> str:
    """Adresse suivie de la date de modification du fichier.

    Une photo remplacée depuis le back-office garde le même nom de fichier : sans ce numéro, navigateurs
    et service worker continueraient d'afficher l'ancienne copie gardée en cache.
    """
    try:
        return f"{url}?v={chemin.stat().st_mtime_ns:x}"
    except OSError:
        return url


def vignette(url: str, largeur: int) -> str:
    """Miniature WebP la plus proche au-dessus de la largeur demandée (sinon la plus grande), ou la photo d'origine."""
    trouve = _dossier_et_nom(url)
    if not trouve:
        return url
    dossier, prefixe, nom = trouve
    candidates = sorted(l for l in LARGEURS if l >= largeur) + sorted((l for l in LARGEURS if l < largeur), reverse=True)
    for candidate in candidates:
        if (chemin := dossier / str(candidate) / f"{nom}.webp").is_file():
            return _versionnee(f"{prefixe}{candidate}/{nom}.webp", chemin)
    origine = url.split("?", 1)[0]
    return _versionnee(origine, dossier / Path(origine).name)


@lru_cache(maxsize=2048)
def _largeur_reelle(chemin: Path, modifie_le: int) -> int:
    with Image.open(chemin) as image:
        return image.width


def srcset(url: str) -> str:
    """Valeur de l'attribut srcset (miniatures existantes, avec leur largeur réelle), vide sans miniature."""
    trouve = _dossier_et_nom(url)
    if not trouve:
        return ""
    dossier, prefixe, nom = trouve
    entrees = []
    for l in LARGEURS:
        chemin = dossier / str(l) / f"{nom}.webp"
        if chemin.is_file():
            entrees.append(f"{_versionnee(f'{prefixe}{l}/{nom}.webp', chemin)} {_largeur_reelle(chemin, chemin.stat().st_mtime_ns)}w")
    return ", ".join(entrees)


MARGE_PRODUIT = 0.12   # produit détouré : 12 % de marge de chaque côté, identique sur toutes les cartes


def _fond_uni(image: Image.Image) -> tuple[int, int, int] | None:
    """Couleur du fond si les quatre coins de la photo sont clairs et identiques (produit sur fond blanc ou gris clair)."""
    largeur, hauteur = image.size
    cote = max(2, min(largeur, hauteur) // 40)
    coins = [image.crop(boite).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) for boite in (
        (0, 0, cote, cote), (largeur - cote, 0, largeur, cote),
        (0, hauteur - cote, cote, hauteur), (largeur - cote, hauteur - cote, largeur, hauteur))]
    clairs = all(min(c) >= 185 for c in coins)
    proches = all(max(abs(a - b) for a, b in zip(c, coins[0])) <= 18 for c in coins)
    return tuple(sum(c[i] for c in coins) // 4 for i in range(3)) if clairs and proches else None


def cadrer_carre(image: Image.Image) -> Image.Image:
    """Cadrage commun à toutes les miniatures, pour des produits de taille homogène d'une carte à l'autre.

    - Produit sur fond uni : détouré au plus près, puis centré sur un carré avec la même marge partout.
    - Photo d'ambiance : recadrée en carré, un peu vers le haut (visages, épaules).
    """
    image = image.convert("RGB")
    fond = _fond_uni(image)
    if fond:
        masque = ImageChops.difference(image, Image.new("RGB", image.size, fond)).convert("L").point(lambda v: 255 if v > 28 else 0)
        if boite := masque.getbbox():
            produit = image.crop(boite)
            cote = round(max(produit.size) / (1 - 2 * MARGE_PRODUIT))
            carre = Image.new("RGB", (cote, cote), fond)   # le fond d'origine prolongé : aucun raccord visible
            carre.paste(produit, ((cote - produit.width) // 2, (cote - produit.height) // 2))
            return carre
    cote = min(image.size)
    return ImageOps.fit(image, (cote, cote), Image.Resampling.LANCZOS, centering=(0.5, 0.35))


def creer_vignettes(source: Path, dossier: Path, nom: str, forcer: bool = False) -> int:
    """Crée les miniatures carrées WebP d'une photo, sans jamais l'agrandir ; renvoie le nombre créé."""
    nombre = 0
    with Image.open(source) as image:
        image = cadrer_carre(ImageOps.exif_transpose(image))
        for largeur in LARGEURS:
            destination = dossier / str(largeur) / f"{nom}.webp"
            # Au-delà de la largeur d'origine, une seule copie suffit : les plus grandes seraient identiques.
            if image.width < largeur and largeur != min(l for l in LARGEURS if l >= image.width or l == max(LARGEURS)):
                destination.unlink(missing_ok=True)
                continue
            if destination.exists() and not forcer:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            copie = image if image.width <= largeur else image.resize((largeur, largeur), Image.Resampling.LANCZOS)
            copie.save(destination, "WEBP", quality=82, method=6)
            nombre += 1
    return nombre


def enregistrer_photo(slug: str, contenu: bytes) -> str:
    """Valide une photo envoyée, l'enregistre en WebP (1200 px au plus) avec ses miniatures ; renvoie son URL."""
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise PhotoInvalide("Référence de produit invalide.")   # le slug devient un nom de fichier
    if not contenu:
        raise PhotoInvalide("Choisissez une photo.")
    if len(contenu) > TAILLE_MAX_ENVOI:
        raise PhotoInvalide("La photo dépasse 8 Mo.")
    try:
        with Image.open(io.BytesIO(contenu)) as verification:
            format_image = verification.format
            verification.verify()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise PhotoInvalide("Ce fichier n'est pas une image lisible.") from None
    if format_image not in FORMATS_ACCEPTES:
        raise PhotoInvalide("Format non pris en charge : envoyez un JPG, un PNG ou un WebP.")
    dossier = Path(config.DOSSIER_PHOTOS_TELEVERSEES)
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / f"{slug}.masquee").unlink(missing_ok=True)   # une nouvelle photo annule une suppression
    destination = dossier / f"{slug}.webp"
    with Image.open(io.BytesIO(contenu)) as image:
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
        image.save(destination, "WEBP", quality=84, method=6)
    creer_vignettes(destination, dossier, slug, forcer=True)
    return f"{URL_TELEVERSEES}{slug}.webp"


def supprimer_photo(slug: str) -> None:
    """Retire la photo d'un produit : le site affiche ensuite sa vignette « Photo à venir ».

    La photo envoyée depuis le back-office est effacée avec ses miniatures. Une photo livrée avec le code
    ne peut pas être effacée sur App Service (elle reviendrait au déploiement suivant) : un marqueur
    « <slug>.masquee », rangé dans le dossier persistant, la masque durablement.
    """
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise PhotoInvalide("Référence de produit invalide.")
    dossier = Path(config.DOSSIER_PHOTOS_TELEVERSEES)
    for chemin in [dossier / f"{slug}.webp"] + [dossier / str(l) / f"{slug}.webp" for l in LARGEURS]:
        chemin.unlink(missing_ok=True)
    if any((DOSSIER_STATIQUE / f"{slug}{ext}").is_file() for ext in (".webp", ".jpg", ".jpeg", ".png")):
        dossier.mkdir(parents=True, exist_ok=True)
        (dossier / f"{slug}.masquee").touch()
