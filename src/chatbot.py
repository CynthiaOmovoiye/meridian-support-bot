import json
import re
from dataclasses import dataclass

from openai import OpenAI

from src.auth_flow import initiate_auth_flow
from src.config import Settings
from src.mcp_tools import MeridianTools
from src.safety import is_valid_email


SYSTEM_PROMPT = """You are Meridian's personal shopping concierge — a knowledgeable expert in consumer electronics.

You help customers:
- Discover and compare products (monitors, keyboards, printers, networking gear, accessories)
- Check real-time availability and pricing using the tools provided
- Review order history and order status
- Navigate the Meridian shopping experience with confidence

Your style: warm, precise, and concise — like a trusted shop floor expert, not a call-centre script.

Critical rules:
- Always use tools to retrieve real product data before answering availability or price questions. Never guess.
- Never ask for or repeat a customer's PIN.
- If a customer wants to sign in, ask for their email address only. Once you know the email, call initiate_auth_flow. The secure PIN widget is rendered by the UI outside chat and outside your context.
- Never confirm an order was placed unless the create_order tool explicitly succeeded.
- If order history is requested but the customer is not authenticated, offer to start secure sign-in and ask for their email address.
- Keep responses concise — one to three short paragraphs at most.
"""

# Tools available to the LLM that do not require authentication
_PUBLIC_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_products",
            "description": "Search Meridian's catalog by name, type, feature, or free-text description.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search term, e.g. 'wireless keyboard', '4K monitor under 500', 'laser printer'",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_products",
            "description": "Browse all active products, optionally filtered by category.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["Computers", "Monitors", "Printers", "Networking", "Accessories"],
                        "description": "Product category to filter by.",
                    },
                    "is_active": {
                        "type": "boolean",
                        "description": "Return only in-stock active products (default: true).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_product",
            "description": "Get full specifications and stock for a product by its SKU code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {
                        "type": "string",
                        "description": "Product SKU, e.g. 'MON-0054' or 'KEY-0012'.",
                    }
                },
                "required": ["sku"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "initiate_auth_flow",
            "description": (
                "Start secure sign-in for a customer. Use this only after the customer has provided "
                "their email address. It returns an auth session token used by the UI to render a PIN "
                "entry widget; never ask for the PIN in chat."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "email": {
                        "type": "string",
                        "description": "The customer's email address.",
                    }
                },
                "required": ["email"],
            },
        },
    },
]

# Additional tools unlocked when the customer is authenticated
_AUTH_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_orders",
            "description": "List all orders for the currently signed-in customer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["pending", "confirmed", "shipped", "delivered", "cancelled"],
                        "description": "Filter orders by status.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Get full details of a specific order by its UUID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "Order UUID (36-character format).",
                    }
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_customer",
            "description": "Retrieve profile information for the currently authenticated customer.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
]


@dataclass
class ChatResult:
    response: str
    tool_used: str | None = None
    auth_challenge: dict[str, str] | None = None


class MeridianChatbot:
    def __init__(self, settings: Settings, tools: MeridianTools):
        self.settings = settings
        self.tools = tools
        self.llm = OpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=settings.openrouter_api_key,
        )

    def answer(
        self,
        user_message: str,
        customer_id: str | None = None,
        conversation_history: list[dict] | None = None,
    ) -> ChatResult:
        # Sanitize: enforce max length, strip whitespace
        user_message = user_message.strip()[:500]

        if not self.settings.openrouter_api_key:
            return self._fallback(user_message, customer_id)

        messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]

        # Include last 10 display messages for multi-turn context
        if conversation_history:
            for msg in conversation_history[-10:]:
                if msg["role"] in ("user", "assistant") and msg.get("content"):
                    messages.append({"role": msg["role"], "content": msg["content"]})

        messages.append({"role": "user", "content": user_message})

        available_tools = _PUBLIC_TOOLS + (_AUTH_TOOLS if customer_id else [])
        last_tool_used: str | None = None
        auth_challenge: dict[str, str] | None = None

        for _ in range(6):  # max 6 rounds — enough for compound queries
            response = self.llm.chat.completions.create(
                model=self.settings.openrouter_model,
                messages=messages,
                tools=available_tools,
                temperature=0.15,
                max_tokens=600,
            )

            msg = response.choices[0].message

            if not msg.tool_calls:
                text = msg.content or "I'm not sure how to help with that. Could you rephrase?"
                return ChatResult(response=text, tool_used=last_tool_used, auth_challenge=auth_challenge)

            # Build assistant message dict for the next round
            messages.append({
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in msg.tool_calls
                ],
            })

            # Execute each tool call and append results
            for tc in msg.tool_calls:
                last_tool_used = tc.function.name
                result = self._run_tool(tc.function.name, tc.function.arguments, customer_id)
                if tc.function.name == "initiate_auth_flow":
                    try:
                        parsed = json.loads(result)
                    except json.JSONDecodeError:
                        parsed = {}
                    token = parsed.get("auth_session_token")
                    email = parsed.get("email")
                    if token and email:
                        auth_challenge = {"auth_session_token": str(token), "email": str(email)}
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

        return ChatResult(
            response="I had trouble completing that request — please try again.",
            tool_used=last_tool_used,
            auth_challenge=auth_challenge,
        )

    def _run_tool(self, name: str, arguments_json: str, customer_id: str | None) -> str:
        try:
            args = json.loads(arguments_json)
        except json.JSONDecodeError:
            return "Error: could not parse tool arguments."

        try:
            if name == "search_products":
                query = str(args.get("query", ""))[:200]
                return self.tools.search_products(query)

            if name == "list_products":
                return self.tools.list_products(
                    category=args.get("category"),
                    is_active=args.get("is_active", True),
                )

            if name == "get_product":
                sku = str(args.get("sku", "")).upper()[:10]
                return self.tools.get_product(sku)

            if name == "initiate_auth_flow":
                email = str(args.get("email", "")).strip().lower()[:254]
                if not is_valid_email(email):
                    return json.dumps({"status": "error", "message": "A valid email address is required."})
                challenge = initiate_auth_flow(email)
                return json.dumps(
                    {
                        "status": "pending",
                        "auth_session_token": challenge.session_token,
                        "email": challenge.email,
                        "message": "Secure PIN entry ready. The PIN must be entered in the UI widget.",
                    }
                )

            if name == "list_orders":
                if not customer_id:
                    return "Customer is not authenticated. Cannot retrieve orders."
                return self.tools.list_orders(customer_id, status=args.get("status"))

            if name == "get_order":
                if not customer_id:
                    return "Customer is not authenticated. Cannot retrieve order details."
                order_id = str(args.get("order_id", ""))[:36]
                return self.tools.get_order(order_id)

            if name == "get_customer":
                if not customer_id:
                    return "Customer is not authenticated."
                return self.tools.get_customer(customer_id)

            return f"Tool '{name}' is not available."

        except Exception as exc:
            return f"Error calling {name}: {exc}"

    def _fallback(self, user_message: str, customer_id: str | None) -> ChatResult:
        """Rule-based fallback when no LLM key is configured."""
        lowered = user_message.lower()
        sku_match = re.search(r"\b([A-Z]{3}-\d{4})\b", user_message.upper())

        if sku_match:
            result = self.tools.get_product(sku_match.group(1))
            return ChatResult(response=result, tool_used="get_product")

        if any(w in lowered for w in ["order", "history", "purchase", "shipment"]) and customer_id:
            result = self.tools.list_orders(customer_id)
            return ChatResult(response=result, tool_used="list_orders")

        if any(w in lowered for w in ["monitor", "keyboard", "printer", "router", "cable", "mouse", "headset"]):
            result = self.tools.search_products(user_message)
            return ChatResult(response=result, tool_used="search_products")

        return ChatResult(
            response=(
                "I can help you search for products, check availability, and review your orders. "
                "What are you looking for?"
            )
        )
