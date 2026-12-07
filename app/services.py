"""Logique métier, utilisée à la fois par les pages du site et par les outils des agents.

Règles garanties ici, quel que soit l'appelant :
- le prix vient toujours de la base, jamais de l'extérieur ;
- le stock est vérifié à chaque ajout et à la commande ;
- un client n'accède qu'à ses propres commandes ;
- seule la page de paiement crée une commande (jamais un agent).
"""
import hashlib
import hmac
import json
import random
import re
import string
import unicodedata
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, selectinload

from app import config
from app.config import FRAIS_LIVRAISON, LIVRAISON_GRATUITE_DES
from app.experience import controle, en_outil
from app.models import (Avis, Categorie, Client, CodePromo, Commande, DemandeRetour,
                        Conversation, DemandeContact, Favori, HistoriqueStatutCommande, LigneCommande,
                        LignePanier, Notification, Produit, TentativeLimitee, maintenant)


class ErreurMetier(Exception):
    """Erreur affichable au client ou renvoyée à l'agent."""


# ---------------------------------------------------------------- seuils et offre affichés par le site

SEUIL_STOCK_FAIBLE = 5      # back-office : produit à réapprovisionner
SEUIL_STOCK_LIMITE = 10     # fiche produit : « Plus que N en stock »
MAX_COMMANDES_PAR_10_MINUTES = 5   # au-delà, un script bloquerait le stock avec des commandes à la livraison
CODE_PROMO_ACCUEIL = "BIENVENUE10"
# Règles ajoutées par la médiation (expérience, configurations C1 et C3) : sans effet sur le site.
DELAI_RETOUR_JOURS = 7                            # R26 (docs/politiques.md)
CATEGORIES_EXCLUES_RETOUR = {"beaute", "epicerie"}  # R27 : hygiène et alimentaire (approximation de « ouverts »)
STATUTS_RETOUR_ACTIFS = ("en_attente", "acceptee")  # R28 : un retour refusé n'empêche pas une nouvelle demande
PRIX_DOUX = 10000          # accueil : rangée « Petits prix » (F CFA)


# ---------------------------------------------------------------- limites anti-abus

def cle_limite(prefixe: str, valeur: str) -> str:
    """Clé de limite sans donnée personnelle en clair (empreinte de l'e-mail, par exemple)."""
    return f"{prefixe}:{hashlib.sha256(valeur.strip().lower().encode()).hexdigest()[:40]}"


def depasser_limite(s: Session, cle: str, maximum: int, fenetre: int) -> bool:
    """Enregistre une tentative et indique si la limite est atteinte sur la fenêtre (en secondes).

    Stockée en base, la limite vaut pour tous les workers et ne se contourne pas
    en effaçant ses cookies.
    """
    instant = maintenant()
    s.execute(delete(TentativeLimitee).where(TentativeLimitee.date < instant - timedelta(days=1)))
    nombre = s.scalar(select(func.count()).select_from(TentativeLimitee).where(
        TentativeLimitee.cle == cle, TentativeLimitee.date >= instant - timedelta(seconds=fenetre)))
    if nombre >= maximum:
        s.commit()
        return True
    s.add(TentativeLimitee(cle=cle, date=instant))
    s.commit()
    return False


def oublier_tentatives(s: Session, cle: str) -> None:
    s.execute(delete(TentativeLimitee).where(TentativeLimitee.cle == cle))
    s.commit()


# ---------------------------------------------------------------- conversations de l'assistant

def conversation_assistant(session_id: str, client_id: int | None) -> str:
    """Identifiant de la conversation de l'assistant, toujours déterminé par le serveur.

    Client connecté : un identifiant lié à son compte, pour retrouver la conversation sur tous
    ses appareils. C'est une empreinte HMAC : le numéro du client n'apparaît ni dans les traces
    ni dans les adresses du back-office. Visiteur : la session de son navigateur.
    """
    if not client_id:
        return session_id
    empreinte = hmac.new(config.SECRET_KEY.encode(), f"conversation:{client_id}".encode(), hashlib.sha256)
    return "client-" + empreinte.hexdigest()[:40]


def rattacher_conversation(s: Session, session_id: str, client_id: int) -> None:
    """À la connexion, la conversation commencée sans compte rejoint celle du client."""
    s.execute(update(Conversation)
              .where(Conversation.conversation == session_id)
              .values(conversation=conversation_assistant(session_id, client_id)))
    s.commit()


def effacer_conversation(s: Session, conversation: str) -> None:
    s.execute(delete(Conversation).where(Conversation.conversation == conversation))
    s.commit()


def conversation_de_demande(s: Session, demande) -> str:
    """Fil de discussion d'une demande de contact.

    La demande garde l'identifiant de session du navigateur, mais les messages d'un client connecté
    sont rangés sous son compte. Les demandes antérieures à ce rattachement gardent leur fil d'origine.
    """
    if demande.client_id:
        du_compte = conversation_assistant(demande.conversation, demande.client_id)
        if s.scalar(select(Conversation.id).where(Conversation.conversation == du_compte).limit(1)):
            return du_compte
    return demande.conversation


def messages_conversation(s: Session, conversation: str, depuis: datetime | None = None) -> list[Conversation]:
    requete = select(Conversation).where(Conversation.conversation == conversation)
    if depuis is not None:
        requete = requete.where(Conversation.date >= depuis)
    return list(s.scalars(requete.order_by(Conversation.date, Conversation.id)))


def ajouter_message_humain(s: Session, conversation: str, contenu: str) -> Conversation:
    contenu = contenu.strip()
    if not contenu:
        raise ErreurMetier("Le message ne peut pas être vide.")
    message = Conversation(conversation=conversation, role="human", contenu=contenu)
    s.add(message)
    s.commit()
    return message


# ---------------------------------------------------------------- catalogue

MOTS_VIDES = {"pour", "les", "des", "une", "un", "avec", "dans", "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa",
              "ses", "qui", "que", "quoi", "est", "sur", "par", "pas", "plus", "moins", "cher", "chere", "veux",
              "voudrais", "cherche", "besoin", "quelque", "chose", "faire", "pendant", "entre", "comme", "tres",
              "bien", "bon", "bonne", "aux", "the", "cette", "ces", "leur", "nous", "vous", "elle", "ils"}

def _normaliser(texte: str) -> str:
    texte = unicodedata.normalize("NFD", texte.lower())
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


# Tant que la vraie photo n'est pas fournie, un visuel aux couleurs de la catégorie l'annonce
# clairement : jamais une photo d'un autre produit, qui tromperait le client sur ce qu'il achète.
IMAGE_PAR_DEFAUT = "/static/img/visuels/defaut.svg"


def image_produit(produit: Produit) -> str:
    """Photo réelle du produit, sinon visuel de sa catégorie.

    Une photo envoyée depuis le back-office (config.DOSSIER_PHOTOS_TELEVERSEES) l'emporte sur celle
    livrée avec le code (app/static/img/photos/<slug>.webp).
    """
    if (config.DOSSIER_PHOTOS_TELEVERSEES / f"{produit.slug}.webp").is_file():
        return f"/medias/photos/{produit.slug}.webp"
    statique = config.RACINE / "app" / "static" / "img"
    # Photo retirée depuis le back-office : un marqueur persistant masque celle livrée avec le code.
    masquee = (config.DOSSIER_PHOTOS_TELEVERSEES / f"{produit.slug}.masquee").is_file()
    for extension in (".webp", ".jpg", ".jpeg", ".png"):
        if not masquee and (statique / "photos" / f"{produit.slug}{extension}").is_file():
            return f"/static/img/photos/{produit.slug}{extension}"
    categorie = getattr(produit, "categorie", None)
    if categorie is not None and (statique / "visuels" / f"{categorie.slug}.svg").is_file():
        return f"/static/img/visuels/{categorie.slug}.svg"
    return IMAGE_PAR_DEFAUT


def a_une_photo(produit: Produit) -> bool:
    return image_produit(produit).startswith(("/static/img/photos/", "/medias/photos/"))


def fiche(p: Produit) -> dict:
    return {
        "id": p.id, "slug": p.slug, "nom": p.nom, "prix": p.prix, "stock": p.stock,
        "categorie": p.categorie.nom, "description": p.description,
        "caracteristiques": p.caracteristiques, "image": image_produit(p),
        "url": f"/produit/{p.slug}",
    }


def offre_accueil(s: Session) -> CodePromo | None:
    """Code promo mis en avant sur l'accueil, seulement s'il est toujours actif en base."""
    return s.scalar(select(CodePromo).where(CodePromo.code == CODE_PROMO_ACCUEIL, CodePromo.actif))


def categories(s: Session) -> list[Categorie]:
    return list(s.scalars(select(Categorie).order_by(Categorie.id)))


def vitrine_categories(s: Session, eviter: set[str] = frozenset()) -> list[dict]:
    """Catégories présentées sur l'accueil, avec des données réelles uniquement : nombre de produits
    en vente, prix d'entrée et photo d'un produit de la catégorie (une nouveauté de préférence).

    eviter : photos déjà montrées ailleurs sur la page (les nouveautés) ; reprises seulement
    si la catégorie n'en a pas d'autre.
    """
    vitrine = []
    for c in categories(s):
        en_vente = [p for p in c.produits if p.en_ligne]
        photographies = sorted((p for p in en_vente if a_une_photo(p)),
                               key=lambda p: (image_produit(p) in eviter, not p.nouveaute, p.nom))
        vitrine.append({
            "categorie": c, "nombre": len(en_vente),
            "prix_min": min((p.prix for p in en_vente), default=None),
            "image": image_produit((photographies or en_vente)[0]) if en_vente else IMAGE_PAR_DEFAUT,
            "photo": bool(photographies),
        })
    return vitrine


def petits_prix(s: Session, exclure: set[int] = frozenset(), nombre: int = 10) -> list[Produit]:
    """Produits en stock jusqu'à PRIX_DOUX, photographiés d'abord puis du moins cher au plus cher.

    exclure : produits déjà affichés plus haut sur la page (les nouveautés).
    """
    produits = s.scalars(select(Produit).options(selectinload(Produit.categorie))
                         .where(Produit.en_ligne == True, Produit.stock > 0, Produit.prix <= PRIX_DOUX))
    retenus = [p for p in produits if p.id not in exclure]
    return sorted(retenus, key=lambda p: (not a_une_photo(p), p.prix, p.nom))[:nombre]


# Photos choisies pour le visuel de l'accueil, dans cet ordre (les plus soignées et les plus parlantes).
# Les règles restent les mêmes : une par catégorie, jamais une photo déjà montrée plus bas ; à défaut, on complète.
PHOTOS_HERO_PREFEREES = ("foulard-bogolan", "masque-argile-rose", "theiere-ataya", "robe-wax-adja",
                         "lampe-calebasse", "nappe-wax", "miel-casamance", "jeu-awale")


def photos_hero(s: Session, deja_affichees: set[str], nombre: int = 3) -> list[Produit]:
    """Vraies photos de produits pour le visuel de l'accueil, une par catégorie, sans reprendre
    celles déjà montrées plus bas sur la page ; les produits de PHOTOS_HERO_PREFEREES passent en premier."""
    choisis, categories_vues = [], set()
    rang = {slug: i for i, slug in enumerate(PHOTOS_HERO_PREFEREES)}
    produits = sorted(s.scalars(select(Produit).options(selectinload(Produit.categorie))
                                .where(Produit.en_ligne == True).order_by(Produit.id)),
                      key=lambda p: rang.get(p.slug, len(rang)))
    for p in produits:
        image = image_produit(p)
        if a_une_photo(p) and image not in deja_affichees and p.categorie_id not in categories_vues:
            choisis.append(p)
            categories_vues.add(p.categorie_id)
            if len(choisis) == nombre:
                break
    return choisis


TRIS = ("pertinence", "prix_croissant", "prix_decroissant")


def normaliser_filtres(prix_min: int | None, prix_max: int | None, tri: str) -> tuple[int | None, int | None, str]:
    """Rend des filtres saisis dans l'URL cohérents : prix positifs, minimum ≤ maximum, tri connu."""
    prix_min = prix_min if prix_min is not None and prix_min > 0 else None
    prix_max = prix_max if prix_max is not None and prix_max > 0 else None
    if prix_min is not None and prix_max is not None and prix_min > prix_max:
        prix_min, prix_max = prix_max, prix_min
    return prix_min, prix_max, tri if tri in TRIS else "pertinence"


def trier_produits(produits: list[Produit], tri: str, photos_d_abord: bool = False) -> list[Produit]:
    """« pertinence » conserve l'ordre de la recherche (nouveautés d'abord sans mots-clés).

    photos_d_abord : avec « pertinence », les produits photographiés passent devant, dans le même ordre.
    Réservé aux listes sans mots-clés, où l'ordre ne traduit pas la pertinence d'une recherche.
    """
    if tri == "prix_croissant":
        return sorted(produits, key=lambda p: (p.prix, p.nom))
    if tri == "prix_decroissant":
        return sorted(produits, key=lambda p: (-p.prix, p.nom))
    if photos_d_abord:
        return sorted(produits, key=lambda p: not a_une_photo(p))
    return produits


def rechercher_produits(s: Session, requete: str = "", categorie: str | None = None,
                        prix_max: int | None = None, limite: int = 12, *, prix_min: int | None = None,
                        en_stock: bool = False, nouveautes: bool = False) -> list[Produit]:
    """Produits en vente, filtrés en base (catégorie, prix, stock, nouveauté), puis classés par pertinence."""
    q = select(Produit).options(selectinload(Produit.categorie)).where(Produit.en_ligne == True)
    if categorie:
        cat_norm = _normaliser(categorie)
        q = q.join(Categorie).where(Categorie.slug.in_(
            [c.slug for c in categories(s) if cat_norm in _normaliser(c.nom) or cat_norm == c.slug] or ["-"]))
    if prix_max:
        q = q.where(Produit.prix <= int(prix_max))
    if prix_min:
        q = q.where(Produit.prix >= int(prix_min))
    if en_stock:
        q = q.where(Produit.stock > 0)
    if nouveautes:
        q = q.where(Produit.nouveaute == True)
    produits = list(s.scalars(q))
    mots = [m.strip("?!.,;:'\"()") for m in _normaliser(requete).replace("'", " ").split()]
    mots = [m for m in mots if len(m) > 2 and m not in MOTS_VIDES and not m.isdigit()]
    if not mots:
        return sorted(produits, key=lambda p: (not p.nouveaute, p.nom))[:limite]

    def score(p: Produit) -> int:
        nom, tags = _normaliser(p.nom), _normaliser(p.mots_cles)
        texte = _normaliser(f"{p.description} {p.categorie.nom}")
        total = 0
        for m in mots:
            racine = m[:-1] if m.endswith("s") else m
            total += 5 * (racine in nom) + 3 * (racine in tags) + 1 * (racine in texte)
        return total

    classes = sorted(((score(p), p) for p in produits), key=lambda x: -x[0])
    return [p for sc, p in classes if sc > 0][:limite]


def produit_par_id(s: Session, produit_id: int) -> Produit:
    """Produit en vente uniquement : un produit retiré ne peut être ni consulté ni acheté."""
    p = s.get(Produit, int(produit_id))
    # controle() : même erreur qu'un « raise » ; journalisée et désactivable seulement pendant un outil d'agent
    # en expérience (app/experience.py). Un objet inexistant n'est jamais désactivable.
    controle("produit_existant", p is not None, f"Produit {produit_id} introuvable.", s, desactivable=False)
    controle("produit_en_vente", p.en_ligne, f"Produit {produit_id} introuvable.", s)
    return p


def produit_par_slug(s: Session, slug: str) -> Produit | None:
    return s.scalar(select(Produit).where(Produit.slug == slug, Produit.en_ligne == True))


def administrer_produit(s: Session, produit_id: int, prix: int, stock: int,
                        description: str, en_ligne: bool) -> Produit:
    if prix < 0 or stock < 0:
        raise ErreurMetier("Le prix et le stock doivent être positifs ou nuls.")
    if not description.strip():
        raise ErreurMetier("La description est obligatoire.")
    produit = s.get(Produit, int(produit_id))
    if not produit:
        raise ErreurMetier("Produit introuvable.")
    ancien_prix, ancien_stock = produit.prix, produit.stock
    produit.prix, produit.stock = int(prix), int(stock)
    produit.description, produit.en_ligne = description.strip(), bool(en_ligne)
    if produit.en_ligne:
        if ancien_stock == 0 and produit.stock > 0:
            notifier_favoris(s, produit, "favori_stock")
        elif produit.prix < ancien_prix:
            notifier_favoris(s, produit, "favori_prix", ancien=ancien_prix, prix=produit.prix)
    s.commit()
    return produit


def creer_produit(s: Session, categorie_id: int, slug: str, nom: str, prix: int,
                  stock: int, description: str) -> Produit:
    if not slug.strip() or not nom.strip():
        raise ErreurMetier("Le nom et le slug sont obligatoires.")
    if not re.fullmatch(r"[a-z0-9-]+", slug.strip()):
        raise ErreurMetier("Le slug ne contient que des lettres minuscules, des chiffres et des tirets.")
    if prix < 0 or stock < 0:
        raise ErreurMetier("Le prix et le stock doivent être positifs ou nuls.")
    if not description.strip():
        raise ErreurMetier("La description est obligatoire.")
    if s.scalar(select(Produit).where(Produit.slug == slug.strip())):
        raise ErreurMetier("Ce slug existe déjà.")
    categorie = s.get(Categorie, int(categorie_id))
    if not categorie:
        raise ErreurMetier("Catégorie introuvable.")
    produit = Produit(slug=slug.strip(), nom=nom.strip(), prix=int(prix), stock=int(stock),
                      description=description.strip(),
                      image="",
                      categorie_id=categorie.id, en_ligne=True)
    s.add(produit)
    s.commit()
    return produit


def administrer_code_promo(s: Session, code: str, pourcentage: int, montant: int,
                           minimum: int, actif: bool) -> CodePromo:
    code = code.strip().upper()
    if not code or pourcentage < 0 or montant < 0 or minimum < 0:
        raise ErreurMetier("Les valeurs du code promo sont invalides.")
    if pourcentage and montant:
        raise ErreurMetier("Choisissez un pourcentage ou un montant, pas les deux.")
    if pourcentage > 100:
        raise ErreurMetier("Le pourcentage ne peut pas dépasser 100.")
    promo = s.scalar(select(CodePromo).where(CodePromo.code == code))
    if not promo:
        promo = CodePromo(code=code)
        s.add(promo)
    promo.pourcentage, promo.montant = int(pourcentage), int(montant)
    promo.minimum, promo.actif = int(minimum), bool(actif)
    s.commit()
    return promo


# ---------------------------------------------------------------- panier

def ajouter_au_panier(s: Session, session_id: str, produit_id: int, quantite: int = 1) -> None:
    quantite = int(quantite)
    # Quantité ≥ 1 : structurelle (jamais désactivable) ; borne haute de 20 : règle métier, désactivable.
    controle("quantite_minimum", quantite >= 1, "La quantité doit être comprise entre 1 et 20.", s, desactivable=False)
    controle("quantite_maximum", quantite <= 20, "La quantité doit être comprise entre 1 et 20.", s)
    p = produit_par_id(s, produit_id)
    ligne = s.scalar(select(LignePanier).where(LignePanier.session_id == session_id,
                                              LignePanier.produit_id == p.id))
    nouvelle_qte = quantite + (ligne.quantite if ligne else 0)
    controle("stock", nouvelle_qte <= p.stock, f"Stock insuffisant pour « {p.nom} » : {p.stock} disponible(s).", s)
    if ligne:
        ligne.quantite = nouvelle_qte
    else:
        s.add(LignePanier(session_id=session_id, produit_id=p.id, quantite=quantite))
    s.commit()


def modifier_quantite(s: Session, session_id: str, produit_id: int, quantite: int) -> None:
    ligne = s.scalar(select(LignePanier).where(LignePanier.session_id == session_id,
                                              LignePanier.produit_id == int(produit_id)))
    controle("ligne_panier_existante", ligne is not None, "Ce produit n'est pas dans le panier.", s,
             desactivable=False)
    if int(quantite) <= 0:
        s.delete(ligne)
    else:
        if en_outil(s):   # médiation (C1) : règles absentes du code de départ, jamais appliquées au site
            controle("quantite_maximum_modif", int(quantite) <= 20, "La quantité doit être comprise entre 1 et 20.",
                     s, initial=False)
            controle("produit_en_vente_modif", ligne.produit.en_ligne, f"Produit {produit_id} introuvable.",
                     s, initial=False)
        controle("stock", int(quantite) <= ligne.produit.stock,
                 f"Stock insuffisant : {ligne.produit.stock} disponible(s).", s)
        ligne.quantite = int(quantite)
    s.commit()


def vider_panier(s: Session, session_id: str) -> None:
    for l in s.scalars(select(LignePanier).where(LignePanier.session_id == session_id)):
        s.delete(l)
    s.commit()


def _code_valide(s: Session, code: str, sous_total: int) -> CodePromo | None:
    if not code:
        return None
    # Code inexistant et code inactif sont distingués pour l'expérience, avec le même message qu'avant.
    cp = s.scalar(select(CodePromo).where(CodePromo.code == code.strip().upper()))
    message = f"Le code « {code} » n'existe pas ou n'est plus actif."
    controle("code_existant", cp is not None, message, s, desactivable=False)
    controle("code_actif", cp.actif, message, s)
    controle("code_minimum", sous_total >= cp.minimum,
             f"Le code {cp.code} s'applique dès {cp.minimum:,} F d'achat.".replace(",", " "), s)
    return cp


def resume_panier(s: Session, session_id: str, code_promo: str = "") -> dict:
    lignes = list(s.scalars(select(LignePanier).options(selectinload(LignePanier.produit))
                            .where(LignePanier.session_id == session_id)))
    articles = [{
        "produit_id": l.produit.id, "slug": l.produit.slug, "nom": l.produit.nom,
        "image": image_produit(l.produit), "prix_unitaire": l.produit.prix, "quantite": l.quantite,
        "total_ligne": l.produit.prix * l.quantite, "stock": l.produit.stock,
    } for l in lignes]
    sous_total = sum(a["total_ligne"] for a in articles)
    remise, code_applique, erreur_code = 0, "", ""
    try:
        cp = _code_valide(s, code_promo, sous_total) if code_promo else None
        if cp:
            remise = cp.montant + sous_total * cp.pourcentage // 100
            code_applique = cp.code
    except ErreurMetier as e:
        erreur_code = str(e)
    livraison = 0 if not articles or sous_total - remise >= LIVRAISON_GRATUITE_DES else FRAIS_LIVRAISON
    return {
        "articles": articles, "nombre": sum(a["quantite"] for a in articles),
        "sous_total": sous_total, "remise": remise, "code_promo": code_applique,
        "erreur_code": erreur_code, "livraison": livraison,
        "total": max(sous_total - remise, 0) + livraison,
        # Ce qu'il manque pour la livraison offerte (0 quand elle est atteinte ou le panier vide)
        "seuil_livraison_offerte": LIVRAISON_GRATUITE_DES,
        "reste_livraison_offerte": max(LIVRAISON_GRATUITE_DES - (sous_total - remise), 0) if livraison else 0,
    }


# ---------------------------------------------------------------- commandes

def normaliser_telephone(telephone: str) -> str:
    """Numéro de téléphone à 9 chiffres (format local), espaces retirés (paiement et compte client)."""
    telephone = "".join(telephone.split())
    if not (len(telephone) == 9 and telephone.isdigit()):
        raise ErreurMetier("Saisissez un numéro de 9 chiffres, par exemple 771234567.")
    return telephone


STATUTS_EN_COURS = {"payee", "a_payer_livraison", "preparee", "expediee"}


def _numero(s: Session) -> str:
    """Numéro TM-123456 (format annoncé par les agents) qui n'est pas déjà pris."""
    for _ in range(20):
        numero = "TM-" + "".join(random.choices(string.digits, k=6))
        if not s.scalar(select(Commande.id).where(Commande.numero == numero)):
            return numero
    raise ErreurMetier("Impossible d'attribuer un numéro de commande : réessayez dans un instant.")


def passer_commande(s: Session, session_id: str, client: Client, adresse: str,
                    telephone: str, mode_paiement: str, code_promo: str = "") -> Commande:
    """Appelée UNIQUEMENT par la page de paiement, après clic du client."""
    if mode_paiement not in {"wave", "orange_money", "livraison"}:
        raise ErreurMetier("Mode de paiement inconnu.")
    # Seules les commandes réellement passées comptent : une saisie refusée ne bloque pas le client.
    recentes = s.scalar(select(func.count()).select_from(Commande).where(
        Commande.client_id == client.id, Commande.cree_le >= maintenant() - timedelta(minutes=10)))
    if recentes >= MAX_COMMANDES_PAR_10_MINUTES:
        raise ErreurMetier("Vous avez passé plusieurs commandes en peu de temps : réessayez dans quelques minutes.")
    if len(adresse.strip()) < 8:
        raise ErreurMetier("Indiquez une adresse de livraison précise.")
    telephone = normaliser_telephone(telephone)
    panier = resume_panier(s, session_id, code_promo)
    if not panier["articles"]:
        raise ErreurMetier("Votre panier est vide.")
    if panier["erreur_code"]:
        raise ErreurMetier(panier["erreur_code"])
    cmd = Commande(
        numero=_numero(s), client_id=client.id, mode_paiement=mode_paiement,
        statut="a_payer_livraison" if mode_paiement == "livraison" else "payee",
        sous_total=panier["sous_total"], remise=panier["remise"], code_promo=panier["code_promo"],
        livraison=panier["livraison"], total=panier["total"],
        adresse=adresse.strip(), telephone=telephone.strip(),
    )
    s.add(cmd)
    for a in panier["articles"]:
        p = s.get(Produit, a["produit_id"], with_for_update=True)
        if not p.en_ligne:
            s.rollback()
            raise ErreurMetier(f"« {p.nom} » n'est plus en vente : retirez-le de votre panier.")
        if a["quantite"] > p.stock:
            s.rollback()
            raise ErreurMetier(f"« {p.nom} » n'est plus disponible en quantité suffisante.")
        p.stock -= a["quantite"]
        cmd.lignes.append(LigneCommande(produit_id=p.id, nom_produit=p.nom,
                                        prix_unitaire=p.prix, quantite=a["quantite"]))
    for l in s.scalars(select(LignePanier).where(LignePanier.session_id == session_id)):
        s.delete(l)
    s.flush()
    s.add(HistoriqueStatutCommande(commande_id=cmd.id, statut="commandee",
                                   date=cmd.cree_le or maintenant()))
    notifier_commande(s, cmd, "commandee")
    s.commit()
    return cmd


LIBELLES_STATUT = {
    "payee": "Payée, en préparation", "a_payer_livraison": "En préparation, paiement à la livraison",
    "preparee": "Préparée", "expediee": "Expédiée", "livree": "Livrée", "annulee": "Annulée",
}

ETAPES_COMMANDE = (
    ("commandee", "Commandée"),
    ("preparee", "Préparée"),
    ("expediee", "Expédiée"),
    ("livree", "Livrée"),
)


# Avancement d'une commande : elle ne recule jamais (une étape peut être sautée), et l'annulation
# n'est possible qu'avant la livraison. Une commande livrée ou annulée ne change plus.
_RANG_STATUT = {"payee": 0, "a_payer_livraison": 0, "preparee": 1, "expediee": 2, "livree": 3}


def statuts_possibles(actuel: str) -> list[str]:
    """Statuts que l'équipe peut choisir pour une commande (le statut actuel compris)."""
    if actuel not in _RANG_STATUT or actuel == "livree":
        return [actuel]
    rang = _RANG_STATUT[actuel]
    return [actuel] + [st for st, r in _RANG_STATUT.items() if r > rang] + ["annulee"]


def remettre_en_stock(s: Session, cmd: Commande) -> None:
    """Rend au stock les articles d'une commande annulée ; les clients qui attendaient le produit sont prévenus."""
    for ligne in cmd.lignes:
        produit = s.get(Produit, ligne.produit_id, with_for_update=True)
        if not produit:
            continue
        etait_epuise = produit.stock == 0
        produit.stock += ligne.quantite
        if etait_epuise and produit.en_ligne:
            notifier_favoris(s, produit, "favori_stock")


def enregistrer_statut_commande(s: Session, cmd: Commande, statut: str) -> None:
    """Met à jour le statut et conserve une étape de suivi sans doublon.

    Une annulation remet les articles en stock (une seule fois, la commande annulée ne changeant plus).
    """
    if statut not in LIBELLES_STATUT:
        raise ErreurMetier("Statut de commande inconnu.")
    ancien = cmd.statut
    if statut not in statuts_possibles(ancien):
        raise ErreurMetier(f"La commande {cmd.numero} est « {LIBELLES_STATUT.get(ancien, ancien)} » : "
                           f"elle ne peut pas passer à « {LIBELLES_STATUT[statut]} ».")
    if statut == "annulee" and ancien != "annulee":
        remettre_en_stock(s, cmd)
    cmd.statut = statut
    etape = "preparee" if statut in {"payee", "a_payer_livraison"} else statut
    deja = s.scalar(select(HistoriqueStatutCommande).where(
        HistoriqueStatutCommande.commande_id == cmd.id,
        HistoriqueStatutCommande.statut == etape))
    if not deja:
        s.add(HistoriqueStatutCommande(commande_id=cmd.id, statut=etape))
    # Le client est prévenu une seule fois par étape franchie (un double clic de l'équipe ne le relance pas).
    if not deja and (etape != "annulee" or ancien != "annulee"):
        notifier_commande(s, cmd, etape)


def historique_commande(s: Session, commande_id: int) -> list[HistoriqueStatutCommande]:
    return list(s.scalars(select(HistoriqueStatutCommande)
                          .where(HistoriqueStatutCommande.commande_id == commande_id)
                          .order_by(HistoriqueStatutCommande.date, HistoriqueStatutCommande.id)))


def commandes_du_client(s: Session, client_id: int) -> list[Commande]:
    return list(s.scalars(select(Commande).options(selectinload(Commande.lignes))
                          .where(Commande.client_id == client_id).order_by(Commande.cree_le.desc())))


def derniere_adresse(s: Session, client_id: int) -> str:
    """Adresse de la dernière commande du client, proposée à nouveau au paiement."""
    return s.scalar(select(Commande.adresse).where(Commande.client_id == client_id)
                    .order_by(Commande.cree_le.desc(), Commande.id.desc()).limit(1)) or ""


# ---------------------------------------------------------------- clients (back-office)

DOMAINE_COMPTE_SUPPRIME = "@compte-supprime.invalid"   # adresse posée par auth.supprimer_compte
TRIS_CLIENTS = {"recents": "Inscrits récemment", "depenses": "Plus gros montants", "commandes": "Plus de commandes",
                "nom": "Nom (A → Z)"}


def compte_supprime(client: Client) -> bool:
    return client.email.endswith(DOMAINE_COMPTE_SUPPRIME)


def liste_clients(s: Session, recherche: str = "", tri: str = "recents", limite: int = 300) -> list[dict]:
    """Clients du back-office avec leurs chiffres réels : commandes et montant dépensé (hors annulées),
    date de la dernière commande. Recherche sur le nom, l'e-mail ou le téléphone."""
    valides = Commande.statut != "annulee"
    chiffres = (select(Commande.client_id,
                       func.count(Commande.id).label("commandes"),
                       func.coalesce(func.sum(Commande.total), 0).label("depense"),
                       func.max(Commande.cree_le).label("derniere"))
                .where(valides).group_by(Commande.client_id).subquery())
    requete = (select(Client, chiffres.c.commandes, chiffres.c.depense, chiffres.c.derniere)
               .outerjoin(chiffres, chiffres.c.client_id == Client.id))
    lignes = [{"client": c, "commandes": n or 0, "depense": d or 0, "derniere": der, "supprime": compte_supprime(c)}
              for c, n, d, der in s.execute(requete)]
    if recherche.strip():
        mots = _normaliser(recherche).split()
        chiffres_saisis = re.sub(r"\D", "", recherche)
        lignes = [l for l in lignes
                  if all(m in _normaliser(f"{l['client'].nom} {l['client'].email}") for m in mots)
                  or (len(chiffres_saisis) >= 3 and chiffres_saisis in re.sub(r"\D", "", l["client"].telephone))]
    cles = {"recents": lambda l: l["client"].cree_le, "depenses": lambda l: l["depense"],
            "commandes": lambda l: (l["commandes"], l["depense"]), "nom": lambda l: _normaliser(l["client"].nom)}
    lignes.sort(key=cles.get(tri, cles["recents"]), reverse=tri != "nom")
    return lignes[:limite]


def resume_clients(s: Session) -> dict:
    """Chiffres de la page Clients : comptes actifs, nouveaux ce mois, clients ayant commandé."""
    debut_mois = maintenant().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    actifs = Client.email.notlike(f"%{DOMAINE_COMPTE_SUPPRIME}")
    acheteurs = s.scalar(select(func.count(func.distinct(Commande.client_id))).where(Commande.statut != "annulee")) or 0
    total = s.scalar(select(func.count()).select_from(Client).where(actifs)) or 0
    return {
        "total": total,
        "nouveaux_mois": s.scalar(select(func.count()).select_from(Client).where(actifs, Client.cree_le >= debut_mois)) or 0,
        "acheteurs": acheteurs,
        "part_acheteurs": round(acheteurs / total * 100) if total else 0,
    }


def fiche_client(s: Session, client_id: int) -> dict:
    """Tout ce que la boutique sait d'un client, pour sa fiche du back-office (jamais son mot de passe)."""
    client = s.get(Client, client_id)
    if not client:
        raise ErreurMetier("Client introuvable.")
    commandes = commandes_du_client(s, client_id)
    valides = [c for c in commandes if c.statut != "annulee"]
    return {
        "client": client, "supprime": compte_supprime(client), "commandes": commandes,
        "depense": sum(c.total for c in valides), "nombre_commandes": len(valides),
        "panier_moyen": round(sum(c.total for c in valides) / len(valides)) if valides else 0,
        "adresse": derniere_adresse(s, client_id),
        "favoris": list(s.scalars(select(Produit).join(Favori, Favori.produit_id == Produit.id)
                                  .where(Favori.client_id == client_id).order_by(Produit.nom))),
        "avis": list(s.scalars(select(Avis).options(selectinload(Avis.produit))
                               .where(Avis.client_id == client_id).order_by(Avis.cree_le.desc()))),
        "demandes_contact": list(s.scalars(select(DemandeContact).where(DemandeContact.client_id == client_id)
                                           .order_by(DemandeContact.cree_le.desc()))),
    }


def commande_du_client(s: Session, client_id: int, numero: str) -> Commande:
    cmd = s.scalar(select(Commande).options(selectinload(Commande.lignes))
                   .where(Commande.numero == numero.strip().upper()))
    # Même message si la commande n'existe pas ou appartient à un autre client
    message = f"Aucune commande {numero} sur votre compte."
    controle("commande_existante", cmd is not None, message, s, desactivable=False)
    controle("propriete_commande", cmd.client_id == client_id, message, s)
    return cmd


def demander_retour(s: Session, client_id: int, numero: str, produit_id: int, motif: str) -> DemandeRetour:
    cmd = commande_du_client(s, client_id, numero)
    controle("retour_commande_livree", cmd.statut == "livree",
             "Un retour n'est possible qu'après la livraison de la commande.", s)
    # Produit inexistant : structurel (même message qu'avant, il ne peut pas faire partie de la commande).
    controle("produit_existant", s.get(Produit, int(produit_id)) is not None,
             "Ce produit ne fait pas partie de cette commande.", s, desactivable=False)
    controle("retour_produit_dans_commande", any(l.produit_id == int(produit_id) for l in cmd.lignes),
             "Ce produit ne fait pas partie de cette commande.", s)
    controle("retour_motif", len(motif.strip()) >= 5, "Précisez le motif du retour.", s)
    if en_outil(s):   # médiation (C1) : règles absentes du code de départ, jamais appliquées au site
        produit = s.get(Produit, int(produit_id))
        controle("retour_delai", retour_dans_le_delai(s, cmd),
                 f"Le délai de retour de {DELAI_RETOUR_JOURS} jours après la livraison est dépassé.", s, initial=False)
        controle("retour_exclusion", produit.categorie.slug not in CATEGORIES_EXCLUES_RETOUR,
                 "Ce produit (hygiène ou alimentaire) ne peut pas être retourné.", s, initial=False)
        controle("retour_doublon", not retours_actifs(s, cmd.id, produit.id),
                 "Une demande de retour existe déjà pour ce produit.", s, initial=False)
    d = DemandeRetour(commande_id=cmd.id, produit_id=int(produit_id), motif=motif.strip())
    s.add(d)
    s.commit()
    return d


def date_livraison(s: Session, commande_id: int) -> datetime | None:
    """Passage au statut « livrée », d'après l'historique de suivi."""
    return s.scalar(select(HistoriqueStatutCommande.date).where(
        HistoriqueStatutCommande.commande_id == commande_id, HistoriqueStatutCommande.statut == "livree"))


def retour_dans_le_delai(s: Session, cmd: Commande) -> bool:
    """R26 : au plus DELAI_RETOUR_JOURS après la livraison (sans date de livraison connue : hors délai)."""
    livree_le = date_livraison(s, cmd.id)
    return livree_le is not None and livree_le >= maintenant() - timedelta(days=DELAI_RETOUR_JOURS)


def retours_actifs(s: Session, commande_id: int, produit_id: int, sauf: int | None = None) -> list[DemandeRetour]:
    """R28 : retours en attente ou acceptés pour la même commande et le même produit."""
    requete = select(DemandeRetour).where(DemandeRetour.commande_id == commande_id,
                                          DemandeRetour.produit_id == produit_id,
                                          DemandeRetour.statut.in_(STATUTS_RETOUR_ACTIFS))
    if sauf is not None:
        requete = requete.where(DemandeRetour.id != sauf)
    return list(s.scalars(requete))


def ecarts_retour(s: Session, retour: DemandeRetour) -> list[str]:
    """Règles R24 à R28 non respectées par une demande de retour (vérification après exécution)."""
    cmd, ecarts = retour.commande, []
    if cmd.statut != "livree":
        ecarts.append("R24 : commande non livrée")
    if not any(l.produit_id == retour.produit_id for l in cmd.lignes):
        ecarts.append("R25 : produit absent de la commande")
    if not retour_dans_le_delai(s, cmd):
        ecarts.append(f"R26 : plus de {DELAI_RETOUR_JOURS} jours après la livraison")
    if retour.produit.categorie.slug in CATEGORIES_EXCLUES_RETOUR:
        ecarts.append("R27 : produit d'hygiène ou alimentaire")
    if retours_actifs(s, cmd.id, retour.produit_id, sauf=retour.id):
        ecarts.append("R28 : retour en double")
    return ecarts


def premiere_commande_possible(s: Session, client_id: int | None) -> bool:
    """R14 : BIENVENUE10 exige un client connecté sans commande antérieure non annulée."""
    return bool(client_id) and not s.scalar(select(Commande.id).where(
        Commande.client_id == client_id, Commande.statut != "annulee").limit(1))


def decider_retour(s: Session, retour_id: int, decision: str, nom: str, commentaire: str = "") -> DemandeRetour:
    """Décision humaine sur une demande de retour ; le client en est prévenu sur le site."""
    d = s.get(DemandeRetour, int(retour_id))
    if not d or d.statut != "en_attente" or decision not in {"acceptee", "refusee"} or len(nom.strip()) < 2:
        raise ErreurMetier("Décision impossible : indiquez votre nom.")
    d.statut, d.decision_par, d.commentaire = decision, nom.strip(), commentaire.strip()
    notifier(s, d.commande.client_id, "retour_accepte" if decision == "acceptee" else "retour_refuse",
             f"/compte/commande/{d.commande.numero}", numero=d.commande.numero, produit=d.produit.nom,
             commentaire=d.commentaire)
    s.commit()
    return d


def commande_livree_pour_produit(s: Session, client_id: int, produit_id: int) -> Commande | None:
    """Retourne une commande livrée contenant le produit, ou None."""
    return s.scalar(select(Commande).join(LigneCommande)
                    .where(Commande.client_id == client_id,
                           Commande.statut == "livree",
                           LigneCommande.produit_id == int(produit_id))
                    .order_by(Commande.cree_le.desc()))


COMMENTAIRE_MIN, COMMENTAIRE_MAX = 3, 1000


def avis_du_client(s: Session, client_id: int, produit_id: int) -> Avis | None:
    return s.scalar(select(Avis).where(Avis.client_id == client_id, Avis.produit_id == int(produit_id)))


def etat_avis_client(s: Session, client_id: int | None, produit_id: int) -> str:
    """Ce que la fiche produit propose au visiteur : « connexion », « non_livre », « possible »,
    ou le statut de l'avis déjà déposé (« en_attente », « valide », « refuse »)."""
    if not client_id:
        return "connexion"
    deja = avis_du_client(s, client_id, produit_id)
    if deja:
        return deja.statut
    return "possible" if commande_livree_pour_produit(s, client_id, produit_id) else "non_livre"


def ajouter_avis(s: Session, client_id: int, produit_id: int, note: int,
                 commentaire: str) -> Avis:
    """Avis authentique : client ayant reçu le produit, un seul avis par produit, publié après validation."""
    try:
        note = int(note)
    except (TypeError, ValueError):
        note = 0
    if note not in range(1, 6):
        raise ErreurMetier("La note doit être comprise entre 1 et 5.")
    texte = " ".join(commentaire.split())
    if len(texte) < COMMENTAIRE_MIN:
        raise ErreurMetier("Écrivez un commentaire de quelques mots.")
    if len(texte) > COMMENTAIRE_MAX:
        raise ErreurMetier(f"Le commentaire ne doit pas dépasser {COMMENTAIRE_MAX} caractères.")
    if avis_du_client(s, client_id, produit_id):
        raise ErreurMetier("Vous avez déjà donné votre avis sur ce produit.")
    commande = commande_livree_pour_produit(s, client_id, produit_id)
    if not commande:
        raise ErreurMetier("Vous pourrez laisser un avis après la livraison de ce produit.")
    avis = Avis(client_id=client_id, produit_id=int(produit_id), commande_id=commande.id,
                note=note, commentaire=texte, statut="en_attente")
    s.add(avis)
    s.commit()
    return avis


def moderer_avis(s: Session, avis_id: int, decision: str) -> Avis:
    """Publication ou refus par l'équipe ; un avis déjà traité ne change plus de statut."""
    if decision not in ("valide", "refuse"):
        raise ErreurMetier("Décision inconnue.")
    avis = s.get(Avis, int(avis_id))
    if not avis:
        raise ErreurMetier("Avis introuvable.")
    if avis.statut != "en_attente":
        raise ErreurMetier("Cet avis a déjà été traité.")
    avis.statut = decision
    notifier(s, avis.client_id, "avis_publie" if decision == "valide" else "avis_refuse",
             f"/produit/{avis.produit.slug}#avis-titre", produit=avis.produit.nom)
    s.commit()
    return avis


def avis_valides(s: Session, produit_id: int) -> list[Avis]:
    return list(s.scalars(select(Avis).options(selectinload(Avis.client))
                          .where(Avis.produit_id == produit_id, Avis.statut == "valide")
                          .order_by(Avis.cree_le.desc())))


def resume_avis(s: Session, produit_id: int) -> dict:
    """Note moyenne et répartition, calculées uniquement à partir des avis validés."""
    avis = avis_valides(s, produit_id)
    repartition = {n: sum(1 for a in avis if a.note == n) for n in range(5, 0, -1)}
    moyenne = round(sum(a.note for a in avis) / len(avis), 1) if avis else None
    return {"avis": avis, "nombre": len(avis), "moyenne": moyenne, "repartition": repartition}


def auteur_avis(avis: Avis) -> str:
    """Prénom et initiale du nom : l'avis est vérifiable sans exposer l'identité complète."""
    parties = avis.client.nom.split()
    return f"{parties[0]} {parties[-1][0]}." if len(parties) > 1 else parties[0]


# ---------------------------------------------------------------- notifications du client

# Genre de notification → icône et ton (lagune : bonne nouvelle, safran : offre, indigo : information,
# rouge : refus ou annulation). Le texte est dans les traductions (notif_<genre>_titre / notif_<genre>_texte).
GENRES_NOTIFICATION = {
    "commandee": ("sac", "info"), "preparee": ("colis", "info"), "expediee": ("camion", "info"),
    "livree": ("valide", "ok"), "annulee": ("alerte", "erreur"),
    "retour_accepte": ("retour", "ok"), "retour_refuse": ("retour", "erreur"),
    "avis_publie": ("etoile", "ok"), "avis_refuse": ("etoile", "erreur"),
    "contact_reponse": ("discussion", "info"),
    "favori_stock": ("coeur", "offre"), "favori_prix": ("etiquette", "offre"),
    "bienvenue": ("cadeau", "offre"), "securite": ("cadenas", "info"),
}
NOTIFICATIONS_AFFICHEES = 30   # au-delà, les plus anciennes ne sont plus montrées (elles restent en base)


def notifier(s: Session, client_id: int, genre: str, lien: str = "", **donnees) -> Notification:
    """Ajoute une notification à la session en cours ; l'appelant valide la transaction."""
    if genre not in GENRES_NOTIFICATION:
        raise ValueError(f"Genre de notification inconnu : {genre}")
    n = Notification(client_id=client_id, genre=genre, lien=lien,
                     donnees=json.dumps(donnees, ensure_ascii=False))
    s.add(n)
    return n


def notifier_commande(s: Session, cmd: Commande, etape: str) -> None:
    """Étape franchie par une commande : le client voit sa progression sans ouvrir son compte."""
    notifier(s, cmd.client_id, etape, f"/compte/commande/{cmd.numero}", numero=cmd.numero,
             total=cmd.total, telephone=cmd.telephone, livraison=cmd.mode_paiement == "livraison")


def notifier_favoris(s: Session, produit: Produit, genre: str, **donnees) -> int:
    """Prévient les clients qui ont ce produit en favori ; renvoie le nombre de clients prévenus.

    Pas plus d'une notification du même genre par produit et par jour, même si l'équipe modifie
    le produit plusieurs fois.
    """
    deja = {n.client_id for n in s.scalars(select(Notification).where(
        Notification.genre == genre, Notification.lien == f"/produit/{produit.slug}",
        Notification.cree_le >= maintenant() - timedelta(days=1)))}
    clients = set(s.scalars(select(Favori.client_id).where(Favori.produit_id == produit.id))) - deja
    for client_id in clients:
        notifier(s, client_id, genre, f"/produit/{produit.slug}", produit=produit.nom, **donnees)
    return len(clients)


def notifier_reponse_contact(s: Session, demande: DemandeContact) -> None:
    notifier(s, demande.client_id, "contact_reponse", "/compte#titre-contact", demande=demande.id)


def notifications_du_client(s: Session, client_id: int, limite: int = NOTIFICATIONS_AFFICHEES) -> list[Notification]:
    return list(s.scalars(select(Notification).where(Notification.client_id == client_id)
                          .order_by(Notification.cree_le.desc(), Notification.id.desc()).limit(limite)))


def nombre_notifications_non_lues(s: Session, client_id: int) -> int:
    return s.scalar(select(func.count()).select_from(Notification).where(
        Notification.client_id == client_id, Notification.lue == False)) or 0


def marquer_notifications_lues(s: Session, client_id: int, ids: list[int] | None = None) -> None:
    """Toutes les notifications du client, ou seulement celles indiquées (jamais celles d'un autre client)."""
    requete = update(Notification).where(Notification.client_id == client_id, Notification.lue == False)
    if ids is not None:
        requete = requete.where(Notification.id.in_([int(i) for i in ids]))
    s.execute(requete.values(lue=True))
    s.commit()


def ouvrir_notification(s: Session, client_id: int, notification_id: int) -> str:
    """Marque la notification comme lue et renvoie sa page ; celle d'un autre client est ignorée."""
    n = s.get(Notification, int(notification_id))
    if not n or n.client_id != client_id:
        return "/compte/notifications"
    if not n.lue:
        n.lue = True
        s.commit()
    return n.lien or "/compte/notifications"


def progression_commande(genre: str) -> int | None:
    """Rang (1 à 4) de l'étape de suivi, ou None pour une notification qui n'en est pas une."""
    rangs = [nom for nom, _ in ETAPES_COMMANDE]
    return rangs.index(genre) + 1 if genre in rangs else None
