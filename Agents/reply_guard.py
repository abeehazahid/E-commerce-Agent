import json
import re

from langchain_core.messages import AIMessage

from Database.db import get_db_connection

DEVANAGARI_OR_ARABIC = re.compile(r"[\u0600-\u06FF\u0900-\u097F]")
SAFE_SCRIPT_REPLY = "Maaf kijiye, jawab mein masla hua. Kripya apna sawal dobara likhein."
PLACEHOLDER = "[payment option]"
SAFE_CLAIM_REPLY = (
    "Mujhe is action ki confirmation system se nahi mili, is liye main ise complete nahi maan sakta. "
    "Kripya dobara koshish karein ya apna sawal dobara likhein."
)

COMMON_PAYMENT_WORDS = [
    "PayPal", "Bank Transfer", "Credit Card", "Debit Card", "Cheque",
    "UPI", "EasyPaisa", "JazzCash", "Bitcoin", "Cryptocurrency",
]

# Each kind of claim needs one of these tools to have succeeded in the SAME customer turn.
# Each kind of claim needs one of these tools to have succeeded in the SAME customer turn.
# my_orders and order_status count for order statements, because they read real data.
WRITE_TOOL_FOR_CLAIM = {
    "order": {"place_order", "my_orders", "order_status"},
    "cancel": {"cancel_order"},
    "cart": {"add_to_cart", "update_quantity", "remove_item"},
    "payment": {"manage_payment_method"},
    "handoff": {"handoff_to_human"},
}

# A NEGATIVE sentence ("cart khali hai", "koi order nahi") describes what the data says, so it is
# backed by the tool that looks at that data, even when the answer was "nothing found".
READ_TOOL_FOR_CLAIM = {
    "order": {"my_orders", "order_status"},
    "cart": {"get_cart", "check_stock"},
    "payment": {"manage_payment_method", "get_checkout_summary", "get_checkout_status"},
    "cancel": {"my_orders", "order_status"},
    "handoff": set(),
}

# A sentence is a claim when it names a topic AND says something was completed.
CLAIM_KEYWORDS = {
    "order": re.compile(r"\border\b|\bplace\b|\bplaced\b", re.IGNORECASE),
    "cancel": re.compile(r"\bcancel", re.IGNORECASE),
    "cart": re.compile(r"\bcart\b|\badd\b|\bdaal\b|\bremove\b|\bnikal\b", re.IGNORECASE),
    "payment": re.compile(r"\bpayment\b", re.IGNORECASE),
    "handoff": re.compile(r"\bhuman\b|\brepresentative\b|\bforward", re.IGNORECASE),
}

COMPLETED_WORDS = re.compile(
    r"\b(ho gaya|ho gaye|ho chuka|ho chuki|successfully|has been|have been|placed|confirmed|"
    r"added|cancell?ed|forwarded|saved|kar diya|diya gaya|set ho|select ho)\b",
    re.IGNORECASE,
)

NEGATION = re.compile(r"\b(nahi|nahin|not|no|koi nahi|never)\b", re.IGNORECASE)

def _active_payment_names():
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT name FROM payment_methods WHERE active = 1").fetchall()
        return [r[0].lower() for r in rows]
    finally:
        conn.close()


def _word_pattern(word):
    return re.compile(rf"\b{re.escape(word)}\b", re.IGNORECASE)


def _unknown_payment_words(text, known):
    found = []
    for word in COMMON_PAYMENT_WORDS:
        if _word_pattern(word).search(text) and not any(word.lower() in k for k in known):
            found.append(word)
    return found


def clean_reply(text):
    """Script and payment-name checks. Returns (text, changed)."""
    text = text or ""
    if DEVANAGARI_OR_ARABIC.search(text):
        return SAFE_SCRIPT_REPLY, True
    unknown = _unknown_payment_words(text, _active_payment_names())
    if not unknown:
        return text, False
    cleaned = text
    for word in unknown:
        cleaned = _word_pattern(word).sub(PLACEHOLDER, cleaned)
    return cleaned, True


def _turn_messages(messages):
    """Only messages after the last customer message (this turn)."""
    last_human = -1
    for i, m in enumerate(messages):
        if getattr(m, "type", None) == "human":
            last_human = i
    return messages[last_human + 1:] if last_human >= 0 else messages


def _successful_tools(turn):
    done = set()
    for m in turn:
        if getattr(m, "type", None) != "tool":
            continue
        try:
            data = json.loads(m.content)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("success") is True and getattr(m, "name", None):
            done.add(m.name)
    return done


def _failed_tools(turn):
    failed = set()
    for m in turn:
        if getattr(m, "type", None) != "tool":
            continue
        try:
            data = json.loads(m.content)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("success") is False and getattr(m, "name", None):
            failed.add(m.name)
    return failed


def _unbacked_claims(text, turn):
    """
    A "done" sentence about orders, cart or payments needs a successful write tool in this turn.
    A negative sentence ("koi order nahi", "cart khali hai") is allowed when a tool for that topic
    ran in this turn: a write that failed, or a read that looked at the data.
    A negative sentence with no tool behind it is still blocked: "you have no orders" said
    without looking is a guess about the customer's data.
    """
    done = _successful_tools(turn)
    failed = _failed_tools(turn)
    looked = done | failed
    missing = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        s = sentence.strip()
        if not s or s.endswith("?"):
            continue
        negative = bool(NEGATION.search(s))
        if not (COMPLETED_WORDS.search(s) or negative):
            continue
        for kind, keyword in CLAIM_KEYWORDS.items():
            if not keyword.search(s):
                continue
            tools = WRITE_TOOL_FOR_CLAIM[kind]
            if tools & done:
                continue
            if negative and (tools & failed or READ_TOOL_FOR_CLAIM.get(kind, set()) & looked):
                continue
            missing.append(kind)
    return missing


def sanitize_result(result):
    """Check only the final AI reply. Tool calls and tool results are not changed."""
    msgs = result["messages"]
    last = msgs[-1]
    if getattr(last, "type", None) != "ai" or getattr(last, "tool_calls", None):
        return result

    text, changed = clean_reply(last.content)

    missing = _unbacked_claims(text, _turn_messages(msgs))
    if missing:
        print(f"[REPLY GUARD] unbacked claim blocked: {sorted(set(missing))}")
        text, changed = SAFE_CLAIM_REPLY, True

    if changed:
        msgs[-1] = AIMessage(content=text, id=last.id)
    return result