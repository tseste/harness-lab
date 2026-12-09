"""HTTP-style handler for the sample product catalog."""

PRODUCTS = (
    {"id": 10, "name": "Notebook", "in_stock": True},
    {"id": 20, "name": "Pen", "in_stock": False},
    {"id": 30, "name": "Pencil", "in_stock": True},
    {"id": 40, "name": "Ruler", "in_stock": True},
    {"id": 70, "name": "Eraser", "in_stock": False},
)


def list_products(query):
    """Return status and response body for the catalog listing."""
    in_stock = query.get("in_stock") == "true"
    products = [dict(product) for product in PRODUCTS if not in_stock or product["in_stock"]]
    return 200, products
