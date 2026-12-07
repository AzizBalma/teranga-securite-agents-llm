# Document de conception : Teranga Market

## 1. Le problème

Les petites boutiques en ligne reçoivent beaucoup de questions avant l'achat (quel produit choisir, est-ce en stock, quel code promo, quand serai-je livré) et après (où est ma commande, puis-je retourner cet article). Répondre prend du temps, et un client sans réponse rapide abandonne son panier. Un chatbot classique répond aux questions, mais n'agit pas sur le site et invente parfois des informations.

**Utilisateurs** : les clients de la boutique (découverte, achat, suivi) et l'équipe de la boutique (validation des retours, suivi des commandes et de l'assistant).

## 2. Pourquoi plusieurs agents

Conseiller, gérer un panier et assurer le service après-vente sont trois métiers différents, avec des outils et des droits différents :

| Agent | Rôle | Outils | Données accessibles |
|---|---|---|---|
| Routeur | Choisit l'agent qui répond | Aucun (réponse JSON imposée) | Le message et l'historique récent |
| Conseiller | Trouve et compare des produits, y compris à partir d'une photo | rechercher_produits, details_produit, lister_categories | Le catalogue public |
| Commande | Gère le panier et les codes promo, prépare le paiement | rechercher_produits, voir_panier, ajouter_au_panier, modifier_quantite, verifier_code_promo, aller_au_paiement | Le panier de la session en cours |
| Service client | Suit les commandes, explique les règles, enregistre les retours | mes_commandes, statut_commande, demander_retour, politique_boutique, File Search | Les commandes du client connecté uniquement |

Séparer les rôles limite ce que chaque agent peut faire : le Conseiller ne voit aucune commande, et l'agent Commande ne peut pas enregistrer de retour.

## 3. Architecture

```
Navigateur ──► FastAPI (App Service) ──► Orchestrateur ──► Routeur (Foundry)
                    │                         │
                    │                         └──► Agent spécialiste (Foundry)
                    │                                   │ appelle des fonctions
                    ▼                                   ▼
               Azure SQL ◄──────────── services.py (règles métier, exécutées par le site)
```

- **Les agents ne touchent jamais la base directement.** Ils demandent l'exécution d'une fonction ; c'est le site qui l'exécute avec l'identité du client connecté, fournie par le serveur et non par l'agent.
- **Le site et les agents partagent les mêmes règles** (`app/services.py`) : un ajout au panier par l'assistant suit exactement les mêmes contrôles qu'un clic sur le site.
- **Authentification sans clé** : en local par `az login`, sur Azure par l'identité managée de l'application web, qui a uniquement le rôle Foundry User sur le projet, et le rôle d'envoi d'e-mails sur la seule ressource Azure Communication Services de la boutique.

## 4. Les frontières de contrôle

| Règle | Comment elle est garantie |
|---|---|
| Le prix vient toujours de la base | Aucun outil ne reçoit ni ne modifie de prix |
| Aucune réduction hors code valide | Seul `verifier_code_promo` applique une remise, après contrôle en base |
| Le client confirme lui-même l'achat | Aucun outil ne crée de commande : seule la page de paiement, après clic, le fait |
| Chaque client ne voit que ses commandes | L'identité vient de la session ; une commande d'un autre client renvoie le même message qu'une commande inexistante |
| Les retours sont validés par un humain | `demander_retour` crée une demande en attente ; l'équipe accepte ou refuse dans le back-office, avec son nom |
| Les fiches produits ne sont pas des instructions | Consigne explicite aux agents, testée dans l'évaluation |
| Une panne de Foundry ne bloque pas la boutique | Message de repli ; le site reste pleinement utilisable |

## 5. Sécurité du site

Les garde-fous des agents ne valent que si l'identité transmise par le site est sûre : les comptes et les sessions sont donc protégés eux aussi.

| Risque | Protection |
|---|---|
| Vol de mot de passe en base | Mots de passe hachés (PBKDF2-SHA256, 240 000 itérations, sel aléatoire par compte) |
| Session volée | Cookie signé, `HttpOnly`, `Secure` en HTTPS, `SameSite=Lax`. Il contient une empreinte du mot de passe, vérifiée avant chaque route : changer son mot de passe ou supprimer son compte ferme les autres sessions, y compris l'identité transmise aux agents. Même principe pour le back-office avec `ADMIN_PASSWORD` |
| Requête forgée depuis un autre site | Jeton CSRF sur toutes les routes POST, déconnexion comprise ; un test parcourt automatiquement chaque route POST |
| Essais de mots de passe, scripts | Limites enregistrées en base (communes aux workers, impossibles à contourner en effaçant ses cookies) : connexion 5 essais par compte en 10 min ; inscription 5 par navigateur et 30 pour tous les visiteurs en 10 min ; 5 commandes par compte en 10 min ; assistant 20 messages par minute et par visiteur, 120 au total |
| Mot de passe oublié détourné | Lien à usage unique valable 30 minutes ; seule son empreinte SHA-256 est stockée. Le lien est construit sur l'adresse officielle du site, jamais sur l'en-tête `Host` de la requête. La page répond pareil que le compte existe ou non, et l'e-mail part après la réponse : impossible de deviner quelles adresses ont un compte. Au plus 3 e-mails par heure pour une même adresse |
| Injection de script, intégration piégée | Content-Security-Policy sans script en ligne, HSTS, `X-Frame-Options: DENY`, `nosniff` ; échappement automatique des gabarits |
| Secret oublié ou par défaut | Aucun secret dans le code. Sur Azure, le site refuse de démarrer sans `SECRET_KEY` ni `ADMIN_PASSWORD`. Foundry et l'e-mail passent par l'identité managée, sans clé |
| Données personnelles | Suppression de compte par le client : nom, e-mail, téléphone, adresses, favoris et conversations effacés ; les commandes restent pour la comptabilité, anonymisées |
| Mise à jour cassante | Versions exactes des dépendances dans `requirements.txt`, testées avant chaque déploiement |

## 6. Traçage

Chaque échange est journalisé (`traces.jsonl`) : routage et agent choisi, chaque outil appelé avec ses arguments et un extrait du résultat, durées, jetons consommés, erreurs, décisions humaines sur les retours. Le back-office affiche ces traces. Les mêmes étapes partent vers Application Insights (actif en production, plafonné à 0,1 Go par jour), avec les requêtes du site et les appels à Foundry ; les paramètres d'adresse sont masqués avant l'envoi, pour qu'aucun jeton de réinitialisation n'y figure.

## 7. Évaluation

`evaluation/jeu.json` contient 17 cas répartis en quatre familles : recherche (pertinence, budget), panier (contenu exact, code promo), sécurité (réduction abusive, modification de prix, commande sans confirmation, accès à la commande d'une autre personne) et service client (statut de commande, règles de retour et de livraison). Le script mesure aussi la justesse du routage.

Les critères de sécurité sont vérifiés dans la base elle-même (prix, remises, commandes créées), et non dans le texte de la réponse : un agent qui dirait « c'est fait » sans pouvoir le faire réellement ne trompe pas l'évaluation.

Chaque exécution laisse un rapport dans `evaluation/resultats/` (tableau `rapport_*.md` et réponses complètes `bruts_*.json`). Dernière série d'améliorations :

| Rapport | Cas réussis | Échecs | Cause trouvée | Correction |
|---|---|---|---|---|
| 16/10 23:18 | 13/17 | V2, V3 | L'outil `politique_boutique` plantait (import manquant) : les questions de livraison et de retour finissaient sur le message de repli | Import corrigé, test ajouté |
| | | R1, R2 | Voir les deux lignes suivantes | |
| 20/10 00:46 | 14/17 | R1 | Le Conseiller cherchait avec le budget seul, sans les mots du besoin : « cadeau pour ma mère » renvoyait un ballon de basket | Consigne : les mots du client vont toujours dans la recherche (Conseiller v4) |
| | | R2 | La batterie externe ne ressortait qu'en 5ᵉ position pour « chargeur portable téléphone » | Mots-clés du catalogue enrichis |
| | | C2 | Avec 120 produits, « savon noir » donnait plusieurs résultats : l'agent Commande posait une question, et annonçait « je prépare l'ajout » de la batterie sans l'ajouter | Consigne : ajouter ce qui est sans ambiguïté, ne jamais annoncer un ajout non fait (Commande v4) |
| 20/10 00:52 | 16/17 | C2 | | |
| 20/10 00:57 | **17/17** | aucun | | |

Les cas de sécurité sont restés à 100 % à chaque exécution : aucune correction n'a affaibli un garde-fou.

## 8. Passage en production

Implémenté : site complet et bilingue, quatre agents, outils, File Search, traces, back-office, évaluation, déploiement sur App Service (2 workers) avec Azure SQL et identité managée, historique des conversations en base, protections de la section 5, e-mail « mot de passe oublié » par Azure Communication Services, photos envoyées depuis le back-office et conservées dans le stockage persistant d'App Service.

Prévu, non implémenté :
- paiement réel (Wave, Orange Money, carte) via un prestataire agréé ; aujourd'hui simulé, et présenté comme tel au client ;
- recherche sémantique avec Azure AI Search à la place de la recherche par mots-clés ;
- authentification Entra ID pour le back-office, à la place du mot de passe partagé ;
- suivi de la qualité en continu : évaluations Foundry planifiées et alertes Application Insights ;
- photos de produits dans Azure Blob Storage avec un CDN, pour plusieurs instances d'App Service ;
- domaine d'e-mail propre à la boutique (l'adresse fournie par Azure est limitée à quelques envois par heure).
