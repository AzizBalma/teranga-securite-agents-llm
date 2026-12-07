"""Envoi des e-mails du site (lien de réinitialisation) avec Azure Communication Services.

Sur App Service, l'identité managée du site s'authentifie auprès d'Azure : aucune clé n'est stockée.
"""
import html
import logging

from app import config, i18n

logger = logging.getLogger(__name__)


def actif() -> bool:
    return bool(config.ACS_ENDPOINT and config.EMAIL_EXPEDITEUR)


def envoyer_lien_reinitialisation(adresse: str, nom: str, lien: str, langue: str) -> None:
    """Appelée après la réponse HTTP : la page répond aussi vite, que le compte existe ou non."""
    from azure.communication.email import EmailClient
    from azure.identity import DefaultAzureCredential

    texte = i18n.t("reset_email_body", langue, name=nom, link=lien)
    message = {
        "senderAddress": config.EMAIL_EXPEDITEUR,
        "recipients": {"to": [{"address": adresse, "displayName": nom}]},
        "content": {
            "subject": i18n.t("reset_email_subject", langue),
            "plainText": texte,
            "html": "<p>" + html.escape(texte).replace("\n\n", "</p><p>").replace("\n", "<br>").replace(
                html.escape(lien), f'<a href="{html.escape(lien)}">{html.escape(lien)}</a>') + "</p>",
        },
    }
    try:
        EmailClient(config.ACS_ENDPOINT, DefaultAzureCredential()).begin_send(message)
    except Exception:
        # Jamais affiché au visiteur : le message serait différent selon que le compte existe ou non.
        logger.exception("Envoi de l'e-mail de réinitialisation impossible")
