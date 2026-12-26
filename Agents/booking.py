import re

from Agents.pending import classify_reply
from Database.db import get_db_connection
from RAG.product_search import search as semantic_search
from Tools.cart_tools import add_to_cart, get_cart, remove_item, update_quantity
from Tools.checkout_tools import apply_coupon, get_checkout_summary, manage_payment_method
from Tools.limits import check_lines, message_ur
from Tools.order_tools import place_order

BOOKING_INTENT = re.compile(
    r"\b(order|oder|ordr|odr|place|checkout|buy|khareed|kharid|khareedna|kharidna)\b",
    re.IGNORECASE,
)
CANCEL_WORDS = re.compile(r"\b(cancel|cancelled|cancellation)\b", re.IGNORECASE)
NO_COUPON = re.compile(r"\b(no|nahi|nahin|skip|none|koi nahi|nahi hai|nahi hain|bina)\b", re.IGNORECASE)

COUPON_PROMPT = "Koi coupon code hai? Code likhein, ya 'no' likh dein."
CANCEL_REPLY = "Theek hai, order cancel kar diya. Cart mein koi change nahi kiya gaya."

# Words that are not product names.
STOP_WORDS = {
    "mujy", "mujhe", "mera", "meri", "mere", "chahiye", "chahye", "chahta", "chahti",
    "karni", "karna", "krni", "krna", "karun", "karu", "krun", "karein", "karen",
    "krdein", "karo", "kro", "krdo", "kar", "kr", "do", "dein", "den", "lo", "lena",
    "order", "oder", "ordr", "odr", "place", "add", "daal", "dal", "cart", "mein", "me",
    "ha", "hai", "hain", "ki", "ka", "ke", "ko", "se", "and", "or", "aur", "ya",
    "please", "bs", "bas", "sirf", "buy", "khareed", "kharid", "khareedna", "kharidna",
    "card", "cash", "wallet", "delivery", "demo", "pay", "payment", "ok", "okay",
    "ye", "yeh", "wali", "wala", "nahi", "konsa", "kaunsa", "one", "ek", "aik",
    "coupon", "code", "lagao", "lagaen", "apply", "aap", "hum",
}


def is_booking_request(message):
    text = message or ""
    return bool(BOOKING_INTENT.search(text)) and not CANCEL_WORDS.search(text)


def parse_request(message):
    text = message or ""
    m = re.search(r"\b(\d{1,2})\b", text)
    qty = int(m.group(1)) if m and int(m.group(1)) > 0 else 1
    words = [w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP_WORDS]
    return qty, " ".join(words)


def resolve_product(query):
    if not query.strip():
        return None
    hits = semantic_search(query, in_stock_only=True)
    return hits[0] if hits else None


def payment_options():
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT id, name FROM payment_methods WHERE active = 1 ORDER BY id").fetchall()
        return [(r["id"], r["name"]) for r in rows]
    finally:
        conn.close()


def payment_prompt(options):
    lines = "\n".join(f"{pid} - {name}" for pid, name in options)
    return f"Payment ka tareeqa chunein:\n{lines}\n(number ya naam likhein)"


def pick_payment(text, options, allow_number=True):
    t = (text or "").strip().lower()
    if allow_number and re.fullmatch(r"\d{1,2}", t):
        for pid, name in options:
            if pid == int(t):
                return pid, name
        return None
    words = [w for w in re.findall(r"[a-z]+", t) if len(w) > 2]
    matches = [(pid, name) for pid, name in options if any(w in name.lower() for w in words)]
    return matches[0] if len(matches) == 1 else None


def lookup_coupon(text):
    """The first valid, active, unexpired coupon found in the text, or None."""
    t = (text or "").strip()
    candidates = [t] + re.findall(r"[A-Za-z0-9]{3,}", t)
    conn = get_db_connection()
    try:
        for cand in candidates:
            row = conn.execute("""
                SELECT code, discount_percent, minimum_amount
                FROM Coupon
                WHERE UPPER(code) = UPPER(?)
                  AND active = 1
                  AND date(expiry_date) >= date('now')
                  AND used_count < usage_limit
            """, (cand,)).fetchone()
            if row is not None:
                return {"code": row["code"], "pct": float(row["discount_percent"]),
                        "min": float(row["minimum_amount"] or 0)}
        return None
    finally:
        conn.close()


def _checkout_terms(cart_id):
    """(discount percent of the checkout's existing coupon, shipping fee)."""
    if not cart_id:
        return 0.0, 200
    conn = get_db_connection()
    try:
        row = conn.execute("""
            SELECT co.shipping_fee, c.discount_percent
            FROM checkouts co
            LEFT JOIN Coupon c ON c.id = co.coupon_id
            WHERE co.cart_id = ?
        """, (cart_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return 0.0, 200
    shipping = row["shipping_fee"] if row["shipping_fee"] is not None else 200
    return float(row["discount_percent"] or 0), shipping


def build_summary(customer_id, new_items, coupon=None):
    cart = get_cart.invoke({"customer_id": customer_id})
    ok = bool(cart.get("success"))
    cart_id = cart.get("cart_id") if ok else None

    lines = {}
    for it in (cart.get("items", []) if ok else []):
        lines[it["product_id"]] = [it["product_name"], it["price"], it["quantity"]]
    for pid, qty, name, price in new_items:
        if pid in lines:
            lines[pid][2] += qty
        else:
            lines[pid] = [name, price, qty]

    subtotal = round(sum(price * qty for _, price, qty in lines.values()), 2)
    existing_pct, shipping = _checkout_terms(cart_id)
    pct = coupon["pct"] if coupon else existing_pct
    discount = round(subtotal * pct / 100, 2)
    total = round(subtotal - discount + shipping, 2)
    return {"lines": lines, "subtotal": subtotal, "discount": discount,
            "shipping": shipping, "total": total}


def summary_text(customer_id, booking):
    s = build_summary(customer_id, booking["new_items"], booking.get("coupon"))
    body = "\n".join(f"- {qty} x {name} ({price} each)" for name, price, qty in s["lines"].values())
    coupon_line = ""
    if booking.get("coupon"):
        coupon_line = f"Coupon {booking['coupon']['code']} ({booking['coupon']['pct']}% off): -{s['discount']}\n"
    return (
        "Order ka summary:\n"
        + (body or "- (cart khali hai)") + "\n"
        f"Subtotal: {s['subtotal']}\n"
        + coupon_line
        + f"Shipping: {s['shipping']}\n"
        f"Total: {s['total']}\n"
        f"Payment: {booking['payment_name']}\n"
        "Kya main ye order place karun? (yes / no)"
    )


def with_quote(customer_id, booking):
    """Remember the exact total the customer is about to approve. The final order must match it."""
    total = build_summary(customer_id, booking["new_items"], booking.get("coupon"))["total"]
    return {**booking, "quoted_total": total}


def open_order_reminder(booking):
    """One line added after a side answer, so the customer knows the order is still waiting."""
    stage = (booking or {}).get("stage")
    if stage == "payment":
        return ("\n\nAap ka order abhi adhura hai. Payment ka tareeqa chunein (number ya naam), "
                "ya cancel ke liye 'no' likhein.")
    if stage == "coupon":
        return "\n\nAap ka order abhi adhura hai. Coupon code likhein, ya 'no' likh dein."
    return "\n\nAap ka order abhi adhura hai. Confirm ke liye 'yes', cancel ke liye 'no' likhein."


def start_booking(customer_id, message):
    qty, query = parse_request(message)
    booking = {"stage": "payment", "new_items": [], "payment_id": None,
               "payment_name": None, "coupon": None}

    if query:
        product = resolve_product(query)
        if product is None:
            return "Ye product mujhe nahi mila. Product ka naam thora aur likhein.", None
        booking["new_items"] = [[product["id"], qty, product["name"], product["price"]]]
    else:
        cart = get_cart.invoke({"customer_id": customer_id})
        if not cart.get("success") or not cart.get("items"):
            return "Aap ka cart khali hai. Pehle product ka naam batayein.", None

    violation = check_lines(build_summary(customer_id, booking["new_items"])["lines"].values())
    if violation:
        return message_ur(violation), None

    options = payment_options()
    picked = pick_payment(message, options, allow_number=False)
    if picked:
        booking.update(stage="coupon", payment_id=picked[0], payment_name=picked[1])
        return COUPON_PROMPT, booking
    return payment_prompt(options), booking


def _two_step(tool, args, flag):
    """Offer first (saved by the tool), then the same call with the flag. Only after the customer's yes."""
    offer = tool.invoke(args)
    if offer.get("success") or not offer.get("confirmation_required"):
        return offer
    return tool.invoke({**args, flag: True})


def _current_quantities(customer_id):
    cart = get_cart.invoke({"customer_id": customer_id})
    if not cart.get("success"):
        return {}
    return {it["product_id"]: it["quantity"] for it in cart.get("items", [])}


def _rollback(customer_id, added, prev, reason):
    """Put the cart back the way it was before this order attempt."""
    for pid in added:
        before = prev.get(pid, 0)
        if before == 0:
            _two_step(remove_item, {"customer_id": customer_id, "product_id": pid}, "confirm_remove")
        else:
            _two_step(update_quantity,
                      {"customer_id": customer_id, "product_id": pid, "new_quantity": before},
                      "confirm_change")
    return f"{reason} Order nahi hua. Cart pehle jaisa kar diya gaya hai."


def execute(customer_id, booking):
    """The whole order after one final yes. Each tool still checks its own offer; any failure rolls the cart back."""
    prev = _current_quantities(customer_id)
    added = []

    for pid, qty, name, _price in booking["new_items"]:
        r = _two_step(add_to_cart,
                      {"customer_id": customer_id, "product_id": pid, "quantity": qty},
                      "confirm_additional")
        if not r.get("success"):
            return _rollback(customer_id, added, prev,
                             f"{name} cart mein add nahi ho saka: {r.get('message', 'masla hua')}.")
        added.append(pid)

    # Makes sure a checkout exists before payment, coupon and order.
    get_checkout_summary.invoke({"customer_id": customer_id})

    r = _two_step(manage_payment_method,
                  {"customer_id": customer_id, "payment_method_id": booking["payment_id"]},
                  "confirm_payment")
    if not r.get("success"):
        return _rollback(customer_id, added, prev,
                         f"Payment set nahi ho saki: {r.get('message', 'masla hua')}.")

    coupon = booking.get("coupon")
    if coupon:
        r = _two_step(apply_coupon,
                      {"customer_id": customer_id, "coupon_code": coupon["code"]},
                      "confirm_apply")
        if not r.get("success"):
            return _rollback(customer_id, added, prev,
                             f"Coupon laga nahi: {r.get('message', 'masla hua')}.")

    place_args = {"customer_id": customer_id}
    if booking.get("quoted_total") is not None:
        place_args["expected_total"] = booking["quoted_total"]
    r = _two_step(place_order, place_args, "confirm_order")
    if not r.get("success"):
        return _rollback(customer_id, added, prev,
                         f"Order nahi ho saka: {r.get('message', 'masla hua')}.")

    coupon_text = f" Coupon {coupon['code']} laga." if coupon else ""
    return (
        f"Order {r.get('order_id')} place ho gaya. Total {r.get('total_amount')}, "
        f"payment {booking['payment_name']}.{coupon_text}\n"
        "Aap ka order store mein save ho gaya hai. Shopping ke liye shukriya! "
        "Agar koi aur item ya maloomat chahiye to batayein."
    )


def booking_step(customer_id, message, booking):
    stage = booking["stage"]

    if stage == "payment":
        if classify_reply(message) == "no":
            return CANCEL_REPLY, None
        options = payment_options()
        picked = pick_payment(message, options, allow_number=True)
        if picked is None:
            return "Payment ka tareeqa samajh nahi aaya.\n" + payment_prompt(options), booking
        booking = {**booking, "stage": "coupon", "payment_id": picked[0], "payment_name": picked[1]}
        return COUPON_PROMPT, booking

    if stage == "coupon":
        if NO_COUPON.search(message or "") and lookup_coupon(message) is None:
            booking = with_quote(customer_id, {**booking, "stage": "confirm", "coupon": None})
            return summary_text(customer_id, booking), booking
        coupon = lookup_coupon(message)
        if coupon is None:
            return "Ye coupon valid nahi hai. Dobara likhein, ya 'no' likh dein.", booking
        subtotal = build_summary(customer_id, booking["new_items"])["subtotal"]
        if subtotal < coupon["min"]:
            return (f"Is coupon ke liye minimum {coupon['min']} ka order chahiye (abhi {subtotal}). "
                    "Koi aur code likhein, ya 'no'."), booking
        booking = with_quote(customer_id, {**booking, "stage": "confirm", "coupon": coupon})
        return summary_text(customer_id, booking), booking

    # stage == "confirm"
    mode = classify_reply(message)
    if mode == "no":
        return CANCEL_REPLY, None
    if mode == "yes":
        return execute(customer_id, booking), None
    booking = with_quote(customer_id, booking)
    return ("Order confirm karne ke liye yes, cancel ke liye no likhein.\n"
            + summary_text(customer_id, booking)), booking