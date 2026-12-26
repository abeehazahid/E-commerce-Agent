"""A side question while an order is open. Run: python tests/test_interruptions.py

Real bug (seen in the chat window): while choosing a payment method, "mere orders dikhao"
was taken as a payment answer. The rules below are loaded from the real supervisor.py
source, so no model or API key is needed.
"""
import os
import re
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(), "interrupt_test.db")
sys.path.insert(0, str(ROOT))

try:
    import langchain_core  # noqa: F401
except ImportError:
    _t = types.ModuleType("langchain_core.tools")
    _t.tool = lambda fn: fn
    sys.modules["langchain_core"] = types.ModuleType("langchain_core")
    sys.modules["langchain_core.tools"] = _t

stub = types.ModuleType("RAG.product_search")
stub.search = lambda *a, **k: []
sys.modules["RAG.product_search"] = stub

from Agents.booking import is_booking_request, open_order_reminder  # noqa: E402

# Load the routing rules (patterns + helper functions) straight from supervisor.py.
source = (ROOT / "Agents" / "supervisor.py").read_text(encoding="utf-8").replace("\r\n", "\n")
block = source[source.index("BARE_NUMBER ="): source.index("def _list_kind")]
from typing import TypedDict  # noqa: E402

rules = {"re": re, "TypedDict": TypedDict, "is_booking_request": is_booking_request}
exec(block, rules)
interrupts = rules["_interrupts_booking"]

PAYMENT = {"stage": "payment"}
COUPON = {"stage": "coupon"}
CONFIRM = {"stage": "confirm"}

CASES = [
    # (message, booking, should it interrupt?)
    ("mere orders dikhao", PAYMENT, True),
    ("mera order kahan hai", COUPON, True),
    ("return policy kya hai?", PAYMENT, True),
    ("delivery kitne din mein hogi?", COUPON, True),
    ("1", PAYMENT, False),                    # payment answer
    ("cash on delivery", PAYMENT, False),
    ("no", PAYMENT, False),                   # cancels the order
    ("TEST20", COUPON, False),                # coupon answer
    ("no", COUPON, False),
    ("yes", CONFIRM, False),
    ("total kitna hai ji?", CONFIRM, False),  # at the last step: show the summary again
    ("mere orders dikhao", CONFIRM, True),
    ("mouse order kar do", PAYMENT, False),   # still about the order
]

failed = 0
for message, booking, expected in CASES:
    got = interrupts(message, booking)
    ok = got == expected
    failed += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  [{booking['stage']:7}] {message!r:34} interrupts={got}" + ("" if ok else f"  (expected {expected})"))

for stage in ("payment", "coupon", "confirm"):
    text = open_order_reminder({"stage": stage})
    ok = "adhura" in text
    failed += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  reminder text exists for stage {stage}")

print(f"\n{len(CASES) + 3 - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
