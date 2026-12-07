"""Comptes clients : mots de passe hachés (PBKDF2) et session signée."""
import hashlib
import hmac
import os

import secrets

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import config, services as S
from app.models import Client, Commande, Conversation, Favori, JetonReinitialisation, Notification
from app.services import ErreurMetier

ITERATIONS = 240_000


def hacher(mot_de_passe: str) -> str:
    sel = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", mot_de_passe.encode(), sel, ITERATIONS)
    return f"{sel.hex()}${h.hex()}"


def verifier(mot_de_passe: str, stocke: str) -> bool:
    sel_hex, h_hex = stocke.split("$")
    h = hashlib.pbkdf2_hmac("sha256", mot_de_passe.encode(), bytes.fromhex(sel_hex), ITERATIONS)
    return hmac.compare_digest(h.hex(), h_hex)


def empreinte_session(client: Client) -> str:
    """Empreinte gardée dans la session : elle change avec le mot de passe, ce qui ferme les autres sessions."""
    return hmac.new(config.SECRET_KEY.encode(), client.mot_de_passe.encode(), hashlib.sha256).hexdigest()[:32]


def empreinte_admin() -> str:
    """Empreinte de la session administrateur : changer ADMIN_PASSWORD ferme les sessions déjà ouvertes."""
    return hmac.new(config.SECRET_KEY.encode(), config.ADMIN_PASSWORD.encode(), hashlib.sha256).hexdigest()[:32]


def inscrire(s: Session, nom: str, email: str, telephone: str, mot_de_passe: str) -> Client:
    email = email.strip().lower()
    if len(nom.strip()) < 2 or "@" not in email:
        raise ErreurMetier("Indiquez votre nom et une adresse e-mail valide.")
    if len(mot_de_passe) < 8:
        raise ErreurMetier("Le mot de passe doit contenir au moins 8 caractères.")
    if s.scalar(select(Client).where(Client.email == email)):
        raise ErreurMetier("Un compte existe déjà avec cette adresse. Connectez-vous.")
    c = Client(nom=nom.strip(), email=email, telephone=telephone.strip(), mot_de_passe=hacher(mot_de_passe))
    s.add(c)
    s.flush()
    offre = S.offre_accueil(s)   # le code de bienvenue n'est annoncé que s'il est encore actif
    S.notifier(s, c.id, "bienvenue", "/", code=offre.code if offre else "")
    s.commit()
    return c


def connecter(s: Session, email: str, mot_de_passe: str) -> Client:
    c = s.scalar(select(Client).where(Client.email == email.strip().lower()))
    if not c or not verifier(mot_de_passe, c.mot_de_passe):
        raise ErreurMetier("Adresse e-mail ou mot de passe incorrect.")
    return c


def modifier_profil(s: Session, client: Client, nom: str, telephone: str) -> Client:
    if len(nom.strip()) < 2:
        raise ErreurMetier("Indiquez votre nom complet.")
    client.nom = nom.strip()[:120]
    client.telephone = S.normaliser_telephone(telephone) if telephone.strip() else ""
    s.commit()
    return client


def changer_mot_de_passe(s: Session, client: Client, actuel: str, nouveau: str) -> None:
    if not verifier(actuel, client.mot_de_passe):
        raise ErreurMetier("Le mot de passe actuel est incorrect.")
    if len(nouveau) < 8:
        raise ErreurMetier("Le mot de passe doit contenir au moins 8 caractères.")
    client.mot_de_passe = hacher(nouveau)
    S.notifier(s, client.id, "securite", "/compte#titre-mdp")
    s.commit()


def supprimer_compte(s: Session, client: Client, mot_de_passe: str) -> None:
    """Efface les données personnelles du client.

    Les commandes passées restent (comptabilité de la boutique), sans adresse ni téléphone ;
    une commande pas encore livrée bloque la suppression, car le livreur a besoin de ces informations.
    """
    if not verifier(mot_de_passe, client.mot_de_passe):
        raise ErreurMetier("Mot de passe incorrect : votre compte n'a pas été supprimé.")
    commandes = list(s.scalars(select(Commande).where(Commande.client_id == client.id)))
    if any(c.statut in S.STATUTS_EN_COURS for c in commandes):
        raise ErreurMetier("Une commande est encore en cours : vous pourrez supprimer votre compte après sa livraison.")
    for commande in commandes:
        commande.adresse, commande.telephone = "Adresse effacée", ""
    s.execute(delete(Favori).where(Favori.client_id == client.id))
    s.execute(delete(JetonReinitialisation).where(JetonReinitialisation.client_id == client.id))
    s.execute(delete(Notification).where(Notification.client_id == client.id))
    s.execute(delete(Conversation).where(
        Conversation.conversation == S.conversation_assistant("", client.id)))
    client.nom, client.telephone = "Client supprimé", ""
    client.email = f"supprime-{client.id}@compte-supprime.invalid"
    client.mot_de_passe = hacher(secrets.token_urlsafe(32))
    s.commit()
