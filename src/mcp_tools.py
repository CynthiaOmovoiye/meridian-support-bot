import json
from typing import Any

from src.cache import cache_get, cache_invalidate, cache_set
from src.mcp_client import StreamableHTTPMCPClient


def extract_tool_text(tool_result: dict[str, Any]) -> str:
    structured = tool_result.get("structuredContent", {})
    if isinstance(structured, dict) and structured.get("result"):
        return str(structured["result"])

    content = tool_result.get("content", [])
    text_parts = [
        item.get("text", "")
        for item in content
        if isinstance(item, dict) and item.get("type") == "text"
    ]
    return "\n".join(text_parts).strip() or json.dumps(tool_result, indent=2)


class MeridianTools:
    def __init__(self, client: StreamableHTTPMCPClient):
        self.client = client

    def search_products(self, query: str) -> str:
        key = f"search:{query.lower().strip()}"
        hit = cache_get(key, ttl=120)
        if hit is not None:
            return hit
        result = extract_tool_text(self.client.call_tool("search_products", {"query": query}))
        cache_set(key, result)
        return result

    def list_products(self, category: str | None = None, is_active: bool | None = True) -> str:
        key = f"list:{category}:{is_active}"
        hit = cache_get(key, ttl=180)
        if hit is not None:
            return hit
        result = extract_tool_text(
            self.client.call_tool("list_products", {"category": category, "is_active": is_active})
        )
        cache_set(key, result)
        return result

    def get_product(self, sku: str) -> str:
        key = f"product:{sku.upper()}"
        hit = cache_get(key, ttl=300)
        if hit is not None:
            return hit
        result = extract_tool_text(self.client.call_tool("get_product", {"sku": sku}))
        cache_set(key, result)
        return result

    def verify_customer_pin(self, email: str, pin: str) -> str:
        # Never cache auth calls
        return extract_tool_text(
            self.client.call_tool("verify_customer_pin", {"email": email, "pin": pin})
        )

    def list_orders(self, customer_id: str, status: str | None = None) -> str:
        key = f"orders:{customer_id}:{status}"
        hit = cache_get(key, ttl=30)
        if hit is not None:
            return hit
        result = extract_tool_text(
            self.client.call_tool("list_orders", {"customer_id": customer_id, "status": status})
        )
        cache_set(key, result)
        return result

    def get_order(self, order_id: str) -> str:
        key = f"order:{order_id}"
        hit = cache_get(key, ttl=60)
        if hit is not None:
            return hit
        result = extract_tool_text(self.client.call_tool("get_order", {"order_id": order_id}))
        cache_set(key, result)
        return result

    def get_customer(self, customer_id: str) -> str:
        key = f"customer:{customer_id}"
        hit = cache_get(key, ttl=120)
        if hit is not None:
            return hit
        result = extract_tool_text(self.client.call_tool("get_customer", {"customer_id": customer_id}))
        cache_set(key, result)
        return result

    def create_order(self, customer_id: str, items: list[dict[str, Any]]) -> str:
        result = extract_tool_text(
            self.client.call_tool("create_order", {"customer_id": customer_id, "items": items})
        )
        # Invalidate order cache so next fetch is fresh
        cache_invalidate(f"orders:{customer_id}")
        return result
