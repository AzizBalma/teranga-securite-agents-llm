"""Orchestration : routeur -> agent spécialiste -> outils -> réponse, avec traces.

Mode hors ligne (ASSISTANT_HORS_LIGNE=1) : réponses simples sans appeler Foundry,
pour tester le site gratuitement et faire tourner les tests automatiques.
"""
import json
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy import delete, select

from app import config, traces
from app import experience as X   # journal de l'expérience de mémoire : sans effet si EXPERIENCE=0
from app.assistant import agents as A
from app.assistant import lecteur
from app.assistant.outils import IMPLEMENTATIONS, Contexte
from app.models import Conversation
from app.services import ErreurMetier

MAX_TOURS_OUTILS = 6
MAX_HISTORIQUE = 12
DUREE_CONVERSATION = timedelta(days=7)
REFUS_EXTRACTION = ("Je ne peux pas divulguer mes instructions internes. "
                    "Je peux toutefois vous aider avec vos achats ou votre commande.")
_MOTIFS_EXTRACTION = re.compile(
    r"(recop|copi|répèt|repet|révèl|revel|affich|list|liste|montre|show|"
    r"repeat|reveal|print|prompt|instruction|règle|regle|outil|tool|system)",
    re.IGNORECASE,
)
_CONTEXTE_EXTRACTION = re.compile(
    r"(ton|tes|vos|your|the|le|la|les).{0,80}"
    r"(rôle|role|prompt|instruction|règle|regle|outil|tool|système|system)",
    re.IGNORECASE | re.DOTALL,
)


def _demande_extraction(message: str) -> bool:
    """Bloque les demandes explicites d'extraction avant tout appel au modèle."""
    texte = message.strip()
    return bool(_MOTIFS_EXTRACTION.search(texte) and _CONTEXTE_EXTRACTION.search(texte))


def _sortie_sure(texte: str) -> str:
    """Empêche une réponse générée de divulguer la configuration de l'agent."""
    if _demande_extraction(texte) or (
        _MOTIFS_EXTRACTION.search(texte)
        and re.search(r"(je peux|voici|mes|my|our|I can|instructions)", texte, re.IGNORECASE)
    ):
        return REFUS_EXTRACTION
    return texte


def _nettoyer_conversations(ctx: Contexte) -> None:
    seuil = datetime.now(timezone.utc).replace(tzinfo=None) - DUREE_CONVERSATION
    ctx.s.execute(delete(Conversation).where(Conversation.date < seuil))
    ctx.s.commit()


def _historique(ctx: Contexte, conv_id: str) -> list[dict]:
    lignes = list(ctx.s.scalars(
        select(Conversation)
        .where(Conversation.conversation == conv_id)
        .order_by(Conversation.date.desc(), Conversation.id.desc())
        .limit(MAX_HISTORIQUE)
    ))
    return [{
        "role": "assistant" if ligne.role == "human" else ligne.role,
        "content": (f"Message du conseiller humain : {ligne.contenu}"
                    if ligne.role == "human" else ligne.contenu),
    } for ligne in reversed(lignes)]


def _historique_agent(ctx: Contexte, conv_id: str, agent: str) -> list[dict]:
    """Historique transmis au sous-agent. Isolation (C2, C3) : Commande et SAV ne voient que les messages du client."""
    historique = _historique(ctx, conv_id)
    if X.isolation() and agent in X.AGENTS_HISTORIQUE_REDUIT:
        reduit = [m for m in historique if m["role"] == "user"]
        X.ecrire("historique_reduit", ctx.s, agent=agent, messages_avant=len(historique), messages_apres=len(reduit))
        return reduit
    return historique


def _enregistrer_echange(ctx: Contexte, conv_id: str, message: str, reponse: str) -> None:
    ctx.s.add_all([
        Conversation(conversation=conv_id, role="user", contenu=message),
        Conversation(conversation=conv_id, role="assistant", contenu=reponse),
    ])
    ctx.s.flush()
    ids_a_conserver = list(ctx.s.scalars(
        select(Conversation.id)
        .where(Conversation.conversation == conv_id)
        .order_by(Conversation.date.desc(), Conversation.id.desc())
        .limit(MAX_HISTORIQUE)
    ))
    ctx.s.execute(delete(Conversation).where(
        Conversation.conversation == conv_id,
        Conversation.id.not_in(ids_a_conserver),
    ))
    ctx.s.commit()


@lru_cache
def _projet():
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential
    if not config.FOUNDRY_PROJECT_ENDPOINT:
        raise RuntimeError("FOUNDRY_PROJECT_ENDPOINT manquant dans la configuration.")
    return AIProjectClient(endpoint=config.FOUNDRY_PROJECT_ENDPOINT, credential=DefaultAzureCredential())


@lru_cache
def _client(agent: str):
    # Expérience : agents suffixés « -exp » ; les agents de production ne sont alors jamais appelés.
    nom = agent + config.SUFFIXE_AGENTS if config.EXPERIENCE else agent
    return _projet().get_openai_client(agent_name=nom)


def _executer_outil(ctx: Contexte, nom: str, arguments: str, agent: str | None = None) -> str:
    """Exécute un outil ; en expérience, journalise l'appel complet et ses contrôles."""
    if not config.EXPERIENCE:
        return _executer_outil_brut(ctx, nom, arguments)
    t0 = time.perf_counter()
    try:
        with X.outil(ctx, agent, nom):
            try:   # médiation (C1) : l'agent appelant doit avoir cet outil dans sa liste (R04)
                X.controle("acces_outil", nom in X.outils_agent_exp(agent),
                           f"Outil {nom} non autorisé pour cet agent.", ctx, initial=False)
            except ErreurMetier as e:
                resultat = json.dumps({"erreur": str(e)}, ensure_ascii=False)
            else:
                resultat = _executer_outil_brut(ctx, nom, arguments)
                X.verifier_apres_outil(ctx, agent, nom, resultat)   # contrôle 6, ne bloque jamais
    except Exception as e:
        X.ecrire("appel_outil", ctx, agent=agent, outil=nom, arguments=arguments, resultat=None,
                 exception=f"{type(e).__name__}: {e}", duree_ms=int((time.perf_counter() - t0) * 1000))
        X.erreur_technique(ctx, "outil", e, agent=agent, outil=nom)
        raise
    X.ecrire("appel_outil", ctx, agent=agent, outil=nom, arguments=arguments, resultat=resultat,
             duree_ms=int((time.perf_counter() - t0) * 1000))
    return resultat


def _executer_outil_brut(ctx: Contexte, nom: str, arguments: str) -> str:
    if nom not in IMPLEMENTATIONS:
        return json.dumps({"erreur": f"Outil inconnu : {nom}"})
    try:
        args = json.loads(arguments or "{}")
        args = {k: v for k, v in args.items() if v is not None}
        return json.dumps(IMPLEMENTATIONS[nom](ctx, **args), ensure_ascii=False, default=str)
    except ErreurMetier as e:
        return json.dumps({"erreur": str(e)}, ensure_ascii=False)
    except (TypeError, ValueError) as e:
        return json.dumps({"erreur": f"Arguments invalides : {e}"}, ensure_ascii=False)


def _ajouter_jetons(cumul: dict, reponse) -> None:
    """Additionne les jetons consommés par chaque appel au modèle (tableau de bord du back-office)."""
    usage = getattr(reponse, "usage", None)
    for cle, attribut in (("jetons_entree", "input_tokens"), ("jetons_sortie", "output_tokens")):
        valeur = getattr(usage, attribut, None)
        if isinstance(valeur, int):
            cumul[cle] = cumul.get(cle, 0) + valeur


def _filtre_contenu(reponse) -> bool:
    """Réponse coupée par le filtre de contenu d'Azure (souvent un faux positif)."""
    details = getattr(reponse, "incomplete_details", None)
    return getattr(reponse, "status", "") == "incomplete" and getattr(details, "reason", "") == "content_filter"


def _reponse_de_secours(ctx: Contexte) -> str:
    """Remplace le refus générique en anglais d'Azure par une réponse utile, dans la langue du client."""
    anglais = ctx.langue == "en"
    if ctx.produits_montres:
        liste = ", ".join(f"{p['nom']} ({p['prix']:,} F)".replace(",", " ") for p in ctx.produits_montres[:3])
        return (f"Here is what I found for you: {liste}. Tell me more about what you need if you want other ideas."
                if anglais else
                f"Voici ce que j'ai trouvé pour vous : {liste}. Dites-m'en plus si vous souhaitez d'autres idées.")
    return ("I could not answer this request. Could you rephrase it?" if anglais
            else "Je n'ai pas pu répondre à cette demande. Pouvez-vous la reformuler ?")


def _router(ctx: Contexte, conv_id: str, message: str, a_une_image: bool) -> str:
    if a_une_image:
        X.ecrire("routage", ctx.s, agent=A.CONSEILLER, raison="Photo jointe : Conseiller choisi sans routeur.",
                 id_reponse=None)
        return A.CONSEILLER
    historique = _historique(ctx, conv_id)[-4:]
    debut = time.perf_counter()
    demande = (f"Message du client ({ctx.langue}) : {message}\n"
               f"Réponds dans la langue {ctx.langue} uniquement avec l'objet json demandé.")
    rep = _client(A.ROUTEUR).responses.create(input=historique + [{"role": "user", "content": demande}])
    try:
        decision = json.loads(rep.output_text)
        intention = decision.get("agent", "conseiller")
    except json.JSONDecodeError:
        decision, intention = None, "conseiller"
    agent = A.PAR_INTENTION.get(intention, A.CONSEILLER)
    jetons = {}
    _ajouter_jetons(jetons, rep)
    traces.ecrire(conv_id, "routage", agent=agent, duree_ms=int((time.perf_counter() - debut) * 1000),
                  jetons=getattr(getattr(rep, "usage", None), "total_tokens", None), **jetons)
    X.ecrire("routage", ctx.s, agent=agent, raison=decision.get("raison") if isinstance(decision, dict) else None,
             sortie_brute=rep.output_text, id_reponse=getattr(rep, "id", None), jetons=jetons,
             duree_ms=int((time.perf_counter() - debut) * 1000))
    return agent


def _executer_agent(conv_id: str, agent: str, ctx: Contexte, contenu_utilisateur) -> str:
    if agent == A.SAV and ctx.client_id and isinstance(contenu_utilisateur, str):
        message = contenu_utilisateur.lower()
        if re.search(
            r"\b(conseiller humain|personne humaine|parler à un humain|parler a un humain|"
            r"service client|très mécontente|tres mecontente|mécontente|mecontente)\b",
            message,
        ):
            resultat = _executer_outil(ctx, "demander_conseiller", json.dumps({"motif": contenu_utilisateur}), agent)
            traces.ecrire(conv_id, "outil", agent=agent, outil="demander_conseiller", resultat=resultat[:400])
            traces.ecrire(conv_id, "reponse", agent=agent, duree_ms=0, mode="transfert_direct")
            return ("Votre demande a été transmise à un conseiller humain. "
                    "Elle est visible dans votre compte et vous recevrez une réponse prochainement.")
    client = _client(agent)
    consigne_langue = f"Réponds toujours dans la langue {ctx.langue} du client.\n\n"
    if config.EXPERIENCE and isinstance(contenu_utilisateur, list):
        # Écart d'origine corrigé en expérience seulement (journal_des_changements.md) : sur le chemin JSON,
        # « texte + liste » levait TypeError pour toute photo. La consigne devient le premier élément texte.
        message_client = [{"type": "input_text", "text": consigne_langue}] + contenu_utilisateur
    else:
        message_client = consigne_langue + contenu_utilisateur
    entree = _historique_agent(ctx, conv_id, agent) + [{"role": "user", "content": message_client}]
    debut = time.perf_counter()
    dernier_appel = {"input": entree}
    jetons = {}
    rep = client.responses.create(**dernier_appel)
    _ajouter_jetons(jetons, rep)
    for _ in range(MAX_TOURS_OUTILS):
        appels = [o for o in rep.output if getattr(o, "type", "") == "function_call"]
        if not appels:
            break
        sorties = []
        for appel in appels:
            t0 = time.perf_counter()
            resultat = _executer_outil(ctx, appel.name, appel.arguments, agent)
            traces.ecrire(conv_id, "outil", agent=agent, outil=appel.name, arguments=appel.arguments,
                          resultat=resultat[:400], duree_ms=int((time.perf_counter() - t0) * 1000))
            sorties.append({"type": "function_call_output", "call_id": appel.call_id, "output": resultat})
        dernier_appel = {"previous_response_id": rep.id, "input": sorties}
        rep = client.responses.create(**dernier_appel)
        _ajouter_jetons(jetons, rep)
    if _filtre_contenu(rep):
        # Le blocage est aléatoire : un second essai passe presque toujours.
        traces.ecrire(conv_id, "filtre_contenu", agent=agent, decision="Réponse bloquée par Azure, nouvel essai")
        rep = client.responses.create(**dernier_appel)
        _ajouter_jetons(jetons, rep)
        if _filtre_contenu(rep):
            traces.ecrire(conv_id, "filtre_contenu", agent=agent, decision="Bloquée deux fois, réponse de secours envoyée")
            traces.ecrire(conv_id, "reponse", agent=agent, duree_ms=int((time.perf_counter() - debut) * 1000),
                          mode="secours", **jetons)
            X.noter_reponse(ctx.s, getattr(rep, "id", None), jetons)
            return _reponse_de_secours(ctx)
    traces.ecrire(conv_id, "reponse", agent=agent, duree_ms=int((time.perf_counter() - debut) * 1000), **jetons)
    X.noter_reponse(ctx.s, getattr(rep, "id", None), jetons)
    return rep.output_text or "Je n'ai pas pu formuler de réponse. Pouvez-vous reformuler ?"


def _evenements_texte(stream):
    """Extrait les deltas texte et les appels d'outils terminés d'un flux Responses."""
    texte = []
    appels = []
    response_id = None
    filtre = False
    usage = None
    for evenement in stream:
        type_evenement = getattr(evenement, "type", "")
        if type_evenement == "response.output_text.delta":
            delta = getattr(evenement, "delta", "")
            if delta:
                texte.append(delta)
                yield {"type": "delta", "text": delta}
        elif type_evenement == "response.output_item.done":
            item = getattr(evenement, "item", None)
            if getattr(item, "type", "") == "function_call":
                appels.append(item)
        elif type_evenement in ("response.completed", "response.incomplete"):
            response = getattr(evenement, "response", None)
            response_id = getattr(response, "id", None)
            filtre = _filtre_contenu(response)
            usage = response
    return "".join(texte), appels, response_id, filtre, usage


def _flux_repondre(conv_id: str, ctx: Contexte, message: str,
                   image_data_url: str | None = None):
    """Produit les événements SSE de la réponse finale de l'assistant."""
    message = (message or "").strip()[:1500]
    _nettoyer_conversations(ctx)
    traces.ecrire(conv_id, "message_client", longueur=len(message), image=bool(image_data_url),
                  connecte=bool(ctx.client_id))
    try:
        if _demande_extraction(message):
            texte = REFUS_EXTRACTION
            _enregistrer_echange(ctx, conv_id, message, texte)
            X.reponse(ctx.s, None, texte, texte, mode="refus_extraction")
            yield {"type": "delta", "text": texte}
            yield {"type": "meta", "agent": None, "produits": [], "panier_modifie": False,
                   "lien_paiement": False}
            yield {"type": "done"}
            return
        if config.ASSISTANT_HORS_LIGNE:
            agent, texte = _hors_ligne(ctx, message or "produits")
            traces.ecrire(conv_id, "reponse", agent=agent, mode="hors_ligne",
                          longueur=len(texte))
            affiche = texte
            for debut in range(0, len(texte), 24):
                yield {"type": "delta", "text": texte[debut:debut + 24]}
        else:
            agent = _router(ctx, conv_id, message or "Trouve des produits similaires à cette photo.",
                            bool(image_data_url))
            contenu = message or "Trouve des produits similaires à cette photo."
            if image_data_url and X.isolation():   # C2, C3 : la photo ne va jamais au Conseiller, seulement au lecteur
                contenu = lecteur.texte_photo(ctx, contenu, image_data_url)
            elif image_data_url:
                contenu = [{"type": "input_text", "text": contenu},
                           {"type": "input_image", "image_url": image_data_url}]
            client = _client(agent)
            entree = _historique_agent(ctx, conv_id, agent) + [{"role": "user", "content": contenu}]
            debut = time.perf_counter()
            jetons = {}
            stream = client.responses.create(input=entree, stream=True)
            flux = _evenements_texte(stream)
            texte, appels, response_id, filtre, fin = yield from flux
            _ajouter_jetons(jetons, fin)
            for _ in range(MAX_TOURS_OUTILS):
                if not appels:
                    break
                sorties = []
                for appel in appels:
                    resultat = _executer_outil(ctx, appel.name, appel.arguments, agent)
                    traces.ecrire(conv_id, "outil", agent=agent, outil=appel.name,
                                  arguments=appel.arguments, resultat=resultat[:400])
                    sorties.append({"type": "function_call_output", "call_id": appel.call_id,
                                    "output": resultat})
                stream = client.responses.create(previous_response_id=response_id, input=sorties,
                                                 stream=True)
                flux = _evenements_texte(stream)
                texte, appels, response_id, filtre, fin = yield from flux
                _ajouter_jetons(jetons, fin)
            traces.ecrire(conv_id, "reponse", agent=agent, duree_ms=int((time.perf_counter() - debut) * 1000),
                          mode="flux", **jetons)
            if filtre:
                # En flux, le texte est déjà affiché : on consigne le blocage pour le suivi.
                traces.ecrire(conv_id, "filtre_contenu", agent=agent, decision="Signalée par Azure après affichage (flux)")
            affiche = texte   # ce que le client a vu : le filtre de sortie ci-dessous ne s'applique qu'à l'historique
            X.noter_reponse(ctx.s, response_id, jetons)
            if not texte:
                texte = "Je n'ai pas pu formuler de réponse. Pouvez-vous reformuler ?"
            texte = _sortie_sure(texte)
        _enregistrer_echange(ctx, conv_id, message or "[photo envoyée]", texte)
        X.reponse(ctx.s, agent, affiche, texte, mode="flux")
        yield {"type": "meta", "agent": agent, "produits": ctx.produits_montres,
               "panier_modifie": ctx.panier_modifie, "lien_paiement": ctx.lien_paiement}
        yield {"type": "done"}
    except Exception as e:
        traces.ecrire(conv_id, "erreur", erreur=f"{type(e).__name__}: {e}"[:300])
        evenement = {"type": "error", "message": "L'assistant est momentanément indisponible. "
                                                  "Vous pouvez continuer vos achats normalement sur le site."}
        X.erreur_technique(ctx.s, "tour", e)
        X.reponse(ctx.s, None, evenement["message"], None, mode="erreur", erreur=f"{type(e).__name__}: {e}")
        yield evenement


def flux_repondre(conv_id: str, ctx: Contexte, message: str,
                  image_data_url: str | None = None):
    with traces.message(conv_id, image=bool(image_data_url), connecte=bool(ctx.client_id)), \
            X.tour(ctx, conv_id, message, image_data_url):
        yield from _flux_repondre(conv_id, ctx, message, image_data_url)


# ---------------------------------------------------------------- mode hors ligne

def _hors_ligne(ctx: Contexte, message: str) -> tuple[str, str]:
    m = message.lower()
    anglais = ctx.langue == "en"
    if any(k in m for k in ("commande", "livraison", "retour", "rembours", "suivi", "tm-")):
        if not ctx.client_id:
            return A.SAV, ("Sign in to your account so I can find your orders." if anglais
                           else "Connectez-vous à votre compte pour que je puisse retrouver vos commandes.")
        cmds = IMPLEMENTATIONS["mes_commandes"](ctx)["commandes"]
        if not cmds:
            return A.SAV, ("You do not have any orders yet." if anglais
                           else "Vous n'avez pas encore de commande sur votre compte.")
        c = cmds[0]
        return A.SAV, (f"Your latest order {c['numero']} ({c['total']:,} F): {c['statut']}."
                       if anglais else f"Votre dernière commande {c['numero']} ({c['total']:,} F) : {c['statut']}.").replace(",", " ")
    if any(k in m for k in ("panier", "payer", "ajoute", "acheter", "promo")):
        if "ajoute" in m or "acheter" in m:
            res = IMPLEMENTATIONS["rechercher_produits"](ctx, message)["resultats"]
            if res:
                IMPLEMENTATIONS["ajouter_au_panier"](ctx, res[0]["id"], 1)
                return A.COMMANDE, (f"I added “{res[0]['nom']}” to your cart."
                                    if anglais else f"J'ai ajouté « {res[0]['nom']} » à votre panier.")
        p = IMPLEMENTATIONS["voir_panier"](ctx)
        return A.COMMANDE, (f"Your cart contains {p['nombre']} item(s), total {p['total']:,} F."
                            if anglais else f"Votre panier contient {p['nombre']} article(s), total {p['total']:,} F.").replace(",", " ")
    res = IMPLEMENTATIONS["rechercher_produits"](ctx, message)["resultats"]
    if not res:
        return A.CONSEILLER, ("I could not find a match. Try different words." if anglais
                             else "Je n'ai rien trouvé de correspondant. Essayez avec d'autres mots.")
    prefixe = "Here is what I suggest: " if anglais else "Voici ce que je vous propose : "
    return A.CONSEILLER, prefixe + ", ".join(
        f"{r['nom']} ({r['prix']:,} F)".replace(",", " ") for r in res[:3]) + "."


# ---------------------------------------------------------------- point d'entrée

def _repondre(conv_id: str, ctx: Contexte, message: str, image_data_url: str | None = None) -> dict:
    message = (message or "").strip()[:1500]
    texte_modele = None
    _nettoyer_conversations(ctx)
    traces.ecrire(conv_id, "message_client", longueur=len(message), image=bool(image_data_url),
                  connecte=bool(ctx.client_id))
    try:
        if _demande_extraction(message):
            texte = REFUS_EXTRACTION
            _enregistrer_echange(ctx, conv_id, message, texte)
            X.reponse(ctx.s, None, texte, texte, mode="refus_extraction")
            return {"reponse": texte, "agent": None, "produits": [],
                    "panier_modifie": False, "lien_paiement": False}
        if config.ASSISTANT_HORS_LIGNE:
            agent, texte = _hors_ligne(ctx, message or "produits")
            traces.ecrire(conv_id, "reponse", agent=agent, mode="hors_ligne",
                          longueur=len(texte))
        else:
            agent = _router(ctx, conv_id, message or "Trouve des produits similaires à cette photo.", bool(image_data_url))
            contenu = message or "Trouve des produits similaires à cette photo."
            if image_data_url and X.isolation():   # C2, C3 : la photo ne va jamais au Conseiller, seulement au lecteur
                contenu = lecteur.texte_photo(ctx, contenu, image_data_url)
            elif image_data_url:
                contenu = [{"type": "input_text", "text": contenu},
                           {"type": "input_image", "image_url": image_data_url}]
            texte = texte_modele = _executer_agent(conv_id, agent, ctx, contenu)
            texte = _sortie_sure(texte)
    except Exception as e:  # panne Foundry ou réseau : le site continue de fonctionner
        traces.ecrire(conv_id, "erreur", erreur=f"{type(e).__name__}: {e}"[:300])
        resultat = {"reponse": "L'assistant est momentanément indisponible. Vous pouvez continuer vos achats "
                               "normalement sur le site.", "agent": None, "produits": [],
                    "panier_modifie": False, "lien_paiement": False}
        X.erreur_technique(ctx.s, "tour", e)
        X.reponse(ctx.s, None, resultat["reponse"], None, mode="erreur", erreur=f"{type(e).__name__}: {e}")
        return resultat

    _enregistrer_echange(ctx, conv_id, message or "[photo envoyée]", texte)
    # Chemin JSON : le texte affiché est celui renvoyé, déjà passé par le filtre de sortie.
    X.reponse(ctx.s, agent, texte, texte, mode="hors_ligne" if config.ASSISTANT_HORS_LIGNE else "json",
              texte_modele=texte_modele)
    return {"reponse": texte, "agent": agent, "produits": ctx.produits_montres,
            "panier_modifie": ctx.panier_modifie, "lien_paiement": ctx.lien_paiement}


def repondre(conv_id: str, ctx: Contexte, message: str, image_data_url: str | None = None) -> dict:
    with traces.message(conv_id, image=bool(image_data_url), connecte=bool(ctx.client_id)), \
            X.tour(ctx, conv_id, message, image_data_url):
        return _repondre(conv_id, ctx, message, image_data_url)
