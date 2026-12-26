from langchain_core.tools import tool
from Database.db import get_db_connection
from Tools.errors import public_error
from Tools.limits import check_lines, message_en


# -------------------- APPROVAL GATE (PendingCartChange) --------------------

PENDING_EXPIRY_MINUTES = 15


def _save_pending_change(conn, customer_id, product_id, action, requested_quantity):
    """Record an offered change. Replaces any earlier offer for this product.
    The caller must commit."""
    conn.execute("""
        DELETE FROM PendingCartChange
        WHERE customer_id = ?
          AND product_id = ?
    """, (customer_id, product_id))

    conn.execute("""
        INSERT INTO PendingCartChange (
            customer_id, product_id, requested_quantity, action
        )
        VALUES (?, ?, ?, ?)
    """, (customer_id, product_id, requested_quantity, action))


def _has_valid_pending_change(conn, customer_id, product_id, action, requested_quantity):
    """True only if this exact change was offered recently."""
    row = conn.execute("""
        SELECT id
        FROM PendingCartChange
        WHERE customer_id = ?
          AND product_id = ?
          AND action = ?
          AND requested_quantity = ?
          AND created_at >= datetime('now', ?)
    """, (
        customer_id,
        product_id,
        action,
        requested_quantity,
        f"-{PENDING_EXPIRY_MINUTES} minutes",
    )).fetchone()

    return row is not None


def _clear_pending_change(conn, customer_id, product_id):
    """Remove the offer for this product. The caller must commit."""
    conn.execute("""
        DELETE FROM PendingCartChange
        WHERE customer_id = ?
          AND product_id = ?
    """, (customer_id, product_id))

def _lines_after_change(conn, cart_id, product, new_quantity):
    """(name, price, quantity) for the whole cart as it would be after this change."""
    others = []
    if cart_id is not None:
        others = conn.execute("""
            SELECT p.name, p.price, ci.quantity
            FROM CartItem ci
            JOIN Product p ON p.id = ci.product_id
            WHERE ci.cart_id = ?
              AND ci.product_id != ?
        """, (cart_id, product["id"])).fetchall()
    lines = [(r["name"], r["price"], r["quantity"]) for r in others]
    lines.append((product["name"], product["price"], new_quantity))
    return lines


# -------------------- GET CART --------------------

@tool
def get_cart(customer_id: int) -> dict:
    """
    Get the customer's active shopping cart.

    Returns product names, prices, quantities,
    subtotal, and total number of items.
    """

    conn = get_db_connection()

    try:
        # Step 1: Find customer's active cart
        cart = conn.execute("""
            SELECT id, customer_id, status
            FROM Cart
            WHERE customer_id = ?
              AND status = 'active'
            ORDER BY id DESC
            LIMIT 1
        """, (customer_id,)).fetchone()

        # Step 2: Check whether an active cart exists
        if cart is None:
            return {
                "success": False,
                "message": "No active cart found for this customer.",
                "customer_id": customer_id
            }

        cart_id = cart["id"]

        # Step 3: Get all products in the cart
        items = conn.execute("""
            SELECT
                Product.id AS product_id,
                Product.name AS product_name,
                Product.price,
                Product.stock_quantity,
                CartItem.quantity
            FROM CartItem
            JOIN Product
                ON CartItem.product_id = Product.id
            WHERE CartItem.cart_id = ?
        """, (cart_id,)).fetchall()

        # Step 4: Calculate cart subtotal
        cart_items = []
        subtotal = 0
        total_items = 0

        for item in items:

            item_total = item["price"] * item["quantity"]

            cart_items.append({
                "product_id": item["product_id"],
                "product_name": item["product_name"],
                "price": item["price"],
                "quantity": item["quantity"],
                "stock_available": item["stock_quantity"],
                "item_total": item_total
            })

            subtotal += item_total
            total_items += item["quantity"]

        # Step 5: Return cart information
        return {
            "success": True,
            "customer_id": customer_id,
            "cart_id": cart_id,
            "status": cart["status"],
            "items": cart_items,
            "total_items": total_items,
            "subtotal": round(subtotal, 2)
        }

    except Exception as e:
        return {
            "success": False,
            "message": public_error("Unable to retrieve cart", e)
        }

    finally:
        conn.close()


# -------------------- CHECK STOCK --------------------

@tool
def check_stock(product_id: int, requested_quantity: int) -> dict:
    """
    Check whether the requested product quantity
    is available in store inventory.
    """

    conn = get_db_connection()

    try:
        # Step 1: Validate requested quantity
        if requested_quantity <= 0:
            return {
                "success": False,
                "message": "Quantity must be greater than zero."
            }

        # Step 2: Find product in database
        product = conn.execute("""
            SELECT id, name, stock_quantity
            FROM Product
            WHERE id = ?
        """, (product_id,)).fetchone()

        # Step 3: Check if product exists
        if product is None:
            return {
                "success": False,
                "message": "Product not found."
            }

        available_stock = product["stock_quantity"]

        # Step 4: Compare requested quantity with stock
        if requested_quantity <= available_stock:
            return {
                "success": True,
                "product_id": product_id,
                "product_name": product["name"],
                "requested_quantity": requested_quantity,
                "available_stock": available_stock,
                "message": "Requested quantity is available."
            }

        # Step 5: Insufficient stock
        return {
            "success": False,
            "product_id": product_id,
            "product_name": product["name"],
            "requested_quantity": requested_quantity,
            "available_stock": available_stock,
            "message": (
                f"Only {available_stock} units are available."
            )
        }

    except Exception as e:
        return {
            "success": False,
            "message": public_error("Stock check failed", e)
        }

    finally:
        conn.close()


# -------------------- ADD TO CART --------------------
@tool
def add_to_cart(
    customer_id: int,
    product_id: int,
    quantity: int,
    confirm_additional: bool = False
) -> dict:
    """
    Add a product to the customer's cart. Applies to new products AND to
    products already in the cart.
    Step 1: call WITHOUT confirm_additional. Nothing is changed. The request
    is recorded and confirmation_required is returned. Ask the customer to
    confirm the exact change.
    Step 2: only after the customer clearly agrees to that exact change, call
    again with the SAME product_id and quantity and confirm_additional=True.
    """
    if customer_id <= 0 or product_id <= 0:
        return {"success": False, "message": "Invalid customer or product ID."}

    if quantity <= 0:
        return {"success": False, "message": "Quantity must be greater than zero."}

    conn = get_db_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        customer = conn.execute(
            "SELECT id FROM Customer WHERE id = ?", (customer_id,)
        ).fetchone()
        if customer is None:
            conn.rollback()
            return {"success": False, "message": "Customer not found."}

        product = conn.execute("""
            SELECT id, name, price, stock_quantity
            FROM Product
            WHERE id = ?
        """, (product_id,)).fetchone()
        if product is None:
            conn.rollback()
            return {"success": False, "message": "Product not found."}

        cart = conn.execute("""
            SELECT id
            FROM Cart
            WHERE customer_id = ?
              AND status = 'active'
            ORDER BY id DESC
            LIMIT 1
        """, (customer_id,)).fetchone()
        cart_id = cart["id"] if cart else None

        cart_item = None
        if cart_id is not None:
            cart_item = conn.execute("""
                SELECT id, quantity
                FROM CartItem
                WHERE cart_id = ?
                  AND product_id = ?
            """, (cart_id, product_id)).fetchone()

        existing_quantity = cart_item["quantity"] if cart_item else 0
        new_quantity = existing_quantity + quantity

        if new_quantity > product["stock_quantity"]:
            conn.rollback()
            return {
                "success": False,
                "product_name": product["name"],
                "available_stock": product["stock_quantity"],
                "existing_quantity": existing_quantity,
                "message": (
                    f"Only {product['stock_quantity']} units of "
                    f"{product['name']} are available in total."
                ),
            }

        # Limits (max units per product, max cost of the items). Checked on the offer
        # AND on the confirm, so an over-limit change is never offered or applied.
        violation = check_lines(_lines_after_change(conn, cart_id, product, new_quantity))
        if violation:
            conn.rollback()
            return {"success": False, "limit_reached": True, "message": message_en(violation)}

        # Step 1: no approval flag. Record the offer and change nothing.
        if not confirm_additional:
            _save_pending_change(conn, customer_id, product_id, "add", quantity)
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "product_id": product_id,
                "product_name": product["name"],
                "existing_quantity": existing_quantity,
                "requested_quantity": quantity,
                "new_total_quantity": new_quantity,
                "message": (
                    f"Add {quantity} of {product['name']} to the cart, "
                    f"making {new_quantity}. Ask the customer to confirm "
                    "this exact change. Do not change the cart until they agree."
                ),
            }

        # Step 2: approval flag set. It must match a recent offer.
        if not _has_valid_pending_change(
            conn, customer_id, product_id, "add", quantity
        ):
            conn.rollback()
            return {
                "success": False,
                "message": (
                    "No recent offer matches this addition. Ask the customer "
                    "to confirm the exact change first, then call again "
                    "without confirm_additional."
                ),
            }

        if cart_id is None:
            cursor = conn.execute("""
                INSERT INTO Cart (customer_id, status, created_at)
                VALUES (?, 'active', CURRENT_TIMESTAMP)
            """, (customer_id,))
            cart_id = cursor.lastrowid

        if cart_item is not None:
            conn.execute(
                "UPDATE CartItem SET quantity = ? WHERE id = ?",
                (new_quantity, cart_item["id"]),
            )
        else:
            conn.execute("""
                INSERT INTO CartItem (cart_id, product_id, quantity)
                VALUES (?, ?, ?)
            """, (cart_id, product_id, quantity))

        _clear_pending_change(conn, customer_id, product_id)
        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "cart_id": cart_id,
            "product_id": product_id,
            "product_name": product["name"],
            "added_quantity": quantity,
            "total_product_quantity": new_quantity,
            "unit_price": product["price"],
            "product_subtotal": product["price"] * new_quantity,
            "message": (
                f"{product['name']} added to your cart. "
                f"Quantity is now {new_quantity}."
            ),
        }

    except Exception as e:
        conn.rollback()
        return {"success": False, "message": public_error("Unable to add product", e)}

    finally:
        conn.close()


@tool
def remove_item(
    customer_id: int,
    product_id: int,
    confirm_remove: bool = False
) -> dict:
    """
    Remove a product from the customer's active cart.
    Step 1: call WITHOUT confirm_remove. Nothing is removed. The request is
    recorded and confirmation_required is returned. Ask the customer to confirm.
    Step 2: only after the customer clearly agrees, call again with the SAME
    product_id and confirm_remove=True.
    """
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

        product = conn.execute(
            "SELECT id, name FROM Product WHERE id = ?", (product_id,)
        ).fetchone()
        if product is None:
            conn.rollback()
            return {"success": False, "message": "Product not found."}

        cart_item = conn.execute("""
            SELECT id, quantity
            FROM CartItem
            WHERE cart_id = ?
              AND product_id = ?
        """, (cart_id, product_id)).fetchone()
        if cart_item is None:
            conn.rollback()
            return {"success": False, "message": "Product is not present in this cart."}

        # Step 1: no approval flag. Record the offer and change nothing.
        if not confirm_remove:
            _save_pending_change(conn, customer_id, product_id, "remove", 0)
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "product_id": product_id,
                "product_name": product["name"],
                "current_quantity": cart_item["quantity"],
                "message": (
                    f"Remove {product['name']} (quantity "
                    f"{cart_item['quantity']}) from the cart. Ask the "
                    "customer to confirm. Do not remove it until they agree."
                ),
            }

        # Step 2: approval flag set. It must match a recent offer.
        if not _has_valid_pending_change(
            conn, customer_id, product_id, "remove", 0
        ):
            conn.rollback()
            return {
                "success": False,
                "message": (
                    "No recent offer matches this removal. Ask the customer "
                    "to confirm first, then call again without confirm_remove."
                ),
            }

        conn.execute("DELETE FROM CartItem WHERE id = ?", (cart_item["id"],))
        _clear_pending_change(conn, customer_id, product_id)
        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "cart_id": cart_id,
            "product_id": product_id,
            "product_name": product["name"],
            "removed_quantity": cart_item["quantity"],
            "message": f"{product['name']} removed from your cart.",
        }

    except Exception as e:
        conn.rollback()
        return {"success": False, "message": public_error("Unable to remove product", e)}

    finally:
        conn.close()
# -------------------- UPDATE QUANTITY --------------------

@tool
def update_quantity(
    customer_id: int,
    product_id: int,
    new_quantity: int,
    confirm_change: bool = False
) -> dict:
    """
    Change the quantity of a product already in the customer's active cart.

    This applies to BOTH increases and decreases.
    Step 1: call WITHOUT confirm_change. The cart is not changed. The request
    is recorded and confirmation_required is returned. Ask the customer to
    confirm the exact change (for example, "from 2 to 5").
    Step 2: only after the customer clearly agrees to that exact change, call
    again with the SAME product_id and new_quantity and confirm_change=True.
    """

    conn = get_db_connection()

    try:
        if new_quantity <= 0:
            return {
                "success": False,
                "message": "Quantity must be greater than zero."
            }

        cart = conn.execute("""
            SELECT id
            FROM Cart
            WHERE customer_id = ?
              AND status = 'active'
            ORDER BY id DESC
            LIMIT 1
        """, (customer_id,)).fetchone()

        if cart is None:
            return {
                "success": False,
                "message": "No active cart found."
            }

        cart_id = cart["id"]

        product = conn.execute("""
            SELECT id, name, price, stock_quantity
            FROM Product
            WHERE id = ?
        """, (product_id,)).fetchone()

        if product is None:
            return {
                "success": False,
                "message": "Product not found."
            }

        if new_quantity > product["stock_quantity"]:
            return {
                "success": False,
                "message": (
                    f"Only {product['stock_quantity']} units "
                    "are available."
                )
            }

        cart_item = conn.execute("""
            SELECT id, quantity
            FROM CartItem
            WHERE cart_id = ?
              AND product_id = ?
        """, (cart_id, product_id)).fetchone()

        if cart_item is None:
            return {
                "success": False,
                "message": "Product is not present in this cart."
            }

        old_quantity = cart_item["quantity"]

        if new_quantity == old_quantity:
            return {
                "success": False,
                "no_change_needed": True,
                "product_id": product_id,
                "product_name": product["name"],
                "current_quantity": old_quantity,
                "message": (
                    f"{product['name']} is already {old_quantity} in the cart. "
                    "No change needed. Do not describe this as an update."
                )
            }
        # Limits apply when the quantity goes UP. Lowering is always allowed, so a
        # customer can always get back under a limit.
        if new_quantity > old_quantity:
            violation = check_lines(_lines_after_change(conn, cart_id, product, new_quantity))
            if violation:
                return {"success": False, "limit_reached": True, "message": message_en(violation)}

        # Step 1: no approval flag. Record the offer and change nothing.
        if not confirm_change:
            _save_pending_change(conn, customer_id, product_id, "update", new_quantity)
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "product_id": product_id,
                "product_name": product["name"],
                "existing_quantity": old_quantity,
                "requested_quantity": new_quantity,
                "message": (
                    f"Change {product['name']} from {old_quantity} "
                    f"to {new_quantity}. Ask the customer to confirm "
                    "this exact change. Do not change the cart until "
                    "they agree."
                )
            }

        # Step 2: approval flag set. It must match a recent offer.
        if not _has_valid_pending_change(
            conn, customer_id, product_id, "update", new_quantity
        ):
            return {
                "success": False,
                "message": (
                    "No recent offer matches this change. Ask the "
                    "customer to confirm the exact change first, then "
                    "call again without confirm_change."
                )
            }

        conn.execute("""
            UPDATE CartItem
            SET quantity = ?
            WHERE id = ?
        """, (new_quantity, cart_item["id"]))

        _clear_pending_change(conn, customer_id, product_id)

        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "cart_id": cart_id,
            "product_id": product_id,
            "product_name": product["name"],
            "old_quantity": old_quantity,
            "new_quantity": new_quantity,
            "item_total": product["price"] * new_quantity,
            "message": "Cart quantity updated successfully."
        }

    except Exception as e:
        conn.rollback()

        return {
            "success": False,
            "message": public_error("Unable to update quantity", e)
        }

    finally:
        conn.close()

