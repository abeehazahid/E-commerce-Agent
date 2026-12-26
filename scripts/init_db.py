"""Create the database and fill it with the demo catalogue.

Run from the project folder:   python scripts/init_db.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from Database.db import init_db

if __name__ == "__main__":
    init_db(with_demo_data=True)
    print(f"Database ready: {config.DB_PATH}")
    print("Demo logins: ali.test@example.com, sara.test@example.com")
