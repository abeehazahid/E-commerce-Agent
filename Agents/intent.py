from langchain_core.messages import SystemMessage

from LLM.connectionLLM import get_LLm

AGENTS = {"cart", "checkout", "support"}
OFF_TOPIC = "offtopic"

CLASSIFIER_PROMPT = """You route customer messages for an online store.
The customer may write in English, Roman Urdu, or a mix of both.

Reply with exactly one word:
- cart: view the cart, add or remove products, change quantities, search for products
- checkout: coupon, payment method, checkout summary or total, save or resume checkout
- support: place an order, my orders, order status, cancel an order, return or refund policy, damaged item, asking for a human
- other: clearly NOT about shopping at this store (coding help, general knowledge, jokes, politics, personal advice, writing tasks).
  Greetings, thanks, and short replies like yes, no, ok, or a number are NOT other.

Use the previous agent only if the message is a plain yes or no answer to a question.
Previous agent: {last_agent}
Reply with one word only, no punctuation."""

_classifier = get_LLm()


def classify_intent(message: str, last_agent: str = None) -> str:
    """Return 'cart', 'checkout', 'support' or OFF_TOPIC. Falls back to last_agent, then cart."""
    fallback = last_agent if last_agent in AGENTS else "cart"
    try:
        response = _classifier.invoke([
            SystemMessage(content=CLASSIFIER_PROMPT.format(last_agent=fallback)),
            ("user", message),
        ])
        word = response.content.strip().lower().strip(".!?")
        if word == "other":
            return OFF_TOPIC
        return word if word in AGENTS else fallback
    except Exception as e:
        print(f"[INTENT ERROR] {type(e).__name__}: {e}")
        return fallback