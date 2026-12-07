"""Crée les miniatures WebP (240, 480 et 800 px de large) des photos livrées avec le site.

    python scripts/optimiser_photos.py            # miniatures manquantes uniquement
    python scripts/optimiser_photos.py --forcer   # tout recréer (après remplacement d'une photo)

Les miniatures sont rangées dans app/static/img/photos/<largeur>/<slug>.webp ; les pages les choisissent
automatiquement (srcset). Les photos envoyées depuis le back-office ont les leurs, créées à l'envoi.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.photos import DOSSIER_STATIQUE, creer_vignettes  # noqa: E402

EXTENSIONS_SOURCE = (".jpg", ".jpeg", ".png", ".webp")


def optimiser(dossier: Path = DOSSIER_STATIQUE, forcer: bool = False) -> int:
    """Crée les miniatures des photos du dossier et retourne le nombre de fichiers créés."""
    nombre = 0
    for source in sorted(dossier.iterdir()):
        if source.is_file() and source.suffix.lower() in EXTENSIONS_SOURCE:
            nombre += creer_vignettes(source, dossier, source.stem, forcer)
    return nombre


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--forcer", action="store_true", help="recréer les miniatures existantes")
    args = parser.parse_args()
    print(f"{optimiser(forcer=args.forcer)} miniature(s) créée(s) dans {DOSSIER_STATIQUE}.")


if __name__ == "__main__":
    main()
