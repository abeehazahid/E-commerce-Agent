import json
import re

FLAG_FOR_TOOL = {
    "add_to_cart": "confirm_additional",
    "update_quantity": "confirm_change",
    "remove_item": "confirm_remove",
    "apply_coupon": "confirm_apply",
    "manage_payment_method": "confirm_payment",
    "place_order": "confirm_order",
    "cancel_order": "confirm_cancel",
}

# --- Reading the customer's yes / no -------------------------------------------------
# A reply counts as yes or no ONLY when the WHOLE message is made of approval words.
# Old rule: "any yes-word anywhere" meant "total kitna hai ji?" placed an order.
# New rule: one extra word that is not on the list (a question, a new request, a
# complaint) makes the message "other", and "other" never approves anything.
YES_TOKENS = {
    "yes", "y", "yep", "yeah", "haan", "han", "ha", "hn", "ji", "jee", "ok", "okay", "k",
    "sure", "bilkul", "theek", "thik", "done", "confirm", "confirmed", "proceed", "agree", "ahead",
}
NO_TOKENS = {"no", "n", "nahi", "nahin", "nai", "nope", "cancel", "mat", "stop", "nhi", "nh"}
# "kar do" / "karo" / "kar dein" mean yes ONLY when no no-word is present ("mat karo" is a no).
VERB_YES_TOKENS = {"kar", "kr", "karo", "kro", "kardo", "krdo", "karein", "karen", "krein"}
# Words that may sit next to a yes/no without changing it ("haan kar do", "go ahead").
FILLER_TOKENS = {
    "do", "dein", "den", "hai", "he", "please", "plz", "pls", "abhi", "na", "bhi",
    "go", "chahiye", "chahye", "thanks", "thank", "shukriya", "you",
}
MAX_REPLY_WORDS = 5


def _norm(message):
    """Lowercase and drop punctuation, so 'yes!' and 'ok.' still match."""
    return re.sub(r"[^\w\s]", " ", (message or "").lower()).strip()


def this_turn(messages):
    """Messages after the last customer message (this turn only)."""
    last_human = -1
    for i, m in enumerate(messages):
        if getattr(m, "type", None) == "human":
            last_human = i
    return messages[last_human + 1:]


def classify_reply(message):
    """'yes', 'no', 'ambiguous' or 'other'.

    A question mark, a long message, or any word that is not an approval word gives 'other'.
    Only 'yes' may approve a change. When unsure the answer is 'other', never 'yes'.
    """
    raw = message or ""
    if "?" in raw:
        return "other"
    words = _norm(raw).split()
    if not words or len(words) > MAX_REPLY_WORDS:
        return "other"
    known = YES_TOKENS | NO_TOKENS | VERB_YES_TOKENS | FILLER_TOKENS
    if not all(w in known for w in words):
        return "other"
    has_no = any(w in NO_TOKENS for w in words)
    has_strong_yes = any(w in YES_TOKENS for w in words)
    has_verb_yes = any(w in VERB_YES_TOKENS for w in words)
    if has_no and has_strong_yes:
        return "ambiguous"
    if has_no:
        return "no"
    if has_strong_yes or has_verb_yes:
        return "yes"
    return "other"


def describe(tool, r):
    """Roman Urdu summary of one pending change, built from the tool's own offer result."""
    if tool == "add_to_cart":
        return (f"{r.get('product_name')} ki {r.get('requested_quantity')} unit(s) cart mein add karna "
                f"(total {r.get('new_total_quantity')} hogi)")
    if tool == "update_quantity":
        return f"{r.get('product_name')} ki quantity {r.get('existing_quantity')} se {r.get('requested_quantity')} karna"
    if tool == "remove_item":
        return f"{r.get('product_name')} (quantity {r.get('current_quantity')}) cart se hatana"
    if tool == "apply_coupon":
        return (f"coupon {r.get('coupon_code')} ({r.get('discount_percent')}% off, "
                f"discount {r.get('discount_amount')}) lagana")
    if tool == "manage_payment_method":
        return f"payment method {r.get('payment_method')} select karna"
    if tool == "place_order":
        items = ", ".join(f"{i.get('quantity')} x {i.get('product_name')}" for i in r.get("items", []))
        return f"order place karna: {items}, total {r.get('total_amount')}"
    if tool == "cancel_order":
        return f"order {r.get('order_id')} (total {r.get('total_amount')}) cancel karna"
    return tool


def pending_from_turn(messages):
    """Every confirmation-required tool result of this turn, with its call args (flag removed)."""
    calls = {}
    for m in messages:
        for c in (getattr(m, "tool_calls", None) or []):
            calls[c["id"]] = (c["name"], dict(c["args"]))

    actions = []
    for m in this_turn(messages):
        if getattr(m, "type", None) != "tool":
            continue
        try:
            data = json.loads(m.content)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("confirmation_required") is not True:
            continue
        name, args = calls.get(getattr(m, "tool_call_id", None), (None, None))
        if name not in FLAG_FOR_TOOL or args is None:
            continue
        args.pop(FLAG_FOR_TOOL[name], None)
        actions.append({"tool": name, "args": args, "summary": describe(name, data)})
    return actions


def confirmation_text(actions):
    if len(actions) == 1:
        return f"{actions[0]['summary']}. Kya main yeh karun? (yes / no)"
    lines = "\n".join(f"- {a['summary']}" for a in actions)
    return f"Ye changes karne hain:\n{lines}\nKya main yeh sab karun? (yes / no)"


def _tool_for(name):
    from Tools.cart_tools import add_to_cart, remove_item, update_quantity
    from Tools.checkout_tools import apply_coupon, manage_payment_method
    from Tools.order_tools import cancel_order, place_order
    return {
        "add_to_cart": add_to_cart,
        "update_quantity": update_quantity,
        "remove_item": remove_item,
        "apply_coupon": apply_coupon,
        "manage_payment_method": manage_payment_method,
        "place_order": place_order,
        "cancel_order": cancel_order,
    }[name]


def execute(action, customer_id):
    """Run one confirmed change. The approval flag is set by code, never by the model."""
    args = dict(action["args"])
    args["customer_id"] = customer_id
    args[FLAG_FOR_TOOL[action["tool"]]] = True
    result = _tool_for(action["tool"]).invoke(args)
    if result.get("success"):
        return f"Ho gaya: {result.get('message', '')}"
    return f"Nahi ho saka: {result.get('message', 'koi masla hua')}"