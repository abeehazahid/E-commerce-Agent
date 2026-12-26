import re
import sqlite3

from Database.db import get_db_connection

# Words that mean the customer is asking about THEIR cart, checkout, order or delivery.
# Common typos are included on purpose (oder, ordr, odr).
IDENTITY_WORDS = [
    "cart", "add", "daal", "remove", "nikal", "quantity",
    "order", "orders", "oder", "ordr", "odr", "checkout", "coupon",
    "payment", "pay", "card", "cancel", "buy", "khareed", "kharid",
    "place", "resume", "track", "status", "save", "delivery", "shipped",
    "kahan", "kahn", "kidhar", "pohanch", "pahunch",
]

_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in IDENTITY_WORDS) + r")\b",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-]{6,18}$")


def needs_identity(message: str) -> bool:
    """True when the message asks about the customer's own cart, checkout, order or delivery."""
    return bool(_PATTERN.search(message or ""))


def _digits(value):
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _phone_key(value):
    """Last 10 digits, so 03001234567, 3001234567 and +923001234567 all match."""
    digits = _digits(value)
    return digits[-10:] if len(digits) >= 10 else digits


def identify_customer(name, email, phone, address):
    """
    Find an existing customer (email + phone must match) or create a new one.
    On success returns ok=True with customer_id, name and returning.
    On failure returns ok=False with error.
    """
    name = (name or "").strip()
    email = (email or "").strip().lower()
    phone = (phone or "").strip()
    address = (address or "").strip()

    if not EMAIL_RE.match(email):
        return {"ok": False, "error": "Email sahi likhein (example: name@example.com)."}
    if not PHONE_RE.match(phone):
        return {"ok": False, "error": "Phone number sahi likhein (sirf digits)."}

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, name, phone FROM Customer WHERE lower(email) = ?", (email,)
        ).fetchone()
        if row is not None:
            if _phone_key(row["phone"]) != _phone_key(phone):
                return {"ok": False, "error": "Ye email registered hai, lekin phone match nahi hua."}
            return {"ok": True, "customer_id": row["id"], "name": row["name"], "returning": True}

        if not (name and address):
            return {"ok": False, "error": "Naam aur address zaroori hain."}

        try:
            cur = conn.execute(
                "INSERT INTO Customer (name, email, phone, address) VALUES (?, ?, ?, ?)",
                (name, email, phone, address),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            return {"ok": False, "error": "Ye email abhi register hua hai. Dobara koshish karein."}
        return {"ok": True, "customer_id": cur.lastrowid, "name": name, "returning": False}
    finally:
        conn.close()