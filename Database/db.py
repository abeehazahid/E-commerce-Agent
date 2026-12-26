
import sqlite3
from pathlib import Path

import config


# Database connection
def get_db_connection():
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

# Create all tables
def create_tables():
    conn = get_db_connection()

    conn.executescript("""

        -- 1. Customer
        CREATE TABLE IF NOT EXISTS Customer (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL,
            address TEXT NOT NULL
        );

        -- 2. Product
        CREATE TABLE IF NOT EXISTS Product (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            price REAL NOT NULL CHECK (price >= 0),
            stock_quantity INTEGER NOT NULL
                CHECK (stock_quantity >= 0)
        );

        -- 3. Cart
        CREATE TABLE IF NOT EXISTS Cart (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'completed', 'abandoned')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (customer_id)
                REFERENCES Customer(id)
        );

        -- 4. CartItem
        CREATE TABLE IF NOT EXISTS CartItem (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cart_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),

            FOREIGN KEY (cart_id) REFERENCES Cart(id),
            FOREIGN KEY (product_id) REFERENCES Product(id),

            UNIQUE (cart_id, product_id)
        );

        -- 5. Coupon
        CREATE TABLE IF NOT EXISTS Coupon (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            discount_percent INTEGER NOT NULL
                CHECK (discount_percent BETWEEN 1 AND 100),
            minimum_amount INTEGER NOT NULL DEFAULT 0
                CHECK (minimum_amount >= 0),
            expiry_date TEXT NOT NULL,
            usage_limit INTEGER NOT NULL DEFAULT 100
                CHECK (usage_limit > 0),
            used_count INTEGER NOT NULL DEFAULT 0
                CHECK (used_count >= 0
                    AND used_count <= usage_limit),
            active INTEGER NOT NULL DEFAULT 1
                CHECK (active IN (0, 1))
        );

        -- 6. Payment Methods
        CREATE TABLE IF NOT EXISTS payment_methods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            active INTEGER NOT NULL DEFAULT 1
                CHECK (active IN (0, 1))
        );

        -- 7. Checkouts
        CREATE TABLE IF NOT EXISTS checkouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cart_id INTEGER NOT NULL UNIQUE,
            coupon_id INTEGER,
            payment_method_id INTEGER,
            shipping_fee INTEGER NOT NULL DEFAULT 200
                CHECK (shipping_fee >= 0),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN (
                    'open', 'abandoned', 'completed', 'expired'
                )),
            resume_link TEXT,
            last_activity_at TEXT DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (cart_id) REFERENCES Cart(id),
            FOREIGN KEY (coupon_id) REFERENCES Coupon(id),
            FOREIGN KEY (payment_method_id)
                REFERENCES payment_methods(id)
        );
        
        
        --8. Human Handoff Requests
        CREATE TABLE IF NOT EXISTS HandoffRequest (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            customer_id INTEGER NOT NULL,

            issue TEXT NOT NULL,

            conversation_summary TEXT NOT NULL,

            urgency TEXT NOT NULL DEFAULT 'medium'
                CHECK (urgency IN ('low', 'medium', 'high')),

            status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN (
              'pending',
              'in_progress',
               'resolved'
        )),

            owner_notes TEXT,

            created_at TEXT DEFAULT CURRENT_TIMESTAMP,

            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,

            resolved_at TEXT,

            FOREIGN KEY (customer_id)
            REFERENCES Customer(id)
        );
        
        -- 9. Pending cart changes (approval gate)
        CREATE TABLE IF NOT EXISTS PendingCartChange (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            requested_quantity INTEGER NOT NULL
                CHECK (requested_quantity >= 0),
            action TEXT NOT NULL
                CHECK (action IN ('add', 'update', 'remove')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (customer_id) REFERENCES Customer(id),
            FOREIGN KEY (product_id) REFERENCES Product(id)
        );
        
        -- 10. Pending checkout changes (coupon and payment approval gate)
        CREATE TABLE IF NOT EXISTS PendingCheckoutChange (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            change_type TEXT NOT NULL
                CHECK (change_type IN ('coupon', 'payment')),
            value TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (customer_id) REFERENCES Customer(id)
        );
        
                -- 11. Orders (header)
        CREATE TABLE IF NOT EXISTS Orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            cart_id INTEGER NOT NULL,
            total REAL NOT NULL CHECK (total >= 0),
            status TEXT NOT NULL DEFAULT 'placed'
                CHECK (status IN ('placed', 'cancelled', 'shipped', 'delivered')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (customer_id) REFERENCES Customer(id),
            FOREIGN KEY (cart_id) REFERENCES Cart(id)
        );

        -- 12. OrderItems (lines inside an order)
        CREATE TABLE IF NOT EXISTS OrderItems (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            unit_price REAL NOT NULL CHECK (unit_price >= 0),

            FOREIGN KEY (order_id) REFERENCES Orders(id),
            FOREIGN KEY (product_id) REFERENCES Product(id),

            UNIQUE (order_id, product_id)
        );

        -- 13. Pending order changes (approval gate for place and cancel)
        CREATE TABLE IF NOT EXISTS PendingOrderChange (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            action TEXT NOT NULL
                CHECK (action IN ('place', 'cancel')),
            target_id INTEGER NOT NULL,
            snapshot TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (customer_id) REFERENCES Customer(id)
        );
""")

    conn.commit()
    conn.close()

    print("Database tables are ready.")


# Insert dummy products
def insert_products_data():
    conn = get_db_connection()

    products = [
        ("Wireless Mouse", "Electronics",
         "Mouse with USB receiver", 1500, 50),

        ("Mechanical Keyboard", "Electronics",
         "Keyboard for typing and gaming", 4500, 25),

        ("Bluetooth Headphones", "Electronics",
         "Wireless headphones", 3500, 0),

        ("Cotton T-Shirt", "Clothing",
         "Comfortable cotton shirt", 1200, 60),

        ("Coffee Mug", "Home",
         "Ceramic coffee mug", 600, 45)
    ]

    count = conn.execute(
        "SELECT COUNT(*) FROM Product"
    ).fetchone()[0]

    if count == 0:
        conn.executemany("""
            INSERT INTO Product
                (name, category, description, price, stock_quantity)
            VALUES (?, ?, ?, ?, ?)
        """, products)

    conn.commit()
    conn.close()


# Insert payment methods
def insert_payment_methods_data():
    conn = get_db_connection()

    methods = [
        ("Cash on Delivery",),
        ("Card - Demo",),
        ("Wallet - Demo",)
    ]

    count = conn.execute(
        "SELECT COUNT(*) FROM payment_methods"
    ).fetchone()[0]

    if count == 0:
        conn.executemany("""
            INSERT INTO payment_methods (name)
            VALUES (?)
        """, methods)

    conn.commit()
    conn.close()


def insert_coupon_data():
    conn = get_db_connection()
    count = conn.execute("SELECT COUNT(*) FROM Coupon").fetchone()[0]
    if count == 0:
        conn.execute("""
            INSERT INTO Coupon (code, discount_percent, minimum_amount, expiry_date, usage_limit)
            VALUES ('TEST20', 20, 1000, '2099-12-31', 100)
        """)
    conn.commit()
    conn.close()


def insert_demo_customers():
    """Two fictional customers so the demo can be logged into straight away."""
    conn = get_db_connection()
    count = conn.execute("SELECT COUNT(*) FROM Customer").fetchone()[0]
    if count == 0:
        conn.executemany("""
            INSERT INTO Customer (name, email, phone, address) VALUES (?, ?, ?, ?)
        """, [
            ("Ali Khan", "ali.test@example.com", "03001234567", "Lahore, Pakistan"),
            ("Sara Test", "sara.test@example.com", "03007654321", "Karachi, Pakistan"),
        ])
    conn.commit()
    conn.close()


def init_db(with_demo_data=True):
    """Create tables and (optionally) the demo catalogue. Safe to run more than once."""
    create_tables()
    insert_products_data()
    insert_payment_methods_data()
    insert_coupon_data()
    if with_demo_data:
        insert_demo_customers()
