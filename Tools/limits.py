"""Order limits. One place for the rules, so the cart tools, the order tools and the
order flow all enforce exactly the same numbers.

Rules (values come from config.py / .env):
  - at most MAX_QTY_PER_ITEM units of one product in an order
  - the items in an order may cost at most MAX_ORDER_TOTAL
    (measured on the items only: before coupon discount, before shipping)
"""
import config


def _num(value):
    """25000.0 -> '25000', 1250.5 -> '1250.5'"""
    return f"{value:g}"


def check_lines(lines):
    """
    lines: iterable of (product_name, unit_price, quantity).
    Returns None when the order is within limits, otherwise a dict describing the first problem.
    """
    lines = list(lines)

    for name, _price, quantity in lines:
        if quantity > config.MAX_QTY_PER_ITEM:
            return {
                "code": "max_quantity",
                "name": name,
                "quantity": quantity,
                "limit": config.MAX_QTY_PER_ITEM,
            }

    subtotal = sum(price * quantity for _name, price, quantity in lines)
    if subtotal > config.MAX_ORDER_TOTAL:
        return {
            "code": "max_total",
            "subtotal": subtotal,
            "limit": config.MAX_ORDER_TOTAL,
        }
    return None


def message_en(violation):
    """For tool results. The model reads this and explains it to the customer."""
    if violation["code"] == "max_quantity":
        return (
            f"Limit reached: at most {violation['limit']} units of one product per order. "
            f"{violation['name']} would be {violation['quantity']}. Nothing was changed. "
            "Tell the customer this limit; do not try to work around it."
        )
    return (
        f"Limit reached: the items in one order can cost at most {_num(violation['limit'])}. "
        f"This cart would be {_num(violation['subtotal'])}. Nothing was changed. "
        "Tell the customer this limit; do not try to work around it."
    )


def message_ur(violation):
    """For replies the customer reads directly (the order flow)."""
    if violation["code"] == "max_quantity":
        return (
            f"Aik order mein ek product ki zyada se zyada {violation['limit']} units ho sakti hain. "
            f"{violation['name']} ki {violation['quantity']} ho jayengi. Kam quantity likh dein."
        )
    return (
        f"Aik order mein items ki total qeemat {_num(violation['limit'])} se zyada nahi ho sakti. "
        f"Aap ke order ki qeemat {_num(violation['subtotal'])} ho jayegi. Kuch items kam kar dein."
    )
