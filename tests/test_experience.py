"""Expérience d'achat côté interface : traduction, offre, jauge, code promo, suggestions, compte, photos, PWA."""
import io
import json
import re

from PIL import Image
from sqlalchemy import select

from app import config, i18n, services as S
from app.main import app, url_statique
from app.models import Client, Commande, CodePromo, Favori, Produit, SessionLocal
from tests.test_site import ClientTest


def client():
    return ClientTest(app)


def inscrire(c, email="expe@test.sn"):
    c.post("/compte/inscription", data={"nom": "Awa Diop", "email": email, "telephone": "771234567",
                                        "mot_de_passe": "motdepasse1"})


def png(largeur=900, hauteur=600) -> bytes:
    sortie = io.BytesIO()
    Image.new("RGB", (largeur, hauteur), "#E5A33D").save(sortie, "PNG")
    return sortie.getvalue()


# ---------------------------------------------------------------- traduction

def test_les_deux_langues_ont_les_memes_cles():
    assert set(i18n.traductions("fr")) == set(i18n.traductions("en"))


def test_parcours_en_anglais_sans_texte_francais_de_l_interface():
    """En anglais, les pages du tunnel n'affichent plus les libellés français (seuls les produits le restent)."""
    with client() as c:
        c.get("/langue/en?retour=/")
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        inscrire(c, "anglais@test.sn")
        pages = {"/": ["Le meilleur de", "Nos univers"],
                 "/produit/robe-wax-adja": ["Ajouter au panier", "Avis clients", "Caractéristiques"],
                 "/panier": ["Votre panier", "Récapitulatif", "Passer au paiement"],
                 "/paiement": ["Finaliser la commande", "Adresse de livraison", "Confirmer et payer"],
                 "/compte": ["Mes commandes", "Mes informations"],
                 "/recherche?q=wax": ["Trier par", "résultat"]}
        for url, francais in pages.items():
            texte = c.get(url).text
            assert '<html lang="en">' in texte, url
            for libelle in francais:
                assert libelle not in texte, f"{url} : « {libelle} » non traduit"
        assert "Proceed to checkout" in c.get("/panier").text
        bloc = re.search(r'<script type="application/json" id="textes-js">(.*?)</script>', c.get("/").text).group(1)
        assert json.loads(bloc)["added"] == "“{name}” added to your cart"   # textes du JavaScript


def test_changer_de_langue_conserve_la_recherche_et_les_filtres():
    with client() as c:
        page = c.get("/recherche?q=wax&tri=prix_croissant").text
        lien = re.search(r'href="(/langue/en\?retour=[^"]+)"', page).group(1).replace("&amp;", "&")
        r = c.get(lien, follow_redirects=False)
        assert r.headers["location"] == "/recherche?q=wax&tri=prix_croissant"


def test_og_locale_suit_la_langue():
    with client() as c:
        assert 'property="og:locale" content="fr_FR"' in c.get("/").text
        c.get("/langue/en?retour=/")
        assert 'property="og:locale" content="en_GB"' in c.get("/").text


# ---------------------------------------------------------------- valeurs métier affichées

def test_bandeau_de_livraison_lit_le_seuil_de_la_configuration(monkeypatch):
    monkeypatch.setattr(config, "LIVRAISON_GRATUITE_DES", 45000)
    with client() as c:
        assert "Livraison offerte dès 45 000 F" in c.get("/").text


def test_offre_de_l_accueil_disparait_quand_le_code_est_desactive():
    with client() as c:
        page = c.get("/").text
        assert "BIENVENUE10" in page and "−10 % sur votre première commande" in page
        with SessionLocal() as s:
            S.administrer_code_promo(s, "BIENVENUE10", 10, 0, 0, False)
        page = c.get("/").text
        assert "BIENVENUE10" not in page and 'id="titre-offre"' not in page


def test_alerte_de_stock_de_la_fiche_utilise_le_seuil_des_services():
    with SessionLocal() as s:
        p = s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja"))
        p.stock = S.SEUIL_STOCK_LIMITE - 1
        s.commit()
    with client() as c:
        assert f"Plus que {S.SEUIL_STOCK_LIMITE - 1} en stock" in c.get("/produit/robe-wax-adja").text
    with SessionLocal() as s:
        s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja")).stock = S.SEUIL_STOCK_LIMITE
        s.commit()
    with client() as c:
        assert 'class="stock faible"' not in c.get("/produit/robe-wax-adja").text


def test_statut_de_l_assistant_annonce_le_mode_demonstration():
    with client() as c:
        page = c.get("/").text
        assert "Mode démonstration · réponses simulées" in page and "réponse en quelques secondes" not in page


# ---------------------------------------------------------------- panier

def test_jauge_de_livraison_offerte():
    with SessionLocal() as s:
        r = S.resume_panier(s, "vide")
        assert r["reste_livraison_offerte"] == 0
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        data = c.get("/api/panier").json()
        assert data["livraison"] and data["reste_livraison_offerte"] == config.LIVRAISON_GRATUITE_DES - data["sous_total"]
        assert "Plus que" in c.get("/panier").text and "pour la livraison offerte" in c.get("/panier").text
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        data = c.get("/api/panier").json()
        assert data["livraison"] == 0 and data["reste_livraison_offerte"] == 0
        assert "Livraison offerte : c&#39;est gagné !" in c.get("/panier").text


def test_code_promo_sans_rechargement():
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        r = c.post("/api/panier/code", data={"code": "bienvenue10"})
        assert r.status_code == 200 and r.json()["code_promo"] == "BIENVENUE10" and r.json()["remise"] == 2450
        assert "appliqué" in r.json()["message"]
        r = c.post("/api/panier/code", data={"code": "FAUX"})
        assert r.status_code == 400 and not r.json()["ok"] and "n'existe pas" in r.json()["message"]
        assert c.get("/api/panier").json()["code_promo"] == "BIENVENUE10"   # le code valide reste appliqué
        r = c.post("/api/panier/code", data={"code": ""})
        assert r.json()["code_promo"] == "" and r.json()["remise"] == 0


def test_la_page_panier_fonctionne_sans_javascript():
    """Les boutons de quantité envoient la nouvelle valeur ; « Retirer » envoie 0."""
    with client() as c:
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        page = c.get("/panier").text
        assert 'name="quantite" value="2"' in page and 'name="quantite" value="0"' in page
        c.post("/panier/modifier", data={"produit_id": 1, "quantite": 0})
        assert c.get("/api/panier").json()["nombre"] == 0


# ---------------------------------------------------------------- recherche

def test_suggestions_de_recherche():
    with client() as c:
        assert c.get("/api/recherche/suggestions?q=w").json() == {"produits": [], "categories": []}
        data = c.get("/api/recherche/suggestions?q=wax").json()
        assert data["produits"] and len(data["produits"]) <= 6
        with SessionLocal() as s:
            prix = {p.slug: p.prix for p in s.scalars(select(Produit))}
        for p in data["produits"]:
            assert p["prix"] == prix[p["url"].rsplit("/", 1)[1]]   # prix lu en base
        assert c.get("/api/recherche/suggestions?q=beaut").json()["categories"][0]["url"] == "/categorie/beaute"


# ---------------------------------------------------------------- compte

def test_modifier_ses_informations_et_son_mot_de_passe():
    with client() as c:
        inscrire(c)
        r = c.post("/compte/profil", data={"nom": "Awa Ndiaye", "telephone": "77 000 11 22"}, follow_redirects=True)
        assert "Vos informations ont été mises à jour." in r.text
        r = c.post("/compte/profil", data={"nom": "Awa", "telephone": "123"}, follow_redirects=True)
        assert "9 chiffres" in r.text
        with SessionLocal() as s:
            client_db = s.scalar(select(Client).where(Client.email == "expe@test.sn"))
            assert client_db.nom == "Awa Ndiaye" and client_db.telephone == "770001122"
        r = c.post("/compte/mot-de-passe", data={"actuel": "mauvais", "nouveau": "nouveau-mdp"}, follow_redirects=True)
        assert "Le mot de passe actuel est incorrect." in r.text
        r = c.post("/compte/mot-de-passe", data={"actuel": "motdepasse1", "nouveau": "nouveau-mdp"}, follow_redirects=True)
        assert "Votre mot de passe a été modifié." in r.text
        c.post("/compte/deconnexion")
        r = c.post("/compte/connexion", data={"email": "expe@test.sn", "mot_de_passe": "nouveau-mdp"}, follow_redirects=False)
        assert r.headers["location"] == "/compte"


def test_changer_son_mot_de_passe_ferme_les_autres_sessions():
    with client() as telephone, client() as ordinateur:
        inscrire(telephone, "sessions@test.sn")
        ordinateur.post("/compte/connexion", data={"email": "sessions@test.sn", "mot_de_passe": "motdepasse1"})
        assert ordinateur.get("/compte", follow_redirects=False).status_code == 200
        telephone.post("/compte/mot-de-passe", data={"actuel": "motdepasse1", "nouveau": "nouveau-mdp"})
        assert telephone.get("/compte", follow_redirects=False).status_code == 200
        assert ordinateur.get("/compte", follow_redirects=False).headers["location"] == "/compte/connexion"


def test_deconnexion_refusee_en_get():
    with client() as c:
        inscrire(c, "get@test.sn")
        assert c.get("/compte/deconnexion").status_code == 405
        assert c.get("/compte", follow_redirects=False).status_code == 200
        c.post("/compte/deconnexion")
        assert c.get("/compte", follow_redirects=False).headers["location"] == "/compte/connexion"


def test_supprimer_son_compte_efface_les_donnees_personnelles():
    with client() as c:
        inscrire(c, "supprime@test.sn")
        c.post("/favoris/basculer", data={"produit_id": 1})
        c.post("/panier/ajouter", data={"produit_id": 1, "quantite": 1})
        c.post("/paiement", data={"adresse": "Médina, rue 11, près du marché", "telephone": "771234567",
                                  "mode_paiement": "livraison"})
        r = c.post("/compte/supprimer", data={"mot_de_passe": "motdepasse1"}, follow_redirects=True)
        assert "Une commande est encore en cours" in r.text
        with SessionLocal() as s:
            cmd = s.scalar(select(Commande).join(Client).where(Client.email == "supprime@test.sn"))
            S.enregistrer_statut_commande(s, cmd, "livree")
            s.commit()
            id_client = cmd.client_id
        r = c.post("/compte/supprimer", data={"mot_de_passe": "faux"}, follow_redirects=True)
        assert "Mot de passe incorrect" in r.text
        r = c.post("/compte/supprimer", data={"mot_de_passe": "motdepasse1"}, follow_redirects=True)
        assert "Votre compte a été supprimé." in r.text
        assert c.get("/compte", follow_redirects=False).headers["location"] == "/compte/connexion"
    with SessionLocal() as s:
        compte = s.get(Client, id_client)
        assert compte.email.endswith("@compte-supprime.invalid") and compte.nom == "Client supprimé" and not compte.telephone
        assert not s.scalars(select(Favori).where(Favori.client_id == id_client)).all()
        cmd = s.scalar(select(Commande).where(Commande.client_id == id_client))
        assert cmd.total > 0 and cmd.adresse == "Adresse effacée" and cmd.telephone == ""   # comptabilité conservée
    with client() as c:
        r = c.post("/compte/connexion", data={"email": "supprime@test.sn", "mot_de_passe": "motdepasse1"}, follow_redirects=True)
        assert "incorrect" in r.text


# ---------------------------------------------------------------- photos du back-office

def admin():
    c = client()
    c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
    return c


def test_photo_envoyee_depuis_le_back_office():
    c = admin()
    with SessionLocal() as s:
        produit = s.scalar(select(Produit).where(Produit.slug == "huile-baobab"))
        assert not S.a_une_photo(produit)
        produit_id = produit.id
    r = c.post(f"/admin/produit/{produit_id}/photo", files={"photo": ("photo.png", png(), "image/png")}, follow_redirects=True)
    assert "Photo de « " in r.text
    dossier = config.DOSSIER_PHOTOS_TELEVERSEES
    assert (dossier / "huile-baobab.webp").is_file() and (dossier / "240" / "huile-baobab.webp").is_file()
    with Image.open(dossier / "huile-baobab.webp") as image:
        assert image.format == "WEBP" and image.width == 900   # jamais agrandie
    with SessionLocal() as s:
        produit = s.get(Produit, produit_id)
        assert S.image_produit(produit) == "/medias/photos/huile-baobab.webp" and S.fiche(produit)["image"].startswith("/medias/")
    fiche = c.get("/produit/huile-baobab").text
    assert "/medias/photos/480/huile-baobab.webp" in fiche or "/medias/photos/800/huile-baobab.webp" in fiche
    assert c.get("/medias/photos/huile-baobab.webp").status_code == 200


def test_photo_remplacee_change_d_adresse_pour_contourner_le_cache():
    c = admin()
    with SessionLocal() as s:
        produit_id = s.scalar(select(Produit).where(Produit.slug == "huile-baobab")).id
    adresse = re.compile(r'/medias/photos/\d+/huile-baobab\.webp\?v=[0-9a-f]+')
    c.post(f"/admin/produit/{produit_id}/photo", files={"photo": ("a.png", png(), "image/png")})
    avant = adresse.search(c.get("/produit/huile-baobab").text).group()
    c.post(f"/admin/produit/{produit_id}/photo", files={"photo": ("b.png", png(700, 500), "image/png")})
    apres = adresse.search(c.get("/produit/huile-baobab").text).group()
    assert avant != apres   # nouvelle adresse : navigateur et service worker rechargent la nouvelle photo
    assert c.get(apres).status_code == 200


def test_photo_invalide_refusee():
    c = admin()
    r = c.post("/admin/produit/1/photo", files={"photo": ("faux.png", b"pas une image", "image/png")}, follow_redirects=True)
    assert "pas une image lisible" in r.text
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    r = c.post("/admin/produit/1/photo", files={"photo": ("a.gif", gif.getvalue(), "image/gif")}, follow_redirects=True)
    assert "Format non pris en charge" in r.text
    assert client().post("/admin/produit/1/photo", files={"photo": ("p.png", png(), "image/png")},
                         follow_redirects=False).headers["location"] == "/admin/connexion"


def test_creation_de_produit_avec_photo_et_slug_controle():
    c = admin()
    with SessionLocal() as s:
        categorie_id = S.categories(s)[0].id
    donnees = {"nom": "Pagne tissé", "slug": "pagne-tisse", "categorie_id": categorie_id, "prix": 12000,
               "stock": 4, "description": "Pagne tissé main."}
    r = c.post("/admin/produit", data=donnees, files={"photo": ("p.png", png(), "image/png")}, follow_redirects=True)
    assert "Produit créé et mis en ligne, avec sa photo." in r.text
    r = c.post("/admin/produit", data={**donnees, "slug": "../../evasion"}, follow_redirects=True)
    assert "Le slug ne contient que" in r.text
    assert not list(config.DOSSIER_PHOTOS_TELEVERSEES.parent.glob("evasion*"))


# ---------------------------------------------------------------- performance et PWA

def test_fichiers_statiques_versionnes_par_leur_contenu():
    url = url_statique("css/style.css")
    assert re.fullmatch(r"/static/css/style\.css\?v=[0-9a-f]{10}", url)
    with client() as c:
        assert url in c.get("/").text
        assert c.get(url).headers["cache-control"] == "public, max-age=31536000, immutable"


def test_styles_du_back_office_charges_seulement_dans_le_back_office():
    with client() as c:
        assert "css/admin.css" not in c.get("/").text
    assert "css/admin.css" in admin().get("/admin").text


def test_miniatures_et_srcset_sur_les_cartes():
    with client() as c:
        page = c.get("/categorie/mode").text
        assert 'srcset="/static/img/photos/240/' in page and "sizes=" in page


def test_site_installable_et_page_hors_ligne():
    with client() as c:
        manifeste = c.get("/manifest.webmanifest")
        assert manifeste.headers["content-type"].startswith("application/manifest+json")
        donnees = manifeste.json()
        assert donnees["start_url"] == "/" and donnees["display"] == "standalone"
        for icone in donnees["icons"]:
            assert c.get(icone["src"]).status_code == 200
        sw = c.get("/sw.js")
        assert sw.status_code == 200 and sw.headers["cache-control"] == "no-cache" and "/api/" in sw.text
        assert "Pas de connexion pour le moment" in c.get("/hors-ligne").text


def test_filtre_sans_photo_du_catalogue():
    c = admin()
    page = c.get("/admin/catalogue?filtre=sans_photo").text
    assert "huile-baobab" in page and "Sans photo" in page and 'data-envoi-photo' in page
    c.post("/admin/produit/{}/photo".format(_id("huile-baobab")), files={"photo": ("p.png", png(), "image/png")})
    assert "huile-baobab" not in c.get("/admin/catalogue?filtre=sans_photo").text


def _id(slug):
    with SessionLocal() as s:
        return s.scalar(select(Produit.id).where(Produit.slug == slug))


def test_supprimer_une_photo_envoyee_ou_livree_avec_le_code():
    c = admin()
    # Photo envoyée depuis le back-office : effacée avec ses miniatures
    c.post(f"/admin/produit/{_id('huile-baobab')}/photo", files={"photo": ("p.png", png(), "image/png")})
    r = c.post(f"/admin/produit/{_id('huile-baobab')}/photo/supprimer", follow_redirects=True)
    assert "supprimée" in r.text
    assert not list(config.DOSSIER_PHOTOS_TELEVERSEES.rglob("huile-baobab.webp"))
    # Photo livrée avec le code : masquée par un marqueur persistant, le fichier du dépôt reste intact
    with SessionLocal() as s:
        robe = s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja"))
        assert S.a_une_photo(robe)
    c.post(f"/admin/produit/{_id('robe-wax-adja')}/photo/supprimer")
    with SessionLocal() as s:
        robe = s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja"))
        assert not S.a_une_photo(robe) and S.image_produit(robe).endswith("/mode.svg")
    assert (config.RACINE / "app/static/img/photos/robe-wax-adja.jpg").is_file()
    # Une nouvelle photo annule la suppression
    c.post(f"/admin/produit/{_id('robe-wax-adja')}/photo", files={"photo": ("p.png", png(), "image/png")})
    with SessionLocal() as s:
        assert S.image_produit(s.scalar(select(Produit).where(Produit.slug == "robe-wax-adja"))) == "/medias/photos/robe-wax-adja.webp"
    assert client().post(f"/admin/produit/{_id('robe-wax-adja')}/photo/supprimer",
                         follow_redirects=False).headers["location"] == "/admin/connexion"
