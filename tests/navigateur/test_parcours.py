"""Parcours réels dans Chromium : ce que les tests HTTP ne voient pas (JavaScript, focus, mise en page)."""
import re
import uuid

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.navigateur


def compteur(page) -> int:
    return int(page.locator("#compteur-panier").inner_text())


def inscrire(page, email=None):
    email = email or f"e2e-{uuid.uuid4().hex[:8]}@test.sn"
    page.goto("/compte/connexion#panneau-inscription")
    page.fill("#nom", "Awa Diop")
    page.fill("#email2", email)
    page.fill("#tel", "771234567")
    page.fill("#mdp2", "motdepasse1")
    page.get_by_role("button", name="Créer mon compte").click()
    expect(page.locator(".flash.ok")).to_contain_text("Bienvenue")
    return email


def test_onglets_connexion_et_inscription(page):
    page.goto("/compte/connexion")
    connexion, inscription = page.locator("#panneau-connexion"), page.locator("#panneau-inscription")
    expect(connexion).to_be_visible()
    expect(inscription).to_be_hidden()
    page.get_by_role("tab", name="Créer un compte").click()
    expect(inscription).to_be_visible()
    expect(connexion).to_be_hidden()
    page.keyboard.press("ArrowLeft")   # le focus est sur l'onglet cliqué : flèche = onglet voisin
    expect(page.get_by_role("tab", name="Se connecter")).to_be_focused()
    expect(connexion).to_be_visible()
    # Adresse déjà utilisée : retour direct sur l'onglet « Créer un compte », message affiché
    email = inscrire(page)
    page.locator("form[action='/compte/deconnexion'] button").click()
    page.goto("/compte/connexion#panneau-inscription")
    page.fill("#nom", "Awa Diop")
    page.fill("#email2", email)
    page.fill("#mdp2", "motdepasse1")
    page.locator("#panneau-inscription button[type=submit]").click()
    expect(inscription).to_be_visible()
    expect(page.locator(".flash")).to_contain_text("existe déjà")


def test_ajout_au_panier_sans_rechargement_puis_mini_panier(page):
    page.goto("/categorie/mode")
    page.evaluate("window.__meme_page = true")
    avant = compteur(page)
    page.locator(".carte-ajout button:not([disabled])").first.click()
    expect(page.locator("#notification-panier")).to_be_visible()
    expect(page.locator("#notification-panier .notification-titre")).to_contain_text("ajouté à votre panier")
    assert compteur(page) == avant + 1
    assert page.evaluate("window.__meme_page") is True          # aucun rechargement
    page.locator("#notification-voir-panier").click()
    mini = page.locator("#mini-panier")
    expect(mini).to_be_visible()
    expect(page.locator("#fermer-mini-panier")).to_be_focused()
    expect(page.locator("#mini-panier-jauge")).to_contain_text("ivraison offerte")
    page.locator("#mini-panier .quantite-bouton").nth(1).click()   # « + »
    expect(mini.locator("output")).to_have_text("2")
    page.keyboard.press("Escape")
    expect(mini).to_be_hidden()


def test_page_panier_quantites_et_code_promo_sans_rechargement(page):
    page.goto("/produit/robe-wax-adja")
    page.get_by_role("button", name="Ajouter au panier").first.click()
    expect(page.locator("#notification-panier")).to_be_visible()
    page.goto("/panier")
    page.evaluate("window.__meme_page = true")
    total_avant = page.locator("[data-recap-total]").inner_text()
    page.get_by_role("button", name="Augmenter la quantité de Robe wax Adja").click()
    expect(page.locator(".ligne-panier output")).to_have_text("2")
    expect(page.locator("[data-recap-total]")).not_to_have_text(total_avant)
    expect(page.locator("[data-jauge-livraison]")).to_contain_text("c'est gagné")
    page.locator(".code-promo summary").click()
    page.fill('input[name="code"]', "CODEFAUX")
    page.get_by_role("button", name="Appliquer").click()
    expect(page.locator("#message-code")).to_contain_text("n'existe pas")
    page.fill('input[name="code"]', "bienvenue10")
    page.get_by_role("button", name="Appliquer").click()
    expect(page.locator("#message-code")).to_contain_text("Code BIENVENUE10 appliqué")
    expect(page.locator("[data-recap-remise]")).to_be_visible()
    assert page.evaluate("window.__meme_page") is True
    page.get_by_role("button", name=re.compile("^Retirer")).first.click()
    expect(page.get_by_role("heading", name="Votre panier est vide")).to_be_visible()


def test_suggestions_de_recherche_au_clavier(page):
    page.goto("/")
    champ = page.locator("#q")
    champ.click()
    champ.press_sequentially("wax", delay=40)
    liste = page.locator("#suggestions-recherche")
    expect(liste).to_be_visible()
    expect(champ).to_have_attribute("aria-expanded", "true")
    premiere = liste.locator("[role=option]").first
    page.keyboard.press("ArrowDown")
    expect(premiere).to_have_attribute("aria-selected", "true")
    expect(champ).to_have_attribute("aria-activedescendant", premiere.get_attribute("id"))
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/(produit|categorie)/"))


def test_produits_phares_accessibles_au_clavier(page):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/")
    bouton = page.locator(".nav-deplier").first
    bouton.focus()
    page.keyboard.press("Enter")
    expect(bouton).to_have_attribute("aria-expanded", "true")
    menu = page.locator(".menu-produits").first
    expect(menu).to_be_visible()
    expect(menu.locator("a").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(bouton).to_have_attribute("aria-expanded", "false")
    expect(bouton).to_be_focused()


def test_zoom_de_la_photo_produit(page):
    page.goto("/produit/robe-wax-adja")
    page.get_by_role("button", name="Agrandir la photo").click()
    zoom = page.locator("#zoom-photo")
    expect(zoom).to_be_visible()
    expect(page.locator("#zoom-image")).to_have_attribute("src", re.compile("robe-wax-adja"))
    page.keyboard.press("Escape")
    expect(zoom).to_be_hidden()


def test_assistant_dialogue_reponse_annoncee_et_confirmation(page):
    page.goto("/")
    page.get_by_role("button", name="Besoin d'aide ?").click()
    dialogue = page.get_by_role("dialog", name="Assistant Teranga")
    expect(dialogue).to_be_visible()
    expect(page.locator("#message")).to_be_focused()
    expect(dialogue).to_contain_text("Mode démonstration")
    page.fill("#message", "Je cherche un sac")
    page.keyboard.press("Enter")
    expect(page.locator("#fil .msg.agent").last).not_to_be_empty(timeout=15000)
    expect(page.locator("#assistant-annonce")).not_to_be_empty(timeout=15000)
    assert page.locator("#fil").get_attribute("aria-live") == "off"   # pas de lecture fragment par fragment
    page.locator("#assistant-nouvelle").click()
    confirmation = page.locator("#assistant-confirmation")
    expect(confirmation).to_be_visible()
    expect(page.locator("#assistant-annuler")).to_be_focused()
    page.keyboard.press("Escape")
    expect(confirmation).to_be_hidden()
    page.locator("#assistant-nouvelle").click()
    page.locator("#assistant-effacer").click()
    expect(page.locator("#fil .assistant-accueil")).to_be_visible()


def test_tunnel_de_paiement_complet(page):
    inscrire(page)
    page.goto("/produit/robe-wax-adja")
    page.get_by_role("button", name="Ajouter au panier").first.click()
    expect(page.locator("#notification-panier")).to_be_visible()
    page.goto("/paiement")
    page.fill("#adresse", "court")
    page.get_by_role("button", name="Continuer vers le paiement").click()
    expect(page.locator("#erreur-adresse")).to_contain_text("au moins 8 caractères")
    expect(page.locator("#adresse")).to_be_focused()
    page.fill("#adresse", "Médina, rue 11, près de la pharmacie")
    page.get_by_role("button", name="Continuer vers le paiement").click()
    expect(page.locator("#titre-paiement")).to_be_focused()
    page.get_by_text("Paiement à la livraison").click()
    page.get_by_role("button", name=re.compile("^Confirmer et payer")).click()
    expect(page.get_by_role("heading", name="Merci, votre commande est confirmée.")).to_be_visible()


def test_compte_modifier_ses_informations(page):
    inscrire(page)
    page.goto("/compte")
    page.fill("#profil-nom", "Awa Ndiaye")
    page.get_by_role("button", name="Enregistrer").click()
    expect(page.locator(".flash.ok")).to_contain_text("Vos informations ont été mises à jour.")
    expect(page.locator("h1")).to_have_text("Bonjour Awa")


def test_interface_en_anglais_jusque_dans_le_javascript(page):
    page.goto("/langue/en?retour=/categorie/mode")
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.locator(".carte-ajout button:not([disabled])").first.click()
    expect(page.locator("#notification-panier .notification-titre")).to_contain_text("added to your cart")
    page.locator("#notification-voir-panier").click()
    expect(page.locator("#mini-panier-jauge")).to_contain_text(re.compile("free delivery", re.I))


def test_mobile_menu_lateral_et_aucun_debordement(navigateur, serveur):
    contexte = navigateur.new_context(base_url=serveur, viewport={"width": 375, "height": 740}, is_mobile=True,
                                      has_touch=True, service_workers="block")
    page = contexte.new_page()
    for url in ["/", "/categorie/mode", "/produit/robe-wax-adja", "/panier", "/compte/connexion", "/recherche?q=wax"]:
        page.goto(url)
        largeur = page.evaluate("document.documentElement.scrollWidth")
        assert largeur <= 375, f"{url} : la page déborde ({largeur} px)"
    page.goto("/")
    page.get_by_role("button", name="Menu").click()
    expect(page.get_by_role("dialog", name="Menu")).to_be_visible()
    expect(page.locator("#fermer-menu")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#menu-mobile")).to_be_hidden()
    contexte.close()


def test_le_site_reste_clair_meme_si_l_appareil_est_en_mode_sombre(navigateur, serveur):
    contexte = navigateur.new_context(base_url=serveur, color_scheme="dark", service_workers="block")
    page = contexte.new_page()
    page.goto("/")
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(247, 248, 250)"   # --fond (theme.css)
    contexte.close()


def test_page_hors_ligne_du_service_worker(navigateur, serveur):
    contexte = navigateur.new_context(base_url=serveur)
    page = contexte.new_page()
    page.goto("/")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()   # la page est maintenant contrôlée par le service worker
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    # La page hors ligne doit être en cache avant de couper le réseau (installation asynchrone du service worker).
    for _ in range(50):
        if page.evaluate("() => caches.match('/hors-ligne').then(r => !!r)"):
            break
        page.wait_for_timeout(100)
    contexte.set_offline(True)
    page.goto("/categorie/maison")
    expect(page.get_by_role("heading", name="Pas de connexion pour le moment")).to_be_visible()
    contexte.set_offline(False)
    contexte.close()


def test_back_office_ajouter_puis_supprimer_une_photo(page, tmp_path):
    from PIL import Image
    fichier = tmp_path / "photo.jpg"
    Image.new("RGB", (600, 500), "#E5A33D").save(fichier)
    page.goto("/admin/connexion")
    page.fill("#mdp", "admin-e2e")
    page.get_by_role("button", name="Se connecter").click()
    page.goto("/admin/catalogue?filtre=sans_photo")
    ligne = page.locator(".admin-produit").first
    nom = ligne.locator(".admin-produit-identite b").inner_text()
    bouton = ligne.get_by_text("Ajouter une photo")
    expect(bouton).to_be_visible()                      # visible sans rien déplier
    with page.expect_file_chooser() as choix:
        bouton.click()
    choix.value.set_files(fichier)
    expect(page.locator(".admin-flash")).to_contain_text(f"Photo de « {nom} » mise à jour.")
    page.goto("/admin/catalogue")
    ligne = page.locator(".admin-produit", has_text=nom)
    expect(ligne.get_by_text("Changer la photo")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    ligne.get_by_role("button", name=re.compile("^Supprimer la photo")).click()
    expect(page.locator(".admin-flash")).to_contain_text(f"Photo de « {nom} » supprimée")
    expect(page.locator(".admin-produit", has_text=nom).get_by_text("Ajouter une photo")).to_be_visible()
