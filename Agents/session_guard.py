import json

from langchain_core.messages import AIMessage

CUSTOMER_TOOLS = {
    "get_cart", "add_to_cart", "update_quantity", "remove_item",
    "get_checkout_summary", "get_checkout_status", "manage_payment_method",
    "apply_coupon", "remove_coupon", "generate_resume_link", "retrieve_resume_link",
    "place_order", "my_orders", "order_status", "cancel_order",
    "handoff_to_human",
}

CONFIRM_FLAGS = {
    "confirm_additional", "confirm_change", "confirm_remove",
    "confirm_apply", "confirm_payment", "confirm_order", "confirm_cancel",
}

SAFE_BLOCKED_TEXT = "Please confirm the exact change first. Nothing has been changed yet."


def _is_human(m):
    return getattr(m, "type", None) == "human"


def _offered_this_turn(history):
    """Tool names that returned confirmation_required after the last customer message."""
    history = history or []
    last_human = -1
    for i, m in enumerate(history):
        if _is_human(m):
            last_human = i

    offered = set()
    for m in history[last_human + 1:]:
        if getattr(m, "type", None) != "tool":
            continue
        try:
            data = json.loads(m.content)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("confirmation_required") is True:
            offered.add(getattr(m, "name", None) or "*")
    return offered


def _has_approval(call):
    return any(call["args"].get(f) is True for f in CONFIRM_FLAGS)


def _filter_calls(message, history):
    """Drop any approval call that has no customer reply behind it. Returns (kept_calls, dropped_any)."""
    calls = message.tool_calls or []
    offered = _offered_this_turn(history)
    offer_steps_now = {c["name"] for c in calls if not _has_approval(c)}

    kept = []
    dropped_any = False
    for call in calls:
        blocked = _has_approval(call) and (
            "*" in offered or call["name"] in offered or call["name"] in offer_steps_now
        )
        if blocked:
            print(f"[GUARD] dropped approval call {call['name']}: customer has not replied yet")
            dropped_any = True
            continue
        kept.append(call)
    return kept, dropped_any


def bind_customer_to_session(message, customer_id, history=None):
    """
    1. Drop approval calls that have no customer reply behind them.
    2. Overwrite customer_id in every customer tool call with the session value.
    The original message is not changed.
    """
    if not getattr(message, "tool_calls", None):
        return message

    kept, dropped_any = _filter_calls(message, history)

    new_calls = []
    for call in kept:
        args = dict(call["args"])
        if call["name"] in CUSTOMER_TOOLS:
            args["customer_id"] = customer_id
        new_calls.append({**call, "args": args})

    content = SAFE_BLOCKED_TEXT if dropped_any else message.content
    return AIMessage(content=content, tool_calls=new_calls, id=message.id)