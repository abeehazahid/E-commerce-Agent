from langchain_core.tools import tool
from Database.db import get_db_connection
from Tools.errors import public_error


import config

BASE_URL = config.PUBLIC_BASE_URL

# -------------------- CHECKOUT APPROVAL GATE --------------------

PENDING_CHECKOUT_EXPIRY_MINUTES = 15


def _save_pending_checkout(conn, customer_id, change_type, value):
    """Record an offered coupon or payment change. Replaces an older offer of the same type. Caller must commit."""
    conn.execute("""
        DELETE FROM PendingCheckoutChange
        WHERE customer_id = ?
          AND change_type = ?
    """, (customer_id, change_type))

    conn.execute("""
        INSERT INTO PendingCheckoutChange (customer_id, change_type, value)
        VALUES (?, ?, ?)
    """, (customer_id, change_type, str(value)))


def _has_valid_pending_checkout(conn, customer_id, change_type, value):
    """True only if this exact coupon or payment was offered recently."""
    row = conn.execute("""
        SELECT id
        FROM PendingCheckoutChange
        WHERE customer_id = ?
          AND change_type = ?
          AND value = ?
          AND created_at >= datetime('now', ?)
    """, (
        customer_id,
        change_type,
        str(value),
        f"-{PENDING_CHECKOUT_EXPIRY_MINUTES} minutes",
    )).fetchone()
    return row is not None


def _clear_pending_checkout(conn, customer_id, change_type):
    """Remove the offer of this type. Caller must commit."""
    conn.execute("""
        DELETE FROM PendingCheckoutChange
        WHERE customer_id = ?
          AND change_type = ?
    """, (customer_id, change_type))

# --- get_checkout_summary.py ---
@tool
def get_checkout_summary(customer_id: int) -> dict:
    """
    Get the customer's checkout summary.

    Creates a checkout record if one does not exist.
    Returns products, subtotal, coupon discount,
    shipping fee, and final payable amount.
    """

    conn = get_db_connection()

    try:
        # Step 1: Find customer's active cart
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

        # Step 2: Get cart products
        items = conn.execute("""
            SELECT
                Product.id AS product_id,
                Product.name AS product_name,
                Product.price,
                CartItem.quantity
            FROM CartItem
            JOIN Product
                ON CartItem.product_id = Product.id
            WHERE CartItem.cart_id = ?
        """, (cart_id,)).fetchall()

        if not items:
            return {
                "success": False,
                "message": "Your cart is empty."
            }

        # Step 3: Calculate subtotal
        cart_items = []
        subtotal = 0

        for item in items:

            item_total = item["price"] * item["quantity"]

            cart_items.append({
                "product_id": item["product_id"],
                "product_name": item["product_name"],
                "price": item["price"],
                "quantity": item["quantity"],
                "item_total": round(item_total, 2)
            })

            subtotal += item_total

        subtotal = round(subtotal, 2)

        # Step 4: Find existing checkout
        checkout = conn.execute("""
            SELECT *
            FROM checkouts
            WHERE cart_id = ?
        """, (cart_id,)).fetchone()

        # Step 5: Create checkout if it does not exist
        if checkout is None:

            conn.execute("""
                INSERT INTO checkouts (cart_id)
                VALUES (?)
            """, (cart_id,))

            conn.commit()

            checkout = conn.execute("""
                SELECT *
                FROM checkouts
                WHERE cart_id = ?
            """, (cart_id,)).fetchone()

        # Step 6: Get shipping fee
        shipping_fee = checkout["shipping_fee"]

        # Step 7: Check applied coupon
        discount = 0
        coupon_details = None
        coupon_message = None

        if checkout["coupon_id"] is not None:

            coupon = conn.execute("""
                SELECT
                    code,
                    discount_percent,
                    minimum_amount,
                    expiry_date,
                    usage_limit,
                    used_count,
                    active,
                    date(expiry_date) AS valid_expiry_date
                FROM Coupon
                WHERE id = ?
            """, (checkout["coupon_id"],)).fetchone()

            if coupon is not None:

                # Check coupon conditions
                if coupon["active"] != 1:
                    coupon_message = "Coupon is inactive."

                elif coupon["valid_expiry_date"] is None:
                    coupon_message = "Coupon expiry date is invalid."

                elif coupon["valid_expiry_date"] < conn.execute(
                    "SELECT date('now')"
                ).fetchone()[0]:
                    coupon_message = "Coupon has expired."

                elif coupon["used_count"] >= coupon["usage_limit"]:
                    coupon_message = "Coupon usage limit reached."

                elif subtotal < coupon["minimum_amount"]:
                    coupon_message = (
                        "Minimum purchase amount for coupon not reached."
                    )

                else:
                    discount = round(
                        subtotal * coupon["discount_percent"] / 100,
                        2
                    )

                    coupon_details = {
                        "code": coupon["code"],
                        "discount_percent": coupon["discount_percent"]
                    }

                    coupon_message = "Coupon applied successfully."

            else:
                coupon_message = "Applied coupon was not found."

        # Step 8: Calculate final amount
        total_amount = round(
            subtotal - discount + shipping_fee, 2
        )

        # Step 9: Return checkout summary
        return {
            "success": True,
            "customer_id": customer_id,
            "cart_id": cart_id,
            "checkout_id": checkout["id"],
            "checkout_status": checkout["status"],
            "items": cart_items,
            "subtotal": subtotal,
            "coupon": coupon_details,
            "coupon_message": coupon_message,
            "discount": discount,
            "shipping_fee": shipping_fee,
            "total_amount": total_amount,
            "payment_method_id": checkout["payment_method_id"],
            "message": "Checkout summary retrieved successfully."
        }

    except Exception as e:
        conn.rollback()

        return {
            "success": False,
            "message": public_error("Unable to retrieve checkout summary", e)
        }

    finally:
        conn.close()


# --- get_checkout_status.py ---
@tool
def get_checkout_status(customer_id: int) -> dict:
    """
    Retrieve the current checkout status
    for the customer's active cart.
    """

    conn = get_db_connection()

    try:
        # Step 1: Find customer's active cart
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
                "message": "No active cart found for this customer."
            }

        cart_id = cart["id"]

        # Step 2: Find checkout associated with cart
        checkout = conn.execute("""
            SELECT
                id,
                cart_id,
                status,
                last_activity_at,
                created_at
            FROM checkouts
            WHERE cart_id = ?
        """, (cart_id,)).fetchone()

        if checkout is None:
            return {
                "success": False,
                "customer_id": customer_id,
                "cart_id": cart_id,
                "message": "No checkout record found for this cart."
            }

        # Step 3: Return checkout information
        return {
            "success": True,
            "customer_id": customer_id,
            "checkout_id": checkout["id"],
            "cart_id": checkout["cart_id"],
            "status": checkout["status"],
            "last_activity_at": checkout["last_activity_at"],
            "created_at": checkout["created_at"],
            "message": "Checkout status retrieved successfully."
        }

    except Exception as e:
        return {
            "success": False,
            "message": public_error("Unable to retrieve checkout status", e)
        }

    finally:
        conn.close()


# --- get_payment_methods.py ---

@tool
def manage_payment_method(
    customer_id: int,
    payment_method_id: int = None,
    confirm_payment: bool = False
) -> dict:
    """
    Show available payment methods, or select one for the customer's checkout.
    Step 1: call WITH payment_method_id but WITHOUT confirm_payment. Nothing is
    saved. The choice is recorded and confirmation_required is returned. Ask the
    customer to confirm the exact payment method by name.
    Step 2: only after the customer clearly agrees to that exact method, call
    again with the SAME payment_method_id and confirm_payment=True.
    """
    conn = get_db_connection()

    try:
        if payment_method_id is None and confirm_payment:
            return {
                "success": False,
                "message": "No payment method was chosen. Send payment_method_id together with confirm_payment=True.",
            }

        if payment_method_id is None:
            methods = conn.execute("""
                SELECT id, name
                FROM payment_methods
                WHERE active = 1
                ORDER BY id
            """).fetchall()

            if not methods:
                return {
                    "success": False,
                    "payment_methods": [],
                    "message": "No payment methods available."
                }

            return {
                "success": True,
                "total_methods": len(methods),
                "payment_methods": [{"id": m["id"], "name": m["name"]} for m in methods],
                "message": "Available payment methods retrieved."
            }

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

        checkout = conn.execute("""
            SELECT id, status, payment_method_id
            FROM checkouts
            WHERE cart_id = ?
        """, (cart["id"],)).fetchone()

        if checkout is None:
            conn.rollback()
            return {"success": False, "message": "Please generate checkout summary first."}

        if checkout["status"] in ["completed", "expired"]:
            conn.rollback()
            return {"success": False, "message": "This checkout can no longer be changed."}

        payment_method = conn.execute("""
            SELECT id, name
            FROM payment_methods
            WHERE id = ?
              AND active = 1
        """, (payment_method_id,)).fetchone()

        if payment_method is None:
            conn.rollback()
            return {"success": False, "message": "Invalid or inactive payment method."}

        if checkout["payment_method_id"] == payment_method["id"]:
            conn.rollback()
            return {
                "success": True,
                "checkout_id": checkout["id"],
                "payment_method_id": payment_method["id"],
                "payment_method": payment_method["name"],
                "message": "This payment method is already selected. No change made."
            }

        # Step 1: no approval flag. Record the choice and save nothing.
        if not confirm_payment:
            _save_pending_checkout(conn, customer_id, "payment", payment_method["id"])
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "payment_method_id": payment_method["id"],
                "payment_method": payment_method["name"],
                "message": (
                    f"Select {payment_method['name']} for this checkout. Ask the customer "
                    "to confirm. Do not change the payment method until they agree."
                )
            }

        # Step 2: approval flag set. It must match a recent offer.
        if not _has_valid_pending_checkout(conn, customer_id, "payment", payment_method["id"]):
            conn.rollback()
            return {
                "success": False,
                "message": (
                    "No recent offer matches this payment method. Ask the customer to "
                    "confirm first, then call again without confirm_payment."
                )
            }

        result = conn.execute("""
            UPDATE checkouts
            SET payment_method_id = ?,
                last_activity_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (payment_method["id"], checkout["id"]))

        if result.rowcount != 1:
            raise Exception("Payment method could not be selected.")

        _clear_pending_checkout(conn, customer_id, "payment")
        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "checkout_id": checkout["id"],
            "payment_method_id": payment_method["id"],
            "payment_method": payment_method["name"],
            "message": "Payment method selected successfully."
        }

    except Exception as e:
        conn.rollback()
        return {"success": False, "message": public_error("Unable to manage payment method", e)}

    finally:
        conn.close()


# --- apply_coupon.py ---
@tool
def apply_coupon(
    customer_id: int,
    coupon_code: str,
    confirm_apply: bool = False
) -> dict:
    """
    Validate a coupon and apply it to the customer's checkout.
    Step 1: call WITHOUT confirm_apply. Nothing is applied. The coupon is
    recorded and confirmation_required is returned with the discount. Ask
    the customer to confirm.
    Step 2: only after the customer clearly agrees to that exact coupon,
    call again with the SAME coupon_code and confirm_apply=True.
    """
    if not coupon_code or not coupon_code.strip():
        return {"success": False, "message": "Please provide a valid coupon code."}

    coupon_code = coupon_code.strip()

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
            SELECT id, coupon_id, status
            FROM checkouts
            WHERE cart_id = ?
        """, (cart_id,)).fetchone()

        if checkout is None:
            conn.rollback()
            return {
                "success": False,
                "message": "Checkout not found. Please generate checkout summary first."
            }

        if checkout["status"] in ["completed", "expired"]:
            conn.rollback()
            return {"success": False, "message": "This checkout can no longer be changed."}

        items = conn.execute("""
            SELECT Product.price, CartItem.quantity
            FROM CartItem
            JOIN Product ON CartItem.product_id = Product.id
            WHERE CartItem.cart_id = ?
        """, (cart_id,)).fetchall()

        if not items:
            conn.rollback()
            return {"success": False, "message": "Your cart is empty."}

        subtotal = sum(item["price"] * item["quantity"] for item in items)

        coupon = conn.execute("""
            SELECT id, code, discount_percent, minimum_amount, expiry_date,
                   usage_limit, used_count, active
            FROM Coupon
            WHERE UPPER(code) = UPPER(?)
        """, (coupon_code,)).fetchone()

        if coupon is None:
            conn.rollback()
            return {"success": False, "message": "Invalid coupon code."}

        if coupon["active"] != 1:
            conn.rollback()
            return {"success": False, "message": "This coupon is inactive."}

        today = conn.execute("SELECT date('now')").fetchone()[0]
        expiry_date = conn.execute("SELECT date(?)", (coupon["expiry_date"],)).fetchone()[0]

        if expiry_date is None:
            conn.rollback()
            return {"success": False, "message": "Coupon has an invalid expiry date."}

        if expiry_date < today:
            conn.rollback()
            return {"success": False, "message": "This coupon has expired."}

        if coupon["used_count"] >= coupon["usage_limit"]:
            conn.rollback()
            return {"success": False, "message": "Coupon usage limit has been reached."}

        if subtotal < coupon["minimum_amount"]:
            conn.rollback()
            return {
                "success": False,
                "minimum_amount": coupon["minimum_amount"],
                "cart_subtotal": round(subtotal, 2),
                "message": "Your cart does not meet the minimum purchase amount."
            }

        if checkout["coupon_id"] == coupon["id"]:
            conn.rollback()
            return {
                "success": True,
                "coupon_code": coupon["code"],
                "message": "This coupon is already applied. No change made."
            }

        if checkout["coupon_id"] is not None:
            conn.rollback()
            return {
                "success": False,
                "message": "Another coupon is already applied. Remove it before applying a new coupon."
            }

        discount = round(subtotal * coupon["discount_percent"] / 100, 2)

        # Step 1: no approval flag. Record the offer and apply nothing.
        if not confirm_apply:
            _save_pending_checkout(conn, customer_id, "coupon", coupon["id"])
            conn.commit()

            return {
                "success": False,
                "confirmation_required": True,
                "coupon_code": coupon["code"],
                "discount_percent": coupon["discount_percent"],
                "cart_subtotal": round(subtotal, 2),
                "discount_amount": discount,
                "message": (
                    f"Apply coupon {coupon['code']} ({coupon['discount_percent']}% off, "
                    f"discount {discount}). Ask the customer to confirm this exact coupon. "
                    "Do not apply it until they agree."
                )
            }

        # Step 2: approval flag set. It must match a recent offer.
        if not _has_valid_pending_checkout(conn, customer_id, "coupon", coupon["id"]):
            conn.rollback()
            return {
                "success": False,
                "message": (
                    "No recent offer matches this coupon. Ask the customer to confirm "
                    "first, then call again without confirm_apply."
                )
            }

        result = conn.execute("""
            UPDATE checkouts
            SET coupon_id = ?,
                last_activity_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (coupon["id"], checkout["id"]))

        if result.rowcount != 1:
            raise Exception("Checkout could not be updated.")

        _clear_pending_checkout(conn, customer_id, "coupon")
        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "checkout_id": checkout["id"],
            "coupon_id": coupon["id"],
            "coupon_code": coupon["code"],
            "discount_percent": coupon["discount_percent"],
            "cart_subtotal": round(subtotal, 2),
            "discount_amount": discount,
            "message": "Coupon applied successfully."
        }

    except Exception as e:
        conn.rollback()
        return {"success": False, "message": public_error("Unable to apply coupon", e)}

    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.close()

# --- remove_coupon.py ---
@tool
def remove_coupon(customer_id: int) -> dict:
    """
    Remove the currently applied coupon
    from the customer's checkout.
    """

    conn = get_db_connection()

    try:
        # Step 1: Start transaction
        conn.execute("BEGIN IMMEDIATE")

        # Step 2: Find customer's active cart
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

        # Step 3: Find checkout and applied coupon
        checkout = conn.execute("""
            SELECT
                checkouts.id AS checkout_id,
                checkouts.coupon_id,
                checkouts.status,
                Coupon.code AS coupon_code
            FROM checkouts
            LEFT JOIN Coupon
                ON checkouts.coupon_id = Coupon.id
            WHERE checkouts.cart_id = ?
        """, (cart_id,)).fetchone()

        if checkout is None:
            return {
                "success": False,
                "message": "Checkout not found."
            }
        if checkout["status"] in ["completed", "expired"]:
            return {
                "success": False,
                "message": "This checkout can no longer be changed."
            }

        # Step 4: Check whether a coupon is applied
        if checkout["coupon_id"] is None:
            return {
                "success": True,
                "message": "No coupon is currently applied."
            }

        # Step 5: Remove coupon from checkout
        result = conn.execute("""
            UPDATE checkouts
            SET coupon_id = NULL,
                last_activity_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (checkout["checkout_id"],))

        if result.rowcount != 1:
            raise Exception("Coupon could not be removed.")

        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "checkout_id": checkout["checkout_id"],
            "removed_coupon": checkout["coupon_code"],
            "message": "Coupon removed successfully."
        }

    except Exception as e:
        conn.rollback()

        return {
            "success": False,
            "message": public_error("Unable to remove coupon", e)
        }

    finally:
        if conn.in_transaction:
            conn.rollback()

        conn.close()


# --- get_resume_link.py ---
@tool
def generate_resume_link(customer_id: int) -> dict:
    """
    Generate and save a resume link
    for the customer's active checkout.
    """

    conn = get_db_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        # Step 1: Find customer's active cart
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

        # Step 2: Check cart products
        items = conn.execute("""
            SELECT id
            FROM CartItem
            WHERE cart_id = ?
        """, (cart_id,)).fetchall()

        if not items:
            return {
                "success": False,
                "message": "Your cart is empty."
            }

        # Step 3: Find existing checkout
        checkout = conn.execute("""
            SELECT id, status, resume_link
            FROM checkouts
            WHERE cart_id = ?
        """, (cart_id,)).fetchone()

        # Step 4: Create checkout if it does not exist
        if checkout is None:

            result = conn.execute("""
                INSERT INTO checkouts (cart_id, status)
                VALUES (?, 'abandoned')
            """, (cart_id,))

            checkout_id = result.lastrowid

        else:
            checkout_id = checkout["id"]

            if checkout["status"] in ["completed", "expired"]:
                return {
                    "success": False,
                    "message": "This checkout cannot be resumed."
                }

            # Reuse existing saved link
            if checkout["resume_link"]:
                return {
                    "success": True,
                    "customer_id": customer_id,
                    "checkout_id": checkout_id,
                    "resume_link": checkout["resume_link"],
                    "message": "Existing resume link retrieved successfully."
                }

        # Step 5: Generate resume link
        resume_link = (
            f"{BASE_URL}/checkout/resume/{checkout_id}"
        )

        # Step 6: Save resume link
        conn.execute("""
            UPDATE checkouts
            SET resume_link = ?,
                status = 'abandoned',
                last_activity_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (resume_link, checkout_id))

        conn.commit()

        return {
            "success": True,
            "customer_id": customer_id,
            "checkout_id": checkout_id,
            "resume_link": resume_link,
            "message": "Resume link generated and saved successfully."
        }

    except Exception as e:
        conn.rollback()

        return {
            "success": False,
            "message": public_error("Unable to generate resume link", e)
        }

    finally:
        if conn.in_transaction:
            conn.rollback()

        conn.close()


@tool
def retrieve_resume_link(customer_id: int) -> dict:
    """
    Retrieve the previously saved resume link
    for the customer's active cart checkout.
    """

    conn = get_db_connection()

    try:
        # Step 1: Find customer's active cart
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

        # Step 2: Find checkout and saved link
        checkout = conn.execute("""
            SELECT id, status, resume_link
            FROM checkouts
            WHERE cart_id = ?
        """, (cart_id,)).fetchone()

        if checkout is None:
            return {
                "success": False,
                "message": "No checkout found."
            }

        # Step 3: Check checkout status
        if checkout["status"] in ["completed", "expired"]:
            return {
                "success": False,
                "message": "This checkout cannot be resumed."
            }

        # Step 4: Check saved link
        if not checkout["resume_link"]:
            return {
                "success": False,
                "message": "No saved resume link found."
            }

        return {
            "success": True,
            "customer_id": customer_id,
            "checkout_id": checkout["id"],
            "resume_link": checkout["resume_link"],
            "message": "Resume link retrieved successfully."
        }

    except Exception as e:
        return {
            "success": False,
            "message": public_error("Unable to retrieve resume link", e)
        }

    finally:
        conn.close()
