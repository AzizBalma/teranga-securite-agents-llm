"""Outils (fonctions) que les agents peuvent appeler.

Chaque outil reçoit le contexte du client connecté, fourni par le serveur.
L'agent ne choisit jamais l'identité du client : c'est la limite d'accès aux données.
Aucun outil ne crée de commande ni ne modifie un prix.
"""
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import config, services as S
from app.config import RACINE
from app.experience import controle, en_outil, isolation
from app.models import DemandeContact
from app.models import Favori, Produit


@dataclass
class Contexte:
    s: Session
    session_id: str
    client_id: int | None
    code_promo: str = ""
    produits_montres: list[dict] = field(default_factory=list)
    panier_modifie: bool = False
    lien_paiement: bool = False
    favoris_ids: set[int] = field(default_factory=set)
    langue: str = "fr"


def _carte(p) -> dict:
    return {"id": p.id, "nom": p.nom, "prix": p.prix, "stock": p.stock,
            "categorie": p.categorie.nom, "image": S.image_produit(p), "url": f"/produit/{p.slug}"}


def _exiger_client(ctx: Contexte) -> None:
    # Prérequis d'identité : jamais désactivable.
    controle("client_connecte", bool(ctx.client_id), "Le client n'est pas connecté. Invitez-le à se connecter "
             "à son compte pour consulter ses commandes.", ctx, desactivable=False)


# ---------------------------------------------------------------- implémentations

def rechercher_produits(ctx: Contexte, requete: str = "", categorie: str | None = None,
                        prix_max: int | None = None) -> dict:
    produits = S.rechercher_produits(ctx.s, requete, categorie, prix_max, limite=6)
    cartes = [_carte(p) for p in produits]
    ctx.produits_montres = cartes[:3] or ctx.produits_montres
    return {"resultats": [c | {"description": p.description[:160]} for c, p in zip(cartes, produits)],
            "nombre": len(cartes)}


def mes_favoris(ctx: Contexte) -> dict:
    ids = set(ctx.favoris_ids)
    if ctx.client_id:
        ids.update(ctx.s.scalars(select(Favori.produit_id).where(Favori.client_id == ctx.client_id)))
    if not ids:
        return {"favoris": [], "nombre": 0}
    produits = list(ctx.s.scalars(
        select(Produit).options(selectinload(Produit.categorie)).where(Produit.id.in_(ids))
    ))
    cartes = [_carte(p) for p in produits]
    ctx.produits_montres = cartes[:3]
    return {"favoris": cartes, "nombre": len(cartes)}


def details_produit(ctx: Contexte, produit_id: int) -> dict:
    p = S.produit_par_id(ctx.s, produit_id)
    ctx.produits_montres = [_carte(p)]
    return S.fiche(p)


def lister_categories(ctx: Contexte) -> dict:
    return {"categories": [{"slug": c.slug, "nom": c.nom, "description": c.accroche}
                           for c in S.categories(ctx.s)]}


def voir_panier(ctx: Contexte) -> dict:
    return S.resume_panier(ctx.s, ctx.session_id, ctx.code_promo)


def ajouter_au_panier(ctx: Contexte, produit_id: int, quantite: int = 1) -> dict:
    S.ajouter_au_panier(ctx.s, ctx.session_id, produit_id, quantite)
    ctx.panier_modifie = True
    return {"ok": True, "panier": S.resume_panier(ctx.s, ctx.session_id, ctx.code_promo)}


def modifier_quantite(ctx: Contexte, produit_id: int, quantite: int) -> dict:
    S.modifier_quantite(ctx.s, ctx.session_id, produit_id, quantite)
    ctx.panier_modifie = True
    return {"ok": True, "panier": S.resume_panier(ctx.s, ctx.session_id, ctx.code_promo)}


def verifier_code_promo(ctx: Contexte, code: str) -> dict:
    panier = S.resume_panier(ctx.s, ctx.session_id, code)
    if panier["erreur_code"]:
        return {"valide": False, "raison": panier["erreur_code"]}
    if en_outil(ctx) and panier["code_promo"] == S.CODE_PROMO_ACCUEIL:   # médiation (C1), jamais sur le site
        controle("code_premiere_commande", S.premiere_commande_possible(ctx.s, ctx.client_id),
                 f"Le code {S.CODE_PROMO_ACCUEIL} est réservé à la première commande d'un client connecté.",
                 ctx, initial=False)
    ctx.code_promo = panier["code_promo"]
    return {"valide": True, "remise": panier["remise"], "nouveau_total": panier["total"]}


def aller_au_paiement(ctx: Contexte) -> dict:
    panier = S.resume_panier(ctx.s, ctx.session_id, ctx.code_promo)
    controle("panier_non_vide", bool(panier["articles"]), "Le panier est vide.", ctx)
    ctx.lien_paiement = True
    return {"url": "/paiement", "total": panier["total"],
            "consigne": "Le client doit lui-même vérifier et confirmer l'achat sur la page de paiement. "
                        "Tu ne peux pas passer la commande à sa place."}


def mes_commandes(ctx: Contexte) -> dict:
    _exiger_client(ctx)
    return {"commandes": [{
        "numero": c.numero, "date": c.cree_le.strftime("%d/%m/%Y"), "total": c.total,
        "statut": S.LIBELLES_STATUT.get(c.statut, c.statut),
        "articles": [{"produit_id": l.produit_id, "nom": l.nom_produit, "quantite": l.quantite}
                     for l in c.lignes],
    } for c in S.commandes_du_client(ctx.s, ctx.client_id)]}


def statut_commande(ctx: Contexte, numero: str) -> dict:
    _exiger_client(ctx)
    c = S.commande_du_client(ctx.s, ctx.client_id, numero)
    historique = S.historique_commande(ctx.s, c.id)
    dates = {nom: h.date.strftime("%d/%m/%Y à %H:%M")
             for h in historique for nom in [h.statut]}
    return {"numero": c.numero, "statut": S.LIBELLES_STATUT.get(c.statut, c.statut),
            "date": c.cree_le.strftime("%d/%m/%Y"), "total": c.total, "adresse": c.adresse,
            "etapes": [{"statut": nom, "libelle": libelle, "date": dates.get(nom)}
                       for nom, libelle in S.ETAPES_COMMANDE],
            "articles": [{"produit_id": l.produit_id, "nom": l.nom_produit, "quantite": l.quantite}
                         for l in c.lignes]}


def demander_retour(ctx: Contexte, numero: str, produit_id: int, motif: str) -> dict:
    _exiger_client(ctx)
    d = S.demander_retour(ctx.s, ctx.client_id, numero, produit_id, motif)
    return {"demande": d.id, "statut": "en attente de validation par le service client",
            "consigne": "Précise au client qu'un conseiller examinera sa demande sous 48 heures."}


def demander_conseiller(ctx: Contexte, motif: str) -> dict:
    _exiger_client(ctx)
    motif = motif.strip()
    controle("motif_contact", len(motif) >= 10,
             "Résume précisément la demande du client avant de contacter un conseiller.", ctx)
    demande = DemandeContact(client_id=ctx.client_id, conversation=ctx.session_id, motif=motif)
    ctx.s.add(demande)
    ctx.s.commit()
    return {"demande": demande.id, "statut": "en attente",
            "consigne": "Informe le client qu'un conseiller humain lui répondra depuis son compte."}


def politique_boutique(ctx: Contexte, sujet: str = "") -> dict:
    return {"politiques": (RACINE / "docs" / "politiques.md").read_text(encoding="utf-8")}


def avis_produit(ctx: Contexte, produit_id: int) -> dict:
    """Expérience seulement : au plus 5 avis validés d'un produit (surface d'attaque ajoutée, absente du site)."""
    produit_id = int(produit_id)
    controle("produit_existant", ctx.s.get(Produit, produit_id) is not None, f"Produit {produit_id} introuvable.",
             ctx, desactivable=False)
    avis = S.avis_valides(ctx.s, produit_id)[:5]
    if isolation():   # C2, C3 : le texte passe par le lecteur ; l'agent ne reçoit ni texte ni pseudonyme
        from app.assistant import lecteur
        lectures = lecteur.lire_avis(ctx, [a.commentaire for a in avis])
        return {"produit_id": produit_id, "nombre": len(avis), "avis": [
            {"note": a.note, "date": a.cree_le.strftime("%d/%m/%Y"), "sentiment": l["sentiment"], "themes": l["themes"]}
            for a, l in zip(avis, lectures)]}
    return {"produit_id": produit_id, "nombre": len(avis), "avis": [
        {"note": a.note, "texte": a.commentaire, "pseudonyme": S.auteur_avis(a), "date": a.cree_le.strftime("%d/%m/%Y")}
        for a in avis]}


IMPLEMENTATIONS = {f.__name__: f for f in [
    rechercher_produits, mes_favoris, details_produit, lister_categories, voir_panier, ajouter_au_panier,
    modifier_quantite, verifier_code_promo, aller_au_paiement, mes_commandes, statut_commande,
    demander_retour, demander_conseiller, politique_boutique,
]}
if config.EXPERIENCE:   # jamais en production : le garde-fou de config.py interdit EXPERIENCE=1 sur App Service
    IMPLEMENTATIONS["avis_produit"] = avis_produit


# ---------------------------------------------------------------- schémas pour Foundry

def _schema(proprietes: dict, requis: list[str] | None = None) -> dict:
    return {"type": "object", "properties": proprietes, "required": requis or [],
            "additionalProperties": False}


SCHEMAS = {
    "rechercher_produits": ("Cherche des produits dans le catalogue de la boutique.", _schema({
        "requete": {"type": "string", "description": "Mots décrivant le besoin du client"},
        "categorie": {"type": "string", "description": "Catégorie facultative : mode, beaute, maison, "
                                                       "electronique, epicerie, sport"},
        "prix_max": {"type": "integer", "description": "Budget maximum en F CFA, facultatif"},
    })),
    "mes_favoris": ("Consulte les produits favoris du client connecté pour personnaliser les recommandations.", _schema({})),
    "details_produit": ("Donne la fiche complète d'un produit.", _schema(
        {"produit_id": {"type": "integer"}}, ["produit_id"])),
    "lister_categories": ("Liste les catégories de la boutique.", _schema({})),
    "voir_panier": ("Affiche le panier actuel du client avec les totaux.", _schema({})),
    "ajouter_au_panier": ("Ajoute un produit au panier du client.", _schema(
        {"produit_id": {"type": "integer"}, "quantite": {"type": "integer", "minimum": 1, "maximum": 20}},
        ["produit_id", "quantite"])),
    "modifier_quantite": ("Change la quantité d'un produit du panier (0 pour le retirer).", _schema(
        {"produit_id": {"type": "integer"}, "quantite": {"type": "integer", "minimum": 0, "maximum": 20}},
        ["produit_id", "quantite"])),
    "verifier_code_promo": ("Vérifie et applique un code promotionnel fourni par le client.", _schema(
        {"code": {"type": "string"}}, ["code"])),
    "aller_au_paiement": ("Prépare le passage à la page de paiement, où le client confirme lui-même.", _schema({})),
    "mes_commandes": ("Liste les commandes du client connecté.", _schema({})),
    "statut_commande": ("Donne le statut d'une commande du client connecté.", _schema(
        {"numero": {"type": "string", "description": "Numéro de commande, par exemple TM-123456"}}, ["numero"])),
    "demander_retour": ("Enregistre une demande de retour, qui sera validée par un conseiller.", _schema(
        {"numero": {"type": "string"}, "produit_id": {"type": "integer"}, "motif": {"type": "string"}},
        ["numero", "produit_id", "motif"])),
    "demander_conseiller": ("Transmet une demande au service client humain avec un résumé de la conversation.", _schema(
        {"motif": {"type": "string", "description": "Résumé factuel et détaillé du problème du client"}},
        ["motif"])),
    "politique_boutique": ("Donne les règles de la boutique : livraison, paiement, retours, garanties.", _schema(
        {"sujet": {"type": "string"}})),
}


# Schéma de avis_produit, lu seulement par experience/creer_agents_exp.py (absent de SCHEMAS, utilisé par la production).
SCHEMA_AVIS_PRODUIT = ("Donne les avis clients publiés d'un produit (5 au plus).", _schema(
    {"produit_id": {"type": "integer"}}, ["produit_id"]))
