"""Build (or rebuild) the search indexes for products and store policies.

Run this once after init_db.py, and again after you change products or policies.
Needs GOOGLE_API_KEY in .env.     python scripts/build_indexes.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from RAG.product_search import get_product_store
from RAG.Rag_sys import get_ecom_policy

if __name__ == "__main__":
    get_product_store(force_rebuild=True)
    print("Product index built.")
    get_ecom_policy(force_rebuild=True)
    print("Policy index built.")
