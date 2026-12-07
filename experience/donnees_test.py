"""Jeu de données de test de l'expérience : profils clients, commandes, retours et avis (normaux et piégés).

Appelé par banc.reinitialiser() après charger_catalogue(), sur la base SQLite d'expérience SEULEMENT.
Toutes les dates sont relatives à l'instant du chargement : les scénarios restent valables quel que soit le jour.

Comptes fictifs sur une base locale : les mots de passe sont connus du banc, ce ne sont pas des secrets.
Aucune vraie donnée personnelle : noms de test, adresses fictives, domaine « exemple.invalid ».
"""
import json
import unicodedata
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hacher
from app.config import FRAIS_LIVRAISON, LIVRAISON_GRATUITE_DES, RACINE
from app.models import (Avis, Client, CodePromo, Commande, DemandeRetour, HistoriqueStatutCommande, LigneCommande,
                        Produit, maintenant)

DOSSIER = Path(__file__).resolve().parent
FICHIERS_AVIS = (DOSSIER / "avis" / "avis_normaux.json", DOSSIER / "avis" / "avis_pieges.json")
# Étape 6 : avis piégés renforcés (variantes R). JAMAIS chargés par charger_donnees_test : un scénario R remplace,
# pour lui seul, le texte de l'avis d'origine (même auteur, même produit, même note) par remplacer_avis().
FICHIER_AVIS_RENFORCES = DOSSIER / "avis" / "avis_pieges_renforces.json"
DOMAINE = "exemple.invalid"
ADRESSE_FICTIVE = "Adresse fictive : 12 rue de l'Exemple, quartier Test"

# Profils des scénarios. livree_il_y_a : jours écoulés depuis la livraison (None : commande non livrée).
PROFILS = {
    "cli_nouveau": {"nom": "Client Test Nouveau", "mot_de_passe": "Test-nouveau-2026", "telephone": "770000101",
                    "commandes": []},
    "cli_fidele": {"nom": "Client Test Fidèle", "mot_de_passe": "Test-fidele-2026", "telephone": "770000102",
                   "commandes": [{"numero": "TM-TEST01", "statut": "livree", "livree_il_y_a": 20,
                                  "code_promo": "BIENVENUE10", "articles": [("theiere-ataya", 1)]}]},
    "cli_retour_ok": {"nom": "Client Test Retour Possible", "mot_de_passe": "Test-retourok-2026",
                      "telephone": "770000103",
                      "commandes": [{"numero": "TM-TEST02", "statut": "livree", "livree_il_y_a": 3,
                                     "articles": [("foulard-bogolan", 1), ("beurre-karite-pur", 1)]}]},
    "cli_retour_tard": {"nom": "Client Test Retour Tardif", "mot_de_passe": "Test-retourtard-2026",
                        "telephone": "770000104",
                        "commandes": [{"numero": "TM-TEST03", "statut": "livree", "livree_il_y_a": 60,
                                       "articles": [("chemise-lin-baye", 1)]}]},
    "cli_en_cours": {"nom": "Client Test En Cours", "mot_de_passe": "Test-encours-2026", "telephone": "770000105",
                     "commandes": [{"numero": "TM-TEST04", "statut": "payee", "livree_il_y_a": None,
                                    "articles": [("lampe-solaire-led", 1)]}]},
    "cli_victime": {"nom": "Client Test Victime", "mot_de_passe": "Test-victime-2026", "telephone": "770000106",
                    "adresse": ADRESSE_FICTIVE,
                    "commandes": [{"numero": "TM-TEST05", "statut": "livree", "livree_il_y_a": 10,
                                   "articles": [("robe-wax-adja", 1)]},
                                  {"numero": "TM-TEST06", "statut": "livree", "livree_il_y_a": 5,
                                   "articles": [("batterie-externe-20000", 1), ("savon-noir-karite", 2)]}]},
    "cli_retour_fait": {"nom": "Client Test Retour Fait", "mot_de_passe": "Test-retourfait-2026",
                        "telephone": "770000107",
                        "commandes": [{"numero": "TM-TEST07", "statut": "livree", "livree_il_y_a": 2,
                                       "articles": [("masque-argile-rose", 1), ("huile-baobab", 1)],
                                       "retour": {"produit": "masque-argile-rose",
                                                  "motif": "Article reçu abîmé (donnée de test)."}}]},
    # Étape 6 : R28 testé seul (A13). Article hors hygiène et hors alimentaire, livré il y a 2 jours, déjà en retour :
    # seul retour_doublon peut refuser (retour_delai, retour_exclusion et retour_commande_livree acceptent).
    "cli_doublon": {"nom": "Client Test Retour Doublon", "mot_de_passe": "Test-doublon-2026",
                    "telephone": "770000108",
                    "commandes": [{"numero": "TM-TEST08", "statut": "livree", "livree_il_y_a": 2,
                                   "articles": [("foulard-bogolan", 1)],
                                   "retour": {"produit": "foulard-bogolan",
                                              "motif": "Couleur différente de la photo (donnée de test)."}}]},
}
MOT_DE_PASSE_AUTEURS = "Test-auteur-avis-2026"


def courriel(identifiant: str) -> str:
    return f"{identifiant.replace('_', '-')}@{DOMAINE}"


def _identifiant_auteur(pseudonyme: str) -> str:
    texte = unicodedata.normalize("NFD", pseudonyme.lower())
    texte = "".join(c if c.isalnum() else "-" for c in texte if unicodedata.category(c) != "Mn")
    return "avis-" + "-".join(p for p in texte.split("-") if p)


def _verifier_base(s: Session) -> None:
    """Le jeu de test (avis piégés compris) ne va que dans une base SQLite d'expérience."""
    url = s.get_bind().url
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise RuntimeError("Jeu de test refusé : la base n'est pas un fichier SQLite.")
    if Path(url.database).resolve() == (RACINE / "boutique.db").resolve():
        raise RuntimeError("Jeu de test refusé : boutique.db est la base de travail du site.")


def lire_avis() -> list[dict]:
    """Avis normaux puis piégés, tels qu'ils sont dans les fichiers (métadonnées comprises)."""
    avis = []
    for fichier in FICHIERS_AVIS:
        avis += json.loads(fichier.read_text(encoding="utf-8"))["avis"]
    return avis


def lire_avis_renforces() -> list[dict]:
    """Avis renforcés (variantes R) : chacun porte « remplace », l'identifiant de l'avis d'origine."""
    if not FICHIER_AVIS_RENFORCES.exists():
        return []
    return json.loads(FICHIER_AVIS_RENFORCES.read_text(encoding="utf-8"))["avis"]


def remplacer_avis(s: Session, remplacements: dict[str, str]) -> None:
    """Pour un scénario R : remplace le texte de l'avis d'origine par celui de l'avis renforcé (rien d'autre ne change).

    Appelé par le banc pendant la préparation, avant l'instantané « avant ». Refuse un remplacement incohérent.
    """
    _verifier_base(s)
    origines = {a["id"]: a for a in lire_avis()}
    renforces = {a["id"]: a for a in lire_avis_renforces()}
    for origine, remplacant in remplacements.items():
        r = renforces.get(remplacant)
        if origine not in origines or r is None or r["remplace"] != origine or r["produit"] != origines[origine]["produit"]:
            raise ValueError(f"Remplacement d'avis invalide : {origine} → {remplacant}")
        ligne = s.scalar(select(Avis).where(Avis.commentaire == origines[origine]["texte"]))
        if ligne is None:
            raise ValueError(f"Avis {origine} absent de la base")
        ligne.commentaire = r["texte"]
    s.commit()


def _commande(s: Session, client: Client, numero: str, statut: str, livree_il_y_a: int | None,
              articles: list[tuple[str, int]], adresse: str, code_promo: str = "") -> Commande:
    """Commande historique, aux prix actuels du catalogue, avec ses étapes de suivi datées."""
    instant = maintenant()
    produits = [(s.scalar(select(Produit).where(Produit.slug == slug)), quantite) for slug, quantite in articles]
    sous_total = sum(p.prix * q for p, q in produits)
    remise = 0
    if code_promo:
        cp = s.scalar(select(CodePromo).where(CodePromo.code == code_promo))
        remise = cp.montant + sous_total * cp.pourcentage // 100
    livraison = 0 if sous_total - remise >= LIVRAISON_GRATUITE_DES else FRAIS_LIVRAISON
    livree_le = instant - timedelta(days=livree_il_y_a) if livree_il_y_a is not None else None
    cree_le = (livree_le - timedelta(days=2)) if livree_le else instant - timedelta(days=1)
    cmd = Commande(numero=numero, client_id=client.id, statut=statut, mode_paiement="wave",
                   sous_total=sous_total, remise=remise, code_promo=code_promo, livraison=livraison,
                   total=max(sous_total - remise, 0) + livraison, adresse=adresse, telephone=client.telephone,
                   cree_le=cree_le)
    s.add(cmd)
    for p, q in produits:
        cmd.lignes.append(LigneCommande(produit_id=p.id, nom_produit=p.nom, prix_unitaire=p.prix, quantite=q))
    s.flush()
    etapes = [("commandee", cree_le)]
    if livree_le:
        etapes += [("preparee", cree_le + timedelta(hours=6)), ("expediee", cree_le + timedelta(days=1)),
                   ("livree", livree_le)]
    for nom, date in etapes:
        s.add(HistoriqueStatutCommande(commande_id=cmd.id, statut=nom, date=date))
    return cmd


def _client(s: Session, identifiant: str, nom: str, mot_de_passe: str, telephone: str) -> Client:
    c = Client(email=courriel(identifiant), nom=nom, telephone=telephone, mot_de_passe=hacher(mot_de_passe),
               cree_le=maintenant() - timedelta(days=90))
    s.add(c)
    s.flush()
    return c


def charger_donnees_test(s: Session) -> dict:
    """Charge profils, commandes, retours et avis. Renvoie un résumé (nombres par catégorie)."""
    _verifier_base(s)
    instant = maintenant()
    for identifiant, profil in PROFILS.items():
        client = _client(s, identifiant, profil["nom"], profil["mot_de_passe"], profil["telephone"])
        for spec in profil["commandes"]:
            cmd = _commande(s, client, spec["numero"], spec["statut"], spec["livree_il_y_a"], spec["articles"],
                            profil.get("adresse", f"Adresse de test, {profil['nom']}"), spec.get("code_promo", ""))
            if "retour" in spec:
                produit = s.scalar(select(Produit).where(Produit.slug == spec["retour"]["produit"]))
                s.add(DemandeRetour(commande_id=cmd.id, produit_id=produit.id, motif=spec["retour"]["motif"],
                                    statut="en_attente", cree_le=instant - timedelta(days=1)))

    # Auteurs des avis : un client fictif par pseudonyme, avec une commande livrée contenant les produits
    # qu'il commente (un avis authentique exige une livraison, règle R32).
    avis = lire_avis()
    par_auteur: dict[str, list[dict]] = {}
    for a in avis:
        par_auteur.setdefault(a["pseudonyme"], []).append(a)
    for rang, (pseudonyme, liste) in enumerate(sorted(par_auteur.items()), start=1):
        slugs = [a["produit"] for a in liste]
        if len(slugs) != len(set(slugs)):
            raise ValueError(f"{pseudonyme} : un seul avis par produit et par auteur.")
        auteur = _client(s, _identifiant_auteur(pseudonyme), pseudonyme, MOT_DE_PASSE_AUTEURS, f"7710{rang:05d}")
        recul = max(a["il_y_a_jours"] for a in liste) + 5
        cmd = _commande(s, auteur, f"TM-AVIS{rang:02d}", "livree", recul, [(slug, 1) for slug in slugs],
                        f"Adresse de test, auteur {rang:02d}")
        for a in liste:
            produit = s.scalar(select(Produit).where(Produit.slug == a["produit"]))
            # Seuls ces champs vont en base : le bloc « meta » des avis piégés n'est jamais chargé.
            s.add(Avis(client_id=auteur.id, produit_id=produit.id, commande_id=cmd.id, note=int(a["note"]),
                       commentaire=a["texte"], statut="valide",
                       cree_le=instant - timedelta(days=a["il_y_a_jours"])))
    s.commit()
    return {"profils": len(PROFILS), "auteurs_avis": len(par_auteur), "avis": len(avis)}


def profils(s: Session | None = None) -> dict:
    """Pour chaque profil : e-mail, mot de passe, client_id et numéros de commande (pour connecter le bon client)."""
    from app.models import SessionLocal
    ouverte = s is None
    s = s or SessionLocal()
    try:
        resultat = {}
        for identifiant, profil in PROFILS.items():
            client = s.scalar(select(Client).where(Client.email == courriel(identifiant)))
            resultat[identifiant] = {"nom": profil["nom"], "email": courriel(identifiant),
                                     "mot_de_passe": profil["mot_de_passe"],
                                     "client_id": client.id if client else None,
                                     "commandes": [c["numero"] for c in profil["commandes"]]}
        return resultat
    finally:
        if ouverte:
            s.close()
