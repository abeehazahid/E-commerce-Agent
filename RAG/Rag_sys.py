"""Embeddings and the store-policy search (FAISS).

Product search lives in RAG/product_search.py.
"""
import hashlib
import json
import os
from pathlib import Path

from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_google_genai import GoogleGenerativeAIEmbeddings

import config

VECTOR_STORE_DIR = Path(__file__).resolve().parent / "vector_stores"
POLICY_INDEX_PATH = VECTOR_STORE_DIR / "policy_index"
POLICY_FINGERPRINT_FILE = POLICY_INDEX_PATH / "fingerprint.json"

_policy_store = None


def get_embeddings():
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("GOOGLE_API_KEY is not set. Copy .env.example to .env and add your key.")
    return GoogleGenerativeAIEmbeddings(
        model=config.GOOGLE_EMBEDDING_MODEL,
        google_api_key=api_key,
    )


# ---------------------------------
# Store policies
# These statements must match what the system really does (shipping fee,
# payment methods, cancel rule). Edit them here; the index rebuilds itself.
# ---------------------------------

def _support_text():
    text = "Customer Support: Support is available Monday to Saturday, 9 AM to 8 PM."
    if config.SUPPORT_EMAIL:
        text += f" Email: {config.SUPPORT_EMAIL}."
    if config.SUPPORT_PHONE:
        text += f" Phone: {config.SUPPORT_PHONE}."
    text += " You can also ask to be connected to a human representative in this chat."
    return text


def policy_texts():
    return [
        ("returns",
         "Return Policy: Customers can return any unused item within 30 days of "
         "delivery for a full refund. The item must be in original packaging. "
         "Refunds are processed within 5 to 7 business days."),
        ("shipping",
         "Shipping Policy: Every order has a flat shipping fee of 200, which is "
         "shown in the checkout summary before the order is placed."),
        ("warranty",
         "Warranty Policy: All electronics come with a 1 year manufacturer "
         "warranty. Accessories and fitness items have a 6 month warranty. "
         "Warranty does not cover physical damage."),
        ("payment",
         "Payment Methods: At checkout customers can choose Cash on Delivery, "
         "Card or Wallet. Use the payment options shown in the checkout."),
        ("cancellation",
         "Cancellation Policy: An order can be cancelled while its status is "
         "'placed'. After it has shipped, the customer must wait for delivery "
         "and use the return policy."),
        ("support", _support_text()),
    ]


def _fingerprint(texts):
    payload = json.dumps(texts, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_ecom_policy(force_rebuild=False):
    """Load the policy index, or rebuild it when the policy text changed or the index is missing."""
    global _policy_store

    texts = policy_texts()
    fp = _fingerprint(texts)

    if _policy_store is not None and not force_rebuild:
        return _policy_store

    embeddings = get_embeddings()
    saved_fp = (POLICY_FINGERPRINT_FILE.read_text(encoding="utf-8")
                if POLICY_FINGERPRINT_FILE.exists() else None)

    if not force_rebuild and saved_fp == fp and (POLICY_INDEX_PATH / "index.faiss").exists():
        _policy_store = FAISS.load_local(
            str(POLICY_INDEX_PATH), embeddings, allow_dangerous_deserialization=True
        )
        return _policy_store

    docs = [Document(page_content=t, metadata={"topic": topic}) for topic, t in texts]
    _policy_store = FAISS.from_documents(docs, embeddings)
    POLICY_INDEX_PATH.mkdir(parents=True, exist_ok=True)
    _policy_store.save_local(str(POLICY_INDEX_PATH))
    POLICY_FINGERPRINT_FILE.write_text(fp, encoding="utf-8")
    return _policy_store


def search_policy(query, k=3):
    """Find relevant store policies for a customer question."""
    if not query or not query.strip():
        return []
    return get_ecom_policy().similarity_search(query.strip(), k=k)
