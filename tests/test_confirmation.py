"""The yes/no reader. Run: python tests/test_confirmation.py   (no model, no database)

Every row is a real message. The first group must approve. The second group looked like
approvals to the old rule ("any yes-word anywhere") and must NOT approve now.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from Agents.pending import classify_reply  # noqa: E402

CASES = [
    # --- plain approvals
    ("yes", "yes"), ("Yes!", "yes"), ("y", "yes"), ("ok", "yes"), ("okay.", "yes"),
    ("haan", "yes"), ("Haan ji", "yes"), ("ji", "yes"), ("theek hai", "yes"),
    ("kar do", "yes"), ("kr do", "yes"), ("karo", "yes"), ("go ahead", "yes"),
    ("yes please", "yes"), ("confirm", "yes"), ("bilkul", "yes"),
    # --- plain refusals
    ("no", "no"), ("nahi", "no"), ("nahi chahiye", "no"), ("mat karo", "no"),
    ("cancel", "no"), ("no thanks", "no"),
    # --- both at once: ask again, never approve
    ("haan nahi", "ambiguous"), ("bilkul nahi", "ambiguous"),
    # --- looked like "yes" to the old rule: must be "other" now
    ("total kitna hai ji?", "other"),
    ("okay but wait, change quantity to 2", "other"),
    ("theek hai lekin shipping zyada hai", "other"),
    ("han to delivery kab tak hogi?", "other"),
    ("confusing hai ye summary", "other"),
    ("ok mujhe return policy batao", "other"),
    ("sure but add one more mouse", "other"),
    ("ji mera order kahan hai", "other"),
    ("ok ok ok ok ok ok", "other"),
    ("yes?", "other"),
    # --- looked like "no" to the old rule: must be "other" now
    ("no problem, go ahead", "other"),
    ("cancel my other order please", "other"),
    ("I have no idea what this costs", "other"),
    # --- empty / noise
    ("", "other"), ("   ", "other"), ("???", "other"), ("123", "other"),
]

failed = 0
for message, expected in CASES:
    got = classify_reply(message)
    ok = got == expected
    failed += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  {message!r:48} -> {got}" + ("" if ok else f"   (expected {expected})"))

print(f"\n{len(CASES) - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
