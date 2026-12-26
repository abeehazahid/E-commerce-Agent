from langchain_core.tools import tool

from RAG.product_search import search as semantic_search

ALLOWED_SORTS = {"relevance", "price_asc", "price_desc"}


@tool
def search_products(
    query: str,
    max_price: float = None,
    sort: str = "relevance",
    in_stock_only: bool = True,
) -> dict:
    """
    Find products by what the customer describes, for example 'good wireless mouse' or 'gym shoes'.
    - Use max_price when the customer gives a budget, for example 'under 2000'.
    - Use sort='price_asc' when the customer asks for the cheapest or minimum price.
    - Use sort='price_desc' when the customer asks for the most expensive.
    Use only product_id values returned here. Prices and stock come from the store, not from you.
    """
    query = (query or "").strip()
    if not query:
        return {"success": False, "message": "Please describe the product you want."}
    if sort not in ALLOWED_SORTS:
        return {"success": False, "message": "sort must be relevance, price_asc or price_desc."}
    if max_price is not None and max_price < 0:
        return {"success": False, "message": "max_price cannot be negative."}

    try:
        items = semantic_search(
            query,
            max_price=max_price,
            sort=sort,
            in_stock_only=in_stock_only,
        )
    except Exception as e:
        return {"success": False, "message": f"Search failed: {type(e).__name__}"}

    products = [
        {
            "product_id": p["id"],
            "name": p["name"],
            "category": p["category"],
            "price": p["price"],
            "stock_available": p["stock_quantity"],
        }
        for p in items[:10]
    ]

    if not products:
        return {"success": True, "products": [], "message": "No matching products found."}

    return {"success": True, "products": products, "message": f"{len(products)} product(s) found."}