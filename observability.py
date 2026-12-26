"""LangSmith tracing: one place for env checks, PII masking and per-run metadata.

Tracing is switched on from .env (LANGSMITH_TRACING=true plus LANGSMITH_API_KEY).
Everything that goes to LangSmith passes through mask_text() first, so emails and
phone numbers typed by customers are replaced before they leave this machine.

If masked tracing cannot be set up, tracing is turned OFF instead of sending
unmasked customer text.
"""
import hashlib
import os
import re

# Order matters: emails first, then phone numbers.
# Pakistani mobiles: 03001234567, 0300-1234567, +92 300 1234567, 923001234567, 3001234567.
_PK_MOBILE = re.compile(r"(?<!\d)(?:(?:\+|00)?92[\s\-]?|0)?3\d{2}[\s\-]?\d{7}(?!\d)")
# Any other international number written with a leading +.
_INTL_PHONE = re.compile(r"\+\d[\d\s\-]{8,16}\d")
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")

PII_RULES = [
    (_EMAIL, "[EMAIL]"),
    (_PK_MOBILE, "[PHONE]"),
    (_INTL_PHONE, "[PHONE]"),
]


def mask_text(text):
    """Replace emails and phone numbers in a string. Addresses and names are NOT detected."""
    if not isinstance(text, str):
        return text
    for pattern, replacement in PII_RULES:
        text = pattern.sub(replacement, text)
    return text


def customer_ref(customer_id):
    """Stable short reference for filtering traces by customer without showing the raw id."""
    if not customer_id:
        return "guest"
    salt = os.getenv("CUSTOMER_APP_SECRET", "")
    digest = hashlib.sha256(f"{salt}:{customer_id}".encode()).hexdigest()
    return digest[:12]


def tracing_requested():
    return os.getenv("LANGSMITH_TRACING", "").strip().lower() in {"1", "true", "yes", "on"}


_state = {"ready": False, "tracer": None}


def _get_tracer():
    """Build the masked tracer once. Returns None when tracing is off or could not be set up safely."""
    if _state["ready"]:
        return _state["tracer"]
    _state["ready"] = True

    if not tracing_requested():
        return None
    if not os.getenv("LANGSMITH_API_KEY"):
        print("[TRACING] LANGSMITH_TRACING is on but LANGSMITH_API_KEY is empty. Tracing skipped.")
        return None

    try:
        from langchain_core.tracers.langchain import LangChainTracer
        from langsmith import Client
        from langsmith.anonymizer import create_anonymizer

        client = Client(anonymizer=create_anonymizer(lambda text, path: mask_text(text)))
        _state["tracer"] = LangChainTracer(client=client, project_name=os.getenv("LANGSMITH_PROJECT") or None)
        print(f"[TRACING] LangSmith on, project={os.getenv('LANGSMITH_PROJECT') or 'default'}, emails/phones masked.")
    except Exception as e:  # noqa: BLE001 - any failure must fall back to "no tracing"
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"
        print(f"[TRACING] Masked tracing could not start ({type(e).__name__}: {e}). Tracing is OFF.")
    return _state["tracer"]


def build_run_config(channel, customer_id, thread_id):
    """Extra LangChain config for one customer turn: run name, tags, metadata and the masked tracer."""
    config = {
        "run_name": "shop_assistant_turn",
        "tags": [f"channel:{channel}"],
        "metadata": {
            "channel": channel,
            "customer_ref": customer_ref(customer_id),
            "is_guest": not customer_id,
        },
    }
    tracer = _get_tracer()
    if tracer is not None:
        config["callbacks"] = [tracer]
    return config


def flush_traces():
    """Send any queued traces. Call before a short-lived script or console session exits."""
    tracer = _state["tracer"]
    if tracer is None:
        return
    try:
        tracer.wait_for_futures()
    except Exception:  # noqa: BLE001
        pass
