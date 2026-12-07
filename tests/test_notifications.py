"""Notifications du client : suivi de commande, retours, avis, service client, favoris, sécurité."""
import re

from sqlalchemy import select

from app import services as S
from app.auth import changer_mot_de_passe, inscrire, supprimer_compte
from app.models import DemandeContact, DemandeRetour, Favori, Notification, SessionLocal
from tests.test_site import ClientTest
from app.main import app


def genres(s, client_id):
    return [n.genre for n in s.scalars(select(Notification).where(Notification.client_id == client_id)
                                         .order_by(Notification.id))]


def client_avec_commande(s, email, mode="wave"):
    c = inscrire(s, "Fatou Sow", email, "771234567", "motdepasse1")
    S.ajouter_au_panier(s, f"sid-{email}", S.produit_par_slug(s, "miel-casamance").id, 1)
    cmd = S.passer_commande(s, f"sid-{email}", c, "Sacré-Coeur 3, villa 12", "771234567", mode)
    return c, cmd


def test_chaque_etape_de_la_commande_est_notifiee_une_seule_fois():
    with SessionLocal() as s:
        c, cmd = client_avec_commande(s, "etapes@test.sn")
        for statut in ("preparee", "expediee", "expediee", "livree"):   # double clic de l'équipe sur « expédiée »
            S.enregistrer_statut_commande(s, cmd, statut)
            s.commit()
        assert genres(s, c.id) == ["bienvenue", "commandee", "preparee", "expediee", "livree"]
        assert [S.progression_commande(g) for g in genres(s, c.id)] == [None, 1, 2, 3, 4]
        assert S.nombre_notifications_non_lues(s, c.id) == 5


def test_annulation_notifiee_avec_le_ton_d_erreur():
    with SessionLocal() as s:
        c, cmd = client_avec_commande(s, "annule@test.sn")
        S.enregistrer_statut_commande(s, cmd, "annulee")
        S.enregistrer_statut_commande(s, cmd, "annulee")
        s.commit()
        assert genres(s, c.id).count("annulee") == 1
        assert S.GENRES_NOTIFICATION["annulee"][1] == "erreur"


def test_api_redige_la_progression_dans_la_langue_du_visiteur():
    with ClientTest(app) as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "api-notif@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567", "mode_paiement": "livraison"})
        donnees = c.get("/api/notifications").json()
        assert donnees["non_lues"] == 2
        commande = donnees["notifications"][0]
        assert commande["genre"] == "commandee" and commande["etape"] == 1
        assert commande["etapes"] == ["Commandée", "Préparée", "Expédiée", "Livrée"]
        assert re.fullmatch(r"Commande TM-\d{6} confirmée", commande["titre"])
        assert "à la livraison" in commande["texte"] and " F" in commande["texte"]   # montant mis en forme
        assert commande["lien"] == f"/compte/notifications/{commande['id']}"
        c.get("/langue/en")
        anglais = c.get("/api/notifications").json()["notifications"][0]
        assert anglais["titre"].startswith("Order TM-") and anglais["etapes"][2] == "Shipped"


def test_cloche_et_compteur_dans_l_en_tete_seulement_pour_un_client_connecte():
    with ClientTest(app) as c:
        assert "data-notifications" not in c.get("/").text
        assert c.get("/api/notifications").json() == {"non_lues": 0, "notifications": []}
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "cloche@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        accueil = c.get("/").text
        assert "data-notifications" in accueil and "notifications.js" in accueil
        assert re.search(r'data-compteur-notif\s*>1<', accueil)   # notification de bienvenue
        page = c.get("/compte/notifications").text
        assert "Bienvenue chez Teranga Market" in page and "BIENVENUE10" in page


def test_ouvrir_une_notification_la_marque_lue_et_mene_a_la_page():
    with ClientTest(app) as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "ouvrir@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567", "mode_paiement": "wave"})
        commande = c.get("/api/notifications").json()["notifications"][0]
        r = c.get(commande["lien"], follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/compte/commande/TM-")
        assert c.get("/api/notifications").json()["non_lues"] == 1
        assert c.post("/api/notifications/lues", json={}).json() == {"non_lues": 0}


def test_un_client_ne_touche_pas_aux_notifications_d_un_autre():
    with SessionLocal() as s:
        autre = inscrire(s, "Moussa Fall", "autre-notif@test.sn", "771234567", "motdepasse1")
        n_autre = s.scalar(select(Notification).where(Notification.client_id == autre.id))
        n_autre_id = n_autre.id
    with ClientTest(app) as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "moi-notif@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/api/notifications/lues", json={"ids": [n_autre_id]})
        assert c.get(f"/compte/notifications/{n_autre_id}", follow_redirects=False).headers["location"] == "/compte/notifications"
    with SessionLocal() as s:
        assert s.get(Notification, n_autre_id).lue is False
    with ClientTest(app) as anonyme:
        assert anonyme.post("/api/notifications/lues", json={}).status_code == 401


def test_admin_change_le_statut_et_le_client_est_prevenu():
    with SessionLocal() as s:
        c, cmd = client_avec_commande(s, "admin-notif@test.sn")
        numero, client_id = cmd.numero, c.id
    with ClientTest(app) as admin:
        admin.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        r = admin.post(f"/admin/commande/{numero}/statut", data={"statut": "expediee"}, follow_redirects=True)
        assert "Le client est prévenu" in r.text
    with SessionLocal() as s:
        assert genres(s, client_id)[-1] == "expediee"


def test_decision_de_retour_notifiee_avec_le_message_de_l_equipe():
    with SessionLocal() as s:
        c, cmd = client_avec_commande(s, "retour-notif@test.sn")
        S.enregistrer_statut_commande(s, cmd, "livree")
        s.commit()
        d = S.demander_retour(s, c.id, cmd.numero, S.produit_par_slug(s, "miel-casamance").id, "Pot abîmé à la livraison")
        retour_id, client_id = d.id, c.id
    with ClientTest(app) as admin:
        admin.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        admin.post(f"/admin/retour/{retour_id}", data={"decision": "acceptee", "nom": "Aminata",
                                                       "commentaire": "Le livreur passe demain."})
        admin.post(f"/admin/retour/{retour_id}", data={"decision": "refusee", "nom": "Aminata"})   # déjà traité
    with SessionLocal() as s:
        assert s.get(DemandeRetour, retour_id).statut == "acceptee"
        assert genres(s, client_id).count("retour_accepte") == 1 and "retour_refuse" not in genres(s, client_id)
    with ClientTest(app) as c:
        c.post("/compte/connexion", data={"email": "retour-notif@test.sn", "mot_de_passe": "motdepasse1"})
        retour = next(n for n in c.get("/api/notifications").json()["notifications"] if n["genre"] == "retour_accepte")
        assert "Miel" in retour["titre"] and "Le livreur passe demain." in retour["texte"]


def test_moderation_d_un_avis_notifiee():
    with SessionLocal() as s:
        c, cmd = client_avec_commande(s, "avis-notif@test.sn")
        S.enregistrer_statut_commande(s, cmd, "livree")
        s.commit()
        avis = S.ajouter_avis(s, c.id, S.produit_par_slug(s, "miel-casamance").id, 5, "Excellent miel, très parfumé")
        S.moderer_avis(s, avis.id, "valide")
        n = s.scalars(select(Notification).where(Notification.client_id == c.id)).all()[-1]
        assert n.genre == "avis_publie" and n.lien == "/produit/miel-casamance#avis-titre"


def test_reponse_du_service_client_notifiee():
    with SessionLocal() as s:
        c = inscrire(s, "Fatou Sow", "contact-notif@test.sn", "771234567", "motdepasse1")
        demande = DemandeContact(client_id=c.id, conversation="conv-test", motif="Où en est ma livraison ?")
        s.add(demande)
        s.commit()
        demande_id, client_id = demande.id, c.id
    with ClientTest(app) as admin:
        admin.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        admin.post(f"/admin/contact/{demande_id}", data={"reponse": "Votre colis part demain.", "statut": "traitee"})
    with SessionLocal() as s:
        assert genres(s, client_id)[-1] == "contact_reponse"


def test_favoris_prevenus_du_retour_en_stock_et_des_baisses_de_prix_sans_doublon():
    with SessionLocal() as s:
        c = inscrire(s, "Fatou Sow", "favori-notif@test.sn", "771234567", "motdepasse1")
        p = S.produit_par_slug(s, "miel-casamance")
        s.add(Favori(client_id=c.id, produit_id=p.id))
        s.commit()
        prix = p.prix
        S.administrer_produit(s, p.id, prix, 0, p.description, True)            # rupture : rien
        S.administrer_produit(s, p.id, prix, 12, p.description, True)           # retour en stock
        S.administrer_produit(s, p.id, prix, 0, p.description, True)
        S.administrer_produit(s, p.id, prix, 5, p.description, True)            # même jour : pas de doublon
        S.administrer_produit(s, p.id, prix - 500, 5, p.description, True)      # baisse de prix
        S.administrer_produit(s, p.id, prix + 1000, 5, p.description, True)     # hausse : rien
        assert genres(s, c.id) == ["bienvenue", "favori_stock", "favori_prix"]
        n = s.scalars(select(Notification).where(Notification.client_id == c.id)).all()[-1]
        assert '"ancien": %d' % prix in n.donnees and '"prix": %d' % (prix - 500) in n.donnees


def test_produit_hors_ligne_ne_declenche_aucune_notification():
    with SessionLocal() as s:
        c = inscrire(s, "Fatou Sow", "horsligne-notif@test.sn", "771234567", "motdepasse1")
        p = S.produit_par_slug(s, "miel-casamance")
        s.add(Favori(client_id=c.id, produit_id=p.id))
        s.commit()
        S.administrer_produit(s, p.id, p.prix - 500, p.stock, p.description, False)
        assert genres(s, c.id) == ["bienvenue"]


def test_changement_de_mot_de_passe_signale_et_suppression_du_compte_efface_tout():
    with SessionLocal() as s:
        c = inscrire(s, "Fatou Sow", "securite-notif@test.sn", "771234567", "motdepasse1")
        changer_mot_de_passe(s, c, "motdepasse1", "nouveaumotdepasse")
        assert genres(s, c.id) == ["bienvenue", "securite"]
        supprimer_compte(s, c, "nouveaumotdepasse")
        assert genres(s, c.id) == []


def test_bienvenue_sans_code_quand_l_offre_est_desactivee():
    from app.models import CodePromo
    with SessionLocal() as s:
        s.scalar(select(CodePromo).where(CodePromo.code == S.CODE_PROMO_ACCUEIL)).actif = False
        s.commit()
    with ClientTest(app) as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "sanscode@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        bienvenue = c.get("/api/notifications").json()["notifications"][0]
        assert bienvenue["genre"] == "bienvenue" and "BIENVENUE10" not in bienvenue["texte"]


def test_annulation_qui_remet_en_stock_previent_les_favoris():
    with SessionLocal() as s:
        p = S.produit_par_slug(s, "miel-casamance")
        fan = inscrire(s, "Aminata Ndiaye", "fan-stock@test.sn", "771234567", "motdepasse1")
        s.add(Favori(client_id=fan.id, produit_id=p.id)); s.commit()
        acheteur = inscrire(s, "Fatou Sow", "tout-le-stock@test.sn", "771234567", "motdepasse1")
        p.stock = 1; s.commit()
        S.ajouter_au_panier(s, "sid-tout-le-stock", p.id, 1)
        cmd = S.passer_commande(s, "sid-tout-le-stock", acheteur, "Sacré-Coeur 3, villa 12", "771234567", "wave")
        assert p.stock == 0
        S.enregistrer_statut_commande(s, cmd, "annulee"); s.commit()
        assert p.stock == 1
        assert "favori_stock" in genres(s, fan.id)
