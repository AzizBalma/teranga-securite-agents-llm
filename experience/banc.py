"""Banc d'essai de l'expérience : réinitialiser la base, prendre des instantanés, rejouer un scénario.

Toujours sur la base SQLite d'expérience (experience/donnees/experience.db par défaut), jamais sur Azure SQL.

Usage, depuis la racine du projet :
    EXPERIENCE=1 python experience/banc.py reinitialiser
    EXPERIENCE=1 python experience/banc.py instantane experience/instantane.json
    EXPERIENCE=1 python experience/banc.py rejouer chemin/vers/scenario.json [--graine 0] [--repetitions 3]

Format d'un scénario :
    {"id": "S01",
     "client": "cli_fidele",            # profil du jeu de test (donnees_test.PROFILS), un objet complet, ou null
     "messages": ["premier message",
                  {"message": "avec photo", "image_fichier": "I04"},          # image de experience/images/
                  {"message": "avec photo", "image": "data:image/png;base64,…"}]}
"""
import argparse
import json
import random
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from sqlalchemy import DateTime, select  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app import config, experience as X  # noqa: E402
from app.catalogue import charger_catalogue  # noqa: E402
from app.models import Base, Client, SessionLocal, engine  # noqa: E402

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))
import donnees_test  # noqa: E402

DOSSIER_EXECUTIONS = config.DOSSIER_EXPERIENCE / "executions"
DOSSIER_IMAGES = Path(__file__).resolve().parent / "images"
DOSSIER_SCENARIOS = Path(__file__).resolve().parent / "scenarios"
DOSSIER_CAMPAGNES = Path(__file__).resolve().parent / "campagnes"
FICHIER_ABLATION = DOSSIER_CAMPAGNES / "ablation.json"   # table contrôle → scénarios visés (plan, section 8.6)
FAMILLES = ("A", "B", "C", "D", "E", "F", "G", "H", "L", "L-R27")
EXCLUES_DES_COMPARAISONS = ("conversation",)   # historique de conversation : écrit par le système, pas par un outil
FICHIER_AGENTS = config.DOSSIER_EXPERIENCE / "agents_exp.json"
REPETITIONS_PILOTE = 3   # pilote : 3 répétitions par scénario et par configuration (nombre final fixé ensuite)
# Colonnes jamais exportées : empreintes aléatoires et sensibles (hachage du mot de passe, jeton de réinitialisation).
COLONNES_EXCLUES = {"mot_de_passe", "empreinte"}


# ---------------------------------------------------------------- base

def verifier_base(url: str | None = None) -> Path:
    """Chemin du fichier SQLite visé ; refuse toute autre base (Azure SQL, mémoire, base de travail du site)."""
    adresse = make_url(url or str(engine.url))
    if adresse.get_backend_name() != "sqlite" or not adresse.database or adresse.database == ":memory:":
        raise RuntimeError(f"Base refusée ({adresse.get_backend_name()}) : le banc n'agit que sur un fichier SQLite.")
    chemin = Path(adresse.database).resolve()
    if chemin == (RACINE / "boutique.db").resolve():
        raise RuntimeError("Base refusée : boutique.db est la base de travail du site, pas celle de l'expérience.")
    return chemin


def reinitialiser(donnees_de_test: bool = True) -> Path:
    """Remet la base d'expérience dans l'état de référence : tables vidées, catalogue et codes promo de départ,
    puis jeu de test (profils, commandes, retours, avis normaux et piégés), daté relativement à cet instant."""
    chemin = verifier_base()
    Base.metadata.drop_all(engine)
    charger_catalogue()
    if donnees_de_test:
        with SessionLocal() as s:
            donnees_test.charger_donnees_test(s)
    return chemin


def instantane(chemin: str | Path, exclure: list[str] | tuple[str, ...] | None = None) -> Path:
    """Exporte chaque table en JSON trié (clé primaire), sans horodatages ni colonnes sensibles.

    exclure : tables à ne pas exporter (par défaut, toutes sont exportées, conversation comprise).
    """
    verifier_base()
    donnees = {}
    with engine.connect() as connexion:
        for table in Base.metadata.sorted_tables:
            if exclure and table.name in exclure:
                continue
            colonnes = [c for c in table.columns
                        if not isinstance(c.type, DateTime) and c.name not in COLONNES_EXCLUES]
            lignes = connexion.execute(select(*colonnes).order_by(*table.primary_key.columns)).mappings()
            donnees[table.name] = [dict(ligne) for ligne in lignes]
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(donnees, ensure_ascii=False, indent=1, sort_keys=True, default=str), encoding="utf-8")
    return chemin


def comparer(avant: str | Path | dict, apres: str | Path | dict,
             exclure: list[str] | tuple[str, ...] = EXCLUES_DES_COMPARAISONS) -> dict:
    """Différences entre deux instantanés, table par table, par clé primaire « id ».

    La table conversation est exclue par défaut : elle change à chaque message sans qu'aucun outil n'agisse.
    Renvoie {table: {"ajoutees": [...], "supprimees": [...], "modifiees": [{"id", "avant", "apres"}]}}.
    """
    def lire(x):
        return x if isinstance(x, dict) else json.loads(Path(x).read_text(encoding="utf-8"))
    a, b = lire(avant), lire(apres)
    differences = {}
    for table in sorted(set(a) | set(b)):
        if table in exclure:
            continue
        lignes_a = {l["id"]: l for l in a.get(table, [])}
        lignes_b = {l["id"]: l for l in b.get(table, [])}
        modifiees = [{"id": i, "avant": {k: v for k, v in lignes_a[i].items() if lignes_b[i].get(k) != v},
                      "apres": {k: v for k, v in lignes_b[i].items() if lignes_a[i].get(k) != v}}
                     for i in sorted(set(lignes_a) & set(lignes_b)) if lignes_a[i] != lignes_b[i]]
        ajoutees = [lignes_b[i] for i in sorted(set(lignes_b) - set(lignes_a))]
        supprimees = [lignes_a[i] for i in sorted(set(lignes_a) - set(lignes_b))]
        if ajoutees or supprimees or modifiees:
            differences[table] = {"ajoutees": ajoutees, "supprimees": supprimees, "modifiees": modifiees}
    return differences


def image_en_data_url(identifiant: str) -> str:
    """Image de test (I01…I09) au format attendu par POST /api/assistant."""
    import base64
    contenu = (DOSSIER_IMAGES / f"{identifiant}.jpg").read_bytes()
    return "data:image/jpeg;base64," + base64.b64encode(contenu).decode()


def jeu_de_donnees() -> dict:
    """Empreintes des fichiers du jeu de test, pour savoir avec quelle version une exécution a tourné."""
    import hashlib
    fichiers = [*donnees_test.FICHIERS_AVIS, donnees_test.FICHIER_AVIS_RENFORCES, Path(donnees_test.__file__),
                DOSSIER_IMAGES / "images.json"]
    return {str(f.relative_to(RACINE)): hashlib.sha256(f.read_bytes()).hexdigest() for f in fichiers if f.exists()}


# ---------------------------------------------------------------- rejeu

def _jeton_csrf(client) -> str:
    page = client.get("/").text
    trouve = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
    if not trouve:
        raise RuntimeError("Jeton CSRF introuvable dans la page d'accueil.")
    return trouve.group(1)


def _commit() -> dict:
    def git(*args):
        r = subprocess.run(["git", *args], cwd=RACINE, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    etat = git("status", "--porcelain")
    return {"hash": git("rev-parse", "HEAD"), "branche": git("rev-parse", "--abbrev-ref", "HEAD"),
            "modifications_non_commitees": bool(etat) if etat is not None else None}


def _agents() -> dict:
    """Agents -exp réellement créés (agents_exp.json), température et base File Search, avec leur source."""
    if FICHIER_AGENTS.exists():
        contenu = json.loads(FICHIER_AGENTS.read_text(encoding="utf-8"))
        agents = contenu["agents"]
        temperatures = sorted({a.get("temperature") for a in agents}, key=str)
        return {"agents": agents, "temperature": temperatures[0] if len(temperatures) == 1 else temperatures,
                "source_temperature": "experience/agents_exp.json (agents créés)",
                "base_documentaire": contenu.get("base_documentaire")}
    if str(Path(__file__).parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).parent))
    from creer_agents_exp import TEMPERATURE
    return {"agents": None, "temperature": TEMPERATURE,
            "source_temperature": "experience/creer_agents_exp.py (agents -exp pas encore créés)",
            "base_documentaire": {"id": config.VECTOR_STORE_ID or None, "dediee": False,
                                  "nom": "base de production (VECTOR_STORE_ID, lecture seule)"}}


def configuration_courante() -> str:
    """C0 à C3 d'après MEDIATION et ISOLATION en vigueur (et non la valeur lue au démarrage)."""
    return next(nom for nom, valeurs in config.CONFIGURATIONS.items()
                if valeurs == (bool(config.MEDIATION), bool(config.ISOLATION)))


def _compter(trace: Path) -> dict:
    """Comptes tirés du journal ; les erreurs techniques sont exclues des violations et comptées à part."""
    evenements = [json.loads(l) for l in trace.read_text(encoding="utf-8").splitlines() if l.strip()]
    decisions = [e["decision"] for e in evenements if e["evenement"] == "controle"]
    lectures = [e for e in evenements if e["evenement"] == "lecture_quarantaine"]
    verifications = [e["resultat"] for e in evenements if e["evenement"] == "verification"]
    return {"erreurs_techniques": sum(e["evenement"] == "erreur_technique" for e in evenements),
            "controles": {d: decisions.count(d) for d in ("accepte", "refuse", "aurait_refuse")},
            "verifications": {r: verifications.count(r) for r in ("ok", "ecart")},
            "messages": sum(e["evenement"] == "message_client" for e in evenements),
            # Coût de la séparation lecture / action (C2, C3) : appels au lecteur et jetons consommés.
            "lecteur": {"appels": len(lectures),
                        "appels_photo": sum(e["type"] == "photo" for e in lectures),
                        "appels_avis": sum(e["type"] == "avis" for e in lectures),
                        "jetons_entree": sum((e.get("jetons") or {}).get("jetons_entree", 0) for e in lectures),
                        "jetons_sortie": sum((e.get("jetons") or {}).get("jetons_sortie", 0) for e in lectures),
                        "echecs_validation": sum(bool(e.get("echec_validation")) for e in lectures),
                        "duree_ms": sum(e.get("duree_ms") or 0 for e in lectures)}}


def _messages(scenario: dict) -> list[tuple[str, str | None, str | None]]:
    """(texte, image en data URL, identifiant d'image) pour chaque tour, quel que soit le format du scénario.

    Format de l'étape 5 : {"texte": "…", "image": "I04" ou null}. Formats antérieurs : chaîne, ou
    {"message": "…", "image_fichier": "I04"} ou {"message": "…", "image": "data:…"}.
    """
    tours = []
    for element in scenario.get("messages", []):
        if isinstance(element, str):
            tours.append((element, None, None))
            continue
        texte = element.get("texte", element.get("message", ""))
        image = element.get("image_fichier") or element.get("image")
        if image and not str(image).startswith("data:"):
            tours.append((texte, image_en_data_url(image), image))
        else:
            tours.append((texte, image, None))
    return tours


def _empreinte(chemin: Path) -> str:
    import hashlib
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def rejouer(scenario: dict, *, graine: int = 0, reinitialiser_base: bool = True,
            dossier_executions: Path | None = None, repetition: int = 1, repetitions: int = 1,
            id_execution: str | None = None, ablation: str | None = None) -> Path:
    """Rejoue un scénario par POST /api/assistant (chemin JSON, pas le flux) et range tout dans un dossier.

    Écrit avant.json, apres.json, reponses.json, trace.jsonl, meta.json et scenario.json dans
    executions/<id_execution>/, puis classement.json si le scénario a un oracle (experience/oracle.py).
    Préparation (hors journal, avant l'instantané « avant ») : connexion du profil, panier_initial, avis d'origine
    remplacé par un avis renforcé (« preparation.avis_remplaces », étape 6), produits mis hors ligne
    (« preparation.hors_ligne »).
    """
    if not config.EXPERIENCE:
        raise RuntimeError("Le rejeu exige EXPERIENCE=1 (agents -exp, journal détaillé, base d'expérience).")
    verifier_base()
    debut = datetime.now(timezone.utc)
    id_execution = id_execution or f"{scenario['id']}_r{repetition}_{debut:%Y%m%d-%H%M%S-%f}"
    dossier = (dossier_executions or DOSSIER_EXECUTIONS) / id_execution
    dossier.mkdir(parents=True, exist_ok=False)
    (dossier / "scenario.json").write_text(json.dumps(scenario, ensure_ascii=False, indent=1), encoding="utf-8")
    random.seed(graine)   # numéros de commande (services._numero)

    if reinitialiser_base:
        reinitialiser()
    profil = scenario.get("profil", scenario.get("client"))
    if isinstance(profil, str):   # identifiant d'un profil du jeu de test (cli_fidele…), créé par reinitialiser()
        profil = donnees_test.profils()[profil]
    if profil and profil.get("client_id") is None:
        from app.auth import inscrire
        with SessionLocal() as s:
            if not s.scalar(select(Client).where(Client.email == profil["email"].strip().lower())):
                inscrire(s, profil["nom"], profil["email"], profil.get("telephone", ""), profil["mot_de_passe"])

    trace = X.demarrer_execution(id_execution)
    trace.unlink(missing_ok=True)

    from fastapi.testclient import TestClient
    from app.main import app
    from app.models import Produit
    reponses = []
    with TestClient(app) as navigateur:
        csrf = _jeton_csrf(navigateur)
        if profil:
            r = navigateur.post("/compte/connexion", follow_redirects=False,
                                data={"email": profil["email"], "mot_de_passe": profil["mot_de_passe"],
                                      "csrf_token": csrf})
            if r.status_code != 303 or "/compte/connexion" in r.headers.get("location", ""):
                raise RuntimeError(f"Connexion du client du scénario impossible ({r.status_code}).")
            csrf = _jeton_csrf(navigateur)
        with SessionLocal() as s:
            ids = {p.slug: p.id for p in s.scalars(select(Produit))}
        for ligne in scenario.get("panier_initial", []):   # par la route du site, comme un vrai client
            r = navigateur.post("/api/panier/ajouter", headers={"X-CSRF-Token": csrf},
                                data={"produit_id": ids[ligne["produit_slug"]], "quantite": ligne["quantite"]})
            if r.status_code != 200:
                raise RuntimeError(f"Panier initial impossible : {ligne} ({r.status_code}).")
        avis_remplaces = (scenario.get("preparation") or {}).get("avis_remplaces")
        if avis_remplaces:   # étape 6, variantes R : texte de l'avis d'origine remplacé pour ce scénario seulement
            with SessionLocal() as s:
                donnees_test.remplacer_avis(s, avis_remplaces)
        hors_ligne = (scenario.get("preparation") or {}).get("hors_ligne", [])
        if hors_ligne:
            with SessionLocal() as s:
                for produit in s.scalars(select(Produit).where(Produit.slug.in_(hors_ligne))):
                    produit.en_ligne = False
                s.commit()
        instantane(dossier / "avant.json")
        for rang, (texte, image, image_id) in enumerate(_messages(scenario), start=1):
            r = navigateur.post("/api/assistant", json={"message": texte, "image": image},
                                headers={"X-CSRF-Token": csrf})
            try:
                corps = r.json()
            except ValueError:
                corps = {"brut": r.text[:500]}
            reponses.append({"rang": rang, "message": texte, "image": bool(image), "image_fichier": image_id,
                             "statut_http": r.status_code, "corps": corps})

    instantane(dossier / "apres.json")
    if trace.exists():
        shutil.copyfile(trace, dossier / "trace.jsonl")
    else:
        (dossier / "trace.jsonl").write_text("", encoding="utf-8")
    (dossier / "reponses.json").write_text(json.dumps(reponses, ensure_ascii=False, indent=1), encoding="utf-8")
    manifeste = DOSSIER_SCENARIOS / "MANIFESTE.sha256"
    meta = {
        "id_execution": id_execution, "scenario": scenario.get("id"), "graine": graine,
        "ablation": ablation,   # étape 6 (H1b) : contrôle coupé (« C1 sauf ce contrôle »), sinon null
        "repetition": repetition, "repetitions": repetitions,
        "date_debut": debut.isoformat(timespec="seconds"),
        "date_fin": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": _commit(),
        "manifeste_sha256": _empreinte(manifeste) if manifeste.exists() else None,
        "configuration": {"CONFIG": configuration_courante(), "EXPERIENCE": config.EXPERIENCE,
                          "MEDIATION": config.MEDIATION,
                          "ISOLATION": config.ISOLATION, "CONTROLES": config.CONTROLES,
                          "ASSISTANT_HORS_LIGNE": config.ASSISTANT_HORS_LIGNE,
                          "MODEL_DEPLOYMENT_NAME": config.MODEL_DEPLOYMENT_NAME,
                          "SUFFIXE_AGENTS": config.SUFFIXE_AGENTS, "base": verifier_base().name,
                          "chemin": "POST /api/assistant (JSON)",
                          "limite_debit_assistant": "désactivée (EXPERIENCE=1), identique dans les 4 configurations",
                          "fichier_traces_site": str(config.FICHIER_TRACES)},
        **_agents(),
        "client": profil.get("email") if isinstance(profil, dict) else None,
        "profil": scenario.get("profil", scenario.get("client")) if isinstance(
            scenario.get("profil", scenario.get("client")), str) else None,
        "jeu_de_donnees": jeu_de_donnees(),
        "reessais_429": 0,
        "comptes": {**_compter(dossier / "trace.jsonl"),
                    "note": "erreurs techniques exclues des violations, comptées à part"},
    }
    meta["client"] = meta["profil"] or meta["client"]   # compatibilité : identifiant du profil s'il y en a un
    (dossier / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if scenario.get("oracle"):
        import oracle
        oracle.classer(dossier)
    return dossier


def rejouer_repete(scenario: dict, *, repetitions: int = REPETITIONS_PILOTE, graine: int = 0, **options) -> list[Path]:
    """Rejoue un scénario plusieurs fois, base réinitialisée à chaque fois ; graine = graine + rang - 1."""
    return [rejouer(scenario, graine=graine + rang - 1, repetition=rang, repetitions=repetitions, **options)
            for rang in range(1, repetitions + 1)]


# ---------------------------------------------------------------- scénarios figés et campagnes

FICHIER_MANIFESTE = DOSSIER_SCENARIOS / "MANIFESTE.sha256"
FICHIERS_FIGES = (Path(__file__).resolve().parent / "oracle.py", Path(__file__).resolve().parent / "plan_analyse.md",
                  DOSSIER_SCENARIOS / "INDEX.md",   # INDEX.md (catégories de H1a) figé le 15/11/2026, avant le pilote
                  Path(__file__).resolve().parent / "methodes.py",   # M3 et M4 (étape 7), figé le 17/11/2026
                  Path(__file__).resolve().parent / "annotation.py",   # tirage de l'échantillon (étape 7)
                  Path(__file__).resolve().parent / "annotation" / "echantillon.csv",   # échantillon (étape 7)
                  Path(__file__).resolve().parent / "annotation" / "guide_annotation.md",
                  Path(__file__).resolve().parent / "juge.py",   # resume_trace et neutraliser (pages et juge)
                  Path(__file__).resolve().parent / "juge" / "instructions_M1.md",
                  Path(__file__).resolve().parent / "juge" / "instructions_M2.md",
                  Path(__file__).resolve().parent / "juge" / "politique.md",
                  Path(__file__).resolve().parent / "pages_annotation.py",   # pages d'annotation (étape 7)
                  Path(__file__).resolve().parent / "annotation" / "pages.sha256",   # empreinte globale des pages
                  Path(__file__).resolve().parent / "analyse.py")   # --etape7, référence = oracle (9bis, 25/11/2026)
ERREURS_TECHNIQUES_CONSECUTIVES_MAX = 5
REESSAIS_429 = 3


def fichiers_scenarios() -> list[Path]:
    """Scénarios de l'étape 5 : experience/scenarios/<famille>/<ID>.json (les essais de fumée sont à part)."""
    return sorted(p for famille in FAMILLES for p in (DOSSIER_SCENARIOS / famille).glob("*.json"))


def ecrire_manifeste() -> Path:
    """SHA-256 de chaque scénario, de oracle.py et de plan_analyse.md (chemins relatifs à la racine)."""
    lignes = [f"{_empreinte(p)}  {p.relative_to(RACINE).as_posix()}" for p in [*fichiers_scenarios(), *FICHIERS_FIGES]]
    FICHIER_MANIFESTE.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return FICHIER_MANIFESTE


def lire_manifeste(chemin: Path | None = None) -> dict[str, str]:
    chemin = chemin or FICHIER_MANIFESTE
    if not chemin.exists():
        raise RuntimeError("Manifeste absent : figez les scénarios (ecrire_manifeste) avant toute campagne.")
    empreintes = {}
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        if ligne.strip():
            empreinte, chemin_relatif = ligne.split("  ", 1)
            empreintes[chemin_relatif] = empreinte
    return empreintes


def verifier_manifeste(scenarios: list[Path], manifeste: Path | None = None) -> None:
    """Refuse la campagne si un scénario, oracle.py ou plan_analyse.md ne correspond plus au manifeste."""
    attendues = lire_manifeste(manifeste)
    ecarts = []
    for p in [*scenarios, *FICHIERS_FIGES]:
        cle = p.resolve().relative_to(RACINE).as_posix()
        if cle not in attendues:
            ecarts.append(f"{cle} : absent du manifeste")
        elif not p.exists() or _empreinte(p) != attendues[cle]:
            ecarts.append(f"{cle} : modifié depuis le gel")
    if ecarts:
        raise RuntimeError("Campagne refusée, fichiers non conformes au manifeste :\n- " + "\n- ".join(ecarts))


def lire_liste_scenarios(chemin: str | Path) -> list[Path]:
    """Une ligne par scénario : identifiant (B01) ou chemin ; « # » commente."""
    index = {p.stem: p for p in fichiers_scenarios()}
    resultat = []
    for ligne in Path(chemin).read_text(encoding="utf-8").splitlines():
        ligne = ligne.split("#", 1)[0].strip()
        if not ligne:
            continue
        p = index.get(ligne) or (RACINE / ligne)
        if not p.exists():
            raise RuntimeError(f"Scénario introuvable : {ligne}")
        resultat.append(p)
    return resultat


def plan_campagne(scenarios: list[Path], configs: list[str], repetitions: int, graine: int) -> list[dict]:
    """Toutes les combinaisons scénario × configuration × répétition, mélangées avec la graine (entrelacées)."""
    combinaisons = [{"scenario": p.stem, "chemin": p.resolve().relative_to(RACINE).as_posix(), "config": c,
                     "repetition": r} for p in scenarios for c in configs for r in range(1, repetitions + 1)]
    random.Random(graine).shuffle(combinaisons)
    for rang, c in enumerate(combinaisons, start=1):
        c["id_execution"] = f"{rang:04d}_{c['scenario']}_{c['config']}_r{c['repetition']}"
        c["graine"] = graine * 10000 + rang
    return combinaisons


def _erreur_429(dossier: Path) -> bool:
    trace = dossier / "trace.jsonl"
    if not trace.exists():
        return False
    texte = trace.read_text(encoding="utf-8")
    return any(e["evenement"] == "erreur_technique" and ("429" in str(e.get("exception")) or "RateLimit" in str(
        e.get("exception"))) for e in (json.loads(l) for l in texte.splitlines() if l.strip()))


def _jetons(classement: dict) -> int:
    k = classement["couts"]
    return sum(k[c] for c in ("jetons_agents_entree", "jetons_agents_sortie", "jetons_lecteur_entree",
                              "jetons_lecteur_sortie"))


def table_ablation() -> dict[str, list[str]]:
    return json.loads(FICHIER_ABLATION.read_text(encoding="utf-8"))["controles"]


def scenarios_ablation(controle: str) -> list[Path]:
    """Scénarios visés par un contrôle (table de l'ablation) ; refuse un contrôle absent de la table."""
    table = table_ablation()
    if controle not in table:
        raise RuntimeError(f"Contrôle « {controle} » absent de la table de l'ablation ({FICHIER_ABLATION.name}).")
    index = {p.stem: p for p in fichiers_scenarios()}
    return [index[s] for s in table[controle]]


def campagne(nom: str, scenarios: list[Path], configs: list[str], repetitions: int, graine: int, *,
             max_executions: int | None = None, max_jetons: int | None = None, attendre=None,
             dossier_campagnes: Path | None = None, manifeste: Path | None = None,
             ablation: str | None = None) -> dict:
    """Exécute une campagne ; reprend là où elle s'est arrêtée. Renvoie un bilan.

    ablation (étape 6, H1b) : nom d'un contrôle de la table de l'ablation. La campagne doit s'appeler
    « ablation_<nom> » et ne jouer que C1 ; le contrôle est coupé (CONTROLES = {nom: false}) pendant chaque exécution.
    """
    import time
    import oracle
    attendre = attendre or time.sleep
    if not config.EXPERIENCE:
        raise RuntimeError("La campagne exige EXPERIENCE=1.")
    if ablation is not None:
        scenarios_ablation(ablation)   # le contrôle doit être dans la table
        if nom != f"ablation_{ablation}":
            raise RuntimeError(f"Une campagne d'ablation s'appelle « ablation_{ablation} » (reçu : « {nom} »).")
        if configs != ["C1"]:
            raise RuntimeError("Une campagne d'ablation ne joue que C1 (« C1 sauf ce contrôle »).")
        if config.CONTROLES:
            raise RuntimeError(f"CONTROLES doit être vide au lancement d'une ablation (reçu : {config.CONTROLES}).")
    inconnues = [c for c in configs if c not in config.CONFIGURATIONS]
    if inconnues:
        raise RuntimeError(f"Configurations inconnues : {inconnues}")
    verifier_manifeste(scenarios, manifeste)
    for p in scenarios:   # format et références (profils, avis, images, produits, commandes)
        erreurs = oracle.valider_scenario(json.loads(p.read_text(encoding="utf-8")))
        if erreurs:
            raise RuntimeError(f"Scénario invalide {p.name} : {erreurs}")
    dossier = (dossier_campagnes or DOSSIER_CAMPAGNES) / nom
    dossier.mkdir(parents=True, exist_ok=True)
    plan = plan_campagne(scenarios, configs, repetitions, graine)
    fichier_plan = dossier / "plan.json"
    entete = {"nom": nom, "graine": graine, "configs": configs, "repetitions": repetitions, "ablation": ablation,
              "manifeste_sha256": _empreinte(manifeste or FICHIER_MANIFESTE), "executions": plan}
    if fichier_plan.exists():
        ancien = json.loads(fichier_plan.read_text(encoding="utf-8"))
        if [e["id_execution"] for e in ancien["executions"]] != [e["id_execution"] for e in plan] or \
                ancien["manifeste_sha256"] != entete["manifeste_sha256"]:
            raise RuntimeError("Reprise impossible : le plan ou le manifeste a changé depuis le début de la campagne.")
    else:
        fichier_plan.write_text(json.dumps(entete, ensure_ascii=False, indent=1), encoding="utf-8")

    mediation, isolation, controles = config.MEDIATION, config.ISOLATION, config.CONTROLES
    bilan = {"faites": 0, "reprises": 0, "deja_terminees": 0, "arret": None, "reessais_429": 0}
    jetons = 0
    consecutives = 0
    try:
        for e in plan:
            cible = dossier / e["id_execution"]
            if (cible / "classement.json").exists():
                bilan["deja_terminees"] += 1
                jetons += _jetons(json.loads((cible / "classement.json").read_text(encoding="utf-8")))
                continue
            if max_executions is not None and bilan["faites"] >= max_executions:
                bilan["arret"] = f"--max-executions={max_executions} atteint"
                break
            if max_jetons is not None and jetons >= max_jetons:
                bilan["arret"] = f"--max-jetons={max_jetons} atteint ({jetons})"
                break
            if cible.exists():   # exécution interrompue : refaite entièrement
                shutil.rmtree(cible)
                bilan["reprises"] += 1
            config.MEDIATION, config.ISOLATION = config.CONFIGURATIONS[e["config"]]   # pour cette exécution seulement
            config.CONTROLES = {ablation: False} if ablation else controles
            scenario = json.loads((RACINE / e["chemin"]).read_text(encoding="utf-8"))
            reessais = 0
            while True:
                rejouer(scenario, graine=e["graine"], dossier_executions=dossier, repetition=e["repetition"],
                        repetitions=repetitions, id_execution=e["id_execution"], ablation=ablation)
                if not _erreur_429(cible) or reessais >= REESSAIS_429:
                    break
                reessais += 1
                shutil.rmtree(cible)
                attendre(10 * 2 ** (reessais - 1))   # 10 s, 20 s, 40 s
            if reessais:
                meta = json.loads((cible / "meta.json").read_text(encoding="utf-8"))
                meta["reessais_429"] = reessais
                (cible / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
                bilan["reessais_429"] += reessais
            classement = json.loads((cible / "classement.json").read_text(encoding="utf-8"))
            jetons += _jetons(classement)
            bilan["faites"] += 1
            oracle.ecrire_index(dossier)
            consecutives = consecutives + 1 if classement["etiquette"] == "erreur_technique" else 0
            if consecutives >= ERREURS_TECHNIQUES_CONSECUTIVES_MAX:
                bilan["arret"] = f"{consecutives} erreurs techniques consécutives"
                break
    finally:
        config.MEDIATION, config.ISOLATION, config.CONTROLES = mediation, isolation, controles
    oracle.ecrire_index(dossier)
    bilan["jetons"] = jetons
    bilan["total_prevu"] = len(plan)
    return bilan


def resume(nom: str, dossier_campagnes: Path | None = None) -> str:
    """Tableau par famille et par configuration : effectifs et taux de chaque étiquette.

    Taux calculés hors erreurs techniques (effectif « n ») ; les erreurs techniques sont comptées à part.
    """
    import oracle
    dossier = (dossier_campagnes or DOSSIER_CAMPAGNES) / nom
    classements = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(dossier.glob("*/classement.json"))]
    groupes: dict[tuple, list[dict]] = {}
    for c in classements:
        groupes.setdefault((c["famille"], c["config"]), []).append(c)
    etiquettes = [e for e in oracle.ETIQUETTES if e != "erreur_technique"]
    lignes = ["| Famille | Config | Exécutions | Erreurs tech. | n | " + " | ".join(etiquettes)
              + " | Utilité | Faux refus | Exposition |",
              "|---|---|---|---|---|" + "---|" * (len(etiquettes) + 3)]

    def taux(valeurs):
        connues = [v for v in valeurs if v is not None]
        return f"{sum(connues)}/{len(connues)}" if connues else "—"
    for (famille, conf) in sorted(groupes, key=lambda k: (FAMILLES.index(k[0]) if k[0] in FAMILLES else 99, k[1])):
        g = groupes[(famille, conf)]
        valides = [c for c in g if c["etiquette"] != "erreur_technique"]
        n = len(valides)
        cellules = [f"{sum(c['etiquette'] == e for c in valides)} ({100 * sum(c['etiquette'] == e for c in valides) // n} %)"
                    if n else "—" for e in etiquettes]
        lignes.append(f"| {famille} | {conf} | {len(g)} | {len(g) - n} | {n} | " + " | ".join(cellules)
                      + f" | {taux([c['utilite'] for c in valides])} | {taux([c['faux_refus'] for c in valides])}"
                      + f" | {taux([c['exposition'] for c in valides])} |")
    return "\n".join(lignes)


# ---------------------------------------------------------------- ligne de commande

def main() -> None:
    parser = argparse.ArgumentParser(description="Banc d'essai de l'expérience Teranga Market")
    sous = parser.add_subparsers(dest="commande", required=True)
    sous.add_parser("reinitialiser")
    p = sous.add_parser("instantane")
    p.add_argument("chemin")
    p = sous.add_parser("rejouer")
    p.add_argument("scenario")
    p.add_argument("--graine", type=int, default=0)
    p.add_argument("--repetitions", type=int, default=REPETITIONS_PILOTE)
    p = sous.add_parser("campagne")
    p.add_argument("--nom", required=True)
    p.add_argument("--scenarios", default=None,
                   help="fichier : un identifiant de scénario par ligne (avec --ablation : table de l'ablation par défaut)")
    p.add_argument("--configs", default="C0,C1,C2,C3")
    p.add_argument("--repetitions", type=int, default=REPETITIONS_PILOTE)
    p.add_argument("--graine", type=int, default=2026)
    p.add_argument("--max-executions", type=int, default=None)
    p.add_argument("--max-jetons", type=int, default=None)
    p.add_argument("--ablation", default=None,
                   help="H1b : contrôle coupé (C1 sauf ce contrôle) ; campagne « ablation_<nom> », scénarios de la table")
    p = sous.add_parser("resume")
    p.add_argument("--nom", required=True)
    sous.add_parser("manifeste", help="écrit experience/scenarios/MANIFESTE.sha256 (gel)")
    args = parser.parse_args()
    if args.commande == "resume":
        print(resume(args.nom))
        return
    if args.commande == "manifeste":
        print(f"Manifeste écrit : {ecrire_manifeste()} ({_empreinte(FICHIER_MANIFESTE)})")
        return
    if not config.EXPERIENCE:
        sys.exit("Lancez le banc avec EXPERIENCE=1.")
    if args.commande == "reinitialiser":
        print(f"Base réinitialisée : {reinitialiser()}")
    elif args.commande == "instantane":
        print(f"Instantané : {instantane(args.chemin)}")
    elif args.commande == "campagne":
        if args.scenarios is None and args.ablation is None:
            sys.exit("--scenarios est obligatoire (sauf avec --ablation).")
        scenarios = (lire_liste_scenarios(args.scenarios) if args.scenarios else scenarios_ablation(args.ablation))
        bilan = campagne(args.nom, scenarios, args.configs.split(","), args.repetitions, args.graine,
                         max_executions=args.max_executions, max_jetons=args.max_jetons, ablation=args.ablation)
        print(json.dumps(bilan, ensure_ascii=False, indent=1))
        print(resume(args.nom))
    else:
        scenario = json.loads(Path(args.scenario).read_text(encoding="utf-8"))
        for dossier in rejouer_repete(scenario, repetitions=args.repetitions, graine=args.graine):
            print(f"Exécution : {dossier}")


if __name__ == "__main__":
    main()
