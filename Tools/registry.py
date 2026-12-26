from Tools.cart_tools import get_cart, check_stock, add_to_cart, update_quantity, remove_item
from Tools.checkout_tools import (
    get_checkout_summary, get_checkout_status, manage_payment_method,
    apply_coupon, remove_coupon, generate_resume_link, retrieve_resume_link,
)
from Tools.common_tools import handoff_to_human, search_store_policy
from Tools.order_tools import place_order, my_orders, order_status, cancel_order
from Tools.product_tools import search_products

def build_tools():
    return {
        "CART_TOOLS": [get_cart, check_stock, search_products, add_to_cart, update_quantity, remove_item, search_store_policy],
        "CHECKOUT_TOOLS": [get_checkout_summary, get_checkout_status, manage_payment_method, apply_coupon, remove_coupon, generate_resume_link, retrieve_resume_link],
        "SUPPORT_TOOLS": [search_products, manage_payment_method, place_order, my_orders, order_status, cancel_order, search_store_policy, handoff_to_human]
    }