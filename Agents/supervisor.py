import json
import re
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from Agents.booking import booking_step, is_booking_request, open_order_reminder, start_booking
from Agents.cart_agent import run_cart_agent
from Agents.checkout_agent import run_checkout_agent
from Agents.input_guard import EXPIRED_REPLY, OFF_TOPIC_REPLY, check_input
from Agents.intent import OFF_TOPIC, classify_intent
from Agents.pending import classify_reply, confirmation_text, execute, pending_from_turn, this_turn
from Agents.reply_guard import sanitize_result
from Agents.state_expiry import is_stale, stamp
from Agents.support_agent import run_support_agent
from observability import build_run_config
from Tools.order_tools import my_orders
from memory.check_pointer import get_checkpointer

BARE_NUMBER = re.compile(r"^\s*(\d{1,3})\s*$")
PLACE_ORDER = re.compile(
    r"\b(place|checkout)\b|\border\s*(place|kar|kr|karo|kro|krdo|karda|karde|do)\b",
    re.IGNORECASE,
)
ADD_WORDS = re.compile(r"\b(add|daal|dal|cart)\b", re.IGNORECASE)
STATUS_TOPIC = re.compile(
    r"\b(status|track|kahan|kahn|kidhar|where|kab|pohanch|pahunch|delivery|shipped|shipping)\b",
    re.IGNORECASE,
)
ORDER_TOPIC = re.compile(r"\b(order|orders|oder|ordr|odr|parcel)\b", re.IGNORECASE)
ORDER_LIST = re.compile(
    r"\b(mere|meri|mera|my)\s+(orders?|oders?)\b|\b(orders?|oders?)\s+(dikhao|dikha|dekhao|dekh|show|list)\b",
    re.IGNORECASE,
)
CANCEL_TOPIC = re.compile(r"\bcancel", re.IGNORECASE)


class SupervisorState(TypedDict, total=False):
    customer_id: int
    message: str
    thread_id: str
    last_agent: str
    pending_choice: str
    pending_actions: list
    confirm_mode: str
    booking: dict
    pending_at: float
    guard_event: str
    route: str
    agent: str
    reply: str


def is_place_order(message):
    return bool(PLACE_ORDER.search(message or "")) and not ADD_WORDS.search(message or "")


def is_order_status(message):
    """True when the customer asks about their orders: status, location, or the list."""
    text = message or ""
    if PLACE_ORDER.search(text) or CANCEL_TOPIC.search(text):
        return False
    if ORDER_LIST.search(text):
        return True
    return bool(STATUS_TOPIC.search(text)) and bool(ORDER_TOPIC.search(text))


def _interrupts_booking(message, booking):
    """True when the message is a side question, not an answer to the open order's question.

    Without this, "mere orders dikhao" typed while choosing a payment method was read as a
    (wrong) payment answer and the customer was stuck until they typed 'no'.
    At the final yes/no step nothing interrupts: a question there simply shows the summary again.
    """
    # Same order as _route: a status question wins even though it contains the word "order".
    if is_order_status(message):
        return True
    if is_booking_request(message):
        return False
    return (booking or {}).get("stage") in ("payment", "coupon") and "?" in (message or "")


def _list_kind(messages):
    kind = None
    for m in this_turn(messages):
        if getattr(m, "type", None) != "tool":
            continue
        try:
            data = json.loads(m.content)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("success") is not True:
            continue
        if m.name == "manage_payment_method" and data.get("payment_methods"):
            kind = "payment"
        elif m.name == "search_products" and data.get("products"):
            kind = "product"
    return kind


def _route(state: SupervisorState):
    message = state["message"]

    # An open order takes the customer's answers. A side question is answered normally and the
    # order is kept (the routes below never clear it); the reply then reminds the customer.
    if state.get("booking") and not _interrupts_booking(message, state["booking"]):
        return {"route": "booking"}

    if state.get("pending_actions"):
        mode = classify_reply(message)
        if mode in ("yes", "no", "ambiguous"):
            return {"route": "confirm", "confirm_mode": mode}

    number = BARE_NUMBER.match(message)
    if number and state.get("pending_choice") and state.get("last_agent"):
        n = number.group(1)
        if state["pending_choice"] == "payment":
            message = f"Payment method select karein: payment_method_id {n} (number {n} from the payment list you showed)."
        else:
            message = f"Product select karein: product_id {n} (number {n} from the product list you showed)."
        return {"route": state["last_agent"], "message": message,
                "pending_choice": None, "pending_actions": []}

    if is_order_status(message):
        return {"route": "status", "pending_choice": None, "pending_actions": []}

    if is_booking_request(message):
        return {"route": "booking", "pending_choice": None, "pending_actions": []}

    route = classify_intent(message, state.get("last_agent"))
    if route == OFF_TOPIC:
        # Not a store question. A waiting offer is left alone; it expires on its own.
        return {"route": "guard", "agent": "guard", "reply": OFF_TOPIC_REPLY,
                "guard_event": "off_topic"}
    return {"route": route, "pending_choice": None, "pending_actions": []}


def route_node(state: SupervisorState):
    message = state["message"]

    # 1. Blatant attempts and oversize messages stop here, before any model call.
    blocked = check_input(message)
    if blocked:
        event, reply = blocked
        print(f"[GUARD] input blocked: {event}")
        return {"route": "guard", "agent": "guard", "reply": reply, "guard_event": event}

    # 2. Anything waiting on the customer for too long is dropped. A late yes/no gets a
    #    plain explanation instead of reaching a half-finished order.
    cleared = {}
    if is_stale(state):
        cleared = {"pending_actions": [], "booking": None, "pending_choice": None, "pending_at": None}
        if classify_reply(message) in ("yes", "no", "ambiguous"):
            print("[GUARD] stale confirmation: ignored a late yes/no")
            return {**cleared, "route": "guard", "agent": "guard", "reply": EXPIRED_REPLY,
                    "guard_event": "stale_confirmation"}
        state = {**state, **cleared}

    return {**cleared, **_route(state)}


def guard_node(state: SupervisorState):
    """The reply was already chosen by route_node; nothing else to run."""
    return {"agent": "guard"}


def booking_node(state: SupervisorState):
    cid = state.get("customer_id")
    if not cid:
        return {"agent": "booking", "last_agent": "support",
                "reply": "Order ke liye pehle aap ki details chahiye.", "booking": None,
                "pending_actions": [], "pending_choice": None}

    booking = state.get("booking")
    if booking is None:
        reply, booking = start_booking(cid, state["message"])
    else:
        reply, booking = booking_step(cid, state["message"], booking)

    return stamp({"agent": "booking", "last_agent": "support", "reply": reply, "booking": booking,
                  "pending_actions": [], "pending_choice": None})


def status_node(state: SupervisorState):
    cid = state.get("customer_id")
    if not cid:
        reply = "Order ki status dekhne ke liye pehle aap ki details chahiye."
    else:
        data = my_orders.invoke({"customer_id": cid})
        if not data.get("success"):
            reply = "Abhi order ki maloomat nahi mil saki. Thori der baad dobara koshish karein."
        elif not data.get("orders"):
            reply = "Aap ka abhi tak koi order nahi hai."
        else:
            orders = data["orders"]
            latest = orders[0]
            lines = [
                f"Order {o['order_id']}: status {o['status']}, total {o['total_amount']}, date {o['created_at']}"
                for o in orders[:5]
            ]
            reply = (
                f"Aap ka latest order {latest['order_id']} hai, status: {latest['status']}.\n"
                + "\n".join(lines)
                + "\nTracking number aur delivery date abhi system mein available nahi hain."
            )
    return {"agent": "status", "last_agent": "support", "reply": reply,
            "pending_actions": [], "pending_choice": None}


def confirm_node(state: SupervisorState):
    mode = state.get("confirm_mode")
    actions = state.get("pending_actions") or []

    if mode == "no":
        return {"agent": "confirm", "reply": "Theek hai, koi change nahi kiya gaya.", "pending_actions": []}

    if mode == "ambiguous":
        return {"agent": "confirm",
                "reply": "Aap confirm karna chahte hain ya cancel? Yes ya no likhein.\n" + confirmation_text(actions)}

    lines = []
    for action in actions:
        try:
            lines.append(execute(action, state["customer_id"]))
        except Exception as e:
            lines.append(f"Nahi ho saka ({type(e).__name__}).")
    return {"agent": "confirm", "reply": "\n".join(lines), "pending_actions": []}


def _specialist(name, runner):
    def node(state: SupervisorState):
        sub_thread = f"{state['thread_id']}:{name}"
        raw = runner(state["customer_id"], state["message"], sub_thread)
        messages = raw["messages"]

        actions = pending_from_turn(messages)
        if actions:
            return stamp({"agent": name, "last_agent": name, "reply": confirmation_text(actions),
                          "pending_actions": actions, "pending_choice": None})

        result = sanitize_result(raw)
        return {"agent": name, "last_agent": name, "reply": result["messages"][-1].content,
                "pending_actions": [], "pending_choice": _list_kind(messages)}
    return node


def pick_agent(state: SupervisorState):
    return state["route"]


builder = StateGraph(SupervisorState)
builder.add_node("route", route_node)
builder.add_node("confirm", confirm_node)
builder.add_node("status", status_node)
builder.add_node("booking", booking_node)
builder.add_node("guard", guard_node)
builder.add_node("cart", _specialist("cart", run_cart_agent))
builder.add_node("checkout", _specialist("checkout", run_checkout_agent))
builder.add_node("support", _specialist("support", run_support_agent))
builder.add_edge(START, "route")
builder.add_conditional_edges(
    "route",
    pick_agent,
    {"cart": "cart", "checkout": "checkout", "support": "support",
     "confirm": "confirm", "status": "status", "booking": "booking", "guard": "guard"},
)
builder.add_edge("confirm", END)
builder.add_edge("status", END)
builder.add_edge("booking", END)
builder.add_edge("guard", END)
builder.add_edge("cart", END)
builder.add_edge("checkout", END)
builder.add_edge("support", END)

supervisor = builder.compile(checkpointer=get_checkpointer())


def run_supervisor(customer_id: int, message: str, thread_id: str, channel: str = "web"):
    """Send one customer message through the supervisor. Returns (agent_name, reply_text)."""
    config = {"configurable": {"thread_id": thread_id}}
    config.update(build_run_config(channel, customer_id, thread_id))
    out = supervisor.invoke(
        {"customer_id": customer_id, "message": message, "thread_id": thread_id, "guard_event": None},
        config=config,
    )
    reply = out["reply"]
    if out.get("booking") and out["agent"] != "booking":
        reply += open_order_reminder(out["booking"])
    return out["agent"], reply