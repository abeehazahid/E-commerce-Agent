import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque

from flask import Flask, jsonify, redirect, render_template, request, session, url_for

import config  # noqa: F401  (loads .env before anything reads the environment)
from Agents.identites import needs_identity
from Agents.supervisor import run_supervisor
from Database.db import get_db_connection
from Tools.order_tools import my_orders, order_status

GUEST_ID = 0  # used only for browsing (product search, policy). Actions need identify first.

app = Flask(__name__)

_secret = os.getenv("CUSTOMER_APP_SECRET")
if not _secret:
    if config.IS_PRODUCTION:
        # A random key per process would log everyone out on every restart and break
        # when more than one worker runs. Refuse to start instead.
        raise RuntimeError("CUSTOMER_APP_SECRET must be set when APP_ENV=production.")
    _secret = secrets.token_hex(32)
    print("[WARNING] CUSTOMER_APP_SECRET is not set. Using a temporary key; set it in .env.")
app.secret_key = _secret
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = config.IS_PRODUCTION  # cookie only over HTTPS in production
app.config["PERMANENT_SESSION_LIFETIME"] = 8 * 60 * 60       # sessions end after 8 hours
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024                 # reject huge request bodies early

if config.TRUST_PROXY:
    # Behind a trusted proxy, request.remote_addr is the proxy. This restores the real client IP.
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-]{6,18}$")

RATE_LIMIT_MESSAGES = int(os.getenv("CHAT_RATE_LIMIT", "20"))
RATE_LIMIT_WINDOW_SECONDS = 60
_recent = defaultdict(deque)
_recent_lock = threading.Lock()


def _rate_limited(key, limit=None, window=None):
    """True when `key` already used its quota. Counts this call when it is still allowed.
    In memory and per process: fine for one server, replace with Redis for several."""
    limit = RATE_LIMIT_MESSAGES if limit is None else limit
    window = RATE_LIMIT_WINDOW_SECONDS if window is None else window
    now = time.monotonic()
    with _recent_lock:
        q = _recent[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


# Login is email + phone, which is NOT strong proof of identity. Until a one-time code or a
# verified channel (WhatsApp) is used, slow guessing down per account and per address.
LOGIN_TRIES_PER_ACCOUNT = 5          # per email, per 10 minutes
LOGIN_WINDOW_SECONDS = 600
NEW_ACCOUNTS_PER_IP = 5              # per hour


def _too_many_logins(email):
    return _rate_limited(f"acct-{email}", LOGIN_TRIES_PER_ACCOUNT, LOGIN_WINDOW_SECONDS)


def _too_many_signups():
    return _rate_limited(f"signup-{request.remote_addr}", NEW_ACCOUNTS_PER_IP, 3600)


def _rate_limit_key():
    cid = session.get("customer_id")
    if cid is not None:
        return f"c{cid}"
    if "guest" not in session:
        session["guest"] = uuid.uuid4().hex
    return f"g{session['guest']}"


def _customer_id():
    return session.get("customer_id")


def _digits(value):
    return re.sub(r"\D", "", value or "")


def _phone_key(value):
    """Last 10 digits, so 03001234567, 3001234567 and +923001234567 all match."""
    digits = _digits(value)
    return digits[-10:] if len(digits) >= 10 else digits


def _find_customer(email):
    conn = get_db_connection()
    try:
        return conn.execute(
            "SELECT id, name, phone FROM Customer WHERE lower(email) = ?",
            ((email or "").strip().lower(),),
        ).fetchone()
    finally:
        conn.close()


def _register_customer(email, name, phone, address):
    conn = get_db_connection()
    try:
        cur = conn.execute(
            "INSERT INTO Customer (name, email, phone, address) VALUES (?, ?, ?, ?)",
            (name, email, phone, address),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _start_session(customer_id, name):
    session.permanent = True  # makes PERMANENT_SESSION_LIFETIME (8 h) apply
    session["customer_id"] = customer_id
    session["customer_name"] = name
    session.setdefault("thread", f"chat-{uuid.uuid4().hex[:10]}")


@app.route("/")
def home():
    return redirect(url_for("chat_page"))


@app.route("/login")
def login():
    # Login is no longer a gate. Details are asked only when the customer wants a cart or order.
    return redirect(url_for("chat_page"))


@app.route("/chat")
def chat_page():
    next_action = "orders" if request.args.get("next") == "orders" else ""
    return render_template(
        "customer_chat.html",
        name=session.get("customer_name"),
        next_action=next_action,
    )


@app.route("/api/identify", methods=["POST"])
def api_identify():
    if _rate_limited(f"id-{request.remote_addr}"):
        return jsonify({"error": "Bahut koshishein. Thori der baad dobara koshish karein."}), 429

    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    name = (data.get("name") or "").strip()
    phone = (data.get("phone") or "").strip()
    address = (data.get("address") or "").strip()

    if not EMAIL_RE.match(email):
        return jsonify({"error": "Email sahi likhein (example: name@example.com)."}), 400
    if not PHONE_RE.match(phone):
        return jsonify({"error": "Phone number sahi likhein (sirf digits)."}), 400

    if _too_many_logins(email):
        return jsonify({"error": "Is account par bahut koshishein hui hain. Thori der baad dobara koshish karein."}), 429

    row = _find_customer(email)
    if row is not None:
        if _phone_key(row["phone"]) != _phone_key(phone):
            return jsonify({"error": "Ye email pehle se registered hai, lekin phone match nahi hua."}), 403
        _start_session(row["id"], row["name"])
        return jsonify({"ok": True, "name": row["name"], "returning": True})

    if not (name and address):
        return jsonify({"error": "Naam aur address zaroori hain."}), 400
    if _too_many_signups():
        return jsonify({"error": "Bahut zyada naye accounts. Thori der baad dobara koshish karein."}), 429

    try:
        customer_id = _register_customer(email, name, phone, address)
    except sqlite3.IntegrityError:
        return jsonify({"error": "Ye email abhi register hua hai. Dobara koshish karein."}), 409

    _start_session(customer_id, name)
    return jsonify({"ok": True, "name": name, "returning": False})


@app.route("/api/chat", methods=["POST"])
def api_chat():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message khali hai."}), 400
    if len(message) > config.MAX_MESSAGE_CHARS:
        return jsonify({"error": "Message bahut lamba hai."}), 400
    if _rate_limited(_rate_limit_key()):
        return jsonify({"error": "Bahut zyada messages. Thori der baad dobara koshish karein."}), 429

    cid = _customer_id()
    if cid is None and needs_identity(message):
        # No model call here. The page shows the details form and resends the message after identify.
        return jsonify({
            "need_details": True,
            "reply": "Cart ya order ke liye pehle aap ki details chahiye. Neeche form bhar dein, phir main aap ki request aage barhaunga.",
        })

    thread = session.setdefault("thread", f"chat-{uuid.uuid4().hex[:10]}")
    # customer_id comes ONLY from the session, never from the request body.
    try:
        agent, reply = run_supervisor(cid if cid is not None else GUEST_ID, message, thread, channel="web")
        return jsonify({"agent": agent, "reply": reply})
    except Exception as e:
        print(f"[CHAT ERROR] {type(e).__name__}: {e}")
        return jsonify({"error": "Kuch masla hua. Dobara koshish karein."}), 500


@app.route("/orders")
@app.route("/orders/<int:order_id>")
def orders_page(order_id=None):
    if _customer_id() is None:
        return render_template(
            "customer_orders.html",
            name=None,
            guest=True,
            form_error=session.pop("form_error", None),
            listing=None,
            detail=None,
            detail_id=None,
        )

    cid = _customer_id()
    listing = my_orders.invoke({"customer_id": cid})
    detail = order_status.invoke({"customer_id": cid, "order_id": order_id}) if order_id else None

    return render_template(
        "customer_orders.html",
        name=session.get("customer_name"),
        guest=False,
        form_error=None,
        listing=listing,
        detail=detail,
        detail_id=order_id,
    )


@app.route("/orders/identify", methods=["POST"])
def orders_identify():
    if _rate_limited(f"oid-{request.remote_addr}"):
        session["form_error"] = "Bahut koshishein. Thori der baad dobara koshish karein."
        return redirect(url_for("orders_page"))

    name = (request.form.get("name") or "").strip()
    email = (request.form.get("email") or "").strip().lower()
    phone = (request.form.get("phone") or "").strip()
    address = (request.form.get("address") or "").strip()

    if not EMAIL_RE.match(email):
        session["form_error"] = "Email sahi likhein (example: name@example.com)."
        return redirect(url_for("orders_page"))
    if not PHONE_RE.match(phone):
        session["form_error"] = "Phone sahi likhein (sirf digits)."
        return redirect(url_for("orders_page"))

    if _too_many_logins(email):
        session["form_error"] = "Is account par bahut koshishein hui hain. Thori der baad dobara koshish karein."
        return redirect(url_for("orders_page"))

    row = _find_customer(email)
    if row is not None:
        if _phone_key(row["phone"]) != _phone_key(phone):
            session["form_error"] = "Ye email registered hai, lekin phone match nahi hua."
            return redirect(url_for("orders_page"))
        _start_session(row["id"], row["name"])
        return redirect(url_for("orders_page"))

    if not (name and address):
        session["form_error"] = "Naya account banane ke liye naam aur address zaroori hain."
        return redirect(url_for("orders_page"))
    if _too_many_signups():
        session["form_error"] = "Bahut zyada naye accounts. Thori der baad dobara koshish karein."
        return redirect(url_for("orders_page"))

    try:
        customer_id = _register_customer(email, name, phone, address)
    except sqlite3.IntegrityError:
        session["form_error"] = "Ye email abhi register hua hai. Page refresh karke dobara koshish karein."
        return redirect(url_for("orders_page"))

    _start_session(customer_id, name)
    return redirect(url_for("orders_page"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("chat_page"))


if __name__ == "__main__":
    app.run(debug=False, port=int(os.getenv("PORT", "5000")))