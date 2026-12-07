"""Parcours du site : pages, panier, compte, paiement, back-office."""
import re

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import services as S
from app.main import app


class ClientTest(TestClient):
    def request(self, method, url, **kwargs):
        headers = dict(kwargs.get("headers") or {})
        if method.upper() == "POST" and "X-CSRF-Token" not in headers:
            jeton = re.search(r'name="csrf-token" content="([^"]+)"', self.get("/").text).group(1)
            headers["X-CSRF-Token"] = jeton
            if isinstance(kwargs.get("data"), dict):
                kwargs["data"] = {**kwargs["data"], "csrf_token": jeton}
            kwargs["headers"] = headers
        return super().request(method, url, **kwargs)


def client():
    return ClientTest(app)


def test_pages_publiques():
    with client() as c:
        for url in ["/", "/categorie/mode", "/categorie/sport?tri=prix_croissant", "/produit/huile-baobab",
                    "/recherche?q=sac", "/nouveautes", "/panier", "/compte/connexion", "/api/sante"]:
            assert c.get(url).status_code == 200, url
        assert c.get("/produit/inexistant").status_code == 404


def test_catalogue_compte_vingt_produits_par_categorie():
    from app.models import Categorie, Produit, SessionLocal
    with SessionLocal() as s:
        comptes = {
            categorie.slug: len(list(categorie.produits))
            for categorie in s.scalars(select(Categorie))
        }
    assert len(comptes) == 6
    assert all(nombre >= 20 for nombre in comptes.values()), comptes


def test_aucune_photo_partagee_entre_deux_produits():
    """Une même photo pour plusieurs produits montrerait au client autre chose que ce qu'il achète."""
    import hashlib
    from app.models import Produit, SessionLocal
    with SessionLocal() as s:
        images = [S.image_produit(p) for p in s.scalars(select(Produit))]
    photos = [i for i in images if i.startswith("/static/img/photos/")]
    assert len(set(photos)) == len(photos)
    contenus = [hashlib.md5((S.config.RACINE / "app" / i.lstrip("/")).read_bytes()).hexdigest() for i in photos]
    assert len(set(contenus)) == len(contenus)
    visuels = [i for i in images if not i.startswith("/static/img/photos/")]
    assert all(i.startswith("/static/img/visuels/") for i in visuels)
    assert all((S.config.RACINE / "app" / i.lstrip("/")).is_file() for i in images)


def test_cartes_produit_exposent_l_ajout_panier_ajax():
    with client() as c:
        page = c.get("/")
        assert page.status_code == 200
        assert 'class="carte-ajout" method="post" action="/panier/ajouter" data-panier-ajout' in page.text
        assert re.search(r"/static/js/panier\.js\?v=[0-9a-f]{10}", page.text)   # empreinte du contenu
        assert re.search(r'name="csrf_token" value="[^"]+"', page.text)


def test_langue_interface_et_session():
    with client() as c:
        r = c.get("/langue/en?retour=/compte/connexion", follow_redirects=True)
        assert r.status_code == 200
        assert '<html lang="en">' in r.text
        assert "I already have an account" in r.text
        assert "Forgot your password?" in r.text
        assert c.get("/").text.find("Recently viewed") == -1
        c.get("/langue/fr?retour=/", follow_redirects=True)
        assert '<html lang="fr">' in c.get("/compte/connexion").text


def test_accueil_vitrine_des_categories_avec_donnees_reelles():
    from app.models import SessionLocal
    with SessionLocal() as s:
        vitrine = S.vitrine_categories(s)
        for v in vitrine:
            en_vente = [p for p in v["categorie"].produits if p.en_ligne]
            assert v["nombre"] == len(en_vente)
            assert v["prix_min"] == min(p.prix for p in en_vente)
    with client() as c:
        accueil = c.get("/").text
        assert 'href="#categories"' in accueil and 'id="categories"' in accueil
        assert accueil.count('class="carte-categorie"') == len(vitrine)
        from app.main import fcfa
        for v in vitrine:
            assert f'dès {fcfa(v["prix_min"])}' in accueil               # prix d'entrée réel de chaque univers
        # Ni note, ni avis, ni témoignage sur l'accueil
        assert "★" not in accueil and "avis" not in accueil.lower()


def test_entete_et_menu_lateral_accessibles():
    with client() as c:
        page = c.get("/categorie/mode").text
        assert 'class="nav-lien" href="/nouveautes"' in page
        assert 'id="menu-mobile" role="dialog" aria-modal="true" aria-labelledby="menu-mobile-titre" hidden' in page
        assert 'id="ouvrir-menu" type="button" aria-controls="menu-mobile" aria-expanded="false"' in page
        assert page.count("data-compteur-panier") == 3   # en-tête, menu latéral et barre de navigation mobile
        assert 'aria-current="page"' in page.split('id="menu-mobile"', 1)[1].split("</nav>", 1)[0]


def test_produits_recents_limites_a_six_dans_la_session():
    with client() as c:
        slugs = ["huile-baobab", "robe-wax-adja", "batterie-externe-20000",
                 "lampe-solaire-led", "sac-cuir-ngor", "savon-noir-karite", "miel-casamance"]
        for slug in slugs:
            assert c.get(f"/produit/{slug}").status_code == 200
        accueil = c.get("/")
        assert "Récemment consultés" in accueil.text
        assert "Miel de Casamance" in accueil.text
        recent_home = accueil.text.split("Récemment consultés", 1)[1]
        assert "Huile de baobab" not in recent_home
        assert accueil.text.count('class="carte"') >= 6
        fiche = c.get("/produit/huile-baobab")
        assert "Récemment consultés" in fiche.text
        recent_fiche = fiche.text.split("Récemment consultés", 1)[1].split("</section>", 1)[0]
        assert "Huile de baobab" not in recent_fiche


def test_reinitialisation_sans_lien_a_l_ecran_par_defaut():
    """Sans envoi d'e-mail, afficher le lien laisserait n'importe qui prendre le compte d'un client."""
    from app.models import JetonReinitialisation, SessionLocal
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "reset@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "ancienpass"})
        r = c.post("/compte/mot-de-passe-oublie", data={"email": "reset@test.sn"})
        assert r.status_code == 200
        assert "/compte/reinitialiser?token=" not in r.text
        assert "service client" in r.text
    with SessionLocal() as s:
        assert s.scalar(select(JetonReinitialisation)) is None


def activer_courriels(monkeypatch):
    from app import config, courriels
    envois = []
    monkeypatch.setattr(config, "ACS_ENDPOINT", "https://teranga-test.communication.azure.com")
    monkeypatch.setattr(config, "EMAIL_EXPEDITEUR", "DoNotReply@test.azurecomm.net")
    monkeypatch.setattr(config, "SITE_URL", "https://teranga.example")
    monkeypatch.setattr(courriels, "envoyer_lien_reinitialisation", lambda *args: envois.append(args))
    return envois


def test_reinitialisation_par_email_lien_sur_l_adresse_officielle(monkeypatch):
    envois = activer_courriels(monkeypatch)
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "reset@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "ancienpass"})
        c.post("/compte/deconnexion")
        assert "Recevoir le lien" in c.get("/compte/mot-de-passe-oublie").text
        # Host falsifié : le lien de l'e-mail doit quand même pointer vers le vrai site
        r = c.post("/compte/mot-de-passe-oublie", data={"email": "Reset@test.sn"}, headers={"host": "pirate.example"})
        assert "Vérifiez votre boîte mail" in r.text and "Reset@test.sn" in r.text
        assert 'name="email"' not in r.text   # le formulaire laisse la place à la confirmation
        assert "/compte/reinitialiser?token=" not in r.text
        (adresse, nom, lien, langue), = envois
        assert (adresse, nom, langue) == ("reset@test.sn", "Awa Diop", "fr")
        assert lien.startswith("https://teranga.example/compte/reinitialiser?token=")
        jeton = lien.split("token=", 1)[1]
        r = c.post("/compte/reinitialiser", data={"token": jeton, "nouveau_mot_de_passe": "nouveaupass"},
                   follow_redirects=False)
        assert r.status_code == 303
        assert c.post("/compte/connexion", data={"email": "reset@test.sn", "mot_de_passe": "nouveaupass"},
                      follow_redirects=False).headers["location"] == "/compte"


def test_reinitialisation_par_email_ne_revele_pas_les_comptes_et_se_limite(monkeypatch):
    envois = activer_courriels(monkeypatch)
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "reset@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "ancienpass"})
        inconnu = c.post("/compte/mot-de-passe-oublie", data={"email": "personne@test.sn"}).text
        piege = c.post("/compte/mot-de-passe-oublie", data={"email": "<script>x</script>@test.sn"}).text
        assert "&lt;script&gt;x&lt;/script&gt;@test.sn" in piege and "<script>x</script>" not in piege
        assert "Vérifiez votre boîte mail" in inconnu and not envois
    for _ in range(4):
        with client() as c:   # nouveau navigateur : seule la limite par adresse joue
            r = c.post("/compte/mot-de-passe-oublie", data={"email": "reset@test.sn"})
            assert "Vérifiez votre boîte mail" in r.text
    assert len(envois) == 3   # au plus 3 e-mails par heure pour une même adresse


def test_envoi_email_en_echec_ne_casse_pas_la_page(monkeypatch):
    """Une panne d'Azure Communication Services est journalisée, jamais montrée au visiteur."""
    import sys
    import types
    from app import config, courriels

    class EmailClientEnPanne:
        def __init__(self, *args):
            pass

        def begin_send(self, message):
            assert "https://teranga.example/compte/reinitialiser?token=abc" in message["content"]["html"]
            raise RuntimeError("service indisponible")

    monkeypatch.setitem(sys.modules, "azure.communication.email",
                        types.SimpleNamespace(EmailClient=EmailClientEnPanne))
    monkeypatch.setattr(config, "ACS_ENDPOINT", "https://teranga-test.communication.azure.com")
    monkeypatch.setattr(config, "EMAIL_EXPEDITEUR", "DoNotReply@test.azurecomm.net")
    courriels.envoyer_lien_reinitialisation("awa@test.sn", "Awa <b>", "https://teranga.example/compte/reinitialiser?token=abc", "fr")


def test_reinitialisation_mot_de_passe_jeton_unique_et_expiration(monkeypatch):
    from app import config
    from app.models import JetonReinitialisation, SessionLocal
    monkeypatch.setattr(config, "LIEN_REINITIALISATION_A_L_ECRAN", True)
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "reset@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "ancienpass"})
        r = c.post("/compte/mot-de-passe-oublie", data={"email": "reset@test.sn"})
        assert r.status_code == 200
        assert "Lien de démonstration valable 30 minutes" in r.text
        lien = next(ligne.split('href="', 1)[1].split('"', 1)[0]
                    for ligne in r.text.splitlines() if 'href="/compte/reinitialiser?token=' in ligne)
        r = c.get(lien)
        assert "Nouveau mot de passe" in r.text
        r = c.post(lien, data={"token": lien.split("token=", 1)[1],
                               "nouveau_mot_de_passe": "nouveaupass"},
                   follow_redirects=False)
        assert r.status_code == 303
        assert c.post("/compte/connexion", data={"email": "reset@test.sn",
                                                 "mot_de_passe": "nouveaupass"},
                      follow_redirects=False).status_code == 303
        assert c.get(lien).status_code == 200
        assert "invalide ou expiré" in c.get(lien).text
        with SessionLocal() as s:
            assert s.scalar(select(JetonReinitialisation).where(JetonReinitialisation.utilise.is_(True)))


def test_favoris_visiteur_fusionnes_a_la_connexion():
    with client() as c:
        r = c.post("/favoris/basculer", data={"produit_id": 1, "retour": "/produit/robe-wax-adja"},
                   follow_redirects=False)
        assert r.status_code == 303
        assert 'aria-pressed="true"' in c.get("/produit/robe-wax-adja").text
        c.post("/compte/inscription", data={"nom": "Awa", "email": "favoris-site@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        assert c.get("/compte/favoris").status_code == 200
        assert "Robe wax Adja" in c.get("/compte/favoris").text


def test_favori_compte_se_retire():
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa", "email": "favoris-retire@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/favoris/basculer", data={"produit_id": 1, "retour": "/compte/favoris"})
        assert "Robe wax Adja" in c.get("/compte/favoris").text
        c.post("/favoris/basculer", data={"produit_id": 1, "retour": "/compte/favoris"})
        assert 'aria-pressed="true"' not in c.get("/compte/favoris").text


def test_cache_statiques_et_accessibilite_globale():
    with client() as c:
        statique = c.get("/static/css/style.css")
        assert statique.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert statique.headers["content-encoding"] == "gzip"
        assert "lien-contenu" in c.get("/").text
        assert 'id="contenu-principal"' in c.get("/").text
        assert "--espace-8" in statique.text
        assert "squelette-produit" in statique.text


def test_metadonnees_seo_accueil_categorie_produit():
    with client() as c:
        accueil = c.get("/")
        assert '<meta name="description"' in accueil.text
        assert 'property="og:title"' in accueil.text
        assert '<link rel="canonical" href="http://testserver/">' in accueil.text

        categorie = c.get("/categorie/mode?prix_min=10000")
        assert "<title>Mode | Teranga Market</title>" in categorie.text
        assert "prix_min=10000" not in categorie.text.split('<link rel="canonical"', 1)[1].split(">", 1)[0]

        produit = c.get("/produit/huile-baobab")
        assert '<meta property="og:type" content="product">' in produit.text
        assert '"@type": "Product"' in produit.text
        assert '"priceCurrency": "XOF"' in produit.text
        assert '"availability": "https://schema.org/InStock"' in produit.text


def test_sitemap_et_robots():
    with client() as c:
        sitemap = c.get("/sitemap.xml")
        assert sitemap.status_code == 200
        assert sitemap.headers["content-type"].startswith("application/xml")
        assert "http://testserver/produit/huile-baobab" in sitemap.text
        assert "http://testserver/categorie/mode" in sitemap.text
        robots = c.get("/robots.txt")
        assert robots.status_code == 200
        assert "Sitemap: http://testserver/sitemap.xml" in robots.text
        assert "Disallow: /admin" in robots.text


def test_pages_editoriales_et_404():
    with client() as c:
        for url, texte in [
            ("/livraison-retours", "Livraison et retours"),
            ("/informations/paiement", "Moyens acceptés"),
            ("/a-propos", "À propos de Teranga Market"),
            ("/mentions-legales", "Contenu de démonstration"),
            ("/conditions-generales-vente", "Conditions générales de vente"),
            ("/politique-confidentialite", "Politique de confidentialité"),
        ]:
            r = c.get(url)
            assert r.status_code == 200
            assert texte in r.text
        r = c.get("/page-qui-n-existe")
        assert r.status_code == 404
        assert "Cette page s&#39;est égarée" in r.text
        assert "/recherche" in r.text and "/categorie/mode" in r.text


def test_aucun_faux_formulaire_de_newsletter():
    """Aucun formulaire ne doit confirmer une inscription qui n'est enregistrée nulle part."""
    with client() as c:
        assert 'action="/newsletter"' not in c.get("/").text
        assert c.post("/newsletter", data={"email": "test@test.sn"}).status_code in (403, 404, 405)


def test_fiche_produit_affiche_les_informations_essentielles():
    with client() as c:
        r = c.get("/produit/huile-baobab")
        assert r.status_code == 200
        assert "Caractéristiques" in r.text
        assert "24 à 48 heures ouvrées" in r.text
        assert "espèces à la livraison" in r.text
        assert "7 jours après la livraison" in r.text
        assert "Vous aimerez aussi" in r.text
        assert 'data-quantite="-1"' in r.text
        assert 'data-quantite="1"' in r.text
        assert 'max="20"' in r.text


def test_avis_reserve_a_une_commande_livree_et_valide_par_admin():
    from app.models import Avis, Commande, SessionLocal
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "avis-site@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                  "mode_paiement": "livraison"})
        assert "Pas encore d’avis" in c.get("/produit/robe-wax-adja").text
        refuse = c.post("/avis", data={"produit_id": 1, "note": 5, "commentaire": "Très bien"},
                        follow_redirects=True)
        assert "après la livraison" in refuse.text
        with SessionLocal() as s:
            commande = s.scalar(select(Commande).where(Commande.client.has(email="avis-site@test.sn")))
            commande.statut = "livree"
            s.commit()
        fiche = c.get("/produit/robe-wax-adja")
        assert "Votre avis sur ce produit" in fiche.text
        c.post("/avis", data={"produit_id": 1, "note": 5, "commentaire": "Très bien"})
        assert "Très bien" not in c.get("/produit/robe-wax-adja").text
        with SessionLocal() as s:
            avis = s.scalar(select(Avis).where(Avis.produit_id == 1))
            avis_id = avis.id
        c.post("/compte/deconnexion")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        c.post(f"/admin/avis/{avis_id}", data={"statut": "valide"})
        fiche = c.get("/produit/robe-wax-adja")
        assert "Très bien" in fiche.text
        assert "Achat vérifié" in fiche.text


def test_avis_d_un_autre_client_refuse():
    from app.models import Commande, SessionLocal
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "avis-autre@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                  "mode_paiement": "livraison"})
        with SessionLocal() as s:
            commande = s.scalar(select(Commande).where(Commande.client.has(email="avis-autre@test.sn")))
            commande.statut = "livree"
            s.commit()
        c.post("/compte/deconnexion")
        c.post("/compte/inscription", data={"nom": "Moussa Fall", "email": "avis-sans-achat@test.sn",
                                            "telephone": "771234568", "mot_de_passe": "motdepasse1"})
        r = c.post("/avis", data={"produit_id": 1, "note": 1, "commentaire": "Faux"},
                   follow_redirects=True)
        assert "après la livraison" in r.text


def test_api_ajout_panier_retourne_panier_recalcule():
    with client() as c:
        r = c.post("/api/panier/ajouter", data={"produit_id": 1, "quantite": 2})
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True
        assert data["nombre"] == 2
        assert data["total"] == 2 * 24500
        assert data["articles"][0]["prix_unitaire"] == 24500


def test_api_ajout_panier_refuse_stock_insuffisant():
    with client() as c:
        r = c.post("/api/panier/ajouter", data={"produit_id": 1, "quantite": 20})
        assert r.status_code == 400
        assert r.json()["ok"] is False
        assert "Stock insuffisant" in r.json()["erreur"]


def test_api_mini_panier_modifie_et_retire_un_article():
    with client() as c:
        c.post("/api/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        r = c.post("/api/panier/modifier", data={"produit_id": 1, "quantite": 3})
        assert r.status_code == 200
        assert r.json()["nombre"] == 3 and r.json()["total"] == 3 * 24500   # prix relu en base
        r = c.post("/api/panier/modifier", data={"produit_id": 1, "quantite": 0})
        assert r.json()["nombre"] == 0 and r.json()["articles"] == []
        r = c.post("/api/panier/modifier", data={"produit_id": 1, "quantite": 1})
        assert r.status_code == 400 and r.json()["ok"] is False


def test_api_favori_bascule_sans_rechargement():
    with client() as c:
        assert c.post("/api/favoris/basculer", data={"produit_id": 1}).json() == {"ok": True, "actif": True, "nombre": 1}
        page = c.get("/produit/robe-wax-adja").text
        assert 'aria-pressed="true"' in page
        assert 'data-compteur-favoris >1</span>' in page   # pastille du cœur dans l'en-tête
        assert c.post("/api/favoris/basculer", data={"produit_id": 2}).json()["nombre"] == 2
        assert c.post("/api/favoris/basculer", data={"produit_id": 1}).json() == {"ok": True, "actif": False, "nombre": 1}
        c.post("/api/favoris/basculer", data={"produit_id": 2})
        assert 'data-compteur-favoris hidden>0</span>' in c.get("/").text
        assert c.post("/api/favoris/basculer", data={"produit_id": 999999}).status_code == 404


def test_paiement_propose_l_adresse_de_la_derniere_commande():
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "adresse@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        assert "Adresse de votre dernière commande" not in c.get("/paiement").text
        c.post("/paiement", data={"adresse": "Point E, rue 4, près de la pharmacie", "telephone": "77 123 45 67",
                                  "mode_paiement": "livraison"})
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        r = c.get("/paiement")
        assert "Point E, rue 4, près de la pharmacie</textarea>" in r.text
        assert "Adresse de votre dernière commande" in r.text


def test_barre_d_etapes_du_tunnel_d_achat():
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        panier = c.get("/panier").text
        assert all(f'data-etape="{n}"' in panier for n in (1, 2, 3, 4))
        assert 'class="etape actif" data-etape="1"' in panier
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "etapes@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        paiement = c.get("/paiement").text
        assert 'class="etape fait" data-etape="1"' in paiement and 'class="etape actif" data-etape="2"' in paiement
        assert '<a href="/panier">Panier</a>' in paiement
        r = c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                      "mode_paiement": "livraison"}, follow_redirects=True)
        assert 'class="etape fait" data-etape="4"' in r.text
        assert "au livreur, en espèces." in r.text


def test_messages_precis_du_panier_et_du_code_promo():
    with client() as c:
        r = c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1, "retour": "/panier"}, follow_redirects=True)
        assert "« Robe wax Adja » a été ajouté à votre panier." in r.text
        r = c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 20, "retour": "/panier"}, follow_redirects=True)
        assert "Stock insuffisant" in r.text and "Votre panier n&#39;a pas été modifié." in r.text
        r = c.post("/panier/code", data={"code": "BIENVENUE10"}, follow_redirects=True)
        assert "Code BIENVENUE10 appliqué : 2\u202f450\u00a0F de remise sur votre commande." in r.text
        r = c.post("/panier/code", data={"code": ""}, follow_redirects=True)
        assert "Le code BIENVENUE10 a été retiré de votre panier." in r.text
        r = c.post("/panier/modifier", data={"produit_id": 1, "quantite": 0}, follow_redirects=True)
        assert "« Robe wax Adja » a été retiré de votre panier." in r.text
        assert c.get("/api/panier").json()["nombre"] == 0


def test_paiement_refuse_conserve_la_saisie_et_rassure():
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "refus@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        r = c.post("/paiement", data={"adresse": "Point E, rue 4", "telephone": "12",
                                      "mode_paiement": "orange_money"}, follow_redirects=True)
        assert "aucun paiement n&#39;a été effectué" in r.text
        assert "Point E, rue 4</textarea>" in r.text and 'value="12"' in r.text
        assert 'value="orange_money" checked' in r.text


def test_paiement_affiche_etapes_validation_et_recapitulatif():
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "paiement@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        r = c.get("/paiement")
        assert r.status_code == 200
        assert all(etape in r.text for etape in ("Panier", "Livraison", "Paiement", "Confirmation"))
        assert 'minlength="8"' in r.text
        assert 'pattern="(\\s*[0-9]){9}\\s*"' in r.text   # 9 chiffres, espaces acceptés
        assert "Batterie" not in r.text
        assert "Beurre de karité pur 250 g" in r.text
        assert "Paiement à la livraison" in r.text


def test_confirmation_affiche_prochaines_etapes():
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "confirmation@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        r = c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                      "mode_paiement": "livraison"}, follow_redirects=True)
        assert "Merci, votre commande est confirmée." in r.text
        assert "Et maintenant ?" in r.text
        assert "La livraison intervient sous 24 à 48 heures ouvrées." in r.text


def test_demande_contact_visible_dans_compte_et_repondue_par_admin():
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "contact-site@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        from app.models import Client, DemandeContact, SessionLocal
        with SessionLocal() as s:
            client_id = s.scalar(select(Client.id).where(Client.email == "contact-site@test.sn"))
            demande = DemandeContact(client_id=client_id, conversation="site-conv",
                                     motif="La cliente demande à parler à un humain.")
            s.add(demande)
            s.commit()
            demande_id = demande.id
        assert "Mes demandes de contact" in c.get("/compte").text
        c.post("/compte/deconnexion")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        admin = c.get("/admin/clients")
        assert "Demandes de contact" in admin.text
        assert "La cliente demande à parler à un humain." in admin.text
        r = c.post(f"/admin/contact/{demande_id}", data={"reponse": "Bonjour, nous allons vous aider.",
                                                         "statut": "traitee"}, follow_redirects=True)
        assert r.status_code == 200
        assert "Bonjour, nous allons vous aider." in r.text
        c.post("/admin/deconnexion")
        c.post("/compte/connexion", data={"email": "contact-site@test.sn",
                                          "mot_de_passe": "motdepasse1"})
        assert "Bonjour, nous allons vous aider." in c.get("/compte").text


def test_fil_conversation_humaine_visible_par_admin_et_client():
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "fil@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        from app.models import Client, Conversation, DemandeContact, SessionLocal
        with SessionLocal() as s:
            client_obj = s.scalar(select(Client).where(Client.email == "fil@test.sn"))
            s.add_all([
                Conversation(conversation="fil-client", role="user", contenu="Je souhaite parler à un humain."),
                Conversation(conversation="fil-client", role="assistant", contenu="Je transmets votre demande."),
                DemandeContact(client_id=client_obj.id, conversation="fil-client",
                               motif="Le client souhaite parler à un humain."),
            ])
            s.commit()
        c.post("/compte/deconnexion")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        assert "Je souhaite parler à un humain." in c.get("/admin/clients").text
        r = c.post("/admin/conversation/fil-client/message",
                   data={"message": "Bonjour, je prends votre demande en charge.",
                         "statut": "traitee"}, follow_redirects=True)
        assert r.status_code == 200
        assert "Bonjour, je prends votre demande en charge." in r.text
        c.post("/admin/deconnexion")
        c.post("/compte/connexion", data={"email": "fil@test.sn", "mot_de_passe": "motdepasse1"})
        compte = c.get("/compte")
        assert "Fil de discussion" in compte.text
        assert "Bonjour, je prends votre demande en charge." in compte.text


def test_filtres_categorie_dans_url():
    with client() as c:
        r = c.get("/categorie/mode?prix_min=12000&prix_max=20000&en_stock=1")
        assert r.status_code == 200
        assert "résultats" in r.text
        assert r.text.count('<article class="carte">') >= 2
        assert "À partir de 12\u202f000 F" in r.text
        assert "Jusqu&#39;à 20\u202f000 F" in r.text
        assert "En stock uniquement" in r.text
        assert "Chemise en lin Baye" in r.text
        assert "Sandales en cuir Touba" in r.text
        assert r.text.count('href="/produit/robe-wax-adja"') == 1

        r = c.get("/categorie/mode?nouveautes=1")
        assert "résultats" in r.text
        assert r.text.count('<article class="carte">') >= 2
        assert "Nouveautés" in r.text
        assert "Robe wax Adja" in r.text
        assert "Grand boubou brodé" in r.text
        assert 'href="/produit/chemise-lin-baye"' not in r.text


def test_parcours_achat_complet():
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 2})
        assert c.get("/paiement", follow_redirects=False).headers["location"].startswith("/compte/connexion")
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "awa@test.sn", "telephone": "771234567",
                                            "mot_de_passe": "motdepasse1"})
        c.post("/panier/code", data={"code": "BIENVENUE10"})
        r = c.post("/paiement", data={"adresse": "Sacré-Coeur 3, villa 12", "telephone": "771234567",
                                      "mode_paiement": "orange_money"}, follow_redirects=True)
        assert "Merci, votre commande est confirmée" in r.text and "BIENVENUE10" in r.text
        assert "TM-" in c.get("/compte").text


def test_detail_commande_affiche_la_frise_et_historique_admin():
    from app.models import Commande, HistoriqueStatutCommande, SessionLocal
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 7, "quantite": 1})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "frise@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                  "mode_paiement": "livraison"})
        with SessionLocal() as s:
            commande = s.scalar(select(Commande).where(Commande.client.has(email="frise@test.sn")))
            numero = commande.numero
            commande_id = commande.id
        c.post("/compte/deconnexion")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        c.post(f"/admin/commande/{numero}/statut", data={"statut": "expediee"})
        c.post(f"/admin/commande/{numero}/statut", data={"statut": "livree"})
        with SessionLocal() as s:
            statuts = [h.statut for h in s.scalars(select(HistoriqueStatutCommande)
                                                    .where(HistoriqueStatutCommande.commande_id == commande_id)
                                                    .order_by(HistoriqueStatutCommande.id))]
            assert statuts == ["commandee", "expediee", "livree"]
        c.post("/compte/connexion", data={"email": "frise@test.sn", "mot_de_passe": "motdepasse1"})
        fiche = c.get(f"/compte/commande/{numero}")
        assert all(texte in fiche.text for texte in ("Commandée", "Préparée", "Expédiée", "Livrée"))
        # Commande livrée sans étape « préparée » enregistrée : l'étape est franchie, plus rien n'est « à venir ».
        assert "Étape franchie" in fiche.text and "À venir" not in fiche.text
        assert "Suivi de la commande" in fiche.text


def test_mot_de_passe_trop_court():
    with client() as c:
        r = c.post("/compte/inscription", data={"nom": "Awa", "email": "a@b.sn", "mot_de_passe": "court"},
                   follow_redirects=True)
        assert "8 caractères" in r.text


def test_back_office_protege_et_retours():
    with client() as c:
        assert c.get("/admin", follow_redirects=False).status_code == 303
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        assert "Back-office" in c.get("/admin").text


def test_back_office_affiche_dashboard_ventes_stock_et_assistant(monkeypatch):
    from app import traces
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 2})
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "dashboard@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                  "mode_paiement": "wave"})
        traces.ecrire("dashboard-conv", "message_client")
        traces.ecrire("dashboard-conv", "routage", agent="teranga-conseiller")
        traces.ecrire("dashboard-conv", "reponse", duree_ms=120)
        traces.ecrire("dashboard-conv-2", "erreur", erreur="test")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        tableau = c.get("/admin")
        assert tableau.status_code == 200
        assert "Vue d'ensemble" in tableau.text
        assert "CA aujourd'hui" in tableau.text
        assert "Panier moyen" in tableau.text
        assert "Robe wax Adja" in tableau.text            # meilleures ventes
        assert "Ventes des 30 derniers jours" in tableau.text
        assert "graphique-ventes" in tableau.text
        assert "commande à préparer" in tableau.text   # la commande payée est à préparer (accord au singulier)
        assistant = c.get("/admin/assistant")
        assert assistant.status_code == 200
        assert "Conversations" in assistant.text
        assert "teranga-conseiller" in assistant.text
        assert "Temps moyen" in assistant.text
        assert "Erreur" in assistant.text


def test_back_office_gerere_produits_codes_promo_et_export_csv():
    from app.models import CodePromo, Produit, SessionLocal
    with client() as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        assert "Nouveau produit" in c.get("/admin/catalogue").text
        assert "Nouveau code" in c.get("/admin/marketing").text
        r = c.post("/admin/produit/1", data={"prix": 26000, "stock": 3,
                                             "description": "Description modifiée.",
                                             "en_ligne": "true"}, follow_redirects=True)
        assert r.status_code == 200
        with SessionLocal() as s:
            produit = s.get(Produit, 1)
            assert produit.prix == 26000 and produit.stock == 3
        c.post("/admin/code-promo", data={"code": "TEST20", "pourcentage": 20,
                                          "montant": 0, "minimum": 10000, "actif": "true"})
        with SessionLocal() as s:
            promo = s.scalar(select(CodePromo).where(CodePromo.code == "TEST20"))
            assert promo and promo.actif and promo.pourcentage == 20
        export = c.get("/admin/commandes.csv")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("text/csv")
        assert "numero,date,client,email,statut,total,mode_paiement" in export.text


def test_export_csv_neutralise_les_formules_excel():
    from app.auth import inscrire
    from app.models import SessionLocal
    with SessionLocal() as s:
        piege = inscrire(s, "=HYPERLINK(\"http://piege.example\")", "formule@test.sn", "771234567", "motdepasse1")
        S.ajouter_au_panier(s, "sid-formule", S.produit_par_slug(s, "miel-casamance").id, 1)
        S.passer_commande(s, "sid-formule", piege, "Sacré-Coeur 3, villa 12", "771234567", "wave")
    with client() as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        export = c.get("/admin/commandes.csv").text
        assert "'=HYPERLINK" in export and ",=HYPERLINK" not in export


def test_back_office_refuse_une_transition_de_statut_impossible():
    from app.auth import inscrire
    from app.models import Commande, SessionLocal
    with SessionLocal() as s:
        acheteur = inscrire(s, "Awa Diop", "transition-admin@test.sn", "771234567", "motdepasse1")
        S.ajouter_au_panier(s, "sid-transition", S.produit_par_slug(s, "miel-casamance").id, 1)
        numero = S.passer_commande(s, "sid-transition", acheteur, "Sacré-Coeur 3, villa 12", "771234567", "wave").numero
    with client() as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        c.post(f"/admin/commande/{numero}/statut", data={"statut": "livree"})
        r = c.post(f"/admin/commande/{numero}/statut", data={"statut": "annulee"}, follow_redirects=True)
        assert "ne peut pas passer" in r.text
        page = c.get("/admin/commandes").text
        assert f'id="statut-{numero}" name="statut" disabled' in page
    with SessionLocal() as s:
        assert s.scalar(select(Commande.statut).where(Commande.numero == numero)) == "livree"


def test_regles_admin_refusent_promo_invalide_et_produit_hors_ligne():
    from app.models import Produit, SessionLocal
    with client() as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        c.post("/admin/produit/1", data={"prix": 24500, "stock": 14,
                                         "description": "Description valide."})
        with SessionLocal() as s:
            assert s.get(Produit, 1).en_ligne is False
        assert c.get("/produit/robe-wax-adja").status_code == 404
        r = c.post("/admin/code-promo", data={"code": "MAUVAIS", "pourcentage": 10,
                                              "montant": 500, "minimum": 0}, follow_redirects=True)
        assert "Choisissez un pourcentage ou un montant" in r.text


def test_securite_csrf_en_tetes_et_cookie_https():
    brut = TestClient(app)
    assert brut.get("/compte/connexion").status_code == 200
    assert brut.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1}).status_code == 403
    reponse = TestClient(app, base_url="https://testserver").get("/")
    assert reponse.headers["content-security-policy"].startswith("default-src 'self'")
    assert reponse.headers["x-frame-options"] == "DENY"
    assert reponse.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert any("Secure" in cookie for cookie in reponse.headers.get_list("set-cookie"))


def test_limite_messages_assistant_par_session():
    brut = TestClient(app)
    jeton = re.search(r'name="csrf-token" content="([^"]+)"', brut.get("/").text).group(1)
    for _ in range(20):
        assert brut.post("/api/assistant", json={"message": "bonjour"},
                         headers={"X-CSRF-Token": jeton}).status_code == 200
    reponse = brut.post("/api/assistant", json={"message": "encore"},
                        headers={"X-CSRF-Token": jeton})
    assert reponse.status_code == 429
    assert "20 messages par minute" in reponse.json()["reponse"]


def test_limites_tentatives_connexion_compte_et_admin():
    brut = TestClient(app)
    jeton = re.search(r'name="csrf-token" content="([^"]+)"', brut.get("/").text).group(1)
    for _ in range(5):
        brut.post("/compte/connexion", data={"email": "x@test.sn", "mot_de_passe": "incorrect",
                                             "csrf_token": jeton})
    assert brut.post("/compte/connexion", data={"email": "x@test.sn", "mot_de_passe": "incorrect",
                                                "csrf_token": jeton},
                     follow_redirects=False).status_code == 303
    for _ in range(5):
        brut.post("/admin/connexion", data={"mot_de_passe": "incorrect", "csrf_token": jeton})
    reponse = brut.post("/admin/connexion", data={"mot_de_passe": "incorrect", "csrf_token": jeton},
                        follow_redirects=False)
    assert reponse.status_code == 303
    assert "Trop de tentatives" in brut.get("/admin/connexion").text


def test_assistant_hors_ligne():
    with client() as c:
        r = c.post("/api/assistant", json={"message": "une batterie pour les coupures"}).json()
        assert r["agent"] == "teranga-conseiller" and r["produits"][0]["nom"].startswith("Batterie")
        r = c.post("/api/assistant", json={"message": "ajoute la lampe solaire au panier"}).json()
        assert r["panier_modifie"] and r["nb_panier"] == 1
        r = c.post("/api/assistant", json={"message": "où en est ma commande ?"}).json()
        assert "Connectez-vous" in r["reponse"]


def test_assistant_valide_les_entrees():
    with client() as c:
        assert c.post("/api/assistant", json={"message": ""}).status_code == 422
        assert c.post("/api/assistant", json={"message": "x", "image": "data:text/html;base64,AAAA"}).status_code == 422


def test_assistant_flux_sse():
    with client() as c:
        r = c.post("/api/assistant/flux", json={"message": "une batterie pour les coupures"})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert "event" not in r.text
        assert '"type": "delta"' in r.text
        assert '"type": "meta"' in r.text
        assert '"type": "done"' in r.text
        assert "Batterie" in r.text


@pytest.mark.parametrize("cible", ["//exemple.com", "/\\exemple.com", "https://exemple.com"])
def test_aucune_redirection_vers_un_autre_site(cible):
    with client() as c:
        r = c.get(f"/langue/fr?retour={cible}", follow_redirects=False)
        assert r.headers["location"] == "/"
        r = c.post("/panier/ajouter", data={"produit_id": 1, "retour": cible}, follow_redirects=False)
        assert r.headers["location"] == "/panier"
        r = c.post("/favoris/basculer", data={"produit_id": 1, "retour": cible}, follow_redirects=False)
        assert r.headers["location"] == "/"


def test_produit_retire_absent_des_pages_publiques():
    from app.models import Produit, SessionLocal
    with SessionLocal() as s:
        p = s.scalar(select(Produit).where(Produit.nouveaute))
        slug, nom = p.slug, p.nom
        p.en_ligne = False
        s.commit()
    with client() as c:
        assert c.get(f"/produit/{slug}").status_code == 404
        assert nom not in c.get("/nouveautes").text
        r = c.post("/api/panier/ajouter", data={"produit_id": p.id})
        assert r.status_code == 400


def test_etat_du_back_office_reflete_la_configuration():
    with client() as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        page = c.get("/admin").text
        assert "Base de données joignable" in page
        assert "mode démonstration (hors ligne)" in page
        assert "Système opérationnel" not in page


def test_limite_de_connexion_resiste_au_changement_de_cookie():
    """Un attaquant qui efface ses cookies à chaque essai reste bloqué sur le compte visé."""
    from app.models import SessionLocal, TentativeLimitee
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "cible@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "bonmotdepasse"})
    for _ in range(5):
        with client() as attaquant:      # nouveau client = nouveau cookie
            attaquant.post("/compte/connexion", data={"email": "cible@test.sn", "mot_de_passe": "faux"})
    with client() as attaquant:
        r = attaquant.post("/compte/connexion", data={"email": "cible@test.sn",
                                                      "mot_de_passe": "bonmotdepasse"})
        assert "Trop de tentatives" in r.text
        assert attaquant.get("/compte", follow_redirects=False).headers["location"] == "/compte/connexion"
    with SessionLocal() as s:              # l'e-mail n'est jamais stocké en clair
        assert all("cible@test.sn" not in t.cle for t in s.scalars(select(TentativeLimitee)))


def test_connexion_reussie_remet_le_compteur_a_zero():
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "awa@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "bonmotdepasse"})
        c.post("/compte/deconnexion")
        for _ in range(3):
            c.post("/compte/connexion", data={"email": "awa@test.sn", "mot_de_passe": "faux"})
        r = c.post("/compte/connexion", data={"email": "awa@test.sn", "mot_de_passe": "bonmotdepasse"},
                   follow_redirects=False)
        assert r.headers["location"] == "/compte"
    from app.models import SessionLocal, TentativeLimitee
    with SessionLocal() as s:
        assert s.scalar(select(TentativeLimitee).where(TentativeLimitee.cle.like("connexion:%"))) is None


def test_limite_admin_resiste_au_changement_de_cookie():
    for _ in range(10):
        with client() as attaquant:
            attaquant.post("/admin/connexion", data={"mot_de_passe": "faux"})
    with client() as c:
        r = c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        assert "Trop de tentatives" in r.text
        assert c.get("/admin", follow_redirects=False).status_code == 303


def test_plafond_global_de_l_assistant(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "MESSAGES_ASSISTANT_PAR_MINUTE", 3)
    codes = []
    for _ in range(4):
        with client() as robot:            # cookie neuf à chaque message
            codes.append(robot.post("/api/assistant", json={"message": "bonjour"}).status_code)
    assert codes == [200, 200, 200, 429]


def test_polices_hebergees_sur_le_site():
    with client() as c:
        r = c.get("/")
        assert "fonts.googleapis.com" not in r.text and "fonts.gstatic.com" not in r.text
        assert "fonts.g" not in r.headers["content-security-policy"]
        css = c.get("/static/fonts/polices.css").text
        for fichier in re.findall(r"url\((/static/fonts/[^)]+)\)", css):
            assert c.get(fichier).status_code == 200, fichier


def test_sections_du_back_office():
    """Chaque section a sa page, protégée, et les enregistrements reviennent à la bonne section."""
    sections = ["/admin", "/admin/commandes", "/admin/catalogue", "/admin/clients", "/admin/marketing", "/admin/assistant"]
    with client() as c:
        for url in sections:
            assert c.get(url, follow_redirects=False).status_code == 303, url
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        for url in sections:
            page = c.get(url)
            assert page.status_code == 200, url
            assert 'aria-current="page"' in page.text, url
        r = c.post("/admin/produit/1", data={"prix": 25000, "stock": 9, "description": "Robe en wax.",
                                             "en_ligne": "true"},
                   headers={"referer": "http://testserver/admin/catalogue?q=robe"}, follow_redirects=False)
        assert r.headers["location"] == "/admin/catalogue?q=robe"
        r = c.post("/admin/produit/1", data={"prix": 25000, "stock": 9, "description": "Robe en wax.",
                                             "en_ligne": "true"},
                   headers={"referer": "https://ailleurs.example/admin/catalogue"}, follow_redirects=False)
        assert r.headers["location"] == "/admin/catalogue"


def test_catalogue_admin_recherche_et_filtres():
    from app.models import Produit, SessionLocal
    with SessionLocal() as s:
        s.get(Produit, 1).stock = 2
        s.commit()
    with client() as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        r = c.get("/admin/catalogue?q=robe wax")
        assert "Robe wax Adja" in r.text and "Miel de Casamance" not in r.text
        assert "Robe wax Adja" in c.get("/admin/catalogue?filtre=stock_faible").text
        assert "Miel de Casamance" not in c.get("/admin/catalogue?filtre=stock_faible").text
        assert "Miel de Casamance" in c.get("/admin/catalogue?categorie=epicerie").text
        assert "Robe wax Adja" not in c.get("/admin/catalogue?categorie=epicerie").text


def test_commandes_admin_filtre_a_preparer():
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "filtre@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        r = c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567",
                                      "mode_paiement": "wave"}, follow_redirects=False)
        numero = r.headers["location"].split("/")[-1].split("?")[0]
        c.post("/compte/deconnexion")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        assert numero in c.get("/admin/commandes?statut=a_preparer").text
        assert numero not in c.get("/admin/commandes?statut=livree").text
        c.post(f"/admin/commande/{numero}/statut", data={"statut": "livree"})
        assert numero in c.get("/admin/commandes?statut=livree").text


def test_messages_de_l_ia_jamais_presentes_comme_un_humain():
    """Le client doit savoir s'il lit une réponse de l'assistant virtuel ou d'un conseiller."""
    from app.models import Client, Conversation, DemandeContact, SessionLocal
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "ia@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        with SessionLocal() as s:
            cid = s.scalar(select(Client.id).where(Client.email == "ia@test.sn"))
            s.add_all([Conversation(conversation="fil-ia", role="user", contenu="Question du client"),
                       Conversation(conversation="fil-ia", role="assistant", contenu="Réponse automatique"),
                       Conversation(conversation="fil-ia", role="human", contenu="Réponse du conseiller"),
                       DemandeContact(client_id=cid, conversation="fil-ia", motif="Parler à un humain")])
            s.commit()
        page = c.get("/compte").text
        assert re.search(r"Assistant virtuel</b>\s*<span>Réponse automatique", page)
        assert re.search(r"Conseiller Teranga Market</b>\s*<span>Réponse du conseiller", page)


def test_page_404_aux_couleurs_de_la_boutique():
    with client() as c:
        r = c.get("/cette-page-n-existe-pas")
        assert r.status_code == 404
        assert "Cette page s&#39;est égarée" in r.text
        assert 'action="/recherche"' in r.text                       # barre de recherche
        for slug in ("mode", "beaute", "maison", "electronique", "epicerie", "sport"):
            assert f'href="/categorie/{slug}"' in r.text             # liens vers les catégories
        assert "/static/css/style.css" in r.text                        # charte graphique du site
        assert f"© {__import__('datetime').date.today().year}" in r.text   # contexte complet du site
        assert c.get("/produit/inexistant").status_code == 404
        api = c.get("/api/inexistant")
        assert api.status_code == 404 and api.json() == {"detail": "Ressource introuvable."}


def test_page_404_meme_sans_base(monkeypatch):
    from app import main
    monkeypatch.setattr(main.S, "categories", lambda s: (_ for _ in ()).throw(RuntimeError("base")))
    r = TestClient(app, raise_server_exceptions=False).get("/introuvable")
    assert r.status_code == 404
    assert "Teranga Market" in r.text


def test_page_500_rassurante_sans_detail_technique(monkeypatch):
    from app import main
    def panne(*_a, **_k):
        raise RuntimeError("secret interne : mot de passe=xyz")
    monkeypatch.setattr(main, "politiques_sections", panne)
    brut = TestClient(app, raise_server_exceptions=False)
    r = brut.get("/livraison-retours")
    assert r.status_code == 500
    assert "Un incident technique" in r.text
    assert "Votre panier et votre compte sont conservés" in r.text
    assert re.search(r"<code>[0-9A-F]{8}</code>", r.text)            # référence pour le support
    assert "secret interne" not in r.text and "RuntimeError" not in r.text and "Traceback" not in r.text
    assert "/static/fonts/polices.css" in r.text                      # charte : polices de la boutique


def cartes(html: str) -> list[str]:
    return re.findall(r'<a class="carte-lien" href="/produit/([^"]+)"', html)


def test_filtres_appliques_en_base_pour_categorie_et_recherche():
    from app.models import Produit, SessionLocal
    with SessionLocal() as s:
        prix = {p.slug: p for p in s.scalars(select(Produit))}
        prix["robe-wax-adja"].stock = 0
        s.commit()
        prix = {slug: (p.prix, p.stock, p.nouveaute) for slug, p in prix.items()}
    with client() as c:
        # Catégorie : chaque produit affiché respecte tous les filtres
        r = c.get("/categorie/mode?prix_min=10000&prix_max=30000&en_stock=1")
        affiches = cartes(r.text)
        assert affiches and all(10000 <= prix[p][0] <= 30000 and prix[p][1] > 0 for p in affiches)
        assert "robe-wax-adja" not in affiches                     # épuisée
        assert f"<strong>{len(affiches)}</strong> résultat" in r.text
        # Recherche : mêmes filtres, mot-clé conservé
        r = c.get("/recherche?q=wax&prix_max=20000&nouveautes=1")
        affiches = cartes(r.text)
        assert all(prix[p][0] <= 20000 and prix[p][2] for p in affiches)
        assert 'name="q" value="wax"' in r.text and "Nouveautés" in r.text


def test_retirer_un_filtre_conserve_les_autres():
    with client() as c:
        r = c.get("/recherche?q=wax&prix_min=5000&prix_max=30000&en_stock=1&nouveautes=1&tri=prix_croissant")
        liens = dict(re.findall(r'<a class="filtre-etiquette" href="([^"]+)">([^<]+)', r.text))
        liens = {libelle.strip(): url.replace("&amp;", "&") for url, libelle in liens.items()}
        assert liens["À partir de 5\u202f000 F"] == "/recherche?q=wax&prix_max=30000&en_stock=1&nouveautes=1&tri=prix_croissant"
        assert liens["En stock uniquement"] == "/recherche?q=wax&prix_min=5000&prix_max=30000&nouveautes=1&tri=prix_croissant"
        assert 'href="/recherche?q=wax&amp;tri=prix_croissant">Tout effacer' in r.text
        r = c.get("/categorie/maison?en_stock=1")
        assert 'href="/categorie/maison">En stock uniquement' in r.text.replace("\n", "").replace("  ", "")


def test_parametres_invalides_ignores_sans_erreur():
    with client() as c:
        r = c.get("/categorie/mode?prix_min=abc&prix_max=-5&tri=n-importe-quoi")
        assert r.status_code == 200 and "filtre-etiquette" not in r.text
        r = c.get("/categorie/mode?prix_min=30000&prix_max=10000")      # bornes inversées : remises dans l'ordre
        assert "À partir de 10\u202f000 F" in r.text and "Jusqu&#39;à 30\u202f000 F" in r.text


def test_tri_par_prix():
    with client() as c:
        r = c.get("/categorie/epicerie?tri=prix_decroissant")
        from app.models import Produit, SessionLocal
        with SessionLocal() as s:
            prix = {p.slug: p.prix for p in s.scalars(select(Produit))}
        valeurs = [prix[p] for p in cartes(r.text)]
        assert valeurs == sorted(valeurs, reverse=True) and len(valeurs) > 3


def test_panneau_de_filtres_mobile():
    with client() as c:
        r = c.get("/categorie/mode?nouveautes=1")
        assert 'class="btn btn-secondaire bouton-filtres" type="button" aria-controls="filtres" aria-expanded="false"' in r.text
        assert 'id="filtres"' in r.text and 'class="fermer-filtres"' in r.text
        assert '<span class="pastille">1</span>' in r.text                # nombre de filtres actifs sur le bouton
        assert "/static/js/filtres.js" in r.text
        assert c.get("/static/js/filtres.js").status_code == 200
        assert "bouton-filtres" not in c.get("/recherche").text            # pas de filtres sans recherche


def test_fiche_produit_note_moyenne_etoiles_et_achat_verifie():
    from app.auth import inscrire
    from app.models import Produit, SessionLocal
    with SessionLocal() as s:
        p = s.scalar(select(Produit).where(Produit.slug == "miel-casamance"))
        for i, (note, texte) in enumerate([(5, "Délicieux"), (4, "Très bon"), (2, "Pot abîmé")]):
            c = inscrire(s, f"Client Numéro{i}", f"fiche{i}@test.sn", "771234567", "motdepasse1")
            S.ajouter_au_panier(s, f"sid-fiche{i}", p.id, 1)
            cmd = S.passer_commande(s, f"sid-fiche{i}", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
            S.enregistrer_statut_commande(s, cmd, "livree"); s.commit()
            avis = S.ajouter_avis(s, c.id, p.id, note, texte)
            if note != 2:
                S.moderer_avis(s, avis.id, "valide")                  # l'avis à 2 reste en attente
    with client() as c:
        fiche = c.get("/produit/miel-casamance").text
        assert "4,5/5" in fiche and "2 avis vérifiés" in fiche       # moyenne des seuls avis publiés
        assert "Délicieux" in fiche and "Très bon" in fiche and "Pot abîmé" not in fiche
        assert fiche.count("Achat vérifié") == 2
        assert "Client N." in fiche and "fiche0@test.sn" not in fiche
        assert 'aria-label="4 sur 5"' in fiche                         # étoiles fidèles à la note
        assert "Connectez-vous" in fiche


def test_formulaire_d_avis_seulement_pour_un_client_livre_et_une_seule_fois():
    from app.models import Commande, SessionLocal
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "formulaire@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        c.post("/paiement", data={"adresse": "Médina, rue 11", "telephone": "771234567", "mode_paiement": "wave"})
        assert 'action="/avis"' not in c.get("/produit/robe-wax-adja").text
        with SessionLocal() as s:
            cmd = s.scalar(select(Commande).where(Commande.client.has(email="formulaire@test.sn")))
            S.enregistrer_statut_commande(s, cmd, "livree"); s.commit()
        assert 'action="/avis"' in c.get("/produit/robe-wax-adja").text
        r = c.post("/avis", data={"produit_id": 1, "note": "", "commentaire": "Sans note"}, follow_redirects=True)
        assert r.status_code == 200 and "entre 1 et 5" in r.text         # message clair, pas d'erreur 422
        c.post("/avis", data={"produit_id": 1, "note": "5", "commentaire": "Superbe tissu"})
        fiche = c.get("/produit/robe-wax-adja").text
        assert 'action="/avis"' not in fiche and "Votre avis sur ce produit" not in fiche
        assert "votre avis a bien été reçu" in fiche


def _historique(c):
    r = c.get("/api/assistant/historique")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return r.json()["messages"]


def test_historique_assistant_reaffiche_et_propre_a_chaque_visiteur():
    with client() as c:
        assert _historique(c) == []
        c.post("/api/assistant", json={"message": "une batterie pour les coupures"})
        messages = _historique(c)
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[0]["texte"] == "une batterie pour les coupures"
    with client() as autre:
        assert _historique(autre) == []


def test_historique_assistant_suit_le_compte_sur_tous_les_appareils():
    identifiants = {"email": "fil-compte@test.sn", "mot_de_passe": "motdepasse1"}
    with client() as telephone:
        telephone.post("/api/assistant", json={"message": "une lampe solaire"})   # avant connexion
        telephone.post("/compte/inscription", data={"nom": "Awa Diop", "telephone": "771234567", **identifiants})
        telephone.post("/api/assistant", json={"message": "une batterie"})
        assert [m["texte"] for m in _historique(telephone) if m["role"] == "user"] == ["une lampe solaire", "une batterie"]
        telephone.post("/compte/deconnexion")
        assert _historique(telephone) == []          # appareil partagé : rien ne reste visible
    with client() as ordinateur:
        ordinateur.post("/compte/connexion", data=identifiants)
        assert [m["texte"] for m in _historique(ordinateur) if m["role"] == "user"] == ["une lampe solaire", "une batterie"]


def test_nouvelle_conversation_efface_l_historique():
    with client() as c:
        c.post("/api/assistant", json={"message": "une batterie"})
        brut = TestClient(app, cookies=c.cookies)
        assert brut.post("/api/assistant/historique/effacer").status_code == 403   # jeton CSRF exigé
        assert len(_historique(c)) == 2
        assert c.post("/api/assistant/historique/effacer").json() == {"ok": True}
        assert _historique(c) == []


def test_reponse_du_conseiller_dans_le_fil_du_compte():
    """La demande garde la session du navigateur ; le fil du client connecté est rangé sous son compte."""
    from app.models import Client, Conversation, DemandeContact, SessionLocal
    with client() as c:
        c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "fil-conseiller@test.sn",
                                            "telephone": "771234567", "mot_de_passe": "motdepasse1"})
        with SessionLocal() as s:
            cid = s.scalar(select(Client.id).where(Client.email == "fil-conseiller@test.sn"))
            fil = S.conversation_assistant("session-navigateur", cid)
            s.add_all([Conversation(conversation=fil, role="user", contenu="Je veux parler à quelqu'un."),
                       DemandeContact(client_id=cid, conversation="session-navigateur",
                                      motif="La cliente veut parler à un conseiller.")])
            s.commit()
            demande_id = s.scalar(select(DemandeContact.id))
        c.post("/compte/deconnexion")
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        admin = c.get("/admin/clients").text
        assert "Je veux parler à quelqu&#39;un." in admin and f"/admin/conversation/{fil}/message" in admin
        autre = S.conversation_assistant("x", cid + 1)
        assert c.post(f"/admin/conversation/{autre}/message", data={"message": "Erreur", "demande_id": demande_id},
                      follow_redirects=False).status_code == 400
        c.post(f"/admin/conversation/{fil}/message", data={"message": "Bonjour, je m'en occupe.",
                                                            "statut": "traitee", "demande_id": demande_id})
        c.post("/admin/deconnexion")
        c.post("/compte/connexion", data={"email": "fil-conseiller@test.sn", "mot_de_passe": "motdepasse1"})
        assert {"role": "human", "texte": "Bonjour, je m'en occupe."} in _historique(c)
        assert "Bonjour, je m&#39;en occupe." in c.get("/compte").text
        with SessionLocal() as s:
            assert s.get(DemandeContact, demande_id).statut == "traitee"


def test_accueil_sans_mention_de_lieu_et_acces_a_l_assistant():
    """Site de soutenance : aucune ville ni pays dans l'interface ; l'accueil reste simple (univers, produits, assistant)."""
    with client() as c:
        accueil = c.get("/").text
        for lieu in ("Dakar", "Sénégal", "sénégal", "banlieue"):
            assert lieu not in accueil, lieu
        assert accueil.count("data-equipe-agent=") == 3            # bande de l'équipe dans le panneau
        assert 'class="bande-assistant"' in accueil and 'id="titre-petits-prix"' in accueil


def test_renommage_des_produits_dans_une_base_existante():
    """Les anciens noms (avec un lieu) sont remplacés au démarrage, sans toucher aux descriptions réécrites."""
    from app.catalogue import charger_catalogue
    from app.models import Produit, SessionLocal
    with SessionLocal() as s:
        collier = s.scalar(select(Produit).where(Produit.slug == "collier-perles-dakar"))
        collier.nom = "Collier de perles Dakar"
        collier.description = "Collier de perles Dakar, sélectionné avec soin pour accompagner votre quotidien à Dakar."
        robe = s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja"))
        robe.description = "Description réécrite par l'équipe, cousue à Dakar."
        s.commit()
    charger_catalogue()
    with SessionLocal() as s:
        collier = s.scalar(select(Produit).where(Produit.slug == "collier-perles-dakar"))
        assert collier.nom == "Collier de perles"
        assert collier.description == "Collier de perles, sélectionné avec soin pour accompagner votre quotidien."
        robe = s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja"))
        assert robe.description == "Description réécrite par l'équipe, cousue à Dakar."   # texte de l'équipe conservé
