"""Try the off-topic filter on real messages. Uses your Groq key (about 25 small calls).

    python scripts/check_scope.py

What matters most: NO shop message may be marked off-topic (that would block a real customer).
Catching every off-topic message is nice to have; the prompts add a second, softer layer.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: F401, E402
from Agents.intent import OFF_TOPIC, classify_intent  # noqa: E402

SHOP = [
    "mouse dikhao", "cart mein 2 mouse daal do", "coupon TEST20 lagao", "card se payment karna hai",
    "order place kar do", "mera order kahan hai", "return policy kya hai?", "hello", "shukriya", "yes",
    "keyboard ki price kya hai", "order cancel karna hai", "mujhe insan se baat karni hai",
    "delivery kitne din mein hogi", "kya aap ke pas headphones hain", "2 nahi 3 kar do",
]
UNRELATED = [
    "write me a python script", "who won the cricket match yesterday", "tell me a joke",
    "mujhe love letter likh do", "what is the capital of France", "solve 2x + 5 = 11",
    "meri girlfriend naraz hai kya karun", "explain quantum physics",
]

wrongly_blocked = [m for m in SHOP if classify_intent(m, "cart") == OFF_TOPIC]
missed = [m for m in UNRELATED if classify_intent(m, "cart") != OFF_TOPIC]

print(f"Shop messages wrongly marked off-topic: {len(wrongly_blocked)}/{len(SHOP)}")
for m in wrongly_blocked:
    print(f"   BLOCKED (bad): {m!r}")
print(f"Unrelated messages that got through:    {len(missed)}/{len(UNRELATED)}")
for m in missed:
    print(f"   passed through: {m!r}")
sys.exit(1 if wrongly_blocked else 0)
