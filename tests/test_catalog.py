from src.catalog import parse_orders, parse_products


def test_parse_product_listing():
    raw = """Found 1 products:

[ACC-0131] Wireless Keyboard - Model A
  Category: Accessories | Price: $60.57 | Stock: 95 units
"""

    products = parse_products(raw)

    assert products[0].sku == "ACC-0131"
    assert products[0].name == "Wireless Keyboard - Model A"
    assert products[0].price == 60.57
    assert products[0].stock == 95


def test_parse_product_detail():
    raw = """Product: 24-inch Monitor - Model D
SKU: MON-0054
Category: Monitors
Price: $166.85 USD
Stock: 8 units
Status: Active
"""

    products = parse_products(raw)

    assert products[0].sku == "MON-0054"
    assert products[0].category == "Monitors"


def test_parse_order_summary():
    raw = """Order ID: bf53e8aa-f6ff-4a72-ae36-8c2f49d8c864
  Status: fulfilled | Payment: paid
  Total: $4603.26 USD
  Created: 2026-04-29
"""

    orders = parse_orders(raw)

    assert orders[0].order_id == "bf53e8aa-f6ff-4a72-ae36-8c2f49d8c864"
    assert orders[0].status == "fulfilled"
    assert orders[0].total == "$4603.26 USD"

