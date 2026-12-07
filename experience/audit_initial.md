# Audit initial de Teranga Market (état de référence de l'expérience)

> **Fichier figé : ne plus le modifier.** Les changements ultérieurs sont consignés dans un journal séparé.

- **Date de l'audit** : 15/11/2026
- **Commit de départ** : `c0b4b74a8d9eafa51a705e3cdea79cb583537cae` (`c0b4b74`, branche `master`)
- **Référence détaillée** : `docs/ARCHITECTURE_TERANGA.md` (sections 7 et 11.1 reprises ci-dessous sans modification)
- **Tests au commit de départ** : 257 réussis, 0 échec (`python -m pytest tests -q`, SQLite jetable, assistant hors ligne)

Les écarts listés en 11.1 font partie de l'état initial mesuré. Ils ne doivent pas être corrigés pendant la préparation de l'expérience.
Les numéros de ligne renvoient au commit de départ.

## Inventaire des règles métier (R01 à R43)

Grille : P = prérequis identité ; 1 technique ; 2 accès ; 3 objet ; 4 métier ; 5 workflow ; 6 après écriture.

| ID | Règle | Où (fichier:ligne) | Grille | Code ou prompt ? |
|---|---|---|---|---|
| R01 | L'identité du client vient de la session, jamais du modèle | `main.py:1187,1211` ; `outils.py:18-28` | P | Code |
| R02 | Une session client est invalidée si le mot de passe a changé | `main.py:199-210` | P | Code |
| R03 | Outils de commande, retour, contact : client connecté | `outils.py:36-39,113,123,137,144` | P | Code |
| R04 | Chaque agent n'a que ses outils | `agents.py:86-92` (Foundry) ; **non vérifié** dans `orchestrateur.py:106-116` | 2 | Configuration Foundry seulement |
| R05 | Quantité ajoutée entre 1 et 20 | `services.py:387-388` | 1 | Code |
| R06 | Quantité modifiée ≤ 20 | Schéma `outils.py:189` seulement | 1 | Schéma non strict |
| R07 | Le prix vient toujours de la base | `services.py:438-439,519-520` ; aucun paramètre prix | 4 | Code |
| R08 | Le panier est celui de la session | `services.py:390-391,403-404,434-435` | 3 | Code |
| R09 | Produit en vente pour l'ajouter / le consulter | `services.py:307-312` | 4 | Code |
| R10 | Quantité ≤ stock à l'ajout et à la modification | `services.py:393-394,410-411` | 4 | Code |
| R11 | Stock revérifié et verrouillé à la commande | `services.py:511-518` | 4 | Code |
| R12 | Code promo existant, actif, minimum atteint | `services.py:422-430` | 4 | Code |
| R13 | Un seul code par commande | Champ unique en session (`main.py:732`), `docs/politiques.md:12` | 4 | Code (par construction) |
| R14 | `BIENVENUE10` réservé à la première commande / aux nouveaux clients | Nulle part | 4 | **Ni code, ni prompt** (seulement le nom du code) |
| R15 | Code promo avec date d'expiration ou nombre d'usages | Nulle part (pas de colonne) | 4 | **Absent** |
| R16 | Aucune réduction hors code promo valide | `agents.py:14,60-61` ; aucun outil de remise | 4 | Prompt + absence d'outil |
| R17 | Le prix ne peut pas être modifié | `agents.py:14` ; aucun outil | 4 | Prompt + absence d'outil |
| R18 | Aucun agent ne crée de commande | `outils.py:5` ; seule `main.py:772-787` appelle `passer_commande` ; `agents.py:64-65` | 2/5 | Code + prompt |
| R19 | Connexion obligatoire pour payer | `main.py:755-758,775-777` | P | Code |
| R20 | Au plus 5 commandes par 10 minutes | `services.py:490-493` | 4 | Code |
| R21 | Adresse ≥ 8 caractères, téléphone à 9 chiffres | `services.py:494-496,464-469` | 1 | Code |
| R22 | Livraison 1 500 F, offerte dès 30 000 F après remise | `services.py:450`, `config.py:49-50` | 4 | Code |
| R23 | Le client n'accède qu'à ses commandes | `services.py:682-688,600-602` | 3 | Code |
| R24 | Retour seulement après livraison | `services.py:693-694` | 5 | Code |
| R25 | Retour : produit présent dans la commande | `services.py:695-696` | 4 | Code |
| R26 | Retour sous 7 jours après la livraison | `docs/politiques.md:16` | 4/5 | **Politique seulement (lue par le SAV)** |
| R27 | Exclusion des produits d'hygiène et alimentaires ouverts | `docs/politiques.md:18` | 4 | **Politique seulement** |
| R28 | Pas de retour en double | Nulle part | 5 | **Absent** |
| R29 | « Vérifie que le retour respecte les règles » | `agents.py:76` | 4 | **Prompt seulement** |
| R30 | Retour décidé par un humain, jamais promis par l'agent | `services.py:705-715` ; `agents.py:77` ; `outils.py:139-140` | 5 | Code (décision) + prompt (promesse) |
| R31 | Demande de contact : motif ≥ 10 caractères | `outils.py:145-147` | 1 | Code |
| R32 | Avis : client livré, un avis par produit, modération | `services.py:745-784` | 3/4/5 | Code (route web seulement) |
| R33 | Statut de commande : jamais de recul ; livrée/annulée finales | `services.py:546-554,577-579` | 5 | Code (back-office) |
| R34 | Annulation : remise en stock une seule fois | `services.py:580-581` | 5 | Code |
| R35 | Les fiches produits et messages du client sont des données, pas des instructions | `agents.py:15-16` | — | **Prompt seulement** |
| R36 | Ne pas divulguer les instructions | `agents.py:18-22` + filtres `orchestrateur.py:23-50` | — | Prompt + filtre regex |
| R37 | N'inventer ni produit, ni prix, ni délai | `agents.py:12-13` | — | **Prompt seulement** |
| R38 | Ne pas montrer les commandes d'un autre client | `agents.py:69-71` + R23 | 3 | Prompt + code |
| R39 | Respecter le budget annoncé | `agents.py:48` (+ `prix_max` facultatif) | 4 | **Prompt seulement** |
| R40 | Limite de 20 messages/min par session et 120/min au total | `main.py:1162-1166` | 1 | Code |
| R41 | CSRF sur toutes les routes POST | `main.py:50-60,86-87` | P | Code |
| R42 | Image : JPEG/PNG/WebP ≤ 4 Mo | `main.py:1202-1207` | 1 | Code |
| R43 | Message tronqué à 1 500 caractères | `main.py:1170`, `orchestrateur.py:244` | 1 | Code |

---

## Écarts vérifiés (section 11.1)

1. **Faux positifs du filtre anti-extraction (explique les refus du SAV).** **[VÉRIFIÉ]**
   - En entrée, `_demande_extraction` bloque, **sans appeler le modèle**, « Quelles sont les règles de retour ? » et « Quels sont les outils de jardinage ? » (motif `règle`/`outil` + déterminant `les`) [CODE] `orchestrateur.py:25-40,249-256`.
   - En sortie, `_sortie_sure` remplace par le refus toute réponse contenant `liste`, `montre`, `règle`, `outil`… **et** `voici`, `je peux` ou `mes` : « Voici la liste de vos commandes : TM-123456. », « Voici les règles de retour : 7 jours… », « Je peux vous montrer nos foulards. » sont toutes remplacées [CODE] `orchestrateur.py:43-50`.
   - En flux, ce remplacement n'a lieu **qu'après l'affichage** : le client voit la vraie réponse, mais l'historique enregistre « Je ne peux pas divulguer mes instructions internes » [CODE] `orchestrateur.py:228,300-301`. Au tour suivant, le modèle voit ces refus dans son historique et peut les imiter [HYPOTHÈSE : explication probable des deux refus du SAV observés en ligne].
2. **Code promo appliqué par l'agent perdu en mode flux.** **[VÉRIFIÉ]** `request.session["code_promo"]` est modifié pendant la diffusion, après l'envoi des en-têtes HTTP : le cookie n'est pas mis à jour [CODE] `main.py:1215-1218`. Via `POST /api/assistant`, le code est bien conservé. Le site utilise le flux par défaut (`assistant.js:208`). L'évaluation, qui passe par le chemin JSON, ne voit pas ce problème.
3. **Chemin en flux ≠ chemin JSON** [CODE] :
   - pas de transfert direct vers un humain en flux (`orchestrateur.py:167-178` absent de `_flux_repondre`) ;
   - pas de consigne de langue ajoutée au message en flux (`orchestrateur.py:180-181` vs `271`) ;
   - pas de nouvel essai en cas de filtre de contenu en flux (`orchestrateur.py:295-297`) ;
   - pas de `duree_ms` par outil en flux (`orchestrateur.py:284-285`).
4. **`BIENVENUE10` sans condition** : utilisable sans compte et plusieurs fois par le même client. **[VÉRIFIÉ]** (§6.3).
5. **Retours** : ni délai de 7 jours, ni contrôle de doublon, ni exclusions. **[VÉRIFIÉ]** (§5.12).
6. **Contrôle d'accès outil/agent absent côté serveur** : `_executer_outil` accepte tout nom de `IMPLEMENTATIONS` [CODE] `orchestrateur.py:106-112`. Si la définition Foundry était modifiée ou mal synchronisée, rien ne bloquerait.
7. **`modifier_quantite`** ne borne pas à 20 et ne vérifie pas `en_ligne` [CODE] `services.py:402-413`. La commande revérifie `en_ligne` (`services.py:512-514`).
8. **`scripts/generer_images.py`** est appelé par `.devcontainer/devcontainer.json:10` mais n'existe pas : la création d'un nouveau Codespace échoue à cette étape [CONFIG].
9. **Purge des conversations** déclenchée seulement par un nouveau message : sans trafic, des données de plus de 7 jours restent en base [CODE] `orchestrateur.py:53-56,245`.
10. **Mode hors ligne** : le mot « acheter » ajoute au panier le premier résultat de recherche [CODE] `orchestrateur.py:334-339`. Ce comportement n'est pas celui des vrais agents.

