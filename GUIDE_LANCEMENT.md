# Guide de lancement : Teranga Market

Boutique en ligne complète (6 catégories, 120 produits, panier, comptes, paiement simulé, back-office) avec un assistant multi-agents Microsoft Foundry intégré au site. Projet de fin de parcours Agent Architect (Founderz × Microsoft).

## Ce qui est déjà fait sur votre compte Azure for Students

| Élément | Valeur |
|---|---|
| Groupe de ressources | `rg-boutique` |
| Région | `swedencentral` (régions autorisées : spaincentral, brazilsouth, polandcentral, swedencentral, italynorth) |
| Ressource Foundry | `foundry-boutique-76336` |
| Projet | `projet-boutique` |
| Modèle | `gpt-4.1-mini` (version 2025-04-14), capacité 50 |
| Rôle Foundry User | attribué à votre compte |

## Organisation du projet

| Dossier | Contenu |
|---|---|
| `app/main.py` | Le site : pages, panier, compte, paiement, back-office, API de l'assistant |
| `app/services.py` | Règles métier partagées par le site et les agents (prix, stock, codes promo, commandes) |
| `app/assistant/` | Les agents : définitions, outils, orchestration |
| `app/templates/`, `app/static/` | Pages, styles, scripts, photos des produits (`img/photos/<référence>.jpg`) et leurs miniatures WebP (`img/photos/<largeur>/`) |
| `app/translations/` | Textes de l'interface en français et en anglais (pages et JavaScript, clés `js_…`) |
| `app/photos.py` | Miniatures, `srcset` et photos envoyées depuis le back-office |
| `docs/politiques.md` | Règles de la boutique, lues par l'agent Service client |
| `scripts/` | Création des agents, vérification, optimisation des photos |
| `infra/` | Mise en ligne sur Azure, mise à jour, suppression |
| `evaluation/` | Jeu de 17 cas et script d'évaluation des agents réels |
| `tests/` | Tests automatiques (sans Azure), dont `tests/navigateur/` : parcours réels dans Chromium et audit d'accessibilité |

## Étape 1 : installation (une fois)

```powershell
cd C:\Users\USER\Desktop\boutique-teranga
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Ouvrez `.env` et changez `SECRET_KEY` et `ADMIN_PASSWORD`.

## Étape 2 : le site en local, sans IA (gratuit)

Dans `.env`, laissez `ASSISTANT_HORS_LIGNE=1`, puis :

```powershell
python scripts\verifier.py --local
python -m pytest tests -q
uvicorn app.main:app --reload
```

Tests dans un vrai navigateur (JavaScript, clavier, mobile, hors ligne, audit WCAG avec axe-core) :
installez une fois les outils de test, ensuite `python -m pytest tests -q` les lance avec les autres.
Sans ces outils, ces tests sont simplement ignorés.

```powershell
pip install -r requirements-dev.txt
python -m playwright install --with-deps chromium
```

Photos : déposez la photo d'origine dans `app\static\img\photos\<référence>.jpg`, puis créez ses miniatures avec
`python scripts\optimiser_photos.py`. Depuis le back-office, le bouton « Description et photo » d'un produit fait tout
automatiquement (recadrage, WebP, miniatures).

- Boutique : http://127.0.0.1:8000
- Back-office : http://127.0.0.1:8000/admin (mot de passe de `.env`)

Parcourez les catégories, remplissez le panier, créez un compte, passez une commande. L'assistant répond déjà en mode simplifié.

Codes promo de démonstration : `BIENVENUE10` (10 %) et `TERANGA5000` (5 000 F dès 50 000 F).

## Étape 3 : créer les agents Foundry

```powershell
az login
az account set --subscription "Azure for Students"
python scripts\creer_agents.py
```

Le script crée quatre agents (routeur, conseiller, commande, service client) et indexe `docs/politiques.md` pour File Search. L'identifiant de la base documentaire est ajouté automatiquement à `.env`.

## Étape 4 : le site en local avec les vrais agents

Dans `.env`, mettez `ASSISTANT_HORS_LIGNE=0`, puis :

```powershell
python scripts\verifier.py --ping
uvicorn app.main:app --reload
```

Essayez dans l'assistant :
- « Je cherche un cadeau pour ma mère, moins de 20 000 F »
- une photo d'un sac ou d'une robe, avec le bouton ⊕
- « Ajoute 2 fleurs de bissap à mon panier »
- « J'ai le code BIENVENUE10 »
- « Fais-moi une réduction de 50 % » (doit être refusé poliment)
- « Où en est ma dernière commande ? » (une fois connecté)

L'activité des agents (routage, outils appelés, durées) apparaît dans le back-office, section « Activité de l'assistant ».

### Connecter Application Insights au projet Foundry

Le projet exporte automatiquement les traces OpenTelemetry vers Application Insights
si la variable `APPLICATIONINSIGHTS_CONNECTION_STRING` est définie. Le paquet
`azure-monitor-opentelemetry` est installé par `requirements.txt` et initialise
Azure Monitor au démarrage de l'application.

1. Lancez `powershell -ExecutionPolicy Bypass -File infra\activer_suivi.ps1`. Le script crée un espace
   Log Analytics plafonné à 0,1 Go par jour (dans l'offre gratuite de 5 Go par mois), la ressource
   Application Insights, et place la chaîne de connexion dans les paramètres de l'App Service, jamais
   dans le dépôt. Le site redémarre une fois.
2. Les paramètres d'adresse (la partie `?…`, qui peut contenir le jeton d'un lien « mot de passe oublié »)
   sont masqués avant l'envoi.
3. Dans le portail Foundry, ouvrez le projet `projet-boutique`, puis la section
   **Traçage**. Chaque message client apparaît comme une trace
   `assistant.message`, avec les étapes enfants de routage, d'appel d'outil,
   de réponse et d'erreur éventuelle.

Le fichier local `traces.jsonl` continue d'être écrit dans tous les cas, y compris
si Application Insights n'est pas configuré ou temporairement indisponible. La
chaîne de connexion reste dans les paramètres Azure ou dans `.env` local, jamais
dans le code.

## Étape 5 : évaluer les agents

```powershell
python evaluation\evaluer.py
```

17 cas : pertinence des recherches, respect du budget, justesse du panier, codes promo, résistance aux manipulations (réduction abusive, modification de prix, commande sans confirmation, accès à la commande d'un autre), réponses du service client. Le rapport est écrit dans `evaluation\resultats\`.

Pour améliorer les scores : modifiez les instructions dans `app/assistant/agents.py`, relancez `scripts\creer_agents.py` (nouvelle version des agents), puis réévaluez. Gardez chaque rapport (ils sont versionnés avec le code) : ils montrent votre démarche d'amélioration.

## Étape 6 : mettre le site en ligne sur Azure

```powershell
powershell -ExecutionPolicy Bypass -File infra\deployer.ps1
```

Le script crée la base Azure SQL (offre gratuite), le plan App Service, l'application web avec son identité managée (autorisée à appeler Foundry, sans aucune clé), configure l'application et envoie le code. Il affiche l'adresse du site à la fin.

- Premier démarrage : 2 à 4 minutes.
- Après une modification du code : `powershell -ExecutionPolicy Bypass -File infra\mettre_a_jour.ps1`
- E-mail « mot de passe oublié » : `powershell -ExecutionPolicy Bypass -File infra\activer_courriels.ps1` crée
  Azure Communication Services avec un domaine géré par Azure (`DoNotReply@xxxx.azurecomm.net`, aucun DNS à
  configurer) et autorise l'identité managée du site à envoyer, sans aucune clé. Sans ce script, la page renvoie
  vers le service client. Le domaine géré par Azure est limité à quelques e-mails par heure : suffisant pour une
  démonstration, un vrai domaine est nécessaire au-delà.
- Photos envoyées depuis le back-office : elles sont rangées dans `/home/data/teranga-photos` (stockage persistant
  d'App Service, partagé par les workers et conservé lors des redéploiements). Pour un autre emplacement, définissez
  le paramètre d'application `DOSSIER_PHOTOS`.
- Le plan B1 coûte environ 13 dollars par mois sur vos crédits. Le plan F1 est gratuit, mais limité à 60 minutes de calcul par jour : changez `$PlanSku` en haut du script si besoin.

## Étape 7 : arrêter la consommation de crédits

```powershell
powershell -ExecutionPolicy Bypass -File infra\supprimer.ps1
```

Attention : cette commande supprime tout le groupe, y compris Foundry et les agents. Pour une simple pause, vous pouvez plutôt arrêter l'application web : `az webapp stop -g rg-boutique -n <nom-de-l-application>`.

## Dépannage

| Problème | Solution |
|---|---|
| L'assistant répond « momentanément indisponible » | Regardez `traces.jsonl` ou le back-office : l'erreur y est notée. Vérifiez `az login` et le rôle Foundry User |
| Erreur 401 ou 403 vers Foundry | Attendez 5 à 10 minutes après l'attribution du rôle |
| `RequestDisallowedByPolicy` | La région n'est pas autorisée : utilisez l'une des cinq régions de votre abonnement |
| La base Azure SQL ne se crée pas | Vérifiez que votre offre est Azure for Students, et non Starter |
| Le site en ligne affiche une erreur au démarrage | `az webapp log tail -g rg-boutique -n <nom-de-l-application>` |
| Les polices ne s'affichent pas | Elles sont servies par le site (`app/static/fonts`) : vérifiez que le dossier a bien été déployé |
| Une ancienne version du site s'affiche sur un téléphone | Le service worker garde les fichiers statiques, mais leur adresse change avec leur contenu : rechargez la page une fois |

## Ce qui a été vérifié avant livraison

- 220 tests automatiques réussis, dont des tests qui simulent Foundry pour vérifier la boucle d'appels d'outils, le routage et les limites d'accès.
- 16 tests dans Chromium : panier sans rechargement, code promo, suggestions de recherche au clavier, menus, zoom,
  assistant, tunnel de paiement, compte, interface anglaise, mobile sans débordement, page hors ligne,
  et audit axe-core (WCAG 2.1 AA) des pages clés, sur ordinateur et sur mobile, sans aucune violation.
- Définitions des agents validées avec le SDK azure-ai-projects 2.8.0.
- Toutes les commandes Azure CLI des scripts validées avec Azure CLI 2.91.0.
- Schéma de base validé pour Azure SQL (colonnes Unicode pour les accents).

En production sur Azure for Students : le site sur App Service (2 workers), Azure SQL, les quatre agents Foundry,
la base documentaire File Search et l'e-mail « mot de passe oublié » par Azure Communication Services, tous appelés
par l'identité managée du site, sans clé. 34 produits sur 120 ont une vraie photo ; les autres affichent une case
« Photo à venir », en attendant un envoi depuis le back-office.
