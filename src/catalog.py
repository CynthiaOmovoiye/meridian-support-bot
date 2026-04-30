import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    price: float
    stock: int


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    status: str
    payment: str
    total: str
    created: str


PRODUCT_PATTERN = re.compile(
    r"\[(?P<sku>[A-Z]{3}-\d{4})\]\s+(?P<name>.+?)\n"
    r"\s+Category:\s+(?P<category>.+?)\s+\|\s+Price:\s+\$(?P<price>\d+(?:\.\d+)?)"
    r"\s+\|\s+Stock:\s+(?P<stock>\d+)",
    re.MULTILINE,
)

PRODUCT_DETAIL_PATTERN = re.compile(
    r"Product:\s+(?P<name>.+?)\n"
    r"SKU:\s+(?P<sku>[A-Z]{3}-\d{4})\n"
    r"Category:\s+(?P<category>.+?)\n"
    r"Price:\s+\$(?P<price>\d+(?:\.\d+)?)\s+\w+\n"
    r"Stock:\s+(?P<stock>\d+)",
    re.MULTILINE,
)

ORDER_PATTERN = re.compile(
    r"Order ID:\s+(?P<order_id>[0-9a-f-]{36})\n"
    r"\s+Status:\s+(?P<status>\w+)\s+\|\s+Payment:\s+(?P<payment>\w+)\n"
    r"\s+Total:\s+(?P<total>\$[0-9.,]+\s+\w+)\n"
    r"\s+Created:\s+(?P<created>\d{4}-\d{2}-\d{2})",
    re.MULTILINE,
)


def parse_products(raw_text: str) -> list[Product]:
    products = [
        Product(
            sku=match.group("sku"),
            name=match.group("name").strip(),
            category=match.group("category").strip(),
            price=float(match.group("price")),
            stock=int(match.group("stock")),
        )
        for match in PRODUCT_PATTERN.finditer(raw_text)
    ]
    if products:
        return products

    detail_match = PRODUCT_DETAIL_PATTERN.search(raw_text)
    if not detail_match:
        return []

    return [
        Product(
            sku=detail_match.group("sku"),
            name=detail_match.group("name").strip(),
            category=detail_match.group("category").strip(),
            price=float(detail_match.group("price")),
            stock=int(detail_match.group("stock")),
        )
    ]


def parse_orders(raw_text: str) -> list[OrderSummary]:
    return [
        OrderSummary(
            order_id=match.group("order_id"),
            status=match.group("status"),
            payment=match.group("payment"),
            total=match.group("total"),
            created=match.group("created"),
        )
        for match in ORDER_PATTERN.finditer(raw_text)
    ]
