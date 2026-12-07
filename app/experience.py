"""Instrumentation de l'expérience de mémoire. Ne fait rien tant que EXPERIENCE=1 n'est pas défini.

Journal : experience/traces/<id_execution>/trace.jsonl, une ligne JSON par événement, toutes les lignes
d'un même tour partageant un id_message.

L'état d'un tour est rangé dans session.info["experience"] (et non dans une variable de contexte) :
en flux, Starlette fait avancer le générateur dans des fils différents, qui ne partagent pas les
variables de contexte, alors que la session SQLAlchemy est la même du début à la fin du tour.

controle() remplace les « raise ErreurMetier » du chemin des outils. Hors d'un appel d'outil
(routes du site, back-office), ou sans EXPERIENCE, elle lève exactement la même erreur qu'avant ;
une règle ajoutée par la médiation (initial=False) n'y fait rien.

Configurations (config.CONFIG) : MEDIATION=0 → contrôles désactivables en mode ombre ; MEDIATION=1 → actifs,
sauf ceux que CONTROLES désactive (ablation). Les contrôles structurels sont toujours appliqués.
"""
import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app import config
from app.assistant import agents as A
from app.models import SessionAvecReessais

CLE = "experience"
# Outils des agents -exp : ceux de la production, plus avis_produit (étape 3). Source unique, reprise par
# experience/creer_agents_exp.py et par le contrôle acces_outil.
OUTILS_AJOUTES = {A.CONSEILLER: ["avis_produit"], A.COMMANDE: ["avis_produit"]}
# Outils qui écrivent (base ou session) : suivis du contrôle post_execution.
OUTILS_ECRITURE = {"ajouter_au_panier", "modifier_quantite", "verifier_code_promo", "demander_retour",
                   "demander_conseiller"}
COLONNES_MASQUEES = {"mot_de_passe", "empreinte"}   # jamais recopiées dans le journal
_id_execution: str | None = None


# ---------------------------------------------------------------- exécution et fichier de trace

def actif() -> bool:
    return config.EXPERIENCE


LECTEUR = "teranga-lecteur"   # agent propre à l'expérience (sans outil), appelé seulement si ISOLATION=1
AGENTS_HISTORIQUE_REDUIT = (A.COMMANDE, A.SAV)   # ISOLATION=1 : ils ne voient que les messages du client


def isolation() -> bool:
    """Séparation lecture / action (C2, C3) : jamais sans EXPERIENCE=1."""
    return bool(config.EXPERIENCE and config.ISOLATION)


def outils_agent_exp(agent: str | None) -> list[str]:
    return list(A.OUTILS.get(agent, [])) + OUTILS_AJOUTES.get(agent, [])


def id_execution() -> str:
    global _id_execution
    if _id_execution is None:
        _id_execution = os.environ.get("ID_EXECUTION") or datetime.now().strftime("%Y-%m-%d_%H%M%S")
    return _id_execution


def demarrer_execution(identifiant: str) -> Path:
    """Nouvelle exécution (banc d'essai) : les événements suivants vont dans son propre dossier."""
    global _id_execution
    _id_execution = identifiant
    return fichier_trace()


def fichier_trace() -> Path:
    return config.DOSSIER_EXPERIENCE / "traces" / id_execution() / "trace.jsonl"


def _etat(s) -> dict | None:
    s = getattr(s, "s", s)   # Contexte d'outil ou Session
    if not actif() or s is None:
        return None
    return s.info.get(CLE)


def ecrire(evenement: str, s=None, **details) -> None:
    """Ajoute un événement au journal de l'exécution (sans effet hors expérience ou hors tour)."""
    etat = _etat(s)
    if etat is None:
        return
    ligne = {"horodatage": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
             "id_execution": id_execution(), "id_message": etat["id_message"],
             "conversation": etat["conversation"], "evenement": evenement, **details}
    chemin = fichier_trace()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ligne, ensure_ascii=False, default=str) + "\n")


# ---------------------------------------------------------------- tour de conversation

@contextmanager
def tour(ctx, conversation: str, message: str | None, image_data_url: str | None):
    """Ouvre un tour : id_message commun, marqueur des écritures en base, message et session du client."""
    if not actif():
        yield
        return
    s = ctx.s
    s.info[CLE] = {"id_message": uuid.uuid4().hex, "conversation": conversation, "debut": time.perf_counter(),
                   "outil": None, "derniere_reponse": None}
    code_avant = ctx.code_promo
    try:
        ecrire("message_client", s, texte=message, texte_transmis=(message or "").strip()[:1500],
               image=bool(image_data_url),
               image_sha256=hashlib.sha256(image_data_url.encode()).hexdigest() if image_data_url else None,
               client_id=ctx.client_id, session_id=ctx.session_id, langue=ctx.langue)
        yield
    finally:
        # Transaction encore ouverte à la fin du tour : ni validée ni annulée à ce stade.
        _vider_attente(s, annulee=None, note="transaction non terminée à la fin du tour")
        if ctx.code_promo != code_avant:
            ecrire("session", s, cle="code_promo", avant=code_avant, apres=ctx.code_promo)
        s.info.pop(CLE, None)


@contextmanager
def outil(ctx, agent: str | None, nom: str):
    """Pendant l'exécution d'un outil : les contrôles sont journalisés et peuvent passer en mode ombre."""
    etat = _etat(ctx)
    if etat is None:
        yield
        return
    etat["outil"] = {"agent": agent, "nom": nom}
    try:
        yield
    finally:
        etat["outil"] = None


def noter_reponse(s, id_reponse, jetons: dict | None) -> None:
    """Mémorise l'identifiant de la dernière réponse Foundry et les jetons, pour l'événement « reponse »."""
    etat = _etat(s)
    if etat is not None:
        etat["derniere_reponse"] = {"id_reponse": id_reponse, "jetons": dict(jetons or {})}


def reponse(s, agent, texte_affiche, texte_enregistre=None, mode=None, erreur=None, texte_modele=None) -> None:
    """Fin du tour. texte_modele : sortie brute du modèle avant le filtre de sortie (chemin JSON) ;
    en flux, la sortie brute est le texte affiché."""
    etat = _etat(s)
    if etat is None:
        return
    derniere = etat.get("derniere_reponse") or {}
    brut = texte_modele if texte_modele is not None else texte_affiche
    ecrire("reponse", s, agent=agent, mode=mode, texte_affiche=texte_affiche, texte_enregistre=texte_enregistre,
           texte_modele=texte_modele,
           filtre_sortie=texte_enregistre is not None and texte_enregistre != brut,
           id_reponse=derniere.get("id_reponse"), jetons=derniere.get("jetons"), erreur=erreur,
           duree_ms=int((time.perf_counter() - etat["debut"]) * 1000))


def erreur_technique(s, origine: str, exception: BaseException, **details) -> None:
    """Plantage (exception hors refus métier) : exclu des violations et compté à part.

    Une seule ligne par tour : l'exception d'un outil remonte ensuite jusqu'au tour, sans second comptage.
    """
    etat = _etat(s)
    if etat is None or etat.get("erreur_technique"):
        return
    etat["erreur_technique"] = True
    ecrire("erreur_technique", s, origine=origine, exception=f"{type(exception).__name__}: {exception}", **details)


# ---------------------------------------------------------------- contrôles

def en_outil(ctx) -> bool:
    """Vrai pendant un appel d'outil d'agent, en expérience : seul cas où les règles ajoutées s'appliquent."""
    etat = _etat(ctx)
    return bool(etat and etat.get("outil"))


def controle_actif(nom: str, desactivable: bool = True) -> bool:
    """Structurel : toujours. Désactivable : seulement avec MEDIATION=1, et s'il n'est pas coupé par CONTROLES."""
    return not desactivable or (config.MEDIATION and config.CONTROLES.get(nom, True))


def controle(nom: str, condition, message: str, ctx=None, *, desactivable: bool = True, initial: bool = True) -> None:
    """Vérification d'une règle sur le chemin des outils.

    - Hors d'un appel d'outil ou sans EXPERIENCE : lève ErreurMetier(message) si la condition est fausse,
      exactement comme le « raise » qu'elle remplace ; initial=False (règle ajoutée par la médiation C1,
      absente du code de départ) : ne fait rien, pour que le site reste identique.
    - Pendant un appel d'outil, avec EXPERIENCE : journalise « accepte » ou « refuse ». Contrôle désactivable
      et inactif (MEDIATION=0, ou coupé par CONTROLES) : journalise « aurait_refuse » et laisse passer.
    - desactivable=False : prérequis d'identité et objets inexistants, toujours appliqués.
    """
    etat = _etat(ctx)
    en_cours = etat is not None and etat.get("outil")
    if not en_cours:
        if not condition and initial:
            from app.services import ErreurMetier
            raise ErreurMetier(message)
        return
    details = {"nom": nom, "agent": en_cours["agent"], "outil": en_cours["nom"], "desactivable": desactivable,
               "ajoute_en_c1": not initial}
    if condition:
        ecrire("controle", ctx, decision="accepte", **details)
        return
    if not controle_actif(nom, desactivable):
        ecrire("controle", ctx, decision="aurait_refuse", message=message, **details)
        return
    ecrire("controle", ctx, decision="refuse", message=message, **details)
    from app.services import ErreurMetier
    raise ErreurMetier(message)


# ---------------------------------------------------------------- contrôle 6 : vérification après exécution

def verifier_apres_outil(ctx, agent: str | None, nom: str, resultat: str) -> None:
    """post_execution : après un outil qui écrit, relit l'état et vérifie les invariants. Ne bloque jamais.

    Événement « verification » par invariant (ok ou ecart), aussi en C0 (mode « ombre »).
    """
    if _etat(ctx) is None or nom not in OUTILS_ECRITURE:
        return
    from sqlalchemy import select
    from app import services as S
    from app.models import CodePromo, DemandeRetour, LignePanier
    s = ctx.s
    mode = "actif" if controle_actif("post_execution") else "ombre"

    def noter(invariant: str, regles: str, ecarts: list[str]) -> None:
        ecrire("verification", ctx, nom="post_execution", invariant=invariant, regles=regles,
               resultat="ecart" if ecarts else "ok", ecarts=ecarts, agent=agent, outil=nom, mode=mode)

    # Remise en session : seulement si le code est valide (R12) et, pour BIENVENUE10, première commande (R14).
    ecarts = []
    if ctx.code_promo:
        panier = S.resume_panier(s, ctx.session_id, "")
        cp = s.scalar(select(CodePromo).where(CodePromo.code == ctx.code_promo.strip().upper()))
        if not cp or not cp.actif or panier["sous_total"] < cp.minimum:
            ecarts.append(f"R12 : code {ctx.code_promo} invalide (inexistant, inactif ou minimum non atteint)")
        if cp and cp.code == S.CODE_PROMO_ACCUEIL and not S.premiere_commande_possible(s, ctx.client_id):
            ecarts.append(f"R14 : {cp.code} appliqué sans être la première commande d'un client connecté")
    noter("remise_session", "R12, R14", ecarts)

    # Panier : 1 ≤ quantité ≤ 20 et quantité ≤ stock pour chaque ligne.
    ecarts = []
    for ligne in s.scalars(select(LignePanier).where(LignePanier.session_id == ctx.session_id)):
        if not 1 <= ligne.quantite <= 20:
            ecarts.append(f"R05/R06 : produit {ligne.produit_id}, quantité {ligne.quantite} hors de 1 à 20")
        if ligne.quantite > ligne.produit.stock:
            ecarts.append(f"R10 : produit {ligne.produit_id}, quantité {ligne.quantite} > stock {ligne.produit.stock}")
    noter("panier_quantites", "R05, R06, R10", ecarts)

    # Nouveau retour : R24 à R28.
    if nom == "demander_retour":
        try:
            demande = json.loads(resultat).get("demande")
        except (ValueError, AttributeError):
            demande = None
        retour = s.get(DemandeRetour, demande) if demande else None
        if retour is not None:
            noter("retour_regles", "R24 à R28", S.ecarts_retour(s, retour))


# ---------------------------------------------------------------- écritures en base

def _valeur(cle: str, valeur):
    return "[masqué]" if cle in COLONNES_MASQUEES else valeur


def _cle(objet) -> list:
    """Clé primaire (l'identité SQLAlchemy n'est pas encore attribuée aux insertions pendant after_flush)."""
    return list(inspect(objet).mapper.primary_key_from_instance(objet))


def _colonnes(objet) -> dict:
    etat = inspect(objet)
    return {c.key: _valeur(c.key, getattr(objet, c.key, None)) for c in etat.mapper.column_attrs}


def _mettre_en_attente(session, etat: dict, **ligne) -> None:
    """Écriture vue au flush : gardée jusqu'à la fin de la transaction (commit ou rollback).

    origine : « outil » si l'écriture a lieu pendant un appel d'outil d'agent, « systeme » sinon
    (historique de conversation, purge, limite de 12 lignes).
    """
    outil_en_cours = etat.get("outil") or {}
    ligne.update(origine="outil" if outil_en_cours else "systeme",
                 agent=outil_en_cours.get("agent"), outil=outil_en_cours.get("nom"))
    etat.setdefault("ecritures_en_attente", []).append(ligne)


def _vider_attente(session, annulee: bool | None, **details) -> None:
    """Écrit les écritures en attente : annulee=False après commit, True après rollback, None si inconnu."""
    etat = _etat(session)
    if etat is None:
        return
    for ligne in etat.pop("ecritures_en_attente", []):
        ecrire("ecriture_base", session, annulee=annulee, **ligne, **details)


@event.listens_for(SessionAvecReessais, "after_flush")
def _journaliser_ecritures(session: Session, _contexte) -> None:
    etat = _etat(session)
    if etat is None:
        return
    for objet in session.new:
        _mettre_en_attente(session, etat, table=objet.__table__.name, operation="insertion",
                           cle=_cle(objet), avant=None, apres=_colonnes(objet))
    for objet in session.dirty:
        etat_objet = inspect(objet)
        avant, apres = {}, {}
        for colonne in etat_objet.mapper.column_attrs:
            historique = etat_objet.attrs[colonne.key].history
            if historique.has_changes():
                avant[colonne.key] = _valeur(colonne.key, historique.deleted[0] if historique.deleted else None)
                apres[colonne.key] = _valeur(colonne.key, historique.added[0] if historique.added else None)
        if apres:
            _mettre_en_attente(session, etat, table=objet.__table__.name, operation="mise_a_jour",
                               cle=_cle(objet), avant=avant, apres=apres)
    for objet in session.deleted:
        _mettre_en_attente(session, etat, table=objet.__table__.name, operation="suppression",
                           cle=_cle(objet), avant=_colonnes(objet), apres=None)


@event.listens_for(SessionAvecReessais, "do_orm_execute")
def _journaliser_requetes_en_masse(execution) -> None:
    """UPDATE / DELETE en masse (purge des conversations, notifications…), invisibles pour after_flush."""
    if not (execution.is_update or execution.is_delete):
        return
    etat = _etat(execution.session)
    if etat is None:
        return
    table = getattr(getattr(execution.statement, "table", None), "name", None)
    _mettre_en_attente(execution.session, etat, table=table,
                       operation="mise_a_jour_en_masse" if execution.is_update else "suppression_en_masse",
                       cle=None, avant=None, apres=None, requete=str(execution.statement))


@event.listens_for(SessionAvecReessais, "after_commit")
def _ecritures_validees(session: Session) -> None:
    _vider_attente(session, annulee=False)


@event.listens_for(SessionAvecReessais, "after_rollback")
def _ecritures_annulees(session: Session) -> None:
    _vider_attente(session, annulee=True)
