"""Empty lines in .env must fall back to defaults. Run: python tests/test_config.py

Real bug this guards against: `DATABASE_PATH=` (empty) made SQLite open a new temporary
database on every connection, so init_db failed with "no such table: Product".
"""
import importlib
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for name in ("DATABASE_PATH", "GROQ_MODEL", "STORE_NAME", "MAX_QTY_PER_ITEM", "PORT", "PUBLIC_BASE_URL"):
    os.environ[name] = ""          # present but empty, like a copied .env.example

import config  # noqa: E402

importlib.reload(config)
passed = failed = 0


def check(name, condition, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


check("config: empty DATABASE_PATH falls back to the data/ folder", config.DB_PATH.endswith("ecommerce.db"), config.DB_PATH)
check("config: empty number setting falls back to its default", config.MAX_QTY_PER_ITEM == 3, config.MAX_QTY_PER_ITEM)
check("config: empty text setting falls back to its default", config.GROQ_MODEL and config.STORE_NAME == "our store")
check("config: empty PUBLIC_BASE_URL falls back", config.PUBLIC_BASE_URL.startswith("http"), config.PUBLIC_BASE_URL)

# The real test: the database must keep its tables between connections.
os.environ["DATABASE_PATH"] = ""
importlib.reload(config)
config.DB_PATH = os.path.join(tempfile.mkdtemp(), "cfg_test.db")   # do not touch the real data folder
from Database.db import get_db_connection, init_db  # noqa: E402

try:
    init_db(with_demo_data=True)
    conn = get_db_connection()
    products = conn.execute("SELECT COUNT(*) FROM Product").fetchone()[0]
    conn.close()
    check("db: init_db works and products are still there on a new connection", products == 5, products)
except Exception as e:  # noqa: BLE001
    check("db: init_db works", False, f"{type(e).__name__}: {e}")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
