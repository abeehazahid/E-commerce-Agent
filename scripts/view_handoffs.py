"""Show requests where a customer asked for a human (store owner view).

Run from the project folder:   python scripts/view_handoffs.py [pending|in_progress|resolved|all]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Database.db import get_db_connection

if __name__ == "__main__":
    status = sys.argv[1] if len(sys.argv) > 1 else "pending"
    conn = get_db_connection()
    try:
        sql = """
            SELECT h.id, h.urgency, h.status, h.created_at, h.issue, h.conversation_summary,
                   c.name, c.email, c.phone
            FROM HandoffRequest h JOIN Customer c ON c.id = h.customer_id
        """
        params = ()
        if status != "all":
            sql += " WHERE h.status = ?"
            params = (status,)
        rows = conn.execute(sql + " ORDER BY h.id DESC", params).fetchall()
    finally:
        conn.close()

    if not rows:
        print(f"No {status} handoff requests.")
    for r in rows:
        print(f"\n#{r['id']} [{r['urgency']}] {r['status']} - {r['created_at']}")
        print(f"  Customer: {r['name']} | {r['email']} | {r['phone']}")
        print(f"  Issue:    {r['issue']}")
        print(f"  Summary:  {r['conversation_summary']}")
