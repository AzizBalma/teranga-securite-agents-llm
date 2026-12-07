"""Audit axe-core (règles WCAG 2.1 A et AA) des pages clés, sur ordinateur et sur mobile."""
import uuid

import pytest

axe_module = pytest.importorskip("axe_playwright_python.sync_playwright", reason="axe-playwright-python non installé")
pytestmark = pytest.mark.navigateur
AXE = axe_module.Axe()
OPTIONS = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}

PAGES = ["/", "/categorie/mode", "/produit/robe-wax-adja", "/recherche?q=wax", "/recherche?q=zzzz", "/nouveautes",
         "/panier", "/compte/connexion", "/livraison-retours", "/a-propos", "/page-inexistante"]


def violations(page) -> list[str]:
    # Les contrastes se mesurent une fois les panneaux ouverts (pas pendant leur fondu d'apparition).
    # (Attente interrogée depuis Python : la CSP du site interdit l'évaluation de texte dans la page.)
    for _ in range(50):
        if page.evaluate("() => document.getAnimations().every(a => a.playState !== 'running' || a.effect?.getTiming().iterations === Infinity)"):
            break
        page.wait_for_timeout(50)
    resultat = AXE.run(page, options=OPTIONS)
    return [f"{v['id']} ({v['impact']}) : {v['help']} → {[n['target'] for n in v['nodes']][:3]}"
            for v in resultat.response["violations"]]


def preparer_panier_et_compte(page):
    page.goto("/compte/connexion#panneau-inscription")
    page.fill("#nom", "Awa Diop")
    page.fill("#email2", f"axe-{uuid.uuid4().hex[:8]}@test.sn")
    page.fill("#mdp2", "motdepasse1")
    page.get_by_role("button", name="Créer mon compte").click()
    page.goto("/produit/robe-wax-adja")
    page.get_by_role("button", name="Ajouter au panier").first.click()
    page.locator("#notification-panier").wait_for()


@pytest.mark.parametrize("largeur", [1280, 375])
def test_pages_sans_violation_wcag(navigateur, serveur, largeur):
    # Animations coupées : axe mesurerait sinon les contrastes d'un texte encore en train d'apparaître.
    contexte = navigateur.new_context(base_url=serveur, viewport={"width": largeur, "height": 900},
                                      service_workers="block", reduced_motion="reduce")
    page = contexte.new_page()
    preparer_panier_et_compte(page)
    problemes = {}
    for url in PAGES + ["/paiement", "/compte", "/panier"]:
        page.goto(url)
        page.wait_for_load_state("networkidle")
        if trouve := violations(page):
            problemes[url] = trouve
    # Composants ouverts par JavaScript : mini-panier, assistant, suggestions
    page.goto("/")
    page.locator(".action-panier").click()
    page.locator("#mini-panier-lignes .mini-panier-ligne").first.wait_for()
    if trouve := violations(page):
        problemes["mini-panier"] = trouve
    page.keyboard.press("Escape")
    page.locator("#assistant-ouvrir").click()
    if trouve := violations(page):
        problemes["assistant"] = trouve
    contexte.close()
    assert not problemes, "\n".join(f"{url} :\n  " + "\n  ".join(v) for url, v in problemes.items())
