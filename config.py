"""Central settings. Everything can be overridden from the .env file."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _env(name, default=""):
    """Read a setting. A line that is present but EMPTY in .env (for example `DATABASE_PATH=`)
    counts as not set. os.getenv would return "" for it and skip the default, and an empty
    database path makes SQLite open a new throw-away database on every connection."""
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip()

# "production" turns on the strict startup checks in customer_app.py.
APP_ENV = _env("APP_ENV", "development").strip().lower()
IS_PRODUCTION = APP_ENV == "production"
# The public address customers can reach (used in links such as "resume checkout").
PUBLIC_BASE_URL = _env("PUBLIC_BASE_URL", "http://localhost:5000").rstrip("/")
# Set to 1 only when a trusted reverse proxy (nginx, Cloudflare...) sits in front of the app.
TRUST_PROXY = _env("TRUST_PROXY", "0") == "1"

# One database file, found the same way no matter which folder you start the app from.
DB_PATH = _env("DATABASE_PATH", str(BASE_DIR / "data" / "ecommerce.db"))

# Gemini_Model = _env("Gemini_Model", "Gemini 3.8 Flash")
GROQ_MODEL = _env("GROQ_MODEL", "openai/gpt-oss-120b")
GOOGLE_EMBEDDING_MODEL = _env("GOOGLE_EMBEDDING_MODEL", "models/gemini-embedding-001")

# Shown to customers by the policy assistant. Leave empty to omit them.
STORE_NAME = _env("STORE_NAME", "our store")
SUPPORT_EMAIL = _env("STORE_SUPPORT_EMAIL", "")
SUPPORT_PHONE = _env("STORE_SUPPORT_PHONE", "")

# ---- Guardrail limits (enforced in code, not in prompts) ----
# Most units of ONE product in one order.
MAX_QTY_PER_ITEM = int(_env("MAX_QTY_PER_ITEM", "3"))
# Most the ITEMS in one order may cost (before discount and shipping).
MAX_ORDER_TOTAL = int(_env("MAX_ORDER_TOTAL", "20000"))
# A half-finished order or an unanswered yes/no question stops counting after this long.
PENDING_TTL_MINUTES = int(_env("PENDING_TTL_MINUTES", "15"))
# Longest customer message the model will see.
MAX_MESSAGE_CHARS = int(_env("MAX_MESSAGE_CHARS", "1000"))
