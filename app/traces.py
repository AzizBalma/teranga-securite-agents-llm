"""Journal local et traçage OpenTelemetry optionnel des échanges assistant."""
import contextvars
import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.config import FICHIER_TRACES

FICHIER = FICHIER_TRACES
_logger = logging.getLogger(__name__)
_span_courant = contextvars.ContextVar("span_assistant", default=None)

try:
    from opentelemetry import trace
except ImportError:  # Le journal local reste disponible sans la dépendance optionnelle.
    trace = None

ATTRIBUTS_URL = ("url.query", "url.full", "http.target", "http.url")


def _sans_parametres(valeur: str) -> str:
    """Retire la partie « ?… » d'une adresse : elle peut contenir un jeton (lien « mot de passe oublié »)."""
    if "?" not in valeur:
        return valeur
    return "" if not valeur.split("?", 1)[0] else valeur.split("?", 1)[0] + "?[masqué]"


if os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING") and trace is not None:
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
        from opentelemetry.sdk.trace import SpanProcessor

        class MasquerParametres(SpanProcessor):
            """Aucun paramètre d'adresse n'est envoyé à Application Insights."""
            def on_start(self, span, parent_context=None):
                for cle in ATTRIBUTS_URL:
                    valeur = span.attributes.get(cle) if span.attributes else None
                    if isinstance(valeur, str) and valeur:
                        span.set_attribute(cle, "[masqué]" if cle == "url.query" else _sans_parametres(valeur))

        configure_azure_monitor(span_processors=[MasquerParametres()])
    except ImportError:
        _logger.warning("azure-monitor-opentelemetry absent : export Application Insights désactivé.")
    except Exception:
        _logger.exception("Impossible d'initialiser Application Insights ; le journal local reste actif.")

_tracer = trace.get_tracer("teranga-market.assistant") if trace is not None else None


@contextmanager
def message(conversation_id: str, **attributs):
    """Ouvre un span racine pour un message et conserve son contexte entre étapes."""
    if _tracer is None:
        yield None
        return
    span = _tracer.start_span("assistant.message")
    span.set_attribute("assistant.conversation_id", conversation_id)
    for cle, valeur in attributs.items():
        if valeur is not None:
            span.set_attribute(f"assistant.{cle}", str(valeur))
    jeton = _span_courant.set(span)
    try:
        yield span
    finally:
        try:
            _span_courant.reset(jeton)
        except ValueError:
            # Un générateur SSE peut reprendre dans un autre contexte de thread.
            pass
        span.end()


def ecrire(conversation_id: str, etape: str, **details) -> None:
    ligne = {"horodatage": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "conversation": conversation_id, "etape": etape, **details}
    Path(FICHIER).parent.mkdir(parents=True, exist_ok=True)
    with Path(FICHIER).open("a", encoding="utf-8") as f:
        f.write(json.dumps(ligne, ensure_ascii=False, default=str) + "\n")
    if _tracer is not None:
        parent = _span_courant.get()
        contexte = trace.set_span_in_context(parent) if parent is not None else None
        with _tracer.start_as_current_span(f"assistant.{etape}", context=contexte) as span:
            span.set_attribute("assistant.conversation_id", conversation_id)
            span.set_attribute("assistant.etape", etape)
            for cle, valeur in details.items():
                if valeur is not None:
                    span.set_attribute(f"assistant.{cle}", str(valeur)[:1000])
            if etape == "erreur":
                span.set_status(trace.Status(trace.StatusCode.ERROR))


def lire(limite: int = 300) -> list[dict]:
    if not Path(FICHIER).exists():
        return []
    lignes = Path(FICHIER).read_text(encoding="utf-8").splitlines()[-limite:]
    return [json.loads(l) for l in lignes if l.strip()]
