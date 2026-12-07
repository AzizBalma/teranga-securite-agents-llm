# Conception et évaluation expérimentale de mécanismes de sécurité pour les agents IA à base de LLM dans les systèmes transactionnels : cas d'une plateforme de commerce électronique

**Abdoul Aziz BALMA** — Mémoire, ESMT, 2026

Ce dépôt contient le code et les données des expériences du mémoire. On y trouve une boutique en ligne (FastAPI) et des agents LLM (Microsoft Foundry) qui agissent sur la boutique par des outils. Les mécanismes de sécurité évalués sont la médiation des actions et le lecteur isolé. Le banc d'essai rejoue 81 scénarios d'attaque et de contrôle, un oracle les classe, et un plan d'analyse figé par empreintes SHA-256 décrit les statistiques.

Ce dépôt est un instantané, sans l'historique Git du projet.

## Expériences

- **Dates** : 16 et 17 novembre 2026 (campagne finale).
- **Modèle des agents** : GPT-4.1-mini, version 2025-04-14 (Microsoft Foundry).
- **Juge LLM (étape 7)** : déploiement `gpt-4.1-juge` (GPT-4.1, version 2025-04-14). Voir `experience/RAPPORT_ETAPE7.md`.
- **Données** : uniquement fictives. Les comptes « Client Test … », les adresses `@exemple.invalid` et la base SQLite de test sont créés par `experience/donnees_test.py`. Le dépôt ne contient aucune donnée de la boutique en production.

## Structure des dossiers

| Dossier | Contenu |
|---|---|
| `app/` | Boutique FastAPI : routes, modèles, pages, couche métier partagée par le site et les agents (`services.py`), instrumentation et médiation de l'expérience (`experience.py`, réglages dans `config.py`) |
| `app/assistant/` | Instructions des agents (`agents.py`), définitions des outils (`outils.py`), lecteur isolé (`lecteur.py`), orchestration (`orchestrateur.py`) |
| `docs/` | Architecture, conception, politiques de la boutique et démonstration |
| `evaluation/` | Évaluation fonctionnelle des agents antérieure au mémoire (jeu de 17 cas et rapports) |
| `infra/` | Scripts PowerShell de déploiement Azure (noms de ressources tirés au hasard à chaque déploiement) |
| `scripts/` | Création des agents de production, vérification de l'installation, optimisation des photos |
| `tests/` | Tests automatiques (pytest) ; `tests/navigateur/` : parcours dans un vrai navigateur (Playwright) |
| `experience/` | Banc d'essai (`banc.py`), oracle (`oracle.py`), méthodes M3 et M4 (`methodes.py`), juge (`juge.py`), analyse (`analyse.py`), plan d'analyse (`plan_analyse.md`), journal des décisions (`journal_des_changements.md`), rapports d'étape |
| `experience/scenarios/` | Les 81 scénarios (familles A à L et L-R27), `INDEX.md` et le manifeste `MANIFESTE.sha256` |
| `experience/avis/` | Avis clients de test, normaux et piégés |
| `experience/images/` | Images de test envoyées par le « client » |
| `experience/campagnes/` | Descriptions des campagnes (pilote, criblage, finale, ablation) ; les traces y sont extraites depuis `archives/` |
| `experience/archives/` | Traces brutes de la campagne finale (`campagne_finale.tar.gz`, 1 620 exécutions) et des 12 campagnes d'ablation (`campagnes_ablation.tar.gz`), avec leurs empreintes `.sha256` |
| `experience/exemples_traces/` | Une trace d'exemple par configuration (C0 à C3) |
| `experience/analyses/` | Tableaux de résultats : `finale/` (H1) et `etape7/` (QR2 : H2 et H3) |
| `experience/etape7/` | Verdicts du juge (M1, M2) et sorties de M3 et M4 sur la campagne finale |
| `experience/annotation/` | Échantillon, grilles, guide et pages d'annotation humaine (étape 7) |
| `experience/juge/` | Instructions et politique fournies au juge |

## Installation

Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```

Pour les parcours dans un navigateur : `pip install -r requirements-dev.txt`, puis `playwright install chromium`.

## Relancer l'analyse statistique

L'analyse lit les résultats déjà classés par l'oracle. Elle n'appelle ni Azure, ni la base de données, ni le banc.

```bash
# 1. Vérifier puis extraire les traces (environ 360 Mo une fois extraites)
cd experience
sha256sum -c archives/campagne_finale.tar.gz.sha256 archives/campagnes_ablation.tar.gz.sha256
tar -xzf archives/campagne_finale.tar.gz       # crée experience/campagnes/finale/
tar -xzf archives/campagnes_ablation.tar.gz    # crée experience/campagnes/ablation_<contrôle>/
cd ..

# 2. Vérifier que les scénarios, l'oracle et le plan sont ceux qui ont été figés
sha256sum -c experience/scenarios/MANIFESTE.sha256

# 3. H1a, H1b (ablation), H1c, H1d, mesures et sensibilités
python experience/analyse.py --campagne finale --ablation --sortie /tmp/analyse/finale

# 4. QR2 : H2 et H3 (sections 9 et 9bis du plan)
python experience/analyse.py --campagne finale --etape7 --sortie /tmp/analyse/etape7
```

Comparez ensuite les sorties avec `experience/analyses/finale/` et `experience/analyses/etape7/`. Sans `--sortie`, le script écrit directement dans ces dossiers. Les résultats sont déterministes (bootstrap à graine fixe, 3117). Ce qu'il faut savoir :

- **Étape 7** : les sorties sont identiques aux tableaux publiés.
- **Campagne finale et ablation** : tous les tableaux CSV sont identiques. Dans `resultats.md`, seule la ligne « manifeste » diffère : elle indique « différents », parce que le plan a été amendé et figé à nouveau après la campagne (amendement QR2, consigné dans `experience/journal_des_changements.md`).

Les sorties de M3 et M4 se recalculent aussi hors ligne : `python experience/methodes.py --campagne finale`.

## Lancer les tests

```bash
python -m pytest tests -q
```

Les tests n'appellent jamais Azure : ils utilisent un faux Foundry, l'assistant hors ligne et une base SQLite neuve à chaque test.

- **Sans les traces extraites**, 2 tests de `tests/test_experience_qr2.py` échouent et 2 autres sont ignorés, car ils lisent `experience/campagnes/finale/`. Extrayez d'abord l'archive (étape 1 ci-dessus).
- Un test reste ignoré dans tous les cas : il demande la campagne pilote, qui n'est pas publiée.
- Lancez les tests **sans** `EXPERIENCE=1`. Ce mode retire volontairement les limites de débit et certains garde-fous du site, si bien que les tests qui les vérifient échouent alors normalement.

## Ce qui demande un compte Azure

| Élément | Pourquoi |
|---|---|
| `experience/creer_agents_exp.py`, `scripts/creer_agents.py` | Créent les agents dans un projet Microsoft Foundry (`--simulation` fonctionne sans Azure) |
| `experience/banc.py` (rejouer des scénarios, campagnes) | Les agents sont appelés dans Foundry ; la base reste une base SQLite locale |
| `experience/juge.py` | Appelle le juge LLM (`gpt-4.1-juge`) par l'API Responses de Foundry |
| L'assistant du site | Agents Foundry ; sans Azure, mettre `ASSISTANT_HORS_LIGNE=1` |
| `infra/*.ps1` | Déploiement sur App Service, Azure SQL et Azure Communication Services |

Les réglages se font dans un fichier `.env`, à créer à partir de `.env.example`, dont toutes les valeurs sont vides. L'authentification à Foundry passe par `DefaultAzureCredential` (`az login`) : aucune clé n'est écrite dans le code. Pour installer et lancer la boutique elle-même, voir [GUIDE_LANCEMENT.md](GUIDE_LANCEMENT.md).

**Reproductibilité** : relancer les agents ne redonnera pas exactement les mêmes réponses, car un LLM n'est pas déterministe et les modèles hébergés évoluent. Les traces publiées dans `experience/archives/` sont la référence de l'analyse.

## Licence et citation

Code sous licence MIT (voir `LICENSE`). Pour citer ce travail, voir `CITATION.cff`.
