"""The whole order flow, offline. Run: python tests/test_order_flow.py

Uses a throw-away database and replaces the semantic search with a fixed lookup, so no
API key and no model is needed. It checks what the customer is really protected by:
  - the order total equals the total the customer approved
  - a question is never read as approval
  - if a price changes after the customer approved, nothing is ordered and the cart is restored
"""
import os
import sys
import tempfile
import types
from pathlib import Path

os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(), "order_flow_test.db")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import langchain_core  # noqa: F401
except ImportError:
    class _Tool:
        def __init__(self, fn):
            self.fn = fn

        def invoke(self, args):
            return self.fn(**args)

    _core = types.ModuleType("langchain_core")
    _tools = types.ModuleType("langchain_core.tools")
    _tools.tool = lambda fn: _Tool(fn)
    sys.modules["langchain_core"] = _core
    sys.modules["langchain_core.tools"] = _tools

from Database.db import get_db_connection, init_db  # noqa: E402

init_db(with_demo_data=True)


def _lookup(query, **_kwargs):
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, name, price FROM Product WHERE lower(name) LIKE ? AND stock_quantity > 0",
            (f"%{query.split()[0].lower()}%",),
        ).fetchone()
        return [dict(row)] if row else []
    finally:
        conn.close()


_stub = types.ModuleType("RAG.product_search")
_stub.search = _lookup
sys.modules["RAG.product_search"] = _stub

from Agents.booking import booking_step, start_booking  # noqa: E402

passed = failed = 0


def check(name, condition, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


def rows(sql, *args):
    conn = get_db_connection()
    try:
        return [tuple(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def reach_summary(customer_id):
    """Walk the flow up to the final yes/no question. Returns (booking, summary_text)."""
    reply, booking = start_booking(customer_id, "2 mouse order kar do")
    assert booking and booking["stage"] == "payment", reply
    reply, booking = booking_step(customer_id, "1", booking)
    assert booking["stage"] == "coupon", reply
    reply, booking = booking_step(customer_id, "no", booking)
    assert booking["stage"] == "confirm", reply
    return booking, reply


ALI, SARA = 1, 2

# 1. Happy path: the order total equals the quoted total.
booking, summary = reach_summary(ALI)
quoted = booking.get("quoted_total")
check("flow: summary stores the quoted total", quoted is not None and f"Total: {quoted:g}" in summary, summary)
reply, booking_after = booking_step(ALI, "yes", booking)
check("flow: plain yes places the order", booking_after is None and "place ho gaya" in reply, reply)
placed = rows("SELECT total FROM Orders WHERE customer_id = ?", ALI)
check("flow: placed total equals the total the customer approved",
      len(placed) == 1 and abs(placed[0][0] - quoted) < 0.005, (placed, quoted))

# 2. A question containing a yes-word must not approve.
booking, summary = reach_summary(SARA)
before = rows("SELECT COUNT(*) FROM Orders WHERE customer_id = ?", SARA)[0][0]
reply, still = booking_step(SARA, "total kitna hai ji?", booking)
after = rows("SELECT COUNT(*) FROM Orders WHERE customer_id = ?", SARA)[0][0]
check("flow: 'total kitna hai ji?' does not place an order", after == before, reply)
check("flow: the summary is shown again", still is not None and "Order ka summary" in reply, reply)

# 3. Price changes after the customer saw the total: nothing is ordered.
conn = get_db_connection()
conn.execute("UPDATE Product SET price = price + 500 WHERE id = (SELECT id FROM Product WHERE lower(name) LIKE '%mouse%')")
conn.commit()
conn.close()
cart_before = rows("SELECT COUNT(*) FROM CartItem ci JOIN Cart c ON c.id = ci.cart_id "
                   "WHERE c.customer_id = ? AND c.status = 'active'", SARA)[0][0]
reply, result = booking_step(SARA, "yes", still)
orders_after = rows("SELECT COUNT(*) FROM Orders WHERE customer_id = ?", SARA)[0][0]
cart_after = rows("SELECT COUNT(*) FROM CartItem ci JOIN Cart c ON c.id = ci.cart_id "
                  "WHERE c.customer_id = ? AND c.status = 'active'", SARA)[0][0]
check("flow: price changed after approval, so no order is placed", orders_after == before, reply)
check("flow: the cart is put back the way it was", cart_after == cart_before, (cart_before, cart_after))
check("flow: the customer is told the order did not happen", "Order nahi" in reply, reply)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
