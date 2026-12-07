"""Back-office : liste des clients et fiche client (données réelles, accès réservé, jamais de mot de passe)."""
from app import services as S
from app.auth import inscrire, supprimer_compte
from app.main import app
from app.models import SessionLocal
from tests.test_site import ClientTest


def client_avec_commandes(s, nom, email, telephone, nombre=1):
    c = inscrire(s, nom, email, telephone, "motdepasse1")
    commandes = []
    for i in range(nombre):
        S.ajouter_au_panier(s, f"sid-{email}-{i}", S.produit_par_slug(s, "miel-casamance").id, 1)
        commandes.append(S.passer_commande(s, f"sid-{email}-{i}", c, "Rue 11, près de la pharmacie", telephone, "livraison"))
    return c, commandes


def test_pages_clients_reservees_a_l_administrateur():
    with SessionLocal() as s:
        c = inscrire(s, "Mariama Ba", "reserve-admin@test.sn", "771112233", "motdepasse1")
        client_id = c.id
    with ClientTest(app) as visiteur:
        for chemin in ("/admin/comptes", f"/admin/comptes/{client_id}"):
            assert visiteur.get(chemin, follow_redirects=False).headers["location"] == "/admin/connexion"


def test_liste_des_clients_avec_chiffres_reels_et_recherche():
    with SessionLocal() as s:
        c, commandes = client_avec_commandes(s, "Ousmane Fall", "ousmane-liste@test.sn", "776543210", nombre=2)
        S.enregistrer_statut_commande(s, commandes[1], "annulee")   # une annulée : ne compte pas
        s.commit()
        attendu = commandes[0].total
        ligne = next(l for l in S.liste_clients(s, "ousmane-liste") if l["client"].id == c.id)
        assert (ligne["commandes"], ligne["depense"]) == (1, attendu)
        assert [l["client"].id for l in S.liste_clients(s, "76 54 32")] == [c.id]       # recherche par téléphone
        assert S.liste_clients(s, "personne-inconnue-xyz") == []
    with ClientTest(app) as admin:
        admin.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        page = admin.get("/admin/comptes?q=ousmane-liste").text
        assert "Ousmane Fall" in page and "ousmane-liste@test.sn" in page and "776543210" in page
        assert f'href="/admin/comptes/{c.id}"' in page
        assert "motdepasse1" not in page and c.mot_de_passe not in page


def test_fiche_client_coordonnees_commandes_sans_mot_de_passe():
    with SessionLocal() as s:
        c, commandes = client_avec_commandes(s, "Khady Diallo", "khady-fiche@test.sn", "781234567")
        client_id, numero, empreinte = c.id, commandes[0].numero, c.mot_de_passe
    with ClientTest(app) as admin:
        admin.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        fiche = admin.get(f"/admin/comptes/{client_id}").text
        assert "Khady Diallo" in fiche and 'href="mailto:khady-fiche@test.sn"' in fiche and "781234567" in fiche
        assert numero in fiche and "Rue 11, près de la pharmacie" in fiche
        assert empreinte not in fiche
        assert admin.get("/admin/comptes/999999").status_code == 404
        # Les commandes renvoient vers la fiche du client
        assert f'href="/admin/comptes/{client_id}"' in admin.get("/admin/commandes").text


def test_compte_supprime_signale_sans_donnees_personnelles():
    with SessionLocal() as s:
        c = inscrire(s, "Aminata Sy", "aminata-suppr@test.sn", "770001122", "motdepasse1")
        supprimer_compte(s, c, "motdepasse1")
        client_id = c.id
        assert next(l for l in S.liste_clients(s) if l["client"].id == client_id)["supprime"]
    with ClientTest(app) as admin:
        admin.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        fiche = admin.get(f"/admin/comptes/{client_id}").text
        assert "Compte supprimé" in fiche and "aminata-suppr@test.sn" not in fiche and "770001122" not in fiche
