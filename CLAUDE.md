# Instructions pour Copilot : Teranga Market

Projet de fin de parcours Agent Architect : boutique en ligne FastAPI avec quatre agents Microsoft Foundry.

## Règles à ne jamais casser
- Le prix vient toujours de la base de données. Aucun outil d'agent ne doit recevoir ni modifier un prix.
- Aucun outil d'agent ne doit créer de commande : seule la route POST /paiement le fait, après le clic du client.
- L'identité du client est fournie par la session du serveur, jamais par l'agent.
- Les règles métier sont dans app/services.py et sont partagées par le site et les agents. Ne pas les dupliquer.
- Ne jamais écrire de secret, de clé ou de mot de passe dans le code : tout passe par .env ou les paramètres Azure.

## Conventions
- Interface et messages en français.
- Après chaque modification, lancer : python -m pytest tests -q
- Les définitions des agents sont dans app/assistant/agents.py ; après modification, relancer scripts/creer_agents.py.
