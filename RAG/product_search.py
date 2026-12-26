import hashlib
import json
from pathlib import Path

from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document

from Database.db import get_db_connection
from RAG.Rag_sys import get_embeddings

INDEX_DIR = Path(__file__).resolve().parent / "vector_stores" / "product_index_v2"
FINGERPRINT_FILE = INDEX_DIR / "fingerprint.json"

# Lower distance = closer match. Set after calibration in Step 2. None = no cut-off.
MAX_DISTANCE = 0.70

_store = None
_store_fp = None


def _load_products():
    conn = get_db_connection()
    try:
        rows = conn.execute("""
            SELECT id, name, category, description, price, stock_quantity
            FROM Product
            ORDER BY id
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _text_for(p):
    return f"{p['name']}. Category: {p['category']}. {p['description']}"


def _fingerprint(products):
    """Only text fields. Price and stock are read from the database at search time, so changing them does not force a rebuild."""
    payload = json.dumps(
        [[p["id"], p["name"], p["category"], p["description"]] for p in products],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _build(products):
    docs = [
        Document(page_content=_text_for(p), metadata={"product_id": p["id"]})
        for p in products
    ]
    store = FAISS.from_documents(docs, get_embeddings())
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    store.save_local(str(INDEX_DIR))
    FINGERPRINT_FILE.write_text(_fingerprint(products), encoding="utf-8")
    return store


def get_product_store(force_rebuild=False):
    """Return the FAISS store. Rebuilds only when product text changed or the index is missing."""
    global _store, _store_fp
    products = _load_products()
    if not products:
        raise ValueError("No products in database.")

    fp = _fingerprint(products)
    if not force_rebuild and _store is not None and _store_fp == fp:
        return _store

    saved_fp = FINGERPRINT_FILE.read_text(encoding="utf-8") if FINGERPRINT_FILE.exists() else None
    if not force_rebuild and saved_fp == fp and (INDEX_DIR / "index.faiss").exists():
        _store = FAISS.load_local(
            str(INDEX_DIR), get_embeddings(), allow_dangerous_deserialization=True
        )
    else:
        _store = _build(products)

    _store_fp = fp
    return _store


def sort_products(items, sort="relevance"):
    """Sort product dicts. 'relevance' keeps the semantic order."""
    if sort == "price_asc":
        return sorted(items, key=lambda p: p["price"])
    if sort == "price_desc":
        return sorted(items, key=lambda p: p["price"], reverse=True)
    return list(items)


def search(query, max_price=None, sort="relevance", in_stock_only=True):
    """
    Semantic ranking first, then database price and stock filters.
    sort: 'relevance', 'price_asc' or 'price_desc'.
    Returns a list of product dicts (from the database, not from the index).
    """
    products = {p["id"]: p for p in _load_products()}
    store = get_product_store()

    hits = store.similarity_search_with_score(query, k=len(products))

    ranked = []
    for doc, distance in hits:
        if MAX_DISTANCE is not None and distance > MAX_DISTANCE:
            continue
        p = products.get(doc.metadata["product_id"])
        if p is None:
            continue
        if in_stock_only and p["stock_quantity"] <= 0:
            continue
        if max_price is not None and p["price"] > max_price:
            continue
        ranked.append(p)

    return sort_products(ranked, sort)

def raw_hits(query, k=2):
    """For calibration only: top hits with distances, ignoring filters."""
    store = get_product_store()
    return [(doc.page_content.split(".")[0], score)
            for doc, score in store.similarity_search_with_score(query, k=k)]