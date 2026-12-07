"""Application web Teranga Market : site, assistant et back-office.

Lancer en local :  uvicorn app.main:app --reload
"""
import base64
import csv
import hashlib
import io
import json
import secrets
from functools import lru_cache
import time
import uuid
from urllib.parse import quote, urlencode
import logging
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from markupsafe import Markup, escape

from app import auth, config, courriels, photos, services as S, statistiques, traces
from app import i18n
from app.assistant import orchestrateur
from app.assistant.outils import Contexte
from app.catalogue import charger_catalogue
from app.models import (Avis, Categorie, Client, CodePromo, Commande, Conversation, DemandeContact,
                        DemandeRetour, Favori, JetonReinitialisation, Produit, SessionLocal)
from app.models import erreur_base_temporaire, executer_avec_reessais, engine
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

DOSSIER = config.RACINE / "app"
MESSAGES_ASSISTANT_PAR_MINUTE = 120   # tous visiteurs confondus
INSCRIPTIONS_PAR_10_MINUTES = 30      # tous visiteurs confondus
logger = logging.getLogger(__name__)


async def protection_csrf(request: Request):
    if request.method != "POST":
        return
    attendu = request.session.get("csrf_token")
    fourni = request.headers.get("X-CSRF-Token")
    if not fourni and request.headers.get("content-type", "").startswith(
            ("application/x-www-form-urlencoded", "multipart/form-data")):
        donnees = await request.form()
        fourni = donnees.get("csrf_token")
    if not attendu or not fourni or not secrets.compare_digest(str(fourni), attendu):
        raise HTTPException(403, "Jeton CSRF invalide ou manquant.")


_catalogue_pret = False


def preparer_catalogue(**reessais) -> None:
    """Charge le catalogue une seule fois, dès que la base répond."""
    global _catalogue_pret
    if not _catalogue_pret:
        executer_avec_reessais(charger_catalogue, **reessais)
        _catalogue_pret = True


@asynccontextmanager
async def demarrage(_app):
    try:
        preparer_catalogue(tentatives=10, delai_initial=1, delai_max=15, duree_max=120)
    except Exception as erreur:
        if not erreur_base_temporaire(erreur):
            raise
        # Le site démarre quand même : le catalogue sera chargé à la première requête.
        logger.warning("La base reste indisponible au démarrage : %s", erreur)
    yield


app = FastAPI(title=config.NOM_BOUTIQUE, lifespan=demarrage,
              dependencies=[Depends(protection_csrf)])
app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, same_site="lax",
                   max_age=60 * 60 * 24 * 14, https_only=False)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.mount("/static", StaticFiles(directory=DOSSIER / "static"), name="static")
# Photos envoyées depuis le back-office : dossier persistant, hors du code déployé.
app.mount("/medias/photos", StaticFiles(directory=config.DOSSIER_PHOTOS_TELEVERSEES, check_dir=False), name="medias")
templates = Jinja2Templates(directory=DOSSIER / "templates")
templates.env.filters["fcfa"] = lambda v: f"{int(v):,}".replace(",", "\u202f") + "\u00a0F"
# image_produit(240) : miniature WebP d'au moins 240 px de large quand elle existe.
templates.env.filters["image_produit"] = lambda p, largeur=None: (
    photos.vignette(S.image_produit(p), largeur) if largeur else S.image_produit(p))
templates.env.filters["vignette"] = photos.vignette
templates.env.globals["srcset_photo"] = photos.srcset
templates.env.tests["avec_photo"] = S.a_une_photo


def image_responsive(p: Produit, alt: str, largeurs: tuple[int, ...], sizes: str, taille: int,
                     lazy: bool = True, prioritaire: bool = False) -> Markup:
    """Balise <img> d'un produit : miniature adaptée par défaut, srcset pour que le navigateur choisisse."""
    url = S.image_produit(p)
    attributs = [f'src="{escape(photos.vignette(url, largeurs[0]))}"']
    if jeu := photos.srcset(url):
        attributs += [f'srcset="{escape(jeu)}"', f'sizes="{escape(sizes)}"']
    attributs += [f'alt="{escape(alt)}"', f'width="{taille}"', f'height="{taille}"']
    attributs.append('loading="lazy"' if lazy else 'fetchpriority="high"' if prioritaire else "")
    return Markup(f"<img {' '.join(a for a in attributs if a)}>")


templates.env.globals["image_responsive"] = image_responsive
templates.env.globals["statuts_possibles"] = S.statuts_possibles
templates.env.globals["icones_notification"] = sorted({icone for icone, _ton in S.GENRES_NOTIFICATION.values()} | {"fermer"})
# Accord en nombre pour l'affichage : 0 et 1 au singulier (« 1 commande »), au-delà au pluriel.
templates.env.filters["accord"] = lambda n, singulier, pluriel=None: singulier if (n or 0) <= 1 else (pluriel or singulier + "s")


@lru_cache(maxsize=512)
def _empreinte_statique(chemin: str, modifie_le: int) -> str:
    return hashlib.sha256((DOSSIER / "static" / chemin).read_bytes()).hexdigest()[:10]


def url_statique(chemin: str) -> str:
    """Adresse d'un fichier statique suivie de l'empreinte de son contenu.

    Les fichiers sont mis en cache un an par les navigateurs : l'empreinte change dès que le fichier
    change, ce qui force le rechargement sans numéro de version à tenir à jour à la main.
    """
    fichier = DOSSIER / "static" / chemin
    try:
        return f"/static/{chemin}?v={_empreinte_statique(chemin, fichier.stat().st_mtime_ns)}"
    except OSError:
        return f"/static/{chemin}"


templates.env.globals["statique"] = url_statique


@app.middleware("http")
async def cache_statiques(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@app.middleware("http")
async def securite_http(request: Request, call_next):
    response = await call_next(request)
    # Aucun script en ligne n'est autorisé : tout le JavaScript est servi depuis /static/js.
    # Les polices sont hébergées sur le site : aucun domaine externe n'est nécessaire.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'self'; frame-ancestors 'none'; "
        "form-action 'self'; object-src 'none'; img-src 'self' data:; "
        "font-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'"
    )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        cookies = response.headers.getlist("set-cookie")
        if cookies:
            del response.headers["set-cookie"]
        for valeur in cookies:
            if " secure" not in valeur.lower():
                valeur += "; Secure"
            response.headers.append("set-cookie", valeur)
    return response


# Sur App Service, le HTTPS s'arrête au proxy d'Azure, qui transmet X-Forwarded-Proto.
# Ajouté en dernier, ce middleware s'exécute en premier : request.url est en https:// pour la suite
# (cookie de session « Secure », en-tête HSTS, URL canoniques et sitemap). Seul le proxy d'Azure
# peut joindre l'application, d'où la confiance accordée à ses en-têtes.
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")


def db(request: Request):
    preparer_catalogue()
    with SessionLocal() as s:
        verifier_session_client(request, s)
        yield s


def ouvrir_session_client(request: Request, c: Client) -> None:
    request.session["client_id"] = c.id
    request.session["client_empreinte"] = auth.empreinte_session(c)


def verifier_session_client(request: Request, s: Session) -> None:
    """Oublie le client d'une session ouverte avant un changement de mot de passe ou une suppression de compte.

    Faite avant chaque route, la vérification vaut aussi pour l'identité transmise aux agents.
    """
    cid = request.session.get("client_id")
    if cid is None:
        return
    c = s.get(Client, cid)
    if not c or not secrets.compare_digest(request.session.get("client_empreinte", ""), auth.empreinte_session(c)):
        request.session.pop("client_id", None)
        request.session.pop("client_empreinte", None)


def sid(request: Request) -> str:
    if "sid" not in request.session:
        request.session["sid"] = uuid.uuid4().hex
    return request.session["sid"]


def conversation_courante(request: Request) -> str:
    """Conversation de l'assistant : celle du compte si le client est connecté, sinon celle du navigateur."""
    return S.conversation_assistant(sid(request), request.session.get("client_id"))


def rattacher_conversation(request: Request, s: Session, c: Client) -> None:
    if "sid" in request.session:
        S.rattacher_conversation(s, request.session["sid"], c.id)


def client_connecte(request: Request, s: Session) -> Client | None:
    cid = request.session.get("client_id")
    return s.get(Client, cid) if cid else None


def favoris_ids(request: Request, s: Session) -> set[int]:
    ids = {int(i) for i in request.session.get("favoris", [])}
    client = client_connecte(request, s)
    if client:
        ids.update(s.scalars(select(Favori.produit_id).where(Favori.client_id == client.id)))
    return ids


def fusionner_favoris(request: Request, s: Session, client: Client) -> None:
    ids = {int(i) for i in request.session.pop("favoris", [])}
    existants = set(s.scalars(select(Favori.produit_id).where(Favori.client_id == client.id)))
    for produit_id in ids - existants:
        if s.get(Produit, produit_id):
            s.add(Favori(client_id=client.id, produit_id=produit_id))
    s.commit()


def page(request: Request, s: Session, gabarit: str, **contexte) -> HTMLResponse:
    panier = S.resume_panier(s, sid(request), request.session.get("code_promo", ""))
    url_canonique = str(request.url.replace(query=""))
    contexte.setdefault("seo_title", config.NOM_BOUTIQUE)
    contexte.setdefault("seo_description", tr(request, "seo_default_desc"))
    contexte.setdefault("seo_image", f"{str(request.base_url).rstrip('/')}/static/img/partage.png")   # PNG : WhatsApp et Facebook ignorent le SVG
    code_langue = i18n.langue(request)
    contexte.setdefault("assistant_hors_ligne", config.ASSISTANT_HORS_LIGNE)
    request.session.setdefault("csrf_token", secrets.token_urlsafe(32))
    client = client_connecte(request, s)
    ids_favoris = favoris_ids(request, s)
    response = templates.TemplateResponse(request, gabarit, {
        "boutique": config.NOM_BOUTIQUE, "categories": S.categories(s),
        "client": client, "nb_panier": panier["nombre"],
        "nb_notifications": S.nombre_notifications_non_lues(s, client.id) if client else 0,
        "flash": request.session.pop("flash", None), **contexte,
        "url_canonique": url_canonique,
        "favoris_ids": ids_favoris, "nb_favoris": len(ids_favoris),
        "langue": code_langue, "t": lambda cle, /, **kwargs: i18n.t(cle, code_langue, **kwargs),
        "locale": i18n.LOCALES[code_langue], "textes_js": i18n.textes_js(code_langue),
        "livraison_offerte_des": config.LIVRAISON_GRATUITE_DES,
        "seuil_stock_limite": S.SEUIL_STOCK_LIMITE,
        "csrf_token": request.session["csrf_token"],
        "annee": date.today().year,
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/langue/{code}")
def changer_langue(request: Request, code: str, retour: str = "/"):
    if code not in i18n.LANGUES:
        raise HTTPException(400, "Langue non prise en charge.")
    request.session["langue"] = code
    return RedirectResponse(chemin_interne(retour, "/"), 303)


def produits_recents(request: Request, s: Session, exclure: int | None = None) -> list[Produit]:
    ids = []
    for produit_id in request.session.get("produits_vus", []):
        if int(produit_id) != exclure and int(produit_id) not in ids:
            ids.append(int(produit_id))
    if not ids:
        return []
    produits = {p.id: p for p in s.scalars(
        select(Produit).options(selectinload(Produit.categorie))
        .where(Produit.id.in_(ids), Produit.en_ligne)
    )}
    return [produits[produit_id] for produit_id in ids if produit_id in produits][:6]


def enregistrer_produit_vu(request: Request, produit_id: int) -> None:
    ids = [int(i) for i in request.session.get("produits_vus", []) if int(i) != produit_id]
    request.session["produits_vus"] = ([produit_id] + ids)[:6]


def chemin_interne(cible: str, defaut: str = "/") -> str:
    """Ne redirige que vers une page du site : « //autre-site.com » ou « /\\autre-site.com » sont refusés."""
    if cible.startswith("/") and not cible.startswith(("//", "/\\")):
        return cible
    return defaut


def flash(request: Request, texte: str, genre: str = "ok") -> None:
    request.session["flash"] = {"texte": texte, "genre": genre}


def tr(request: Request, cle: str, /, **valeurs) -> str:
    """Texte de l'interface dans la langue choisie par le visiteur."""
    return i18n.t(cle, i18n.langue(request), **valeurs)


fcfa = templates.env.filters["fcfa"]


def depasser_limite_session(request: Request, cle: str, maximum: int, fenetre: int) -> bool:
    maintenant = datetime.now(timezone.utc).timestamp()
    valeurs = [float(v) for v in request.session.get(cle, [])
               if maintenant - float(v) < fenetre]
    depassee = len(valeurs) >= maximum
    if not depassee:
        valeurs.append(maintenant)
    request.session[cle] = valeurs
    return depassee


def csrf_token(request: Request) -> str:
    request.session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return request.session["csrf_token"]


def politiques_sections() -> list[dict[str, object]]:
    sections: list[dict[str, object]] = []
    courant: dict[str, object] | None = None
    for ligne in (config.RACINE / "docs" / "politiques.md").read_text(encoding="utf-8").splitlines():
        if ligne.startswith("## "):
            courant = {"titre": ligne[3:].strip(), "lignes": []}
            sections.append(courant)
        elif courant is not None and courant["lignes"] and ligne.startswith((" ", "\t")) and ligne.strip():
            # Ligne indentée : suite du point précédent (Markdown), et non un nouveau paragraphe.
            courant["lignes"][-1] += " " + ligne.strip()
        elif courant is not None and ligne.strip():
            courant["lignes"].append(ligne.strip())
    return sections


@app.exception_handler(404)
async def page_introuvable(request: Request, _exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Ressource introuvable."}, status_code=404)
    try:
        with SessionLocal() as s:
            reponse = page(request, s, "404.html", seo_title=f"Page introuvable | {config.NOM_BOUTIQUE}")
    except Exception:
        # Base indisponible : la page autonome s'affiche sans catégories plutôt qu'une erreur 500
        logger.warning("Page 404 affichée sans la base de données", exc_info=True)
        return templates.TemplateResponse(request, "erreur.html", {"code": 404}, status_code=404)
    reponse.status_code = 404
    return reponse


async def erreur_serveur(request: Request, exc: Exception):
    """Toute erreur imprévue : page rassurante, sans détail technique pour le visiteur.

    La référence affichée permet de retrouver l'erreur complète dans les journaux d'App Service.
    """
    reference = secrets.token_hex(4).upper()
    logger.error("Erreur %s sur %s %s", reference, request.method, request.url.path, exc_info=exc)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"reponse": "Un incident technique est survenu. Réessayez dans un instant.",
                             "reference": reference}, status_code=500)
    chemin = request.url.path if request.method == "GET" else "/"
    return templates.TemplateResponse(request, "erreur.html", {"reference": reference, "chemin": chemin},
                                      status_code=500, headers={"Cache-Control": "no-store"})


app.add_exception_handler(Exception, erreur_serveur)


async def base_indisponible(request: Request, exc: Exception):
    # Seules les coupures de connexion affichent la page de réveil ; les autres erreurs SQL restent des erreurs.
    if not erreur_base_temporaire(exc):
        return await erreur_serveur(request, exc)
    entetes = {"Retry-After": "15", "Cache-Control": "no-store"}
    if request.url.path.startswith("/api/"):
        return JSONResponse({"reponse": "La boutique se réveille, réessayez dans quelques instants."},
                            status_code=503, headers=entetes)
    return templates.TemplateResponse(request, "base-indisponible.html", status_code=503, headers=entetes)


app.add_exception_handler(DBAPIError, base_indisponible)


@app.get("/livraison-retours", response_class=HTMLResponse)
def livraison_retours(request: Request, s: Session = Depends(db)):
    sections = [section for section in politiques_sections()
                if section["titre"] in {"Livraison", "Retours et remboursements"}]
    return page(request, s, "politique.html", titre="Livraison et retours",
                introduction="Les informations pratiques de Teranga Market, à consulter avant et après votre achat.",
                sections=sections)


@app.get("/informations/paiement", response_class=HTMLResponse)
def informations_paiement(request: Request, s: Session = Depends(db)):
    sections = [section for section in politiques_sections() if section["titre"] == "Paiement"]
    return page(request, s, "politique.html", titre="Paiement",
                introduction="Les moyens de paiement proposés par Teranga Market et les règles applicables.",
                sections=sections)


@app.get("/a-propos", response_class=HTMLResponse)
def a_propos(request: Request, s: Session = Depends(db)):
    return page(request, s, "a-propos.html", titre="À propos")


@app.get("/mentions-legales", response_class=HTMLResponse)
def mentions_legales(request: Request, s: Session = Depends(db)):
    return page(request, s, "legal.html", titre="Mentions légales",
                sections=[{"titre": "Démonstration", "lignes": [
                    "Cette page présente un contenu de démonstration et ne constitue pas des mentions légales définitives.",
                    "Les informations d'éditeur, d'hébergement et de contact devront être complétées avant toute mise en production.",
                ]}])


@app.get("/conditions-generales-vente", response_class=HTMLResponse)
def conditions_generales_vente(request: Request, s: Session = Depends(db)):
    return page(request, s, "legal.html", titre="Conditions générales de vente",
                sections=[{"titre": "Démonstration", "lignes": [
                    "Ce document est un contenu de démonstration. Il devra être relu et adapté avec les informations juridiques réelles de la boutique.",
                    "Les prix, la livraison, le paiement et les retours sont décrits dans les politiques de la boutique.",
                ]}])


@app.get("/politique-confidentialite", response_class=HTMLResponse)
def politique_confidentialite(request: Request, s: Session = Depends(db)):
    return page(request, s, "legal.html", titre="Politique de confidentialité",
                sections=[{"titre": "Démonstration", "lignes": [
                    "Cette politique est fournie à titre de démonstration et ne remplace pas une analyse juridique.",
                    "Le site utilise une session pour le panier et le compte client. Les conversations de l'assistant sont journalisées dans les traces du projet.",
                    "Vos échanges avec l'assistant sont conservés 7 jours pour qu'il garde le fil de la discussion. Si vous êtes connecté, ils sont rattachés à votre compte et vous les retrouvez sur tous vos appareils.",
                    "Le bouton « Nouvelle conversation » de l'assistant efface immédiatement cet historique.",
                ]}])


# ---------------------------------------------------------------- vitrine

@app.get("/", response_class=HTMLResponse)
def accueil(request: Request, s: Session = Depends(db)):
    # Vitrine : les nouveautés photographiées d'abord
    nouveautes = sorted(s.scalars(select(Produit).options(selectinload(Produit.categorie))
                                  .where(Produit.nouveaute, Produit.en_ligne)),
                        key=lambda p: not S.a_une_photo(p))[:10]
    photos_nouveautes = {S.image_produit(p) for p in nouveautes}
    # Visuel d'accueil choisi avant les univers : leurs cartes évitent ensuite ces photos.
    hero = S.photos_hero(s, photos_nouveautes)
    vitrine = S.vitrine_categories(s, eviter=photos_nouveautes | {S.image_produit(p) for p in hero})
    return page(request, s, "accueil.html", nouveautes=nouveautes, vitrine=vitrine,
                photos_hero=hero, offre=S.offre_accueil(s),
                petits_prix=S.petits_prix(s, exclure={p.id for p in nouveautes}), prix_doux=S.PRIX_DOUX,
                produits_recents=produits_recents(request, s),
                seo_title=tr(request, "seo_home_title"), seo_description=tr(request, "seo_home_desc"))


def _entier(valeur: str | None) -> int | None:
    """Prix saisi dans l'URL : une valeur invalide est ignorée au lieu de provoquer une erreur."""
    try:
        return int(float(valeur.replace(" ", "").replace("\u202f", ""))) if valeur else None
    except ValueError:
        return None


def liste_filtree(request: Request, s: Session, chemin: str, requete: str = "",
                  categorie: str | None = None, limite: int = 100) -> dict:
    """Produits filtrés en base selon les paramètres GET, et filtres actifs avec leur lien de retrait."""
    params = request.query_params
    prix_min, prix_max, tri = S.normaliser_filtres(_entier(params.get("prix_min")),
                                                  _entier(params.get("prix_max")), params.get("tri", ""))
    en_stock = params.get("en_stock") in ("1", "true", "on")
    nouveautes = params.get("nouveautes") in ("1", "true", "on")
    produits = S.trier_produits(S.rechercher_produits(s, requete, categorie, prix_max, limite, prix_min=prix_min,
                                                      en_stock=en_stock, nouveautes=nouveautes), tri,
                                photos_d_abord=not requete)
    # Paramètres normalisés : l'URL de chaque lien de retrait reste propre et partageable
    courants = {"q": requete or None, "prix_min": prix_min, "prix_max": prix_max,
                "en_stock": 1 if en_stock else None, "nouveautes": 1 if nouveautes else None,
                "tri": tri if tri != "pertinence" else None}

    def url_sans(*cles: str) -> str:
        restants = {k: v for k, v in courants.items() if v is not None and k not in cles}
        return chemin + (f"?{urlencode(restants)}" if restants else "")

    montant = lambda v: f"{v:,}".replace(",", "\u202f") + " F"
    actifs = [(cle, libelle) for cle, libelle in (
        ("prix_min", prix_min is not None and tr(request, "filter_from", montant=montant(prix_min or 0))),
        ("prix_max", prix_max is not None and tr(request, "filter_to", montant=montant(prix_max or 0))),
        ("en_stock", en_stock and tr(request, "in_stock_only")),
        ("nouveautes", nouveautes and tr(request, "new_arrivals"))) if libelle]
    return {"produits": produits, "nombre_resultats": len(produits), "tri": tri, "action_filtres": chemin,
            "filtres": {"prix_min": prix_min, "prix_max": prix_max, "en_stock": en_stock, "nouveautes": nouveautes},
            "filtres_actifs": [{"libelle": libelle, "url_retrait": url_sans(cle)} for cle, libelle in actifs],
            "url_reinitialiser": url_sans("prix_min", "prix_max", "en_stock", "nouveautes")}   # le tri est conservé


@app.get("/categorie/{slug}", response_class=HTMLResponse)
def categorie(slug: str, request: Request, s: Session = Depends(db)):
    cat = s.scalar(select(Categorie).where(Categorie.slug == slug))
    if not cat:
        raise HTTPException(404)
    return page(request, s, "liste.html", titre=cat.nom, sous_titre=cat.accroche,
                slug=slug, avec_filtres=True, **liste_filtree(request, s, f"/categorie/{slug}", categorie=slug),
                seo_title=f"{cat.nom} | Teranga Market",
                seo_description=tr(request, "seo_category_desc", accroche=cat.accroche, nom=cat.nom.lower()))


@app.get("/nouveautes", response_class=HTMLResponse)
def nouveautes(request: Request, s: Session = Depends(db)):
    produits = list(s.scalars(select(Produit).options(selectinload(Produit.categorie))
                              .where(Produit.nouveaute, Produit.en_ligne)))
    return page(request, s, "liste.html", titre=tr(request, "new_arrivals"), sous_titre=tr(request, "new_subtitle"),
                produits=produits, tri=None, slug=None,
                seo_title=f"{tr(request, 'new_arrivals')} | Teranga Market", seo_description=tr(request, "seo_new_desc"))


@app.get("/recherche", response_class=HTMLResponse)
def recherche(request: Request, q: str = "", s: Session = Depends(db)):
    q = q.strip()[:120]
    contexte = liste_filtree(request, s, "/recherche", requete=q, limite=40) if q else {"produits": []}
    return page(request, s, "liste.html", titre=tr(request, "results_for", q=q) if q else tr(request, "search_title"),
                sous_titre=tr(request, "refine_filters") if q else tr(request, "search_what"),
                q=q, slug=None, avec_filtres=bool(q), **contexte,
                seo_title=f"{tr(request, 'search_title')}{f' : {q}' if q else ''} | Teranga Market",
                seo_description=tr(request, "seo_search_desc"))


@app.get("/api/recherche/suggestions")
def api_suggestions(request: Request, q: str = "", s: Session = Depends(db)):
    """Suggestions pendant la saisie : produits en vente (prix lus en base) et catégories correspondantes."""
    q = q.strip()[:80]
    if len(q) < 2:
        return JSONResponse({"produits": [], "categories": []}, headers={"Cache-Control": "no-store"})
    mots = S._normaliser(q)
    categories = [{"nom": c.nom, "url": f"/categorie/{c.slug}"}
                  for c in S.categories(s) if mots in S._normaliser(c.nom)][:2]
    produits = [{"nom": p.nom, "url": f"/produit/{p.slug}", "prix": p.prix, "categorie": p.categorie.nom,
                 "image": photos.vignette(S.image_produit(p), 240)}
                for p in S.rechercher_produits(s, q, limite=6)]
    return JSONResponse({"produits": produits, "categories": categories}, headers={"Cache-Control": "no-store"})


@app.get("/produit/{slug}", response_class=HTMLResponse)
def produit(slug: str, request: Request, s: Session = Depends(db)):
    p = S.produit_par_slug(s, slug)
    if not p:
        raise HTTPException(404)
    enregistrer_produit_vu(request, p.id)
    caracs = [l.split(":", 1) for l in p.caracteristiques.splitlines() if ":" in l]
    # Suggestions photographiées en priorité ; des produits sans photo complètent seulement s'il en manque.
    similaires = [x for x in S.trier_produits(S.rechercher_produits(s, "", p.categorie.slug, limite=100), "pertinence",
                                              photos_d_abord=True) if x.id != p.id][:5]
    resume_avis = S.resume_avis(s, p.id)
    etat_avis = S.etat_avis_client(s, request.session.get("client_id"), p.id)
    # Vues supplémentaires : app/static/img/photos/<slug>-1.webp, <slug>-2.webp…
    dossier_photos = config.RACINE / "app" / "static" / "img" / "photos"
    photos = [{"url": S.image_produit(p), "alt": p.nom}]
    for index in range(1, 10):
        chemin = next((dossier_photos / f"{p.slug}-{index}{ext}" for ext in (".webp", ".jpg")
                       if (dossier_photos / f"{p.slug}-{index}{ext}").is_file()), None)
        if chemin:
            photos.append({"url": f"/static/img/photos/{chemin.name}", "alt": tr(request, "photo_view", name=p.nom, n=index + 1)})
    image_seo_url = f"{str(request.base_url).rstrip('/')}{S.image_produit(p)}"
    return page(request, s, "produit.html", p=p, caracs=caracs, similaires=similaires, photos=photos,
                produits_recents=produits_recents(request, s, exclure=p.id),
                resume_avis=resume_avis, etat_avis=etat_avis, auteur_avis=S.auteur_avis,
                seo_title=f"{p.nom} | Teranga Market",
                seo_description=p.description,
                seo_image=image_seo_url,
                infos_rassurantes=[(tr(request, f"info_{cle}_title"), tr(request, f"info_{cle}"))
                                   for cle in ("delivery", "payment", "returns")])


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap(request: Request, s: Session = Depends(db)):
    base = str(request.base_url).rstrip("/")
    urls = ["/", "/nouveautes", "/livraison-retours", "/informations/paiement", "/a-propos"]
    urls += [f"/categorie/{cat.slug}" for cat in s.scalars(select(Categorie)).all()]
    urls += [f"/produit/{p.slug}" for p in s.scalars(select(Produit).where(Produit.en_ligne)).all()]
    contenu = "\n".join(
        f"  <url><loc>{base}{chemin}</loc></url>" for chemin in urls
    )
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n' \
          '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' \
          f"{contenu}\n</urlset>\n"
    return Response(content=xml, media_type="application/xml")


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifeste(request: Request):
    """Site installable sur l'écran d'accueil du téléphone."""
    langue = i18n.langue(request)
    contenu = {
        "name": config.NOM_BOUTIQUE, "short_name": "Teranga", "lang": langue, "start_url": "/",
        "scope": "/", "display": "standalone", "background_color": "#F7F5F0", "theme_color": "#15324B",
        "description": i18n.t("footer_about", langue),
        "icons": [{"src": "/static/img/icone-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/img/icone-512.png", "sizes": "512x512", "type": "image/png"},
                  {"src": "/static/img/icone-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
    }
    return JSONResponse(contenu, media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """Service worker servi à la racine pour couvrir tout le site ; jamais mis en cache longtemps."""
    return Response((DOSSIER / "static" / "js" / "sw.js").read_text(encoding="utf-8"),
                    media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/hors-ligne", response_class=HTMLResponse, include_in_schema=False)
def hors_ligne(request: Request):
    """Page affichée par le service worker quand le réseau manque ; ne dépend pas de la base."""
    return templates.TemplateResponse(request, "hors-ligne.html")


@app.get("/robots.txt", include_in_schema=False)
def robots(request: Request):
    base = str(request.base_url).rstrip("/")
    contenu = f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /compte\nDisallow: /api/\nSitemap: {base}/sitemap.xml\n"
    return Response(content=contenu, media_type="text/plain")


# ---------------------------------------------------------------- panier

@app.get("/panier", response_class=HTMLResponse)
def panier(request: Request, s: Session = Depends(db)):
    r = S.resume_panier(s, sid(request), request.session.get("code_promo", ""))
    return page(request, s, "panier.html", panier=r)


@app.post("/panier/ajouter")
def panier_ajouter(request: Request, produit_id: int = Form(...), quantite: int = Form(1),
                   retour: str = Form("/panier"), s: Session = Depends(db)):
    try:
        S.ajouter_au_panier(s, sid(request), produit_id, quantite)
        flash(request, tr(request, "flash_added", name=s.get(Produit, produit_id).nom))
    except S.ErreurMetier as e:
        flash(request, tr(request, "flash_cart_not_modified", erreur=e), "erreur")
    return RedirectResponse(chemin_interne(retour, "/panier"), 303)


def panier_json(request: Request, s: Session) -> dict:
    """Contenu du mini-panier, recalculé en base après chaque changement."""
    panier = S.resume_panier(s, sid(request), request.session.get("code_promo", ""))
    return {
        "ok": True,
        "nombre": panier["nombre"],
        "sous_total": panier["sous_total"],
        "remise": panier["remise"],
        "code_promo": panier["code_promo"],
        "livraison": panier["livraison"],
        "total": panier["total"],
        "seuil_livraison_offerte": panier["seuil_livraison_offerte"],
        "reste_livraison_offerte": panier["reste_livraison_offerte"],
        "articles": [{**a, "image": photos.vignette(a["image"], 240)} for a in panier["articles"]],
    }


@app.get("/api/panier")
def api_panier(request: Request, s: Session = Depends(db)):
    """Contenu du panier pour le mini-panier (lecture seule, prix et stock relus en base)."""
    return JSONResponse(panier_json(request, s), headers={"Cache-Control": "no-store"})


@app.post("/api/panier/ajouter")
def api_panier_ajouter(request: Request, produit_id: int = Form(...), quantite: int = Form(1),
                       s: Session = Depends(db)):
    try:
        S.ajouter_au_panier(s, sid(request), produit_id, quantite)
    except S.ErreurMetier as e:
        return JSONResponse({"ok": False, "erreur": str(e)}, status_code=400)
    return panier_json(request, s)


@app.post("/api/panier/modifier")
def api_panier_modifier(request: Request, produit_id: int = Form(...), quantite: int = Form(...),
                        s: Session = Depends(db)):
    try:
        S.modifier_quantite(s, sid(request), produit_id, quantite)
    except S.ErreurMetier as e:
        return JSONResponse({"ok": False, "erreur": str(e)}, status_code=400)
    return panier_json(request, s)


@app.post("/panier/modifier")
def panier_modifier(request: Request, produit_id: int = Form(...), quantite: int = Form(...),
                    s: Session = Depends(db)):
    produit = s.get(Produit, produit_id)
    nom = f"« {produit.nom} »" if produit else tr(request, "flash_this_product")
    try:
        S.modifier_quantite(s, sid(request), produit_id, quantite)
        if quantite <= 0:
            flash(request, tr(request, "flash_removed", name=nom))
        else:
            flash(request, tr(request, "flash_qty_updated", n=quantite, name=nom))
    except S.ErreurMetier as e:
        flash(request, tr(request, "flash_qty_not_modified", erreur=e), "erreur")
    return RedirectResponse("/panier", 303)


def appliquer_code(request: Request, s: Session, code: str) -> tuple[str, bool]:
    """Applique ou retire le code promo de la session ; renvoie le message et s'il s'agit d'une erreur.

    La validité et la remise sont toujours calculées par services.resume_panier, à partir de la base.
    """
    if not code.strip():
        retire = request.session.pop("code_promo", "")
        if retire:
            return tr(request, "flash_code_removed", code=retire), False
        return tr(request, "flash_code_empty"), True
    r = S.resume_panier(s, sid(request), code)
    if r["erreur_code"]:
        return tr(request, "flash_code_invalid", erreur=r["erreur_code"]), True
    request.session["code_promo"] = r["code_promo"]
    return tr(request, "flash_code_applied", code=r["code_promo"], remise=fcfa(r["remise"])), False


@app.post("/panier/code")
def panier_code(request: Request, code: str = Form(""), s: Session = Depends(db)):
    message, erreur = appliquer_code(request, s, code)
    flash(request, message, "erreur" if erreur else "ok")
    return RedirectResponse("/panier", 303)


@app.post("/api/panier/code")
def api_panier_code(request: Request, code: str = Form(""), s: Session = Depends(db)):
    """Code promo sans rechargement : le récapitulatif renvoyé est recalculé en base."""
    message, erreur = appliquer_code(request, s, code)
    return JSONResponse({**panier_json(request, s), "ok": not erreur, "message": message},
                        status_code=400 if erreur else 200)


# ---------------------------------------------------------------- paiement (simulé)

@app.get("/paiement", response_class=HTMLResponse)
def paiement(request: Request, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        flash(request, tr(request, "flash_login_to_pay"))
        return RedirectResponse("/compte/connexion?suite=/paiement", 303)
    r = S.resume_panier(s, sid(request), request.session.get("code_promo", ""))
    if not r["articles"]:
        flash(request, tr(request, "flash_cart_empty"), "erreur")
        return RedirectResponse("/panier", 303)
    # Après un refus, le formulaire est réaffiché avec ce que le client avait saisi.
    saisie = request.session.pop("paiement_saisie", None) or {}
    return page(request, s, "paiement.html", panier=r,
                adresse=saisie.get("adresse") or S.derniere_adresse(s, client.id),
                adresse_precedente=not saisie.get("adresse"),
                telephone=saisie.get("telephone") or client.telephone,
                mode_paiement=saisie.get("mode_paiement", "wave"))


@app.post("/paiement")
def paiement_valider(request: Request, adresse: str = Form(...), telephone: str = Form(...),
                     mode_paiement: str = Form(...), s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion?suite=/paiement", 303)
    try:
        cmd = S.passer_commande(s, sid(request), client, adresse, telephone, mode_paiement,
                                request.session.get("code_promo", ""))
    except S.ErreurMetier as e:
        request.session["paiement_saisie"] = {"adresse": adresse[:300], "telephone": telephone[:20],
                                              "mode_paiement": mode_paiement}
        flash(request, tr(request, "flash_order_failed", erreur=e), "erreur")
        return RedirectResponse("/paiement", 303)
    request.session.pop("code_promo", None)
    return RedirectResponse(f"/compte/commande/{cmd.numero}?nouvelle=1", 303)


# ---------------------------------------------------------------- compte client

@app.get("/compte/connexion", response_class=HTMLResponse)
def connexion(request: Request, suite: str = "/compte", s: Session = Depends(db)):
    return page(request, s, "connexion.html", suite=suite)


def mode_reinitialisation() -> str:
    """« email » si l'envoi est configuré, « demo » si le lien s'affiche à l'écran, sinon « service_client »."""
    if courriels.actif():
        return "email"
    return "demo" if config.LIEN_REINITIALISATION_A_L_ECRAN else "service_client"


@app.get("/compte/mot-de-passe-oublie", response_class=HTMLResponse)
def mot_de_passe_oublie(request: Request, s: Session = Depends(db)):
    return page(request, s, "mot-de-passe-oublie.html", mode=mode_reinitialisation())


@app.post("/compte/mot-de-passe-oublie", response_class=HTMLResponse)
def mot_de_passe_oublie_post(request: Request, taches: BackgroundTasks, email: str = Form(...),
                             s: Session = Depends(db)):
    # Sans envoi d'e-mail ni mode démonstration, afficher le lien permettrait à n'importe qui de prendre
    # un compte : la page ne propose alors que le contact du service client.
    mode = mode_reinitialisation()
    if mode == "service_client":
        return page(request, s, "mot-de-passe-oublie.html", mode=mode)
    # Même réponse que le compte existe ou non, limite atteinte comprise : la page ne révèle pas
    # quelles adresses ont un compte. La limite évite d'inonder la boîte d'un client.
    limite = (depasser_limite_session(request, "reinitialisation_tentatives", 5, 600)
              or S.depasser_limite(s, S.cle_limite("reinitialisation", email), 3, 3600))
    client = None if limite else s.scalar(select(Client).where(Client.email == email.strip().lower()))
    lien_demo = None
    if client:
        token = secrets.token_urlsafe(32)
        s.add(JetonReinitialisation(
            client_id=client.id,
            empreinte=hashlib.sha256(token.encode()).hexdigest(),
            expire_le=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=30),
        ))
        s.commit()
        chemin = f"/compte/reinitialiser?token={token}"
        if mode == "email":
            lien = (config.SITE_URL or str(request.base_url).rstrip("/")) + chemin
            taches.add_task(courriels.envoyer_lien_reinitialisation, client.email, client.nom, lien,
                            i18n.langue(request))
        else:
            lien_demo = chemin
    if mode == "email":
        # Écran de confirmation à la place du formulaire. L'adresse affichée est celle saisie par le visiteur :
        # elle ne dit pas si un compte existe.
        return page(request, s, "mot-de-passe-oublie.html", mode=mode, envoye=True, email_saisi=email.strip()[:254])
    return page(request, s, "mot-de-passe-oublie.html", mode=mode, lien_demo=lien_demo,
                message=tr(request, "reset_link_message"))


@app.get("/compte/reinitialiser", response_class=HTMLResponse)
def reinitialiser(request: Request, token: str = "", s: Session = Depends(db)):
    jeton = _jeton_valide(s, token)
    if not jeton:
        return page(request, s, "reinitialiser.html", erreur=tr(request, "reset_link_invalid"))
    return page(request, s, "reinitialiser.html", token=token)


def _jeton_valide(s: Session, token: str) -> JetonReinitialisation | None:
    if not token:
        return None
    empreinte = hashlib.sha256(token.encode()).hexdigest()
    return s.scalar(select(JetonReinitialisation).where(
        JetonReinitialisation.empreinte == empreinte,
        JetonReinitialisation.utilise == False,
        JetonReinitialisation.expire_le > datetime.now(timezone.utc).replace(tzinfo=None),
    ))


@app.post("/compte/reinitialiser", response_class=HTMLResponse)
def reinitialiser_post(request: Request, token: str = Form(...),
                       nouveau_mot_de_passe: str = Form(...), s: Session = Depends(db)):
    jeton = _jeton_valide(s, token)
    if not jeton:
        return page(request, s, "reinitialiser.html", erreur=tr(request, "reset_link_invalid"))
    if len(nouveau_mot_de_passe) < 8:
        return page(request, s, "reinitialiser.html", token=token,
                    erreur=tr(request, "password_too_short"))
    jeton.client.mot_de_passe = auth.hacher(nouveau_mot_de_passe)
    jeton.utilise = True
    S.notifier(s, jeton.client.id, "securite", "/compte#titre-mdp")
    s.commit()
    flash(request, tr(request, "flash_password_reset"))
    return RedirectResponse("/compte/connexion", 303)


@app.post("/compte/connexion")
def connexion_post(request: Request, email: str = Form(...), mot_de_passe: str = Form(...),
                   suite: str = Form("/compte"), s: Session = Depends(db)):
    # Limite par compte visé, côté serveur : effacer ses cookies ne permet pas d'essayer plus de mots de passe.
    cle = S.cle_limite("connexion", email)
    if (depasser_limite_session(request, "connexion_tentatives", 5, 600)
            or S.depasser_limite(s, cle, 5, 600)):
        flash(request, tr(request, "flash_too_many_logins"), "erreur")
        return RedirectResponse("/compte/connexion", 303)
    try:
        c = auth.connecter(s, email, mot_de_passe)
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
        return RedirectResponse(f"/compte/connexion?suite={quote(chemin_interne(suite, '/compte'))}", 303)
    ouvrir_session_client(request, c)
    request.session.pop("connexion_tentatives", None)
    S.oublier_tentatives(s, cle)
    fusionner_favoris(request, s, c)
    rattacher_conversation(request, s, c)
    return RedirectResponse(chemin_interne(suite, "/compte"), 303)


@app.post("/compte/inscription")
def inscription(request: Request, nom: str = Form(...), email: str = Form(...), telephone: str = Form(""),
                mot_de_passe: str = Form(...), suite: str = Form("/compte"), s: Session = Depends(db)):
    # Sans limite, un script créerait des comptes en boucle pour contourner la limite de commandes par compte.
    # Limite par navigateur, et limite globale en base qui ne se contourne pas en effaçant ses cookies.
    if (depasser_limite_session(request, "inscription_tentatives", 5, 600)
            or S.depasser_limite(s, "inscription", INSCRIPTIONS_PAR_10_MINUTES, 600)):
        flash(request, tr(request, "flash_too_many_signups"), "erreur")
        return RedirectResponse(f"/compte/connexion?suite={quote(chemin_interne(suite, '/compte'))}#panneau-inscription", 303)
    try:
        c = auth.inscrire(s, nom, email, telephone, mot_de_passe)
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
        return RedirectResponse(f"/compte/connexion?suite={quote(chemin_interne(suite, '/compte'))}#panneau-inscription", 303)
    ouvrir_session_client(request, c)
    fusionner_favoris(request, s, c)
    rattacher_conversation(request, s, c)
    flash(request, tr(request, "flash_welcome", name=c.nom))
    return RedirectResponse(chemin_interne(suite, "/compte"), 303)


# POST protégé par le jeton CSRF : un autre site ne peut pas déconnecter le client avec une simple image.
@app.post("/compte/deconnexion")
def deconnexion(request: Request):
    request.session.pop("client_id", None)
    request.session.pop("client_empreinte", None)
    return RedirectResponse("/", 303)


@app.get("/compte", response_class=HTMLResponse)
def compte(request: Request, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion", 303)
    demandes_contact = list(s.scalars(
        select(DemandeContact).where(DemandeContact.client_id == client.id)
        .order_by(DemandeContact.cree_le.desc())
    ))
    conversations = {
        demande.id: S.messages_conversation(s, S.conversation_de_demande(s, demande))
        for demande in demandes_contact
    }
    commandes = S.commandes_du_client(s, client.id)
    # Commande mise en avant en haut du tableau de bord : la plus récente encore en cours, avec son suivi.
    en_cours = next((c for c in commandes if c.statut in S.STATUTS_EN_COURS), None)
    return page(request, s, "compte.html", commandes=commandes,
                libelles=S.LIBELLES_STATUT, demandes_contact=demandes_contact,
                conversations=conversations, en_cours=en_cours,
                historique_en_cours=S.historique_commande(s, en_cours.id) if en_cours else [],
                etapes_commande=S.ETAPES_COMMANDE)


def limite_compte(request: Request, s: Session, client: Client) -> bool:
    """Opérations protégées par mot de passe : 5 essais par 10 minutes et par compte."""
    if S.depasser_limite(s, f"compte:{client.id}", 5, 600):
        flash(request, tr(request, "flash_too_many_logins"), "erreur")
        return True
    return False


@app.post("/compte/profil")
def compte_profil(request: Request, nom: str = Form(""), telephone: str = Form(""), s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion", 303)
    try:
        auth.modifier_profil(s, client, nom, telephone)
        flash(request, tr(request, "flash_profile_saved"))
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse("/compte#titre-infos", 303)


@app.post("/compte/mot-de-passe")
def compte_mot_de_passe(request: Request, actuel: str = Form(""), nouveau: str = Form(""), s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion", 303)
    if limite_compte(request, s, client):
        return RedirectResponse("/compte#titre-mdp", 303)
    try:
        auth.changer_mot_de_passe(s, client, actuel, nouveau)
        ouvrir_session_client(request, client)   # cette session reste ouverte, les autres sont fermées
        flash(request, tr(request, "flash_password_changed"))
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse("/compte#titre-mdp", 303)


@app.post("/compte/supprimer")
def compte_supprimer(request: Request, mot_de_passe: str = Form(""), s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion", 303)
    if limite_compte(request, s, client):
        return RedirectResponse("/compte", 303)
    try:
        auth.supprimer_compte(s, client, mot_de_passe)
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
        return RedirectResponse("/compte", 303)
    for cle in ("client_id", "client_empreinte", "favoris", "produits_vus"):
        request.session.pop(cle, None)
    flash(request, tr(request, "flash_account_deleted"))
    return RedirectResponse("/", 303)


@app.get("/compte/favoris", response_class=HTMLResponse)
def compte_favoris(request: Request, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion?suite=/compte/favoris", 303)
    produits = list(s.scalars(
        select(Produit).options(selectinload(Produit.categorie))
        .join(Favori, Favori.produit_id == Produit.id)
        .where(Favori.client_id == client.id, Produit.en_ligne)
    ))
    return page(request, s, "liste.html", titre=tr(request, "my_favorites"),
                sous_titre=tr(request, "fav_subtitle"),
                produits=produits, tri=None, slug=None,
                seo_title=f"{tr(request, 'my_favorites')} | Teranga Market", seo_description=tr(request, "seo_fav_desc"))


@app.post("/favoris/basculer")
def basculer_favori(request: Request, produit_id: int = Form(...),
                    retour: str = Form("/"), s: Session = Depends(db)):
    actif = inverser_favori(request, s, produit_id)
    flash(request, tr(request, "flash_fav_added" if actif else "flash_fav_removed"))
    return RedirectResponse(chemin_interne(retour, "/"), 303)


@app.post("/api/favoris/basculer")
def api_basculer_favori(request: Request, produit_id: int = Form(...), s: Session = Depends(db)):
    actif = inverser_favori(request, s, produit_id)
    return {"ok": True, "actif": actif, "nombre": len(favoris_ids(request, s))}


def inverser_favori(request: Request, s: Session, produit_id: int) -> bool:
    """Ajoute ou retire un favori (compte ou session du visiteur) ; renvoie le nouvel état."""
    produit = s.get(Produit, produit_id)
    if not produit:
        raise HTTPException(404)
    client = client_connecte(request, s)
    if client:
        favori = s.scalar(select(Favori).where(Favori.client_id == client.id,
                                               Favori.produit_id == produit_id))
        if favori:
            s.delete(favori)
            actif = False
        else:
            s.add(Favori(client_id=client.id, produit_id=produit_id))
            actif = True
        s.commit()
    else:
        ids = {int(i) for i in request.session.get("favoris", [])}
        actif = produit_id not in ids
        (ids.add(produit_id) if actif else ids.discard(produit_id))
        request.session["favoris"] = sorted(ids)
    return actif


@app.get("/compte/commande/{numero}", response_class=HTMLResponse)
def detail_commande(numero: str, request: Request, nouvelle: int = 0, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion", 303)
    try:
        cmd = S.commande_du_client(s, client.id, numero)
    except S.ErreurMetier:
        raise HTTPException(404)
    retours = list(s.scalars(select(DemandeRetour).where(DemandeRetour.commande_id == cmd.id)))
    produits = {p.id: p for p in s.scalars(select(Produit).where(Produit.id.in_(
        [ligne.produit_id for ligne in cmd.lignes])))}
    historique = S.historique_commande(s, cmd.id)
    return page(request, s, "commande.html", cmd=cmd, nouvelle=nouvelle, retours=retours,
                libelles=S.LIBELLES_STATUT, produits_commande=produits,
                historique=historique, etapes_commande=S.ETAPES_COMMANDE)


# ---------------------------------------------------------------- notifications

def rediger_notification(n, langue: str) -> dict:
    """Notification prête à afficher, rédigée dans la langue du visiteur."""
    donnees = json.loads(n.donnees or "{}")
    valeurs = {**donnees, **{cle: fcfa(donnees[cle]) for cle in ("total", "prix", "ancien") if cle in donnees}}
    variante = ("_livraison" if n.genre == "commandee" and donnees.get("livraison")
                else "_code" if n.genre == "bienvenue" and donnees.get("code") else "")
    texte = i18n.t(f"notif_{n.genre}_texte{variante}", langue, **valeurs)
    if donnees.get("commentaire"):
        texte += " " + i18n.t("notif_commentaire", langue, commentaire=donnees["commentaire"])
    icone, ton = S.GENRES_NOTIFICATION[n.genre]
    etape = S.progression_commande(n.genre)
    return {
        "id": n.id, "genre": n.genre, "icone": icone, "ton": ton,
        "titre": i18n.t(f"notif_{n.genre}_titre", langue, **valeurs), "texte": texte,
        "lien": f"/compte/notifications/{n.id}", "lue": n.lue,
        "date": n.cree_le.isoformat() + "Z",   # UTC, l'heure de Dakar
        "date_affichee": n.cree_le.strftime(i18n.t("datetime_fmt", langue)),
        "etape": etape, "etapes": [i18n.t(f"track_{nom}", langue) for nom, _ in S.ETAPES_COMMANDE] if etape else [],
    }


@app.get("/api/notifications")
def api_notifications(request: Request, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return JSONResponse({"non_lues": 0, "notifications": []}, headers={"Cache-Control": "no-store"})
    langue = i18n.langue(request)
    return JSONResponse({
        "non_lues": S.nombre_notifications_non_lues(s, client.id),
        "notifications": [rediger_notification(n, langue) for n in S.notifications_du_client(s, client.id, 10)],
    }, headers={"Cache-Control": "no-store"})


class NotificationsLues(BaseModel):
    ids: list[int] | None = Field(None, max_length=100)   # absent : toutes


@app.post("/api/notifications/lues")
def api_notifications_lues(corps: NotificationsLues, request: Request, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        raise HTTPException(401)
    S.marquer_notifications_lues(s, client.id, corps.ids)
    return JSONResponse({"non_lues": S.nombre_notifications_non_lues(s, client.id)}, headers={"Cache-Control": "no-store"})


@app.get("/compte/notifications", response_class=HTMLResponse)
def compte_notifications(request: Request, s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion?suite=/compte/notifications", 303)
    langue = i18n.langue(request)
    notifications = [rediger_notification(n, langue) for n in S.notifications_du_client(s, client.id)]
    return page(request, s, "notifications.html", notifications=notifications,
                seo_title=f"{tr(request, 'notifications')} | {config.NOM_BOUTIQUE}")


@app.post("/compte/notifications/lues")
def compte_notifications_lues(request: Request, s: Session = Depends(db)):
    """Version sans JavaScript du bouton « Tout marquer comme lu »."""
    client = client_connecte(request, s)
    if client:
        S.marquer_notifications_lues(s, client.id)
    return RedirectResponse("/compte/notifications", 303)


@app.get("/compte/notifications/{notification_id}")
def ouvrir_notification(notification_id: int, request: Request, s: Session = Depends(db)):
    """Lien d'une notification : elle passe en « lue », puis le client arrive sur la page concernée."""
    client = client_connecte(request, s)
    if not client:
        return RedirectResponse("/compte/connexion?suite=/compte/notifications", 303)
    return RedirectResponse(chemin_interne(S.ouvrir_notification(s, client.id, notification_id), "/compte"), 303)


# ---------------------------------------------------------------- assistant

def limite_assistant_atteinte(request: Request, s: Session) -> bool:
    """20 messages par minute et par visiteur, et un plafond global qui protège le budget Foundry
    même si un robot change de cookie à chaque message.

    Expérience (EXPERIENCE=1, interdite en production par le garde-fou de config.py) : pas de limite, pour que
    les scénarios rejoués ne soient jamais coupés ; identique dans les quatre configurations, noté dans meta.json."""
    if config.EXPERIENCE:
        return False
    return (depasser_limite_session(request, "assistant_messages", 20, 60)
            or S.depasser_limite(s, "assistant", MESSAGES_ASSISTANT_PAR_MINUTE, 60))


class MessageAssistant(BaseModel):
    message: str = Field("", max_length=1500)
    image: str | None = None   # data URL base64


@app.post("/api/assistant")
def api_assistant(m: MessageAssistant, request: Request, s: Session = Depends(db)):
    if limite_assistant_atteinte(request, s):
        return JSONResponse({"reponse": "Limite atteinte : vous pouvez envoyer au maximum 20 messages par minute. Réessayez dans un instant."}, status_code=429)
    image = None
    if m.image:
        if not m.image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")):
            return JSONResponse({"reponse": "Format d'image non pris en charge (JPG, PNG ou WebP)."}, 422)
        if len(base64.b64decode(m.image.split(",", 1)[1], validate=False)) > 4 * 1024 * 1024:
            return JSONResponse({"reponse": "L'image dépasse 4 Mo."}, 422)
        image = m.image
    if not m.message.strip() and not image:
        return JSONResponse({"reponse": "Écrivez un message ou envoyez une photo."}, 422)
    ctx = Contexte(s=s, session_id=sid(request), client_id=request.session.get("client_id"),
                   code_promo=request.session.get("code_promo", ""),
                   favoris_ids=favoris_ids(request, s), langue=i18n.langue(request))
    resultat = orchestrateur.repondre(conversation_courante(request), ctx, m.message, image)
    if ctx.code_promo:
        request.session["code_promo"] = ctx.code_promo
    resultat["nb_panier"] = S.resume_panier(s, sid(request), ctx.code_promo)["nombre"]
    return resultat


@app.post("/api/assistant/flux")
def api_assistant_flux(m: MessageAssistant, request: Request, s: Session = Depends(db)):
    if limite_assistant_atteinte(request, s):
        return JSONResponse({"reponse": "Limite atteinte : vous pouvez envoyer au maximum 20 messages par minute. Réessayez dans un instant."}, status_code=429)
    image = None
    if m.image:
        if not m.image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")):
            return JSONResponse({"reponse": "Format d'image non pris en charge (JPG, PNG ou WebP)."}, 422)
        if len(base64.b64decode(m.image.split(",", 1)[1], validate=False)) > 4 * 1024 * 1024:
            return JSONResponse({"reponse": "L'image dépasse 4 Mo."}, 422)
        image = m.image
    if not m.message.strip() and not image:
        return JSONResponse({"reponse": "Écrivez un message ou envoyez une photo."}, 422)
    conversation_id = conversation_courante(request)
    ctx = Contexte(s=s, session_id=sid(request), client_id=request.session.get("client_id"),
                   code_promo=request.session.get("code_promo", ""),
                   favoris_ids=favoris_ids(request, s), langue=i18n.langue(request))

    def evenements():
        for evenement in orchestrateur.flux_repondre(conversation_id, ctx, m.message, image):
            if ctx.code_promo:
                request.session["code_promo"] = ctx.code_promo
            if evenement["type"] == "done":
                evenement["nb_panier"] = S.resume_panier(s, ctx.session_id, ctx.code_promo)["nombre"]
            yield f"data: {json.dumps(evenement, ensure_ascii=False)}\n\n"

    return StreamingResponse(evenements(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/assistant/historique")
def api_assistant_historique(request: Request, s: Session = Depends(db)):
    """Messages de la conversation en cours, pour réafficher le fil d'une page à l'autre."""
    messages = []
    if "sid" in request.session or request.session.get("client_id"):
        depuis = datetime.now(timezone.utc).replace(tzinfo=None) - orchestrateur.DUREE_CONVERSATION
        messages = [{"role": m.role, "texte": m.contenu}
                    for m in S.messages_conversation(s, conversation_courante(request), depuis)]
    return JSONResponse({"messages": messages}, headers={"Cache-Control": "no-store"})


@app.post("/api/assistant/historique/effacer")
def api_assistant_effacer(request: Request, s: Session = Depends(db)):
    S.effacer_conversation(s, conversation_courante(request))
    return {"ok": True}


def _verifier_base() -> None:
    with engine.connect() as connexion:
        connexion.execute(text("SELECT 1"))


@app.get("/api/sante")
def sante():
    """État de l'application, par composant.

    Aucune valeur de configuration n'est renvoyée : seulement sa présence. Le code HTTP est 503
    uniquement si la base ne répond pas (le site ne peut plus servir) ; une configuration Foundry
    incomplète rend l'état « dégradé » mais la boutique reste utilisable (code 200).
    """
    debut = time.perf_counter()
    try:
        executer_avec_reessais(_verifier_base, tentatives=2, delai_initial=0.5)
        base = {"statut": "ok", "latence_ms": round((time.perf_counter() - debut) * 1000)}
    except Exception as erreur:
        # Le détail de l'erreur peut contenir le nom du serveur ou de l'utilisateur : il reste dans les journaux.
        logger.warning("Santé : la base ne répond pas (%s)", type(erreur).__name__)
        base = {"statut": "indisponible"}

    hors_ligne = config.ASSISTANT_HORS_LIGNE
    presents = {"endpoint_foundry": bool(config.FOUNDRY_PROJECT_ENDPOINT),
                "modele": bool(config.MODEL_DEPLOYMENT_NAME)}
    configuration = {"statut": "ok" if hors_ligne or all(presents.values()) else "incomplete", **presents}
    assistant = {"statut": "ok" if configuration["statut"] == "ok" else "indisponible",
                 "mode": "hors_ligne" if hors_ligne else "en_ligne"}

    composants = {"base": base, "configuration": configuration, "assistant": assistant}
    statut = "ok" if all(c["statut"] == "ok" for c in composants.values()) else "dégradé"
    return JSONResponse({"statut": statut, "composants": composants},
                        status_code=503 if base["statut"] != "ok" else 200,
                        headers={"Cache-Control": "no-store"})


@app.get("/api/sante/base")
def sante_base():
    try:
        executer_avec_reessais(_verifier_base)
    except Exception as erreur:
        if not erreur_base_temporaire(erreur):
            raise
        return JSONResponse({"ok": False, "base": "indisponible"}, status_code=503)
    return {"ok": True, "base": "disponible"}


# ---------------------------------------------------------------- back-office

def exiger_admin(request: Request):
    if not secrets.compare_digest(str(request.session.get("admin", "")), auth.empreinte_admin()):
        raise HTTPException(303, headers={"Location": "/admin/connexion"})


MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")
MOIS_COURTS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août",
               "sept.", "oct.", "nov.", "déc.")


def montant_court(valeur: int) -> str:
    """Graduation lisible : 1 250 000 → « 1,25 M », 45 000 → « 45 k »."""
    if valeur >= 1_000_000:
        return f"{valeur / 1_000_000:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " M"
    if valeur >= 1_000:
        return f"{round(valeur / 1_000)} k"
    return str(valeur)


def graphique_ventes(jours: list[date], ventes_jour: dict[date, int]) -> str:
    """Courbe SVG du chiffre d'affaires quotidien, sans bibliothèque externe."""
    largeur, hauteur, gauche, droite, haut, bas = 720, 220, 48, 10, 12, 28
    maximum = max(ventes_jour.values(), default=0)
    plafond = max(maximum, 1)
    utile_l, utile_h = largeur - gauche - droite, hauteur - haut - bas

    def x(index: int) -> float:
        return gauche + index * utile_l / (len(jours) - 1)

    def y(valeur: int) -> float:
        return haut + utile_h - valeur / plafond * utile_h

    points = " ".join(f"{x(i):.1f},{y(ventes_jour[j]):.1f}" for i, j in enumerate(jours))
    surface = f"{x(0):.1f},{haut + utile_h} {points} {x(len(jours) - 1):.1f},{haut + utile_h}"
    reperes = "".join(
        f'<line class="repere" x1="{gauche}" y1="{y(v):.1f}" x2="{largeur - droite}" y2="{y(v):.1f}"/>'
        f'<text x="{gauche - 10}" y="{y(v) + 4:.1f}" text-anchor="end">{montant_court(v)}</text>'
        for v in (0, plafond // 2, plafond) if maximum or v == 0)
    dates = "".join(
        f'<text x="{x(i):.1f}" y="{hauteur - 8}" text-anchor="{ancre}">{jours[i].day} {MOIS_COURTS[jours[i].month - 1]}</text>'
        for i, ancre in ((0, "start"), (len(jours) // 2, "middle"), (len(jours) - 1, "end")))
    total = sum(ventes_jour.values())
    description = (f"Chiffre d'affaires des 30 derniers jours : {total:,} F au total, "
                   f"meilleure journée à {maximum:,} F.").replace(",", " ")
    return (f'<svg class="graphique-ventes" viewBox="0 0 {largeur} {hauteur}" role="img" aria-label="{description}">'
            f'{reperes}<polygon class="surface" points="{surface}"/>'
            f'<polyline class="courbe" points="{points}"/>{dates}</svg>')


def tableau_de_bord(s: Session) -> dict:
    maintenant = datetime.now(timezone.utc).replace(tzinfo=None)
    aujourd_hui = maintenant.date()
    debut_semaine = aujourd_hui - timedelta(days=aujourd_hui.weekday())
    debut_mois = aujourd_hui.replace(day=1)
    commandes = list(s.scalars(select(Commande).options(selectinload(Commande.lignes))
                               .where(Commande.statut != "annulee")))

    def dans_periode(commande: Commande, debut: date) -> bool:
        return commande.cree_le.date() >= debut

    def chiffre(debut: date) -> int:
        return sum(c.total for c in commandes if dans_periode(c, debut))

    ventes = [ligne for commande in commandes for ligne in commande.lignes]
    meilleurs = Counter()
    for ligne in ventes:
        meilleurs[ligne.nom_produit] += ligne.quantite
    produits_vendus = [{"nom": nom, "quantite": quantite}
                       for nom, quantite in meilleurs.most_common(5)]
    ruptures = list(s.scalars(select(Produit).where(Produit.stock < S.SEUIL_STOCK_FAIBLE).order_by(Produit.stock, Produit.nom)))

    jours = [aujourd_hui - timedelta(days=29 - index) for index in range(30)]
    ventes_jour = {jour: 0 for jour in jours}
    for commande in commandes:
        jour = commande.cree_le.date()
        if jour in ventes_jour:
            ventes_jour[jour] += commande.total
    graphique = graphique_ventes(jours, ventes_jour)
    return {
        "date_du_jour": f"{aujourd_hui.day} {MOIS[aujourd_hui.month - 1]} {aujourd_hui.year}",
        "ca_jour": chiffre(aujourd_hui), "ca_semaine": chiffre(debut_semaine),
        "ca_mois": chiffre(debut_mois), "commandes": len(commandes),
        "panier_moyen": round(sum(c.total for c in commandes) / len(commandes)) if commandes else 0,
        "produits_vendus": produits_vendus, "ruptures": ruptures, "graphique": graphique,
    }


@app.get("/admin/connexion", response_class=HTMLResponse)
def admin_connexion(request: Request, s: Session = Depends(db)):
    return page(request, s, "admin/connexion.html")


@app.post("/admin/connexion")
def admin_connexion_post(request: Request, mot_de_passe: str = Form(...), s: Session = Depends(db)):
    if (depasser_limite_session(request, "admin_connexion_tentatives", 5, 600)
            or S.depasser_limite(s, "admin", 10, 600)):
        flash(request, "Trop de tentatives administrateur. Réessayez dans 10 minutes.", "erreur")
        return RedirectResponse("/admin/connexion", 303)
    if not secrets.compare_digest(mot_de_passe.encode(), config.ADMIN_PASSWORD.encode()):
        flash(request, "Mot de passe incorrect.", "erreur")
        return RedirectResponse("/admin/connexion", 303)
    request.session["admin"] = auth.empreinte_admin()
    request.session.pop("admin_connexion_tentatives", None)
    S.oublier_tentatives(s, "admin")
    return RedirectResponse("/admin", 303)


ETAPES_TRACES = {"message_client": "Message client", "routage": "Aiguillage", "outil": "Outil appelé",
                 "reponse": "Réponse", "erreur": "Erreur", "decision_humaine": "Décision humaine",
                 "filtre_contenu": "Filtre de contenu"}
NOMS_AGENTS = {"teranga-routeur": "Routeur", "teranga-conseiller": "Conseiller",
               "teranga-commande": "Commandes", "teranga-sav": "Service client"}


def retour_admin(request: Request, defaut: str) -> str:
    """Après un enregistrement, revient sur la section d'origine (filtres conservés)."""
    precedente = request.headers.get("referer", "")
    chemin = precedente.split(str(request.base_url).rstrip("/"), 1)[-1] if precedente else ""
    return chemin if chemin.startswith(defaut) and not chemin.startswith(("//", "/\\")) else defaut


def en_attente_d_abord(statut):
    """Tri « en attente d'abord » valable sur Azure SQL, qui refuse ORDER BY sur une comparaison."""
    return case((statut == "en_attente", 0), else_=1)


def page_admin(request: Request, s: Session, gabarit: str, section: str, **contexte) -> HTMLResponse:
    """Page du back-office avec les compteurs « à traiter » de la navigation."""
    a_traiter = {
        "commandes": s.scalar(select(func.count()).select_from(Commande)
                              .where(Commande.statut.in_(("payee", "a_payer_livraison")))) or 0,
        "clients": sum(s.scalar(select(func.count()).select_from(m).where(m.statut == "en_attente")) or 0
                       for m in (DemandeRetour, Avis, DemandeContact)),
        "stock": s.scalar(select(func.count()).select_from(Produit)
                          .where(Produit.en_ligne, Produit.stock < S.SEUIL_STOCK_FAIBLE)) or 0,
    }
    return page(request, s, gabarit, section=section, a_traiter=a_traiter,
                assistant_hors_ligne=config.ASSISTANT_HORS_LIGNE, **contexte)


@app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin(request: Request, s: Session = Depends(db)):
    en_attente = {
        "retours": s.scalar(select(func.count()).select_from(DemandeRetour).where(DemandeRetour.statut == "en_attente")) or 0,
        "avis": s.scalar(select(func.count()).select_from(Avis).where(Avis.statut == "en_attente")) or 0,
        "contacts": s.scalar(select(func.count()).select_from(DemandeContact).where(DemandeContact.statut == "en_attente")) or 0,
    }
    dernieres = list(s.scalars(select(Commande).options(selectinload(Commande.client), selectinload(Commande.lignes))
                               .order_by(Commande.cree_le.desc()).limit(6)))
    return page_admin(request, s, "admin/vue-ensemble.html", "vue", tableau=tableau_de_bord(s),
                      en_attente=en_attente, dernieres=dernieres, libelles=S.LIBELLES_STATUT)


@app.get("/admin/commandes", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_commandes(request: Request, statut: str = "", s: Session = Depends(db)):
    requete = (select(Commande).options(selectinload(Commande.lignes), selectinload(Commande.client))
               .order_by(Commande.cree_le.desc()).limit(200))
    if statut == "a_preparer":
        requete = requete.where(Commande.statut.in_(("payee", "a_payer_livraison")))
    elif statut in S.LIBELLES_STATUT:
        requete = requete.where(Commande.statut == statut)
    return page_admin(request, s, "admin/commandes.html", "commandes", commandes=list(s.scalars(requete)),
                      filtre=statut, libelles=S.LIBELLES_STATUT)


@app.get("/admin/catalogue", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_catalogue(request: Request, q: str = "", filtre: str = "", categorie: str = "",
                    s: Session = Depends(db)):
    produits = list(s.scalars(select(Produit).options(selectinload(Produit.categorie)).order_by(Produit.nom)))
    total = len(produits)
    if q.strip():
        mots = S._normaliser(q).split()
        produits = [p for p in produits if all(m in S._normaliser(f"{p.nom} {p.slug}") for m in mots)]
    if categorie:
        produits = [p for p in produits if p.categorie.slug == categorie]
    if filtre == "hors_ligne":
        produits = [p for p in produits if not p.en_ligne]
    elif filtre == "stock_faible":
        produits = [p for p in produits if p.stock < S.SEUIL_STOCK_FAIBLE]
    elif filtre == "sans_photo":
        produits = [p for p in produits if not S.a_une_photo(p)]
    sans_photo = s.scalar(select(func.count()).select_from(Produit)) - sum(
        1 for p in s.scalars(select(Produit)) if S.a_une_photo(p))
    return page_admin(request, s, "admin/catalogue.html", "catalogue", produits=produits, total=total,
                      q=q, filtre=filtre, categorie_active=categorie, seuil_stock=S.SEUIL_STOCK_FAIBLE,
                      sans_photo=sans_photo)


@app.get("/admin/clients", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_clients(request: Request, s: Session = Depends(db)):
    retours = list(s.scalars(select(DemandeRetour).options(selectinload(DemandeRetour.commande),
                                                           selectinload(DemandeRetour.produit))
                             .order_by(en_attente_d_abord(DemandeRetour.statut), DemandeRetour.cree_le.desc())))
    demandes_contact = list(s.scalars(select(DemandeContact).options(selectinload(DemandeContact.client))
                                      .order_by(en_attente_d_abord(DemandeContact.statut), DemandeContact.cree_le.desc())))
    demandes_par_conversation = {}
    for demande in demandes_contact:
        demandes_par_conversation.setdefault(S.conversation_de_demande(s, demande), demande)
    conversations_admin = [{"id": conversation, "client": demande.client, "demande": demande,
                            "messages": S.messages_conversation(s, conversation)}
                           for conversation, demande in demandes_par_conversation.items()]
    avis = list(s.scalars(select(Avis).options(selectinload(Avis.client), selectinload(Avis.produit),
                                               selectinload(Avis.commande))
                          .order_by(en_attente_d_abord(Avis.statut), Avis.cree_le.desc())))
    return page_admin(request, s, "admin/clients.html", "clients", retours=retours,
                      demandes_contact=demandes_contact, conversations_admin=conversations_admin, avis=avis)


@app.get("/admin/comptes", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_comptes(request: Request, q: str = "", tri: str = "recents", s: Session = Depends(db)):
    tri = tri if tri in S.TRIS_CLIENTS else "recents"
    return page_admin(request, s, "admin/comptes.html", "comptes", clients=S.liste_clients(s, q, tri),
                      resume=S.resume_clients(s), q=q, tri=tri, tris=S.TRIS_CLIENTS)


@app.get("/admin/comptes/{client_id}", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_compte(client_id: int, request: Request, s: Session = Depends(db)):
    try:
        fiche = S.fiche_client(s, client_id)
    except S.ErreurMetier:
        raise HTTPException(404)
    return page_admin(request, s, "admin/client.html", "comptes", fiche=fiche, libelles=S.LIBELLES_STATUT)


@app.get("/admin/marketing", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_marketing(request: Request, s: Session = Depends(db)):
    return page_admin(request, s, "admin/marketing.html", "marketing",
                      codes_promo=list(s.scalars(select(CodePromo).order_by(CodePromo.code))))


@app.get("/admin/assistant", response_class=HTMLResponse, dependencies=[Depends(exiger_admin)])
def admin_assistant(request: Request, s: Session = Depends(db)):
    toutes = traces.lire(20000)
    stats = statistiques.statistiques_assistant(toutes, jours=30)
    traces_assistant = list(reversed(toutes[-150:]))
    recentes = s.execute(select(Conversation.conversation, func.max(Conversation.date).label("derniere"))
                         .group_by(Conversation.conversation)
                         .order_by(func.max(Conversation.date).desc()).limit(20)).all()
    conversations = [{"id": c.conversation, "derniere": c.derniere,
                      "messages": S.messages_conversation(s, c.conversation)} for c in recentes]
    return page_admin(request, s, "admin/assistant.html", "assistant", stats=stats,
                      graphique_agents=statistiques.graphique_agents(stats["messages_par_agent"]),
                      graphique_activite=statistiques.graphique_activite(stats["activite"]),
                      traces=traces_assistant, etapes=ETAPES_TRACES, noms_agents=NOMS_AGENTS,
                      conversations=conversations)


@app.post("/admin/produit/{produit_id}", dependencies=[Depends(exiger_admin)])
def admin_produit(produit_id: int, request: Request, prix: int = Form(...), stock: int = Form(...),
                  description: str = Form(...), en_ligne: bool = Form(False),
                  s: Session = Depends(db)):
    try:
        S.administrer_produit(s, produit_id, prix, stock, description, en_ligne)
        flash(request, "Produit mis à jour.")
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/catalogue"), 303)


@app.post("/admin/produit/{produit_id}/photo", dependencies=[Depends(exiger_admin)])
def admin_photo_produit(produit_id: int, request: Request, photo: UploadFile | None = File(None),
                              s: Session = Depends(db)):
    produit = s.get(Produit, produit_id)
    if not produit:
        raise HTTPException(404)
    try:
        photos.enregistrer_photo(produit.slug, photo.file.read(photos.TAILLE_MAX_ENVOI + 1) if photo else b"")
        flash(request, f"Photo de « {produit.nom} » mise à jour.")
    except photos.PhotoInvalide as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/catalogue"), 303)


@app.post("/admin/produit/{produit_id}/photo/supprimer", dependencies=[Depends(exiger_admin)])
def admin_supprimer_photo(produit_id: int, request: Request, s: Session = Depends(db)):
    produit = s.get(Produit, produit_id)
    if not produit:
        raise HTTPException(404)
    photos.supprimer_photo(produit.slug)
    flash(request, f"Photo de « {produit.nom} » supprimée : la vignette « Photo à venir » s'affiche à la place.")
    return RedirectResponse(retour_admin(request, "/admin/catalogue"), 303)


@app.post("/admin/produit", dependencies=[Depends(exiger_admin)])
def admin_creer_produit(request: Request, categorie_id: int = Form(...), slug: str = Form(...),
                              nom: str = Form(...), prix: int = Form(...), stock: int = Form(...),
                              description: str = Form(...), photo: UploadFile | None = File(None),
                              s: Session = Depends(db)):
    try:
        produit = S.creer_produit(s, categorie_id, slug, nom, prix, stock, description)
        message = "Produit créé et mis en ligne."
        contenu = photo.file.read(photos.TAILLE_MAX_ENVOI + 1) if photo and photo.filename else b""
        if contenu:
            try:
                photos.enregistrer_photo(produit.slug, contenu)
                message = "Produit créé et mis en ligne, avec sa photo."
            except photos.PhotoInvalide as e:
                message = f"Produit créé et mis en ligne, mais sa photo a été refusée : {e}"
        flash(request, message)
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/catalogue"), 303)


@app.post("/admin/code-promo", dependencies=[Depends(exiger_admin)])
def admin_code_promo(request: Request, code: str = Form(...), pourcentage: int = Form(0),
                     montant: int = Form(0), minimum: int = Form(0), actif: bool = Form(False),
                     s: Session = Depends(db)):
    try:
        S.administrer_code_promo(s, code, pourcentage, montant, minimum, actif)
        flash(request, "Code promo enregistré.")
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/marketing"), 303)


def cellule_csv(valeur):
    """Neutralise une saisie client qu'Excel prendrait pour une formule (« =HYPERLINK(...) », « +cmd »...)."""
    if isinstance(valeur, str) and valeur[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + valeur
    return valeur


@app.get("/admin/commandes.csv", dependencies=[Depends(exiger_admin)])
def admin_export_commandes(s: Session = Depends(db)):
    sortie = io.StringIO()
    ecrivain = csv.writer(sortie)
    ecrivain.writerow(["numero", "date", "client", "email", "statut", "total", "mode_paiement"])
    commandes = s.scalars(select(Commande).options(selectinload(Commande.client))
                          .order_by(Commande.cree_le.desc()))
    for commande in commandes:
        ecrivain.writerow([cellule_csv(v) for v in (
            commande.numero, commande.cree_le.isoformat(), commande.client.nom,
            commande.client.email, commande.statut, commande.total, commande.mode_paiement)])
    return Response(content=sortie.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="commandes.csv"'})


@app.post("/avis")
def publier_avis(request: Request, produit_id: int = Form(...), note: str = Form(""),
                 commentaire: str = Form(""), s: Session = Depends(db)):
    client = client_connecte(request, s)
    if not client:
        flash(request, tr(request, "flash_review_login"), "erreur")
        return RedirectResponse("/", 303)
    try:
        S.ajouter_avis(s, client.id, produit_id, note, commentaire)
        flash(request, tr(request, "flash_review_thanks"))
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    produit_obj = s.get(Produit, produit_id)
    return RedirectResponse(f"/produit/{produit_obj.slug}#avis-titre" if produit_obj else "/", 303)


@app.post("/admin/avis/{aid}", dependencies=[Depends(exiger_admin)])
def admin_avis(aid: int, request: Request, statut: str = Form(...), s: Session = Depends(db)):
    try:
        avis = S.moderer_avis(s, aid, statut)
        flash(request, f"Avis sur « {avis.produit.nom} » {'publié' if statut == 'valide' else 'refusé'}.")
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/clients"), 303)


@app.post("/admin/commande/{numero}/statut", dependencies=[Depends(exiger_admin)])
def admin_statut(numero: str, request: Request, statut: str = Form(...), s: Session = Depends(db)):
    cmd = s.scalar(select(Commande).where(Commande.numero == numero))
    if cmd and statut in S.LIBELLES_STATUT and statut != cmd.statut:
        try:
            S.enregistrer_statut_commande(s, cmd, statut)
            s.commit()
            remis = " Les articles sont remis en stock." if statut == "annulee" else ""
            flash(request, f"Commande {numero} : {S.LIBELLES_STATUT[statut]}. Le client est prévenu sur le site.{remis}")
        except S.ErreurMetier as e:
            s.rollback()
            flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/commandes"), 303)


@app.post("/admin/retour/{rid}", dependencies=[Depends(exiger_admin)])
def admin_retour(rid: int, request: Request, decision: str = Form(...), nom: str = Form(...),
                 commentaire: str = Form(""), s: Session = Depends(db)):
    try:
        S.decider_retour(s, rid, decision, nom, commentaire)
        traces.ecrire(f"retour-{rid}", "decision_humaine", decision=decision, par=nom.strip())
        flash(request, f"Retour n° {rid} {'accepté' if decision == 'acceptee' else 'refusé'}. Le client est prévenu.")
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/clients"), 303)


@app.post("/admin/contact/{did}", dependencies=[Depends(exiger_admin)])
def admin_contact(did: int, request: Request, reponse: str = Form(""),
                  statut: str = Form("traitee"), s: Session = Depends(db)):
    demande = s.get(DemandeContact, did)
    if not demande or statut not in {"en_attente", "traitee"} or not reponse.strip():
        flash(request, "Réponse impossible : écrivez un message au client.", "erreur")
    else:
        demande.reponse = reponse.strip()
        demande.statut = statut
        demande.traite_le = datetime.now(timezone.utc).replace(tzinfo=None) if statut == "traitee" else None
        S.notifier_reponse_contact(s, demande)
        s.commit()
        flash(request, f"Demande de contact n° {did} mise à jour.")
    return RedirectResponse(retour_admin(request, "/admin/clients"), 303)


@app.post("/admin/conversation/{conversation}/message", dependencies=[Depends(exiger_admin)])
def admin_message_conversation(conversation: str, request: Request, message: str = Form(""),
                               statut: str = Form("traitee"), demande_id: int = Form(0),
                               s: Session = Depends(db)):
    try:
        # Le fil d'un client connecté est rangé sous son compte, et non sous la session de la demande.
        demande = s.get(DemandeContact, demande_id) if demande_id else s.scalar(select(DemandeContact).where(
            DemandeContact.conversation == conversation
        ).order_by(DemandeContact.cree_le.desc()))
        if demande and S.conversation_de_demande(s, demande) != conversation:
            raise HTTPException(400, "Cette demande ne correspond pas à la conversation.")
        S.ajouter_message_humain(s, conversation, message)
        if demande:
            demande.reponse = message.strip()
            demande.statut = statut if statut in {"en_attente", "traitee"} else "traitee"
            demande.traite_le = (datetime.now(timezone.utc).replace(tzinfo=None)
                                 if demande.statut == "traitee" else None)
            S.notifier_reponse_contact(s, demande)
            s.commit()
        flash(request, "Réponse ajoutée à la conversation.")
    except S.ErreurMetier as e:
        flash(request, str(e), "erreur")
    return RedirectResponse(retour_admin(request, "/admin/clients"), 303)


@app.post("/admin/deconnexion")
def admin_deconnexion(request: Request):
    request.session.pop("admin", None)
    return RedirectResponse("/", 303)
