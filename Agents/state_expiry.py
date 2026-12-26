"""Expiry for conversation state that is waiting on the customer.

Two things wait on the customer: an unanswered yes/no (pending_actions) and a half-finished
order (booking). The order flow in Agents/booking.py places the whole order after one final
"yes", so a late "ok" must not reach it. Without an expiry, a chat that lives for days
(WhatsApp) would accept that late "ok".

pending_at holds the time of the last step that is still waiting. Every step restamps it,
so the clock measures idle time, not total time.
"""
import time

import config


def ttl_seconds():
    return config.PENDING_TTL_MINUTES * 60


def stamp(update, now=None):
    """Add pending_at to a node's update when that update leaves something waiting."""
    if update.get("pending_actions") or update.get("booking"):
        update["pending_at"] = time.time() if now is None else now
    return update


def is_stale(state, now=None):
    """True when something is waiting on the customer and has been idle too long.

    Waiting with no timestamp counts as stale: an approval nobody timed must not be honoured.
    """
    if not (state.get("pending_actions") or state.get("booking")):
        return False
    started = state.get("pending_at")
    if not started:
        return True
    current = time.time() if now is None else now
    return (current - started) > ttl_seconds()
