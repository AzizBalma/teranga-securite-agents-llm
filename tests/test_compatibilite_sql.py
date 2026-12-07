"""Les tests tournent sur SQLite, la production sur Azure SQL (SQL Server).

Chaque requête exécutée par les pages est recompilée pour SQL Server afin de détecter
les écritures que SQLite accepte mais que SQL Server refuse.
"""
import re

from sqlalchemy import event
from sqlalchemy.dialects import mssql
from sqlalchemy.orm import Session

from app.main import app
from tests.test_site import ClientTest

PAGES_PUBLIQUES = ["/", "/categorie/mode?prix_min=1000&en_stock=1&tri=prix_croissant", "/recherche?q=wax&nouveautes=1",
                   "/nouveautes", "/produit/robe-wax-adja", "/panier", "/livraison-retours", "/page-inexistante"]
PAGES_ADMIN = ["/admin", "/admin/commandes", "/admin/commandes?statut=a_preparer", "/admin/catalogue?filtre=stock_faible",
               "/admin/clients", "/admin/marketing", "/admin/assistant"]
COMPARAISON = re.compile(r"(!=|<>|<=|>=|(?<![<>!])=(?!=)|<|>)")


def requetes_executees(pages: list[str], admin: bool) -> list:
    capturees = []

    def capturer(etat):
        capturees.append(etat.statement)

    event.listen(Session, "do_orm_execute", capturer)
    try:
        c = ClientTest(app)
        if admin:
            c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        for url in pages:
            assert c.get(url).status_code in (200, 404), url
    finally:
        event.remove(Session, "do_orm_execute", capturer)
    return capturees


def test_requetes_compatibles_avec_azure_sql():
    from app.models import Avis, Commande, DemandeContact, DemandeRetour, SessionLocal
    from sqlalchemy import select
    # Données pour que les pages « relation client » exécutent toutes leurs requêtes
    with SessionLocal() as s:
        cmd = s.scalar(select(Commande))
        if cmd is None:
            from app import services as S
            from app.auth import inscrire
            client = inscrire(s, "Awa Diop", "sql@test.sn", "771234567", "motdepasse1")
            S.ajouter_au_panier(s, "sid-sql", 1, 1)
            cmd = S.passer_commande(s, "sid-sql", client, "Sacré-Cœur 3, villa 12", "771234567", "wave")
        s.add_all([DemandeRetour(commande_id=cmd.id, produit_id=1, motif="Taille trop petite"),
                   Avis(client_id=cmd.client_id, produit_id=1, commande_id=cmd.id, note=5, commentaire="Parfait"),
                   DemandeContact(client_id=cmd.client_id, conversation="fil-sql", motif="Parler à un humain")])
        s.commit()

    requetes = requetes_executees(PAGES_PUBLIQUES, admin=False) + requetes_executees(PAGES_ADMIN, admin=True)
    assert len(requetes) > 20
    for requete in requetes:
        sql = str(requete.compile(dialect=mssql.dialect()))
        if "ORDER BY" in sql:
            tri = sql.rsplit("ORDER BY", 1)[1]
            tri = re.sub(r"CASE .*? END", "", tri, flags=re.S)      # CASE WHEN … est accepté par SQL Server
            assert not COMPARAISON.search(tri), f"Tri refusé par SQL Server : ORDER BY{tri}"
