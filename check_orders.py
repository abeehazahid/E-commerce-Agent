from Database.db import get_db_connection

conn = get_db_connection()
for row in conn.execute("SELECT id, customer_id, status, total FROM Orders ORDER BY id DESC LIMIT 5"):
    print(dict(row))
conn.close()