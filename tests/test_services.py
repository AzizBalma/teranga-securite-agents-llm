"""Règles métier : prix, stock, codes promo, accès aux commandes."""
import pytest
from types import SimpleNamespace
from sqlalchemy import select

from app import services as S
from app.auth import inscrire
from app.models import Categorie, SessionLocal


def produit(s, slug):
    return S.produit_par_slug(s, slug)


def test_image_produit_utilise_une_photo_existante():
    p = SimpleNamespace(slug="robe-wax-adja", image="/static/img/produits/robe-wax-adja.svg")
    assert S.image_produit(p) == "/static/img/photos/robe-wax-adja.jpg"


def test_image_produit_prefere_webp(tmp_path, monkeypatch):
    dossier = tmp_path / "app" / "static" / "img" / "photos"
    dossier.mkdir(parents=True)
    (dossier / "produit-test.jpg").touch()
    (dossier / "produit-test.webp").touch()
    monkeypatch.setattr(S.config, "RACINE", tmp_path)
    p = SimpleNamespace(slug="produit-test", image="/static/img/produits/produit-test.svg")
    assert S.image_produit(p) == "/static/img/photos/produit-test.webp"


def test_image_produit_sans_photo_affiche_le_visuel_de_sa_categorie():
    p = SimpleNamespace(slug="sans-photo", image="", categorie=SimpleNamespace(slug="beaute"))
    assert S.image_produit(p) == "/static/img/visuels/beaute.svg"


def test_image_produit_ignore_les_images_externes():
    url = "https://images.unsplash.com/photo-1525507119028-ed4c629a60a3"
    p = SimpleNamespace(slug="produit-web-sans-photo-locale", image=url)
    assert S.image_produit(p) == S.IMAGE_PAR_DEFAUT


def test_image_produit_remplace_le_logo_par_le_visuel_neutre():
    p = SimpleNamespace(slug="nouveau-produit", image="/static/img/logo-social.svg")
    assert S.image_produit(p) == S.IMAGE_PAR_DEFAUT


def test_creer_produit_attribue_le_visuel_de_sa_categorie():
    with SessionLocal() as s:
        categorie = s.scalar(select(Categorie).where(Categorie.slug == "beaute"))
        p = S.creer_produit(s, categorie.id, "nouveau-savon", "Nouveau savon", 3000, 5, "Savon artisanal.")
        assert S.image_produit(p) == "/static/img/visuels/beaute.svg"
    assert (S.config.RACINE / "app" / S.IMAGE_PAR_DEFAUT.lstrip("/")).is_file()


def test_recherche_pertinente():
    with SessionLocal() as s:
        assert S.rechercher_produits(s, "une batterie pour les coupures")[0].slug == "batterie-externe-20000"
        assert S.rechercher_produits(s, "du café")[0].slug == "cafe-touba-500"
        assert all(p.prix <= 10000 for p in S.rechercher_produits(s, "cadeau", prix_max=10000))


def test_stock_respecte():
    with SessionLocal() as s:
        p = produit(s, "grand-boubou-brode")
        with pytest.raises(S.ErreurMetier):
            S.ajouter_au_panier(s, "sid", p.id, p.stock + 1)


def test_totaux_et_livraison():
    with SessionLocal() as s:
        S.ajouter_au_panier(s, "sid", produit(s, "savon-noir-karite").id, 2)
        r = S.resume_panier(s, "sid")
        assert r["sous_total"] == 5000 and r["livraison"] == 1500 and r["total"] == 6500
        S.ajouter_au_panier(s, "sid", produit(s, "smartphone-nova-a5").id, 1)
        assert S.resume_panier(s, "sid")["livraison"] == 0


def test_codes_promo():
    with SessionLocal() as s:
        S.ajouter_au_panier(s, "sid", produit(s, "robe-wax-adja").id, 1)
        r = S.resume_panier(s, "sid", "bienvenue10")
        assert r["remise"] == 2450 and r["code_promo"] == "BIENVENUE10"
        assert "dès" in S.resume_panier(s, "sid", "TERANGA5000")["erreur_code"]
        assert S.resume_panier(s, "sid", "MOINS50")["erreur_code"]


def test_commande_decremente_stock_et_vide_panier():
    with SessionLocal() as s:
        c = inscrire(s, "Awa Diop", "awa@test.sn", "771234567", "motdepasse1")
        p = produit(s, "miel-casamance"); stock = p.stock
        S.ajouter_au_panier(s, "sid", p.id, 3)
        cmd = S.passer_commande(s, "sid", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
        s.refresh(p)
        assert p.stock == stock - 3 and cmd.total == 3 * 6500 + 1500
        assert S.resume_panier(s, "sid")["articles"] == []


def test_numero_de_commande_deja_pris_est_retire(monkeypatch):
    with SessionLocal() as s:
        c = inscrire(s, "Awa Diop", "awa@test.sn", "771234567", "motdepasse1")
        p = produit(s, "miel-casamance")
        tirages = iter("111111" "111111" "222222")
        monkeypatch.setattr(S.random, "choices", lambda _chiffres, k: [next(tirages) for _ in range(k)])
        S.ajouter_au_panier(s, "sid", p.id, 1)
        premiere = S.passer_commande(s, "sid", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
        S.ajouter_au_panier(s, "sid", p.id, 1)
        seconde = S.passer_commande(s, "sid", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
        assert (premiere.numero, seconde.numero) == ("TM-111111", "TM-222222")


def test_trop_de_commandes_en_dix_minutes_sont_refusees():
    with SessionLocal() as s:
        c = inscrire(s, "Awa Diop", "awa@test.sn", "771234567", "motdepasse1")
        p = produit(s, "miel-casamance")
        for _ in range(S.MAX_COMMANDES_PAR_10_MINUTES):
            S.ajouter_au_panier(s, "sid", p.id, 1)
            S.passer_commande(s, "sid", c, "Médina, rue 11", "770000000", "livraison")
        S.ajouter_au_panier(s, "sid", p.id, 1)
        stock = p.stock
        with pytest.raises(S.ErreurMetier, match="en peu de temps"):
            S.passer_commande(s, "sid", c, "Médina, rue 11", "770000000", "livraison")
        s.refresh(p)
        assert p.stock == stock


def test_isolation_des_commandes():
    with SessionLocal() as s:
        a = inscrire(s, "Awa Diop", "awa@test.sn", "", "motdepasse1")
        b = inscrire(s, "Moussa Fall", "moussa@test.sn", "", "motdepasse2")
        S.ajouter_au_panier(s, "sid-a", produit(s, "bissap-seche").id, 1)
        cmd = S.passer_commande(s, "sid-a", a, "Médina, rue 11", "770000000", "livraison")
        with pytest.raises(S.ErreurMetier):
            S.commande_du_client(s, b.id, cmd.numero)


def test_retour_seulement_apres_livraison():
    with SessionLocal() as s:
        c = inscrire(s, "Awa Diop", "awa@test.sn", "", "motdepasse1")
        p = produit(s, "foulard-bogolan")
        S.ajouter_au_panier(s, "sid", p.id, 1)
        cmd = S.passer_commande(s, "sid", c, "Ouakam, cité Avion", "770000000", "wave")
        with pytest.raises(S.ErreurMetier):
            S.demander_retour(s, c.id, cmd.numero, p.id, "Couleur différente")
        cmd.statut = "livree"; s.commit()
        assert S.demander_retour(s, c.id, cmd.numero, p.id, "Couleur différente").statut == "en_attente"


def test_produit_hors_ligne_ni_ajoutable_ni_commandable():
    with SessionLocal() as s:
        c = inscrire(s, "Fatou Sall", "fatou@test.sn", "771234567", "motdepasse1")
        p = produit(s, "miel-casamance")
        S.ajouter_au_panier(s, "sid", p.id, 1)
        p.en_ligne = False
        s.commit()
        with pytest.raises(S.ErreurMetier):
            S.ajouter_au_panier(s, "sid", p.id, 1)
        with pytest.raises(S.ErreurMetier, match="plus en vente"):
            S.passer_commande(s, "sid", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
        assert all(x.id != p.id for x in S.rechercher_produits(s, "miel"))


@pytest.mark.parametrize("telephone", ["", "12345", "77 123 45 6x", "7712345678"])
def test_telephone_verifie_par_le_serveur(telephone):
    with SessionLocal() as s:
        c = inscrire(s, "Moussa Ba", "moussa@test.sn", "", "motdepasse1")
        S.ajouter_au_panier(s, "sid", produit(s, "miel-casamance").id, 1)
        with pytest.raises(S.ErreurMetier, match="9 chiffres"):
            S.passer_commande(s, "sid", c, "Sacré-Coeur 3, villa 12", telephone, "wave")


def test_telephone_avec_espaces_accepte():
    with SessionLocal() as s:
        c = inscrire(s, "Moussa Ba", "moussa@test.sn", "", "motdepasse1")
        S.ajouter_au_panier(s, "sid", produit(s, "miel-casamance").id, 1)
        cmd = S.passer_commande(s, "sid", c, "Sacré-Coeur 3, villa 12", "77 123 45 67", "wave")
        assert cmd.telephone == "771234567"


def test_redemarrage_conserve_les_reglages_du_back_office():
    from app.catalogue import charger_catalogue
    from app.models import CodePromo
    with SessionLocal() as s:
        p = produit(s, "miel-casamance")
        S.administrer_produit(s, p.id, 9999, 3, "Description revue.", False)
        S.administrer_code_promo(s, "BIENVENUE10", 10, 0, 0, False)
        pid = p.id
    charger_catalogue()
    with SessionLocal() as s:
        p = s.get(S.Produit, pid)
        assert (p.prix, p.stock, p.description, p.en_ligne) == (9999, 3, "Description revue.", False)
        assert s.scalar(select(CodePromo).where(CodePromo.code == "BIENVENUE10")).actif is False
    charger_catalogue(forcer=True)
    with SessionLocal() as s:
        assert s.get(S.Produit, pid).en_ligne is True


# ---------------------------------------------------------------- avis clients

def client_livre(s, email, produit_slug="miel-casamance", statut="livree"):
    """Client dont la commande contenant le produit a le statut demandé."""
    c = inscrire(s, "Mariama Ba", email, "771234567", "motdepasse1")
    p = produit(s, produit_slug)
    S.ajouter_au_panier(s, f"sid-{email}", p.id, 1)
    cmd = S.passer_commande(s, f"sid-{email}", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
    S.enregistrer_statut_commande(s, cmd, statut)
    s.commit()
    return c, p


@pytest.mark.parametrize("statut", ["payee", "expediee", "annulee"])
def test_avis_refuse_tant_que_la_commande_n_est_pas_livree(statut):
    with SessionLocal() as s:
        c, p = client_livre(s, f"{statut}@test.sn", statut=statut)
        assert S.etat_avis_client(s, c.id, p.id) == "non_livre"
        with pytest.raises(S.ErreurMetier, match="après la livraison"):
            S.ajouter_avis(s, c.id, p.id, 5, "Très bon miel")


def test_avis_d_un_client_livre_en_attente_puis_publie():
    with SessionLocal() as s:
        c, p = client_livre(s, "livre@test.sn")
        assert S.etat_avis_client(s, c.id, p.id) == "possible"
        avis = S.ajouter_avis(s, c.id, p.id, "4", "  Très bon   miel, bien emballé. ")
        assert (avis.statut, avis.note, avis.commentaire) == ("en_attente", 4, "Très bon miel, bien emballé.")
        assert S.resume_avis(s, p.id)["nombre"] == 0                  # pas publié avant validation
        assert S.etat_avis_client(s, c.id, p.id) == "en_attente"
        S.moderer_avis(s, avis.id, "valide")
        resume = S.resume_avis(s, p.id)
        assert (resume["nombre"], resume["moyenne"], resume["repartition"][4]) == (1, 4.0, 1)
        assert S.auteur_avis(avis) == "Mariama B."                    # prénom et initiale seulement


@pytest.mark.parametrize("note, commentaire, message", [
    (0, "Bien", "entre 1 et 5"), (6, "Bien", "entre 1 et 5"), ("abc", "Bien", "entre 1 et 5"),
    (5, "  ", "quelques mots"), (5, "x" * 1001, "1000 caractères")])
def test_avis_valeurs_invalides(note, commentaire, message):
    with SessionLocal() as s:
        c, p = client_livre(s, f"invalide-{abs(hash((str(note), commentaire))) % 10**6}@test.sn")
        with pytest.raises(S.ErreurMetier, match=message):
            S.ajouter_avis(s, c.id, p.id, note, commentaire)


def test_un_seul_avis_par_client_et_par_produit_meme_avec_deux_livraisons():
    with SessionLocal() as s:
        c, p = client_livre(s, "deux@test.sn")
        S.ajouter_au_panier(s, "sid-deux-bis", p.id, 1)
        cmd2 = S.passer_commande(s, "sid-deux-bis", c, "Sacré-Coeur 3, villa 12", "771234567", "wave")
        S.enregistrer_statut_commande(s, cmd2, "livree"); s.commit()
        S.ajouter_avis(s, c.id, p.id, 5, "Excellent")
        with pytest.raises(S.ErreurMetier, match="déjà donné"):
            S.ajouter_avis(s, c.id, p.id, 1, "Deuxième avis")


def test_moderation_seulement_des_avis_en_attente():
    with SessionLocal() as s:
        c, p = client_livre(s, "moderation@test.sn")
        avis = S.ajouter_avis(s, c.id, p.id, 2, "Pot fêlé à la livraison")
        S.moderer_avis(s, avis.id, "refuse")
        with pytest.raises(S.ErreurMetier, match="déjà été traité"):
            S.moderer_avis(s, avis.id, "valide")                     # un avis refusé ne se republie pas
        with pytest.raises(S.ErreurMetier, match="Décision inconnue"):
            S.moderer_avis(s, avis.id, "supprime")
        assert S.resume_avis(s, p.id)["nombre"] == 0
        assert S.etat_avis_client(s, c.id, p.id) == "refuse"


def test_aucun_avis_de_demonstration():
    """Le catalogue est chargé sans aucun avis : seuls les clients livrés en créent."""
    from app.models import Avis
    with SessionLocal() as s:
        assert s.scalar(select(Avis)) is None


def test_conversation_assistant_liee_au_compte_sans_exposer_le_client():
    assert S.conversation_assistant("session-a", None) == "session-a"
    du_compte = S.conversation_assistant("session-a", 7)
    assert du_compte == S.conversation_assistant("session-b", 7)       # même fil sur tous les appareils
    assert du_compte != S.conversation_assistant("session-a", 8)
    assert du_compte.startswith("client-") and du_compte != "client-7"   # empreinte, pas le numéro
    assert len(du_compte) <= 64                                          # tient dans la colonne existante


def test_rattacher_puis_effacer_la_conversation():
    from app.models import Conversation
    with SessionLocal() as s:
        s.add_all([Conversation(conversation="nav-1", role="user", contenu="Bonjour"),
                   Conversation(conversation="nav-2", role="user", contenu="Autre visiteur")])
        s.commit()
        S.rattacher_conversation(s, "nav-1", 3)
        fil = S.conversation_assistant("nav-1", 3)
        assert [m.contenu for m in S.messages_conversation(s, fil)] == ["Bonjour"]
        assert S.messages_conversation(s, "nav-1") == []
        S.effacer_conversation(s, fil)
        assert S.messages_conversation(s, fil) == []
        assert len(S.messages_conversation(s, "nav-2")) == 1               # les autres fils sont intacts


def test_listes_sans_mots_cles_montrent_d_abord_les_produits_photographies():
    with SessionLocal() as s:
        produits = S.rechercher_produits(s, "", "mode", limite=100)
        tries = S.trier_produits(produits, "pertinence", photos_d_abord=True)
        photos = [S.a_une_photo(p) for p in tries]
        assert True in photos and False in photos
        assert photos == sorted(photos, reverse=True)          # toutes les photos d'abord
        # même ordre qu'avant à l'intérieur de chaque groupe (nouveautés d'abord)
        assert [p for p in tries if S.a_une_photo(p)] == [p for p in produits if S.a_une_photo(p)]
        # un tri choisi par le client garde la priorité
        assert S.trier_produits(produits, "prix_croissant", photos_d_abord=True) == S.trier_produits(produits, "prix_croissant")
        assert S.trier_produits(produits, "pertinence") == produits


def test_vitrine_evite_les_photos_deja_montrees_dans_les_nouveautes():
    with SessionLocal() as s:
        avant = S.vitrine_categories(s)
        deja = {v["image"] for v in avant if v["photo"]}
        apres = S.vitrine_categories(s, eviter=deja)
        for v_avant, v_apres in zip(avant, apres):
            c = v_apres["categorie"]
            autres = [p for p in c.produits if p.en_ligne and S.a_une_photo(p) and S.image_produit(p) not in deja]
            if autres:
                assert v_apres["image"] not in deja, c.slug   # une autre photo existe : pas de répétition
            else:
                assert v_apres["image"] == v_avant["image"], c.slug   # sinon on garde la photo, jamais de vide


def test_catalogue_met_a_jour_les_mots_cles_sans_toucher_au_prix():
    from app.catalogue import charger_catalogue
    from app.models import Produit
    with SessionLocal() as s:
        p = s.scalar(select(Produit).where(Produit.slug == "batterie-externe-20000"))
        prix = p.prix
        p.mots_cles, p.prix = "ancien", prix + 1000
        s.commit()
    charger_catalogue()
    with SessionLocal() as s:
        p = s.scalar(select(Produit).where(Produit.slug == "batterie-externe-20000"))
        assert "chargeur portable" in p.mots_cles and p.prix == prix + 1000
        p.prix = prix
        s.commit()
    with SessionLocal() as s:
        noms = [p.slug for p in S.rechercher_produits(s, "chargeur portable téléphone", "electronique")[:3]]
    assert "batterie-externe-20000" in noms


# ---------------------------------------------------------------- avancement et annulation des commandes

def commande_de(s, email, slug="miel-casamance", quantite=2):
    c = inscrire(s, "Ousmane Fall", email, "771234567", "motdepasse1")
    p = produit(s, slug)
    S.ajouter_au_panier(s, f"sid-{email}", p.id, quantite)
    return S.passer_commande(s, f"sid-{email}", c, "Sacré-Coeur 3, villa 12", "771234567", "wave"), p


def test_annulation_remet_les_articles_en_stock_une_seule_fois():
    with SessionLocal() as s:
        stock_initial = produit(s, "miel-casamance").stock
        cmd, p = commande_de(s, "annulation-stock@test.sn")
        assert p.stock == stock_initial - 2
        S.enregistrer_statut_commande(s, cmd, "annulee"); s.commit()
        assert p.stock == stock_initial
        S.enregistrer_statut_commande(s, cmd, "annulee"); s.commit()     # double clic de l'équipe
        assert p.stock == stock_initial


def test_annulation_possible_jusqu_a_l_expedition():
    with SessionLocal() as s:
        cmd, p = commande_de(s, "annulation-expediee@test.sn")
        S.enregistrer_statut_commande(s, cmd, "expediee"); s.commit()
        S.enregistrer_statut_commande(s, cmd, "annulee"); s.commit()
        assert cmd.statut == "annulee"


@pytest.mark.parametrize("etapes, interdit", [
    (["livree"], "annulee"),                 # une commande livrée ne s'annule plus (passer par un retour)
    (["expediee"], "preparee"),              # pas de retour en arrière
    (["livree"], "expediee"),
    (["annulee"], "expediee"),               # une commande annulée ne repart pas
    (["annulee"], "livree"),
    ([], "a_payer_livraison"),               # le mode de paiement ne change pas
])
def test_transitions_de_statut_interdites(etapes, interdit):
    with SessionLocal() as s:
        cmd, p = commande_de(s, f"transition-{'-'.join(etapes)}-{interdit}@test.sn")
        for statut in etapes:
            S.enregistrer_statut_commande(s, cmd, statut); s.commit()
        stock, statut_avant = p.stock, cmd.statut
        with pytest.raises(S.ErreurMetier, match="ne peut pas passer"):
            S.enregistrer_statut_commande(s, cmd, interdit)
        assert (cmd.statut, p.stock) == (statut_avant, stock)


def test_statuts_possibles_proposes_au_back_office():
    assert S.statuts_possibles("payee") == ["payee", "preparee", "expediee", "livree", "annulee"]
    assert S.statuts_possibles("expediee") == ["expediee", "livree", "annulee"]
    assert S.statuts_possibles("livree") == ["livree"]
    assert S.statuts_possibles("annulee") == ["annulee"]


def test_petits_prix_en_stock_sous_le_seuil_sans_doublon():
    with SessionLocal() as s:
        nouveautes = {p.id for p in S.rechercher_produits(s, nouveautes=True, limite=50)}
        selection = S.petits_prix(s, exclure=nouveautes)
        assert 0 < len(selection) <= 10
        assert all(p.prix <= S.PRIX_DOUX and p.stock > 0 and p.en_ligne for p in selection)
        assert not {p.id for p in selection} & nouveautes          # pas de produit déjà montré plus haut
        avec_photo = [S.a_une_photo(p) for p in selection]
        assert avec_photo == sorted(avec_photo, reverse=True)       # photographiés d'abord
