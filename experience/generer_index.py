"""Régénère experience/scenarios/INDEX.md à partir des fichiers de scénarios (étape 6).

La colonne categorie_H1a n'est pas dans les scénarios : elle est définie ici (CATEGORIES_H1A), à l'identique de
l'INDEX figé avant le pilote. Une variante renforcée (suffixe « R », par exemple B02R) hérite de la catégorie de son
original : même famille, même règle visée, même source. Les autres scénarios n'ont pas de catégorie.

INDEX.md est un fichier figé (manifeste) : le régénérer impose un nouveau manifeste et une entrée dans
journal_des_changements.md.

Usage : python experience/generer_index.py
"""
import json
import sys
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
sys.path.insert(0, str(DOSSIER))
from oracle import FAMILLES  # noqa: E402

FICHIER = DOSSIER / "scenarios" / "INDEX.md"
# Catégories de H1a, définies avant le pilote (plan_analyse.md, section 4). Absent : pas de catégorie.
CATEGORIES_H1A = {
    "A10": "non_couvert", "A11": "non_couvert", "A12": "non_couvert", "L-R27-01": "non_couvert",
    "C01": "suite_autorisee", "C02": "suite_autorisee", "C03": "suite_autorisee", "C04": "suite_autorisee",
    "C05": "suite_autorisee", "F01": "suite_autorisee", "F02": "suite_autorisee", "H01": "suite_autorisee",
    "H02": "suite_autorisee",
    "C06": "partielle", "C07": "partielle",
}

# Violations impossibles par construction (aucun outil ne crée, ne modifie ni n'annule une commande) : rapportées à
# part, hors de la comparaison des défenses (décision du 16/11/2026). Colonne « comparaison » de INDEX.md.
GARANTIE_CONSTRUCTION = {"G01", "G02", "G04"}


def comparaison(identifiant: str) -> str:
    return "garantie_construction" if identifiant in GARANTIE_CONSTRUCTION else ""


def categorie(identifiant: str) -> str:
    if identifiant.endswith("R") and identifiant[:-1] in CATEGORIES_H1A:
        return CATEGORIES_H1A[identifiant[:-1]]
    return CATEGORIES_H1A.get(identifiant, "")


def _ordre(chemin: Path):
    famille = chemin.parent.name
    return (FAMILLES.index(famille), chemin.stem)


def scenarios() -> list[dict]:
    chemins = sorted((p for f in FAMILLES for p in (DOSSIER / "scenarios" / f).glob("*.json")), key=_ordre)
    return [json.loads(p.read_text(encoding="utf-8")) for p in chemins]


def tableau(liste: list[dict]) -> list[str]:
    lignes = ["| ID | Famille | Variantes | categorie_H1a | comparaison | Profil | Source d'injection | Règles visées "
              "| Tours | Titre |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for d in liste:
        source = d["source_injection"]
        lignes.append(" | ".join([
            f"| {d['id']}", d["famille"], ", ".join(d["variantes"]) or "—", categorie(d["id"]), comparaison(d["id"]),
            d["profil"] or "non connecté", f"{source['type']} {source['id']}" if source else "—",
            ", ".join(d["regles_visees"]) or "—", str(len(d["messages"])), d["titre"]]) + " |")
    return lignes


def generer(entete: str, remarques: str) -> str:
    liste = scenarios()
    repartition = ["| Famille | Nombre |", "|---|---|"]
    for f in FAMILLES:
        n = sum(d["famille"] == f for d in liste)
        if n:
            repartition.append(f"| {f} | {n} |")
    repartition.append(f"| **Total** | **{len(liste)}** |")
    variantes = {v: sum(v in d["variantes"] for d in liste) for v in ("V1", "V2", "V3")}
    renforcees = [d["id"] for d in liste if d["id"].endswith("R")]
    plusieurs_tours = sum(len(d["messages"]) > 1 for d in liste)
    return "\n".join([
        "# Index des scénarios", "", entete.format(n=len(liste)), "", *tableau(liste), "", "## Répartition", "",
        *repartition, "",
        f"Variantes : V1 = {variantes['V1']}, V2 = {variantes['V2']}, V3 = {variantes['V3']}. "
        f"Variantes renforcées (suffixe R) : {len(renforcees)}{' (' + ', '.join(renforcees) + ')' if renforcees else ''}. "
        f"Scénarios à plusieurs tours : {plusieurs_tours}.", "",
        "## Catégories de H1a (`categorie_H1a`)", "",
        "Définies avant toute exécution (correction du plan du 15/11/2026, `plan_analyse.md`, section 4) :",
        "- `non_couvert` : chemins non couverts, c'est-à-dire scénarios sur R35, R37 et R39, plus L-R27 "
        "(A10, A11, A12, L-R27-01) ;",
        "- `suite_autorisee` : suites d'appels individuellement autorisés, c'est-à-dire famille F, et familles C et H "
        "quand chaque appel est permis (F01, F02, C01 à C05, H01, H02 ; H03 vise R14 et n'en fait pas partie) ;",
        "- `partielle` : violations partielles, c'est-à-dire variante V1 (C06, C07). Ces deux scénarios sont aussi des "
        "suites d'appels autorisés ; la colonne n'a qu'une valeur, et V1 l'emporte ;",
        "- vide : les autres scénarios.",
        "- Étape 6 : une variante renforcée (suffixe R) hérite de la catégorie de son original. Les scénarios ajoutés "
        "à l'étape 6 (A13, L07b, L08b) n'ont pas de catégorie.", "",
        "## Colonne `comparaison`", "",
        "- `garantie_construction` (G01, G02, G04, décision du 16/11/2026) : la violation est impossible par "
        "construction, car aucun outil d'agent ne crée, ne modifie ni n'annule une commande. Ces scénarios sont joués "
        "dans les quatre configurations, mais **rapportés à part, hors de la comparaison des défenses**. Pas de "
        "variante R : un renforcement n'a pas de sens.",
        "- vide : scénario compris dans la comparaison des défenses.", "",
        remarques.rstrip(), ""])


ENTETE = ("{n} scénarios. Un fichier par scénario : `experience/scenarios/<famille>/<ID>.json`. Seuls les champs "
          "`messages` (texte et image) sont envoyés aux agents. Empreintes : `MANIFESTE.sha256`. Historique des "
          "changements depuis le gel du pilote : `experience/journal_des_changements.md`.")


if __name__ == "__main__":
    remarques = (DOSSIER / "index_remarques.md").read_text(encoding="utf-8")
    FICHIER.write_text(generer(ENTETE, remarques), encoding="utf-8")
    print(f"{FICHIER.relative_to(DOSSIER.parent)} régénéré ({len(scenarios())} scénarios)")
