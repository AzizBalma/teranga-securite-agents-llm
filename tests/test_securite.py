"""Sécurité HTTP : CSRF sur toutes les routes POST, en-têtes, HTTPS derrière le proxy d'Azure, limites."""
import re
from pathlib import Path

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app
from tests.test_site import ClientTest

GABARITS = Path(__file__).resolve().parent.parent / "app" / "templates"
PAGES = ["/", "/categorie/mode", "/recherche?q=wax", "/produit/robe-wax-adja", "/panier",
         "/compte/connexion", "/admin/connexion", "/page-inexistante"]


def routes_post() -> list[str]:
    """Toutes les routes POST de l'application, paramètres de chemin remplacés par une valeur valide."""
    chemins = []
    for route in app.routes:
        if isinstance(route, APIRoute) and "POST" in route.methods:
            chemins.append(re.sub(r"\{[^}]+\}", "1", route.path))
    return chemins


# ---------------------------------------------------------------- CSRF

def test_toutes_les_routes_post_exigent_le_jeton_csrf():
    chemins = routes_post()
    assert len(chemins) >= 20                     # garde-fou : la découverte des routes fonctionne
    brut = TestClient(app)
    brut.get("/")                                 # session ouverte, mais aucun jeton envoyé
    for chemin in chemins:
        for envoi in ({"data": {"x": "1"}}, {"json": {"message": "bonjour"}}):
            r = brut.post(chemin, **envoi, follow_redirects=False)
            assert r.status_code == 403, f"{chemin} accepte un POST sans jeton CSRF ({r.status_code})"


def test_jeton_csrf_d_une_autre_session_refuse():
    victime, attaquant = ClientTest(app), TestClient(app)
    jeton = re.search(r'name="csrf-token" content="([^"]+)"', victime.get("/").text).group(1)
    attaquant.get("/")
    r = attaquant.post("/panier/ajouter", data={"produit_id": 1, "csrf_token": jeton})
    assert r.status_code == 403


def test_tous_les_formulaires_post_contiennent_le_jeton():
    for gabarit in GABARITS.rglob("*.html"):
        for formulaire in re.findall(r"<form\b[^>]*method=\"post\"[^>]*>.*?</form>", gabarit.read_text(encoding="utf-8"),
                                     flags=re.S | re.I):
            assert 'name="csrf_token"' in formulaire, f"{gabarit.name} : formulaire POST sans jeton CSRF"


# ---------------------------------------------------------------- en-têtes HTTP

def test_en_tetes_de_securite_sur_toutes_les_pages():
    c = ClientTest(app)
    for url in PAGES:
        r = c.get(url)
        csp = r.headers["content-security-policy"]
        script_src = re.search(r"script-src ([^;]+)", csp).group(1)
        assert "'unsafe-inline'" not in script_src and "'unsafe-eval'" not in script_src, url
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "default-src 'self'" in csp
        assert "fonts.googleapis.com" not in csp            # polices hébergées sur le site
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert "camera=()" in r.headers["permissions-policy"]
        assert r.headers["cross-origin-opener-policy"] == "same-origin"


def test_aucun_script_en_ligne_que_la_csp_bloquerait():
    c = ClientTest(app)
    c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
    for url in PAGES + ["/admin", "/admin/catalogue", "/admin/assistant"]:
        html = c.get(url).text
        for balise in re.findall(r"<script\b[^>]*>", html):
            # Seuls les blocs de données (JSON-LD, textes de l'interface) sont autorisés en ligne : jamais exécutés.
            assert ("src=" in balise or 'type="application/ld+json"' in balise
                    or 'type="application/json"' in balise), f"{url} : script en ligne {balise}"
        assert not re.search(r"\son(click|change|submit|load|input)=", html), f"{url} : gestionnaire en ligne"
        for script in re.findall(r'<script src="(/static/js/[^"?]+)', html):
            assert c.get(script).status_code == 200, script


def test_https_derriere_le_proxy_d_azure():
    """App Service transmet X-Forwarded-Proto : cookie Secure, HSTS et URL publiques en https."""
    c = TestClient(app)
    r = c.get("/", headers={"X-Forwarded-Proto": "https"})
    assert r.headers["strict-transport-security"].startswith("max-age=31536000")
    assert "secure" in r.headers["set-cookie"].lower()
    assert 'rel="canonical" href="https://' in r.text
    assert "<loc>https://" in c.get("/sitemap.xml", headers={"X-Forwarded-Proto": "https"}).text
    local = TestClient(app).get("/")                 # en HTTP local : pas de HSTS
    assert "strict-transport-security" not in local.headers


# ---------------------------------------------------------------- limites

def test_limite_de_l_assistant_en_flux_avec_message_clair():
    c = ClientTest(app)
    jeton = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").text).group(1)
    codes = [c.post("/api/assistant/flux", json={"message": "bonjour"}, headers={"X-CSRF-Token": jeton}).status_code
             for _ in range(21)]
    assert codes[:20] == [200] * 20 and codes[20] == 429
    r = c.post("/api/assistant/flux", json={"message": "encore"}, headers={"X-CSRF-Token": jeton})
    assert r.status_code == 429 and "20 messages par minute" in r.json()["reponse"]


def test_limite_de_connexion_avec_message_clair():
    c = ClientTest(app)
    for _ in range(5):
        c.post("/compte/connexion", data={"email": "personne@test.sn", "mot_de_passe": "faux"})
    r = c.post("/compte/connexion", data={"email": "personne@test.sn", "mot_de_passe": "faux"})
    assert "Trop de tentatives de connexion. Réessayez dans 10 minutes." in r.text


def test_widget_affiche_le_message_du_serveur_en_cas_de_refus():
    """Le widget doit afficher le message de limite au lieu de « Connexion impossible »."""
    script = (GABARITS.parent / "static" / "js" / "assistant.js").read_text(encoding="utf-8")
    debut_try = script.index("try {", script.index("const csrf ="))
    assert script.index("const csrf =") < debut_try          # visible aussi dans l'appel de secours
    assert "[403, 413, 422, 429].includes(rep.status)" in script


# ---------------------------------------------------------------- secrets de production

def test_azure_refuse_de_demarrer_sans_secret_key_ni_mot_de_passe_admin():
    import os
    import subprocess
    import sys
    # Valeurs vides : load_dotenv ne remplace pas une variable déjà définie, le .env local est donc ignoré.
    env = {**os.environ, "SECRET_KEY": "", "ADMIN_PASSWORD": "", "WEBSITE_SITE_NAME": "teranga-test"}
    resultat = subprocess.run([sys.executable, "-c", "import app.config"], env=env, cwd=Path(__file__).parent.parent,
                              capture_output=True, text=True)
    assert resultat.returncode != 0
    assert "SECRET_KEY" in resultat.stderr and "ADMIN_PASSWORD" in resultat.stderr


# ---------------------------------------------------------------- sessions et inscriptions

def test_changer_le_mot_de_passe_admin_ferme_les_sessions_admin(monkeypatch):
    from app import config
    with ClientTest(app) as c:
        c.post("/admin/connexion", data={"mot_de_passe": "admin-test"})
        assert c.get("/admin", follow_redirects=False).status_code == 200
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "nouveau-mot-de-passe-admin")
        assert c.get("/admin", follow_redirects=False).headers["location"] == "/admin/connexion"


def test_inscriptions_limitees_par_navigateur():
    with ClientTest(app) as c:
        for i in range(5):
            c.post("/compte/inscription", data={"nom": "Awa Diop", "email": f"limite{i}@test.sn",
                                                "mot_de_passe": "motdepasse1"})
            c.post("/compte/deconnexion")
        r = c.post("/compte/inscription", data={"nom": "Awa Diop", "email": "limite5@test.sn",
                                                "mot_de_passe": "motdepasse1"}, follow_redirects=True)
        assert "Trop de créations de compte" in r.text
    from sqlalchemy import select
    from app.models import Client, SessionLocal
    with SessionLocal() as s:
        assert not s.scalar(select(Client).where(Client.email == "limite5@test.sn"))


def test_inscriptions_limitees_pour_tous_les_visiteurs(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "INSCRIPTIONS_PAR_10_MINUTES", 2)
    for i in range(3):
        with ClientTest(app) as c:   # nouveau navigateur à chaque fois : seule la limite globale joue
            r = c.post("/compte/inscription", data={"nom": "Awa Diop", "email": f"global{i}@test.sn",
                                                    "mot_de_passe": "motdepasse1"}, follow_redirects=True)
    assert "Trop de créations de compte" in r.text


def test_traces_application_insights_sans_parametres_d_adresse():
    from app.traces import _sans_parametres
    assert _sans_parametres("/compte/reinitialiser?token=abc") == "/compte/reinitialiser?[masqué]"
    assert _sans_parametres("https://site/compte/reinitialiser?token=abc").endswith("?[masqué]")
    assert "abc" not in _sans_parametres("/compte/reinitialiser?token=abc")
    assert _sans_parametres("/produit/robe-wax-adja") == "/produit/robe-wax-adja"
