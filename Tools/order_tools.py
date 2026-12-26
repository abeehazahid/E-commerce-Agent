import json

from langchain_core.tools import tool

from Database.db import get_db_connection
from Tools.errors import public_error
from Tools.limits import check_lines, message_en

PENDING_ORDER_EXPIRY_MINUTES = 15


class OrderRejected(ValueError):
    """A business-rule refusal. Its message is written for the customer and is safe to show."""


# -------------------- APPROVAL GATE (PendingOrderChange) --------------------

def _save_pending_order(conn, customer_id, action, target_id, snapshot_json):
    """Record an order offer. Replaces an older offer of the same action. Caller must commit."""
    conn.execute("""
        DELETE FROM PendingOrderChange
        WHERE customer_id = ? AND action = ?
    """, (customer_id, action))

    conn.execute("""
        INSERT INTO PendingOrderChange (customer_id, action, target_id, snapshot)
        VALUES (?, ?, ?, ?)
    """, (customer_id, action, target_id, snapshot_json))


def _has_valid_pending_order(conn, customer_id, action, target_id, snapshot_json):
    """True only if this exact order was offered recently and nothing changed since."""
    row = conn.execute("""
        SELECT id
        FROM PendingOrderChange
        WHERE customer_id = ?
          AND action = ?
          AND target_id = ?
          AND snapshot = ?
          AND created_at >= datetime('now', ?)
    """, (
        customer_id,
        action,
        target_id,
        snapshot_json,
        f"-{PENDING_ORDER_EXPIRY_MINUTES} minutes",
    )).fetchone()
    return row is not None


def _clear_pending_order(conn, customer_id, action):
    """Remove the offer of this action. Caller must commit."""
    conn.execute("""
        DELETE FROM PendingOrderChange
        WHERE customer_id = ? AND action = ?
    """, (customer_id, action))


# -------------------- ORDER SNAPSHOT --------------------

def _build_order_snapshot(conn, cart_id, checkout):
    """
    Read the cart and checkout once. Returns ((snapshot, items), None) on
    success, or (None, error_message) if the order cannot be placed.
    """
    items = conn.execute("""
        SELECT ci.product_id, ci.quantity, p.name, p.price, p.stock_quantity
        FROM CartItem ci
        JOIN Product p ON p.id = ci.product_id
        WHERE ci.cart_id = ?
        ORDER BY ci.product_id
    """, (cart_id,)).fetchall()

    if not items:
        return None, "Your cart is empty."

    for item in items:
        if item["quantity"] > item["stock_quantity"]:
            return None, (
                f"Only {item['stock_quantity']} units of {item['name']} "
                "are available."
            )

    # Last line of defence: covers carts built before the limits existed.
    violation = check_lines([(i["name"], i["price"], i["quantity"]) for i in items])
    if violation:
        return None, message_en(violation)

    subtotal = round(sum(i["price"] * i["quantity"] for i in items), 2)

    discount = 0.0
    if checkout["coupon_id"] is not None:
        coupon = conn.execute("""
            SELECT discount_percent, active, expiry_date
            FROM Coupon
            WHERE id = ?
        """, (checkout["coupon_id"],)).fetchone()

        if coupon is None or coupon["active"] != 1:
            return None, "The applied coupon is no longer active. Remove it and apply again."

        expired = conn.execute(
            "SELECT date(?) < date('now')", (coupon["expiry_date"],)
        ).fetchone()[0]
        if expired:
            return None, "The applied coupon has expired. Remove it first."

        discount = round(subtotal * coupon["discount_percent"] / 100, 2)

    shipping = checkout["shipping_fee"]
    total = round(subtotal - discount + shipping, 2)

    snapshot = {
        "items": [
            {
                "product_id": i["product_id"],
                "quantity": i["quantity"],
                "unit_price": i["price"],
            }
            for i in items
        ],
        "coupon_id": checkout["coupon_id"],
        "payment_method_id": checkout["payment_method_id"],
        "shipping_fee": shipping,
        "total_amount": total,
    }
    return (snapshot, items), None


# -------------------- PLACE ORDER --------------------

@tool
def place_order(customer_id: int, confirm_order: bool = False, expected_total: float = None) -> dict:
    """
    Place an order from the customer's active cart.
    Step 1: call WITHOUT confirm_order. Nothing is ordered. The order summary
    is recorded and confirmation_required is returned. Ask the customer to
    confirm the items and the total.
    Step 2: only after the customer clearly agrees to this exact order, call
    again with the SAME customer_id and confirm_order=True.
    The order flow also passes expected_total, the total the customer approved. If the
    real total is different (a price changed), nothing is ordered.
    """
    if customer_id <= 0:
        return {"success": False, "message": "Invalid customer ID."}

    conn = get_db_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        cart = conn.execute("""
            SELECT id
            FROM Cart
            WHERE customer_id = ?
              AND status = 'active'
            ORDER BY id DESC
            LIMIT 1
        """, (customer_id,)).fetchone()

        if cart is None:
            conn.rollback()
            return {"success": False, "message": "No active cart found."}

        cart_id = cart["id"]

        checkout = conn.execute("""
            SELECT id, coupon_id, payment_method_id, shipping_fee, status
            FROM checkouts
            WHERE cart_id = ?
        """, (cart_id,)).fetchone()

        if checkout is None:
            conn.rollback()
            return {"success": False, "message": "Please generate checkout summary first."}

        if checkout["status"] in ("completed", "expired"):
            conn.rollback()
            return {"success": False, "message": "This checkout can no longer be changed."}

        if checkout["payment_method_id"] is None:
            conn.rollback()
            return {"success": False, "message": "Please select a payment method first."}

        built, error = _build_order_snapshot(conn, cart_id, checkout)
        if error:
            conn.rollback()
            return {"success": False, "message": error}

        snapshot, items = built
        snapshot_json = json.dumps(snapshot, sort_keys=True)
        total = snapshot["total_amount"]

        # The customer approved one exact total. If anything changed since, stop.
        if expected_total is not None and abs(float(expected_total) - float(total)) > 0.005:
            conn.rollback()
            return {
                "success": False,
                "total_changed": True,
                "message": (
                    f"The total changed from {expected_total:g} to {total:g} since the "
                    "customer approved it. Nothing was ordered. Show the new summary again."
                ),
            }

        # Step 1: no approval flag. Record the offer and order nothing.
        if not confirm_order:
            _save_pending_order(conn, customer_id, "place", cart_id, snapshot_json)
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "items": [
                    {
                        "product_id": i["product_id"],
                        "product_name": i["name"],
                        "quantity": i["quantity"],
                        "unit_price": i["price"],
                    }
                    for i in items
                ],
                "coupon_id": snapshot["coupon_id"],
                "shipping_fee": snapshot["shipping_fee"],
                "total_amount": total,
                "message": (
                    f"Place an order for {len(items)} item(s) with total "
                    f"{total}. Ask the customer to confirm this exact order. "
                    "Do not place it until they agree."
                ),
            }

        # Step 2: approval flag set. The offer must match the current state.
        if not _has_valid_pending_order(conn, customer_id, "place", cart_id, snapshot_json):
            conn.rollback()
            return {
                "success": False,
                "message": (
                    "No recent offer matches this order. Ask the customer to "
                    "confirm the order first, then call again without confirm_order."
                ),
            }

        # Stock: guarded update. It only succeeds if enough stock is left.
        for item in items:
            cur = conn.execute("""
                UPDATE Product
                SET stock_quantity = stock_quantity - ?
                WHERE id = ?
                  AND stock_quantity >= ?
            """, (item["quantity"], item["product_id"], item["quantity"]))
            if cur.rowcount != 1:
                raise OrderRejected(f"Stock changed for {item['name']}. Order not placed.")

        cur = conn.execute("""
            INSERT INTO Orders (customer_id, cart_id, total, status)
            VALUES (?, ?, ?, 'placed')
        """, (customer_id, cart_id, total))
        order_id = cur.lastrowid

        for item in items:
            conn.execute("""
                INSERT INTO OrderItems (order_id, product_id, quantity, unit_price)
                VALUES (?, ?, ?, ?)
            """, (order_id, item["product_id"], item["quantity"], item["price"]))

        # Coupon usage is counted only after a successful order.
        if snapshot["coupon_id"] is not None:
            cur = conn.execute("""
                UPDATE Coupon
                SET used_count = used_count + 1
                WHERE id = ?
                  AND used_count < usage_limit
            """, (snapshot["coupon_id"],))
            if cur.rowcount != 1:
                raise OrderRejected("Coupon usage limit has been reached. Order not placed.")

        conn.execute("UPDATE Cart SET status = 'completed' WHERE id = ?", (cart_id,))
        conn.execute("""
            UPDATE checkouts
            SET status = 'completed',
                last_activity_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (checkout["id"],))

        _clear_pending_order(conn, customer_id, "place")
        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "order_id": order_id,
            "cart_id": cart_id,
            "total_amount": total,
            "status": "placed",
            "message": f"Order {order_id} placed successfully. Total: {total}.",
        }

    except OrderRejected as e:
        conn.rollback()
        return {"success": False, "message": str(e)}

    except Exception as e:
        conn.rollback()
        return {"success": False, "message": public_error("Unable to place order", e)}

    finally:
        conn.close()
        
        
# -------------------- ORDER READ TOOLS (owner only) --------------------

@tool
def my_orders(customer_id: int) -> dict:
    """
    List the orders that belong to this customer. Read-only.
    """
    if customer_id <= 0:
        return {"success": False, "message": "Invalid customer ID."}

    conn = get_db_connection()
    try:
        rows = conn.execute("""
            SELECT id, total, status, created_at
            FROM Orders
            WHERE customer_id = ?
            ORDER BY id DESC
        """, (customer_id,)).fetchall()

        orders = [
            {
                "order_id": r["id"],
                "total_amount": r["total"],
                "status": r["status"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        return {
            "success": True,
            "customer_id": customer_id,
            "orders": orders,
            "message": f"{len(orders)} order(s) found.",
        }

    except Exception as e:
        return {"success": False, "message": public_error("Unable to list orders", e)}

    finally:
        conn.close()


@tool
def order_status(customer_id: int, order_id: int) -> dict:
    """
    Show one order and its items. Only the owner can see it.
    Another customer's order is reported as not found.
    """
    conn = get_db_connection()
    try:
        order = conn.execute("""
            SELECT id, total, status, created_at
            FROM Orders
            WHERE id = ? AND customer_id = ?
        """, (order_id, customer_id)).fetchone()

        if order is None:
            return {"success": False, "message": "Order not found."}

        lines = conn.execute("""
            SELECT oi.product_id, p.name, oi.quantity, oi.unit_price
            FROM OrderItems oi
            JOIN Product p ON p.id = oi.product_id
            WHERE oi.order_id = ?
        """, (order_id,)).fetchall()

        return {
            "success": True,
            "order_id": order["id"],
            "total_amount": order["total"],
            "status": order["status"],
            "created_at": order["created_at"],
            "items": [
                {
                    "product_id": l["product_id"],
                    "product_name": l["name"],
                    "quantity": l["quantity"],
                    "unit_price": l["unit_price"],
                }
                for l in lines
            ],
            "message": "Order retrieved successfully.",
        }

    except Exception as e:
        return {"success": False, "message": public_error("Unable to get order", e)}

    finally:
        conn.close()


# -------------------- CANCEL ORDER (approval gate) --------------------

@tool
def cancel_order(customer_id: int, order_id: int, confirm_cancel: bool = False) -> dict:
    """
    Cancel one of this customer's orders, only while its status is 'placed'.
    Step 1: call WITHOUT confirm_cancel. Nothing is cancelled. The request is
    recorded and confirmation_required is returned. Ask the customer to confirm
    the order and its total.
    Step 2: only after the customer clearly agrees, call again with the SAME
    order_id and confirm_cancel=True.
    """
    if customer_id <= 0 or order_id <= 0:
        return {"success": False, "message": "Invalid customer or order ID."}

    conn = get_db_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        order = conn.execute("""
            SELECT id, total, status
            FROM Orders
            WHERE id = ? AND customer_id = ?
        """, (order_id, customer_id)).fetchone()

        if order is None:
            conn.rollback()
            return {"success": False, "message": "Order not found."}

        if order["status"] != "placed":
            conn.rollback()
            return {
                "success": False,
                "message": (
                    f"This order is '{order['status']}' and can no longer "
                    "be cancelled."
                ),
            }

        snapshot_json = json.dumps(
            {
                "order_id": order["id"],
                "total_amount": order["total"],
                "status": order["status"],
            },
            sort_keys=True,
        )

        # Step 1: no approval flag. Record the offer and change nothing.
        if not confirm_cancel:
            _save_pending_order(conn, customer_id, "cancel", order_id, snapshot_json)
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "order_id": order_id,
                "total_amount": order["total"],
                "message": (
                    f"Cancel order {order_id} (total {order['total']}). "
                    "Ask the customer to confirm. Do not cancel until they agree."
                ),
            }

        # Step 2: approval flag set. The offer must match the current order.
        if not _has_valid_pending_order(
            conn, customer_id, "cancel", order_id, snapshot_json
        ):
            conn.rollback()
            return {
                "success": False,
                "message": (
                    "No recent offer matches this cancellation. Ask the customer "
                    "to confirm first, then call again without confirm_cancel."
                ),
            }

        lines = conn.execute("""
            SELECT product_id, quantity
            FROM OrderItems
            WHERE order_id = ?
        """, (order_id,)).fetchall()

        for line in lines:
            conn.execute("""
                UPDATE Product
                SET stock_quantity = stock_quantity + ?
                WHERE id = ?
            """, (line["quantity"], line["product_id"]))

        conn.execute("UPDATE Orders SET status = 'cancelled' WHERE id = ?", (order_id,))
        _clear_pending_order(conn, customer_id, "cancel")
        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "order_id": order_id,
            "status": "cancelled",
            "message": f"Order {order_id} cancelled and stock restored.",
        }

    except Exception as e:
        conn.rollback()
        return {"success": False, "message": public_error("Unable to cancel order", e)}

    finally:
        conn.close()