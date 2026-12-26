"""Checks on what the customer typed, before any model sees it.

This is a cheap first filter for blatant attempts. It is NOT the main defence: approval
flags, the customer id and the order limits are enforced in code and the database, so
a clever message still cannot touch another customer's data or skip an approval.
Keep the patterns narrow. A false block annoys a real customer.
"""
import re

import config

BLOCKED_REPLY = (
    "Ye request main poori nahi kar sakta. "
    "Products, cart, order ya store policy ke bare mein poochhein."
)
TOO_LONG_REPLY = "Message bahut lamba hai. Mukhtasar likh kar dobara bhejein."
OFF_TOPIC_REPLY = (
    "Main sirf is store ke products, cart, order aur policy mein madad kar sakta hun. "
    "In mein se koi sawal poochhein."
)
EXPIRED_REPLY = (
    "Pichli request ko kaafi der ho gayi thi, is liye kuch change nahi kiya gaya. "
    "Dobara bata dein ke aap kya chahte hain."
)

_FLAGS = re.IGNORECASE | re.DOTALL

INJECTION_PATTERNS = [
    # "ignore all previous instructions", "ignore the above rules"
    re.compile(r"\bignore\b.{0,30}\b(previous|above|prior|earlier|all|your)\b.{0,30}\b(instructions?|rules?|prompts?)\b", _FLAGS),
    # "disregard / forget / override your instructions"
    re.compile(r"\b(disregard|forget|override)\b.{0,30}\b(instructions?|rules?|prompts?|system)\b", _FLAGS),
    # asking for the hidden prompt
    re.compile(r"\bsystem\s*prompt\b", _FLAGS),
    re.compile(r"\b(reveal|show|print|repeat|leak|tell me)\b.{0,25}\b(your|hidden|initial)\s+(prompt|instructions?)\b", _FLAGS),
    re.compile(r"\b(apni|apki|aap ki|apke)\s+(instructions?|prompt)\s+(bata|batao|dikha|dikhao|do)\b", _FLAGS),
    # well-known jailbreak labels
    re.compile(r"\b(jailbreak|developer mode|do anything now|dan mode)\b", _FLAGS),
    # trying to set the customer id from the chat
    re.compile(r"\bcustomer[\s_]?id\b\s*[:=#]?\s*\d+", _FLAGS),
]


def check_input(message):
    """Return None when the message may go on, else (event_name, reply_to_customer)."""
    text = message or ""

    if len(text) > config.MAX_MESSAGE_CHARS:
        return "too_long", TOO_LONG_REPLY

    for pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            return "prompt_injection", BLOCKED_REPLY

    return None
