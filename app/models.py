"""Modèle de données de la boutique (SQLAlchemy 2), compatible SQLite et Azure SQL.

Les textes sont en Unicode (NVARCHAR sur Azure SQL) pour conserver les accents.
"""
import time
from datetime import datetime, timezone
from typing import Callable, TypeVar

from sqlalchemy import (ForeignKey, Integer, Unicode as String, UnicodeText as Text, DateTime, Boolean,
                        UniqueConstraint, create_engine, event, inspect, text)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column, relationship,
                            sessionmaker)

from app.config import DATABASE_URL


def maintenant() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


_T = TypeVar("_T")
_CODES_AZURE_TEMPORAIRES = ("40613", "40197", "40501", "49918", "49919", "49920")
_MESSAGES_DECONNEXION = (
    "connection reset", "connection closed", "connection lost", "server has gone away",
    "communication link failure", "not connected", "transport-level error",
    "could not open a connection", "server is unavailable", "login timeout",
    "timeout expired", "db-lib error message 20009", "08s01",
)


def erreur_base_temporaire(erreur: BaseException) -> bool:
    """Indique si une erreur peut être résolue en reconnectant à Azure SQL."""
    courant: BaseException | None = erreur
    while courant is not None:
        if isinstance(courant, DBAPIError) and courant.connection_invalidated:
            return True
        texte = str(courant).lower()
        if any(code in texte for code in _CODES_AZURE_TEMPORAIRES):
            return True
        if any(message in texte for message in _MESSAGES_DECONNEXION):
            return True
        courant = courant.__cause__ or courant.__context__
    return isinstance(erreur, ConnectionError)


def executer_avec_reessais(operation: Callable[[], _T], *, tentatives: int = 3,
                            delai_initial: float = 0.5, delai_max: float = 15,
                            duree_max: float | None = None) -> _T:
    """Exécute une opération et reconnecte après une indisponibilité temporaire."""
    debut = time.monotonic()
    dernier: BaseException | None = None
    for tentative in range(tentatives):
        try:
            return operation()
        except Exception as erreur:
            if not erreur_base_temporaire(erreur):
                raise
            dernier = erreur
            if tentative == tentatives - 1:
                break
            delai = min(delai_initial * (2 ** tentative), delai_max)
            if duree_max is not None:
                restant = duree_max - (time.monotonic() - debut)
                if restant <= 0:
                    break
                delai = min(delai, restant)
            time.sleep(delai)
    assert dernier is not None
    raise dernier


class Base(DeclarativeBase):
    pass


class Categorie(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    nom: Mapped[str] = mapped_column(String(80))
    accroche: Mapped[str] = mapped_column(String(200))
    couleur: Mapped[str] = mapped_column(String(7))
    produits: Mapped[list["Produit"]] = relationship(back_populates="categorie")


class Produit(Base):
    __tablename__ = "produits"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    nom: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    prix: Mapped[int] = mapped_column(Integer)            # en F CFA, toujours source de vérité
    stock: Mapped[int] = mapped_column(Integer)
    mots_cles: Mapped[str] = mapped_column(String(400), default="")
    caracteristiques: Mapped[str] = mapped_column(Text, default="")   # "Clé: valeur" par ligne
    image: Mapped[str] = mapped_column(String(200))
    nouveaute: Mapped[bool] = mapped_column(Boolean, default=False)
    en_ligne: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    categorie_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    categorie: Mapped[Categorie] = relationship(back_populates="produits")


class Favori(Base):
    __tablename__ = "favoris"
    __table_args__ = (UniqueConstraint("client_id", "produit_id", name="uq_favori_client_produit"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    produit_id: Mapped[int] = mapped_column(ForeignKey("produits.id"), index=True)
    client: Mapped["Client"] = relationship()
    produit: Mapped[Produit] = relationship()


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(160), unique=True)
    nom: Mapped[str] = mapped_column(String(120))
    telephone: Mapped[str] = mapped_column(String(20), default="")
    mot_de_passe: Mapped[str] = mapped_column(String(200))
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant)


class JetonReinitialisation(Base):
    __tablename__ = "jetons_reinitialisation"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    empreinte: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expire_le: Mapped[datetime] = mapped_column(DateTime, index=True)
    utilise: Mapped[bool] = mapped_column(Boolean, default=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant)
    client: Mapped[Client] = relationship()


class LignePanier(Base):
    __tablename__ = "paniers"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    produit_id: Mapped[int] = mapped_column(ForeignKey("produits.id"))
    quantite: Mapped[int] = mapped_column(Integer)
    produit: Mapped[Produit] = relationship()


class Conversation(Base):
    __tablename__ = "conversation"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(20))
    contenu: Mapped[str] = mapped_column(Text)
    date: Mapped[datetime] = mapped_column(DateTime, default=maintenant, index=True)


class CodePromo(Base):
    __tablename__ = "codes_promo"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    pourcentage: Mapped[int] = mapped_column(Integer, default=0)
    montant: Mapped[int] = mapped_column(Integer, default=0)
    minimum: Mapped[int] = mapped_column(Integer, default=0)
    actif: Mapped[bool] = mapped_column(Boolean, default=True)


class Commande(Base):
    __tablename__ = "commandes"
    id: Mapped[int] = mapped_column(primary_key=True)
    numero: Mapped[str] = mapped_column(String(20), unique=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    statut: Mapped[str] = mapped_column(String(30))      # payee, a_payer_livraison, expediee, livree, annulee
    mode_paiement: Mapped[str] = mapped_column(String(30))
    sous_total: Mapped[int] = mapped_column(Integer)
    remise: Mapped[int] = mapped_column(Integer, default=0)
    code_promo: Mapped[str] = mapped_column(String(40), default="")
    livraison: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)
    adresse: Mapped[str] = mapped_column(String(300))
    telephone: Mapped[str] = mapped_column(String(20))
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant)
    client: Mapped[Client] = relationship()
    lignes: Mapped[list["LigneCommande"]] = relationship(back_populates="commande")


class LigneCommande(Base):
    __tablename__ = "lignes_commande"
    id: Mapped[int] = mapped_column(primary_key=True)
    commande_id: Mapped[int] = mapped_column(ForeignKey("commandes.id"))
    produit_id: Mapped[int] = mapped_column(ForeignKey("produits.id"))
    nom_produit: Mapped[str] = mapped_column(String(120))
    prix_unitaire: Mapped[int] = mapped_column(Integer)
    quantite: Mapped[int] = mapped_column(Integer)
    commande: Mapped[Commande] = relationship(back_populates="lignes")


class HistoriqueStatutCommande(Base):
    __tablename__ = "historique_statuts_commande"
    id: Mapped[int] = mapped_column(primary_key=True)
    commande_id: Mapped[int] = mapped_column(ForeignKey("commandes.id"), index=True)
    statut: Mapped[str] = mapped_column(String(30), index=True)
    date: Mapped[datetime] = mapped_column(DateTime, default=maintenant, index=True)
    commande: Mapped[Commande] = relationship()


class Avis(Base):
    __tablename__ = "avis"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    produit_id: Mapped[int] = mapped_column(ForeignKey("produits.id"), index=True)
    commande_id: Mapped[int] = mapped_column(ForeignKey("commandes.id"), index=True)
    note: Mapped[int] = mapped_column(Integer)
    commentaire: Mapped[str] = mapped_column(Text)
    statut: Mapped[str] = mapped_column(String(20), default="en_attente", index=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant, index=True)
    client: Mapped[Client] = relationship()
    produit: Mapped[Produit] = relationship()
    commande: Mapped[Commande] = relationship()


class DemandeRetour(Base):
    __tablename__ = "retours"
    id: Mapped[int] = mapped_column(primary_key=True)
    commande_id: Mapped[int] = mapped_column(ForeignKey("commandes.id"))
    produit_id: Mapped[int] = mapped_column(ForeignKey("produits.id"))
    motif: Mapped[str] = mapped_column(Text)
    statut: Mapped[str] = mapped_column(String(20), default="en_attente")  # en_attente, acceptee, refusee
    decision_par: Mapped[str] = mapped_column(String(80), default="")
    commentaire: Mapped[str] = mapped_column(Text, default="")
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant)
    commande: Mapped[Commande] = relationship()
    produit: Mapped[Produit] = relationship()


class DemandeContact(Base):
    __tablename__ = "demandes_contact"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    conversation: Mapped[str] = mapped_column(String(64), index=True)
    motif: Mapped[str] = mapped_column(Text)
    reponse: Mapped[str] = mapped_column(Text, default="")
    statut: Mapped[str] = mapped_column(String(20), default="en_attente")
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant, index=True)
    traite_le: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    client: Mapped[Client] = relationship()


class Notification(Base):
    """Événement signalé au client sur le site : cloche de l'en-tête, fenêtre de progression, page Mes notifications.

    Le texte n'est pas stocké : il est rédigé à l'affichage, dans la langue du visiteur, à partir du genre
    et des données (numéro de commande, nom du produit…).
    """
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    genre: Mapped[str] = mapped_column(String(40))
    donnees: Mapped[str] = mapped_column(Text, default="{}")   # JSON
    lien: Mapped[str] = mapped_column(String(200), default="")
    lue: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=maintenant, index=True)


class TentativeLimitee(Base):
    """Trace d'une action limitée (connexion, assistant), partagée par tous les workers."""
    __tablename__ = "tentatives_limitees"
    id: Mapped[int] = mapped_column(primary_key=True)
    cle: Mapped[str] = mapped_column(String(100), index=True)
    date: Mapped[datetime] = mapped_column(DateTime, default=maintenant, index=True)


_options = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    _options["connect_args"] = {"check_same_thread": False}
elif DATABASE_URL.startswith("mssql"):
    _options["deprecate_large_types"] = True   # NVARCHAR(max) plutôt que NTEXT
engine = create_engine(DATABASE_URL, **_options)

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _cles_etrangeres(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

class SessionAvecReessais(Session):
    """Session qui retente les lectures après une perte de connexion.

    Une requête n'est rejouée que si la transaction en cours n'a encore rien écrit :
    rejouer après une écriture perdrait silencieusement les modifications annulées.
    """

    def _avec_reessais(self, operation: Callable[[], _T]) -> _T:
        if self.new or self.dirty or self.deleted or self.info.get("ecritures"):
            return operation()

        def tentative():
            try:
                return operation()
            except Exception as erreur:
                if erreur_base_temporaire(erreur):
                    self.rollback()   # libère la connexion perdue avant de rejouer
                raise

        return executer_avec_reessais(tentative)

    def execute(self, *args, **kwargs):
        return self._avec_reessais(lambda: super(SessionAvecReessais, self).execute(*args, **kwargs))

    def scalar(self, *args, **kwargs):
        return self._avec_reessais(lambda: super(SessionAvecReessais, self).scalar(*args, **kwargs))

    def scalars(self, *args, **kwargs):
        return self._avec_reessais(lambda: super(SessionAvecReessais, self).scalars(*args, **kwargs))


@event.listens_for(SessionAvecReessais, "after_flush")
def _noter_ecritures(session, _contexte):
    session.info["ecritures"] = True


@event.listens_for(SessionAvecReessais, "after_commit")
@event.listens_for(SessionAvecReessais, "after_rollback")
def _oublier_ecritures(session):
    session.info.pop("ecritures", None)


SessionLocal = sessionmaker(bind=engine, class_=SessionAvecReessais, expire_on_commit=False)


def creer_tables() -> None:
    Base.metadata.create_all(engine)
    if DATABASE_URL.startswith("sqlite"):
        colonnes = {colonne["name"] for colonne in inspect(engine).get_columns("produits")}
        if "en_ligne" not in colonnes:
            with engine.begin() as connexion:
                connexion.execute(
                    text("ALTER TABLE produits ADD COLUMN en_ligne BOOLEAN NOT NULL DEFAULT 1")
                )
                connexion.execute(
                    text("CREATE INDEX IF NOT EXISTS ix_produits_en_ligne ON produits (en_ligne)")
                )
