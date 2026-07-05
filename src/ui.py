import re
import secrets
import json
from urllib.parse import quote, unquote
from time import monotonic
from typing import Any

import streamlit as st

from src.auth_flow import complete_auth_flow, extract_customer_id, has_pending_challenge, initiate_auth_flow
from src.catalog import Product, parse_orders, parse_products
from src.chatbot import MeridianChatbot
from src.config import get_settings
from src.mcp_client import StreamableHTTPMCPClient
from src.mcp_tools import MeridianTools
from src.safety import is_valid_email, is_valid_pin


CATEGORIES = ["All", "Computers", "Monitors", "Printers", "Networking", "Accessories"]
AUTH_SESSIONS: dict[str, dict[str, str]] = {}


# ---------------------------------------------------------------------------
# Product detail dialog: defined at module level so @st.dialog works.
# Accesses `tools` from session state to avoid circular arguments.
# ---------------------------------------------------------------------------

@st.dialog("Product Details", width="large")
def _product_detail_dialog(sku: str) -> None:
    tools: MeridianTools | None = st.session_state.get("_tools")
    if not tools:
        _notice("Service unavailable.", "error")
        return

    with st.spinner("Loading product details..."):
        raw = tools.get_product(sku)
    products = parse_products(raw)

    if not products:
        _notice(f"Could not parse details for <b>{sku}</b>.", "warning")
        st.code(raw)
        return

    p = products[0]
    in_stock = p.stock > 0

    st.markdown(f"### {p.name}")
    st.markdown(
        f"**SKU** &nbsp;`{p.sku}` &nbsp;&nbsp; **Category** &nbsp;{p.category}",
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<p class="product-price" style="font-size:1.5rem">${p.price:,.2f}</p>',
        unsafe_allow_html=True,
    )
    if in_stock:
        st.markdown(
            f'<p class="stock-in">In stock - {p.stock} units available</p>',
            unsafe_allow_html=True,
        )
        qty = st.number_input(
            "Quantity",
            min_value=1,
            max_value=p.stock,
            value=1,
            key=f"dialog_qty_{sku}",
        )
        if st.button("Add to cart", type="primary", use_container_width=True, key=f"dialog_add_{sku}"):
            _add_to_cart(p, int(qty))
            st.toast(f"Added {p.name} to cart.")
            st.rerun()
    else:
        st.markdown('<p class="stock-out">Out of stock</p>', unsafe_allow_html=True)
        _notice("This product is currently out of stock.", "info")

    with st.expander("Raw product data"):
        st.code(raw)

_GOLD = "#8A6A16"
_DARK = "#1C1917"
_MUTED = "#57534E"
_BORDER = "#E7E5E4"
_GREEN = "#15803D"
_RED = "#B91C1C"
_CARD_BG = "#FFFFFF"
_PAGE_BG = "#F8F7F4"


# ---------------------------------------------------------------------------
# Service bootstrap: initialized once per Streamlit session
# ---------------------------------------------------------------------------

def _get_services() -> tuple[bool, MeridianTools | None, MeridianChatbot | None, str | None]:
    """Return (ok, tools, chatbot, error). Initialises MCP once per session."""
    if st.session_state.get("_svc_ok") is True:
        return True, st.session_state["_tools"], st.session_state["_chatbot"], None

    # Rate-limit retries so a flaky server doesn't hammer on every rerender
    if monotonic() - st.session_state.get("_svc_last_try", 0) < 10:
        return False, None, None, st.session_state.get("_svc_error", "Connecting...")

    st.session_state["_svc_last_try"] = monotonic()
    try:
        settings = get_settings()
        client = StreamableHTTPMCPClient(settings.mcp_server_url)
        client.initialize()
        tools = MeridianTools(client)
        chatbot = MeridianChatbot(settings, tools)
        st.session_state["_tools"] = tools
        st.session_state["_chatbot"] = chatbot
        st.session_state["_svc_ok"] = True
        st.session_state["_svc_error"] = None
        return True, tools, chatbot, None
    except Exception as exc:
        st.session_state["_svc_error"] = str(exc)
        return False, None, None, str(exc)


def _ensure_session() -> None:
    defaults: dict[str, Any] = {
        "messages": [],
        "customer_id": None,
        "customer_email": None,
        "customer_profile": None,
        "cart": {},
        "order_detail_id": None,
        "last_product": None,
        "last_products": [],
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value

    token = st.query_params.get("msid")
    if not st.session_state.customer_id and token in AUTH_SESSIONS:
        auth_session = AUTH_SESSIONS[token]
        st.session_state.customer_id = auth_session["customer_id"]
        st.session_state.customer_email = auth_session["customer_email"]
        st.session_state.customer_profile = auth_session.get("customer_profile")

    if not st.session_state.cart:
        st.session_state.cart = _cart_from_query_param()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_app() -> None:
    st.set_page_config(
        page_title="Meridian Electronics",
        layout="wide",
        initial_sidebar_state="auto",
    )
    _apply_styles()
    _ensure_session()

    with st.spinner("Connecting to Meridian services..."):
        ok, tools, chatbot, error = _get_services()

    # Sidebar: always-visible concierge
    with st.sidebar:
        _render_concierge(ok, tools, chatbot)

    # Main area
    _render_header(ok, tools)

    if not ok:
        _notice("Meridian systems are temporarily unavailable. Please try again shortly.", "error")
        if error:
            st.caption(error)
        return

    shop_tab, cart_tab, orders_tab = st.tabs(
        ["  Shop  ", f"  Cart - {_cart_count()}  ", "  Orders  "]
    )

    with shop_tab:
        _render_shop(tools)

    with cart_tab:
        _render_cart(tools)

    with orders_tab:
        _render_orders(tools)


# ---------------------------------------------------------------------------
# Sidebar concierge
# ---------------------------------------------------------------------------

def _render_concierge(ok: bool, tools: MeridianTools | None, chatbot: MeridianChatbot | None) -> None:
    st.markdown(
        '<p class="concierge-label">MERIDIAN CONCIERGE</p>',
        unsafe_allow_html=True,
    )

    # Auth state
    if st.session_state.customer_id:
        st.markdown(
            f'<p class="concierge-user">Signed in - {_mask_email(st.session_state.customer_email or "")}</p>',
            unsafe_allow_html=True,
        )
    else:
        st.caption("Sign in (top-right) for order history & checkout.")

    st.divider()

    # Chat history: fixed-height scrollable region.
    with st.container(height=400, border=False):
        if not st.session_state.messages:
            st.markdown(
                """
                <div class="concierge-welcome">
                Good day. How can I assist you today?<br><br>
                I can help you find products, check availability,
                compare options, or review your orders.
                </div>
                """,
                unsafe_allow_html=True,
            )
            # Contextual quick-start chips
            _render_suggestions()
        else:
            for index, msg in enumerate(st.session_state.messages):
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])
                    if msg.get("product"):
                        product = _product_from_dict(msg["product"])
                        _render_chat_product_actions(product, index)
                    if msg.get("products"):
                        for product_index, product_data in enumerate(msg["products"]):
                            product = _product_from_dict(product_data)
                            st.markdown(
                                f"**{product.name}**  \n`{product.sku}` - ${product.price:,.2f} - {product.stock} in stock"
                            )
                            _render_chat_product_actions(product, index, product_index)
                    if msg.get("signed_in_suggestions"):
                        _render_signed_in_suggestions(index)

    active_auth_index = _active_chat_auth_index()
    if active_auth_index is not None and tools:
        _render_chat_auth_prompt(active_auth_index, tools)

    # Chat input pinned at the bottom of the sidebar
    if prompt := st.chat_input("Ask your concierge...", key="concierge_input"):
        if not ok:
            st.session_state.messages.append(
                {"role": "assistant", "content": "I'm unable to connect right now. Please try again shortly."}
            )
        else:
            with st.spinner("Meridian Concierge is checking live product and order data..."):
                _handle_concierge_message(prompt.strip(), tools, chatbot)
        st.rerun()


def _render_suggestions() -> None:
    authenticated = bool(st.session_state.customer_id)
    suggestions = (
        [
            ("4K monitors", "Show me your 4K monitors"),
            ("Keyboards", "What keyboards do you have in stock?"),
            ("My orders", "Show my recent orders"),
            ("Networking", "Show me networking equipment"),
        ]
        if authenticated
        else [
            ("4K monitors", "Show me your 4K monitors"),
            ("Keyboards", "What keyboards do you have in stock?"),
            ("Printers", "Show me available printers"),
            ("Networking", "What networking products do you carry?"),
        ]
    )
    for label, prompt in suggestions:
        if st.button(label, key=f"sug_{label}", use_container_width=True):
            with st.spinner("Meridian Concierge is checking live product and order data..."):
                _handle_concierge_message(
                    prompt,
                    st.session_state.get("_tools"),
                    st.session_state.get("_chatbot"),
                )
            st.rerun()


def _handle_concierge_message(
    prompt: str,
    tools: MeridianTools | None,
    chatbot: MeridianChatbot | None,
) -> None:
    prompt = prompt.strip()[:500]
    if not prompt:
        return

    if _looks_like_pin_submission(prompt):
        st.session_state.messages.append({"role": "user", "content": "[PIN entry redacted]"})
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": (
                    "For your security, I cannot accept a PIN in chat. "
                    "Please enter it in the secure sign-in field above."
                ),
            }
        )
        return

    st.session_state.messages.append({"role": "user", "content": prompt})

    # Cart-action shortcut: "add [SKU] to cart" does not need LLM.
    sku, qty = _parse_add_to_cart_intent(prompt)
    if sku and tools:
        response = _execute_add_to_cart(sku, qty, tools)
    elif _is_pronoun_add_to_cart(prompt) and tools:
        response = _execute_add_last_product_to_cart(_quantity_from_prompt(prompt))
    elif tools and _is_named_add_to_cart(prompt):
        product = _resolve_product_from_prompt(prompt, tools)
        if product:
            _add_to_cart(product, _quantity_from_prompt(prompt))
            st.session_state.last_product = _product_to_dict(product)
            response = f"Added **{_quantity_from_prompt(prompt)} x {product.name}** to your cart."
        else:
            response = "I could not find that product. Try the exact product name or SKU."
    elif tools and _is_product_detail_prompt(prompt):
        response, product, products = _handle_product_detail_prompt(prompt, tools)
        message = {"role": "assistant", "content": response}
        if product:
            message["product"] = _product_to_dict(product)
            st.session_state.last_product = _product_to_dict(product)
        if products:
            message["products"] = [_product_to_dict(item) for item in products]
            st.session_state.last_products = message["products"]
        st.session_state.messages.append(message)
        return
    elif tools and _is_product_search_prompt(prompt):
        response, products = _handle_product_search_prompt(prompt, tools)
        message = {"role": "assistant", "content": response}
        if products:
            message["products"] = [_product_to_dict(item) for item in products]
        st.session_state.messages.append(message)
        return
    elif tools and _requires_chat_auth(prompt) and not st.session_state.customer_id:
        post_auth_prompt = prompt if _is_auth_only_action_prompt(prompt) else None
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": "I can help with that after secure sign-in.",
                "auth_prompt": True,
                "post_auth_prompt": post_auth_prompt,
            }
        )
        return
    elif tools and _is_order_history_prompt(prompt) and st.session_state.customer_id:
        response = _handle_order_history_prompt(tools)
    elif chatbot:
        history = st.session_state.messages[:-1]  # exclude the message we just added
        result = chatbot.answer(
            prompt,
            customer_id=st.session_state.customer_id,
            conversation_history=history,
        )
        response = result.response
        message = {"role": "assistant", "content": response}
        if result.auth_challenge:
            message["auth_challenge"] = result.auth_challenge
        st.session_state.messages.append(message)
        return
    else:
        response = "Service unavailable. Please try again."

    st.session_state.messages.append({"role": "assistant", "content": response})


def _handle_order_history_prompt(tools: MeridianTools) -> str:
    if not st.session_state.customer_id:
        return "I can show your order history after secure sign-in."

    raw_orders = tools.list_orders(st.session_state.customer_id)
    orders = parse_orders(raw_orders)
    if not orders:
        return "I could not find any orders for your account."

    lines = ["Here are your recent orders:"]
    for order in orders[:5]:
        lines.append(
            f"- `{order.order_id}` - {order.status.title()} - {order.payment.title()} - {order.total} - {order.created}"
        )
    lines.append("\nOpen the Orders tab to view details for any order.")
    return "\n".join(lines)


def _execute_add_to_cart(sku: str, qty: int, tools: MeridianTools) -> str:
    try:
        product_text = tools.get_product(sku)
        products = parse_products(product_text)
        if not products:
            return f"I couldn't find a product with SKU **{sku}**. Please double-check the code."
        product = products[0]
        st.session_state.last_product = _product_to_dict(product)
        if product.stock <= 0:
            return f"**{product.name}** is currently out of stock and cannot be added to your cart."
        qty = min(qty, product.stock)
        _add_to_cart(product, qty)
        return f"Added **{qty} x {product.name}** to your cart. Open the Cart tab to review and checkout."
    except Exception as exc:
        return f"I had trouble looking up that product: {exc}"


def _execute_add_last_product_to_cart(qty: int) -> str:
    product_data = st.session_state.get("last_product")
    if not product_data:
        return "I am not sure which product you mean. Please mention the product name or SKU."

    product = _product_from_dict(product_data)
    if product.stock <= 0:
        return f"**{product.name}** is currently out of stock and cannot be added to your cart."

    _add_to_cart(product, qty)
    return f"Added **{qty} x {product.name}** to your cart. Open the Cart tab to review and checkout."


def _render_chat_product_actions(
    product: Product,
    message_index: int,
    product_index: int | None = None,
) -> None:
    key_suffix = f"{message_index}_{product_index if product_index is not None else product.sku}_{product.sku}"
    add_col, detail_col = st.columns(2)
    if product.sku in st.session_state.cart:
        if add_col.button("In cart", key=f"chat_in_cart_{key_suffix}", disabled=True, use_container_width=True):
            pass
    elif add_col.button("Add to cart", key=f"chat_add_{key_suffix}", use_container_width=True):
        _add_to_cart(product, 1)
        st.session_state.last_product = _product_to_dict(product)
        st.toast(f"Added {product.name} to cart.")
        st.rerun()

    if detail_col.button("View details", key=f"chat_detail_{key_suffix}", use_container_width=True):
        st.session_state.last_product = _product_to_dict(product)
        _product_detail_dialog(product.sku)


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

def _render_header(ok: bool, tools: MeridianTools | None) -> None:
    left, right = st.columns([0.65, 0.35], vertical_alignment="center")

    with left:
        st.markdown(
            '<h1 class="brand-wordmark">Meridian</h1>'
            '<p class="brand-tagline">Premium electronics, expertly curated.</p>',
            unsafe_allow_html=True,
        )

    with right:
        cols = st.columns([0.45, 0.3, 0.25], vertical_alignment="center")

        # Cart count
        count = _cart_count()
        cols[0].markdown(
            f'<p class="header-cart">{count} item{"s" if count != 1 else ""} in cart</p>',
            unsafe_allow_html=True,
        )

        if st.session_state.customer_id:
            cols[1].markdown('<p class="auth-badge">Signed in</p>', unsafe_allow_html=True)
            if cols[2].button("Sign out", key="signout_btn"):
                token = st.query_params.get("msid")
                if token:
                    AUTH_SESSIONS.pop(token, None)
                    st.query_params.pop("msid", None)
                st.session_state.customer_id = None
                st.session_state.customer_email = None
                st.session_state.customer_profile = None
                st.rerun()
        else:
            if cols[2].button("Sign in", type="primary", key="signin_btn", disabled=not ok):
                _open_sign_in_dialog(tools)

    st.divider()


@st.dialog("Sign in to Meridian")
def _open_sign_in_dialog(tools: MeridianTools | None) -> None:
    st.caption("Enter your account email and 4-digit PIN.")
    email = st.text_input("Email address", placeholder="you@example.com")
    pin = st.text_input("PIN", type="password", max_chars=4, placeholder="1234")

    if st.button("Sign in", type="primary"):
        if not is_valid_email(email):
            _notice("Please enter a valid email address.", "warning")
            return
        if not is_valid_pin(pin):
            _notice("PIN must be exactly 4 digits.", "warning")
            return
        if not tools:
            st.error("Service unavailable.")
            return
        try:
            with st.spinner("Signing you in securely..."):
                result = tools.verify_customer_pin(email, pin)
            _apply_auth_result(_extract_customer_id(result), email, result)
            _notice("Welcome back.", "success")
            st.rerun()
        except Exception as exc:
            _notice(f"Sign-in failed: {exc}", "error")


def _render_chat_auth_prompt(index: int, tools: MeridianTools) -> None:
    message = st.session_state.messages[index]
    if st.session_state.customer_id:
        _notice(f"Signed in as {_mask_email(st.session_state.customer_email or '')}.", "success")
        return

    if message.get("auth_challenge"):
        _render_auth_challenge_widget(message["auth_challenge"], tools, f"chat_auth_{index}")
        return

    if not message.get("auth_email_entry") and not message.get("auth_challenge"):
        st.button(
            "Sign in securely",
            type="primary",
            key=f"chat_auth_start_{index}",
            on_click=_start_chat_auth_email_entry,
            args=(index,),
        )
        return

    if message.get("auth_email_entry") and not message.get("auth_challenge"):
        if message.get("auth_error"):
            _notice(str(message["auth_error"]), "warning")
        email = st.text_input(
            "Email address",
            placeholder="you@example.com",
            key=f"chat_auth_email_{index}",
        )
        st.button(
            "Continue",
            type="primary",
            key=f"chat_auth_email_continue_{index}",
            on_click=_continue_chat_auth_flow,
            args=(index, f"chat_auth_email_{index}"),
        )


def _active_chat_auth_index() -> int | None:
    if st.session_state.customer_id:
        return None
    for index in range(len(st.session_state.messages) - 1, -1, -1):
        message = st.session_state.messages[index]
        if message.get("role") == "assistant" and (
            message.get("auth_prompt") or message.get("auth_challenge") or message.get("auth_email_entry")
        ):
            return index
    return None


def _start_chat_auth_email_entry(index: int) -> None:
    messages = list(st.session_state.messages)
    messages[index] = {**messages[index], "auth_email_entry": True}
    st.session_state.messages = messages


def _continue_chat_auth_flow(index: int, email_key: str) -> None:
    email = str(st.session_state.get(email_key, "")).strip().lower()
    messages = list(st.session_state.messages)
    message = dict(messages[index])
    if not is_valid_email(email):
        message["auth_error"] = "Please enter a valid email address."
        messages[index] = message
        st.session_state.messages = messages
        return

    challenge = initiate_auth_flow(email)
    message.pop("auth_email_entry", None)
    message.pop("auth_error", None)
    message["auth_challenge"] = {
        "auth_session_token": challenge.session_token,
        "email": challenge.email,
        "post_auth_prompt": message.get("post_auth_prompt", ""),
    }
    messages[index] = message
    st.session_state.messages = messages


def _render_auth_challenge_widget(
    challenge: dict[str, str],
    tools: MeridianTools | None,
    key_prefix: str,
) -> None:
    session_token = challenge.get("auth_session_token", "")
    email = challenge.get("email", "")

    if st.session_state.customer_id:
        _notice(f"Signed in as {_mask_email(st.session_state.customer_email or email)}.", "success")
        return

    if not tools:
        _notice("Service unavailable.", "error")
        return

    if not session_token or not has_pending_challenge(session_token):
        _notice("This sign-in field has expired. Ask me to sign you in again.", "warning")
        return

    st.markdown(
        f'<div class="secure-auth-box"><p>Secure PIN entry for <b>{_mask_email(email)}</b></p></div>',
        unsafe_allow_html=True,
    )
    pin = st.text_input(
        "PIN",
        type="password",
        max_chars=4,
        placeholder="4-digit PIN",
        key=f"{key_prefix}_pin_{session_token}",
    )

    if st.button("Complete secure sign-in", type="primary", key=f"{key_prefix}_submit_{session_token}"):
        if not is_valid_pin(pin):
            _notice("PIN must be exactly 4 digits.", "warning")
            return
        with st.spinner("Signing you in securely..."):
            result = complete_auth_flow(session_token, pin, tools.verify_customer_pin)
        if not result.success:
            _notice("Sign-in failed. Please check the PIN or start a new sign-in.", "error")
            return
        _apply_auth_result(result.customer_id or "", result.customer_email or email, result.customer_profile or "")
        if key_prefix.startswith("chat_auth_"):
            _complete_chat_auth_followup(challenge, tools)
            st.rerun()
        _notice("Welcome back.", "success")
        st.rerun()


def _complete_chat_auth_followup(challenge: dict[str, str], tools: MeridianTools) -> None:
    _clear_chat_auth_state()
    post_auth_prompt = str(challenge.get("post_auth_prompt", "")).strip()
    if post_auth_prompt:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": _run_post_auth_prompt(post_auth_prompt, tools),
            }
        )
        return

    st.session_state.messages.append(
        {
            "role": "assistant",
            "content": "You're signed in. Here are a few things I can help with now:",
            "signed_in_suggestions": True,
        }
    )


def _clear_chat_auth_state() -> None:
    messages = []
    for msg in st.session_state.messages:
        if not isinstance(msg, dict):
            messages.append(msg)
            continue
        cleaned = dict(msg)
        for key in ("auth_prompt", "auth_email_entry", "auth_challenge", "auth_error", "post_auth_prompt"):
            cleaned.pop(key, None)
        messages.append(cleaned)
    st.session_state.messages = messages


def _run_post_auth_prompt(prompt: str, tools: MeridianTools) -> str:
    lowered = prompt.lower()
    if _is_order_history_prompt(prompt) or "order" in lowered or "shipment" in lowered:
        return _handle_order_history_prompt(tools)
    if "profile" in lowered or "account" in lowered:
        return tools.get_customer(st.session_state.customer_id)
    if "checkout" in lowered:
        return "You're signed in. Open the Cart tab to review and place your order."
    return "You're signed in. What would you like to do next?"


def _render_signed_in_suggestions(index: int) -> None:
    suggestions = [
        ("My orders", "Show my recent orders"),
        ("My profile", "Show my account profile"),
        ("Checkout", "Help me checkout"),
        ("Find accessories", "Show me accessories"),
    ]
    for label, prompt in suggestions:
        if st.button(label, key=f"signed_in_sug_{index}_{label}", use_container_width=True):
            with st.spinner("Meridian Concierge is checking live account data..."):
                _handle_concierge_message(
                    prompt,
                    st.session_state.get("_tools"),
                    st.session_state.get("_chatbot"),
                )
            st.rerun()


def _apply_auth_result(customer_id: str, email: str, profile: str) -> None:
    st.session_state.customer_id = customer_id
    st.session_state.customer_email = email
    st.session_state.customer_profile = profile
    token = secrets.token_urlsafe(24)
    AUTH_SESSIONS[token] = {
        "customer_id": customer_id,
        "customer_email": email,
        "customer_profile": profile,
    }
    st.query_params["msid"] = token


# ---------------------------------------------------------------------------
# Shop tab
# ---------------------------------------------------------------------------

def _render_shop(tools: MeridianTools) -> None:
    st.markdown('<h2 class="section-title">Browse Products</h2>', unsafe_allow_html=True)

    search_col, cat_col = st.columns([0.68, 0.32])
    query = search_col.text_input(
        "Search",
        placeholder="Search monitors, keyboards, printers, routers...",
        label_visibility="collapsed",
        key="shop_search",
    )
    category = cat_col.selectbox(
        "Category",
        CATEGORIES,
        label_visibility="collapsed",
        key="shop_category",
    )

    with st.spinner("Loading products from Meridian catalog..."):
        if query.strip():
            raw = tools.search_products(query.strip())
        else:
            raw = tools.list_products(
                category=None if category == "All" else category,
                is_active=True,
            )

    products = parse_products(raw)
    if not products:
        _notice("No products matched your search. Try a different term or browse all categories.", "info")
        return

    st.markdown(
        f'<p class="result-count">{len(products)} product{"s" if len(products) != 1 else ""} found</p>',
        unsafe_allow_html=True,
    )

    for row_start in range(0, min(len(products), 24), 3):
        cols = st.columns(3, gap="medium")
        for col, product in zip(cols, products[row_start : row_start + 3]):
            with col:
                _render_product_card(product)


def _render_product_card(product: Product) -> None:
    in_stock = product.stock > 0
    stock_class = "stock-in" if in_stock else "stock-out"
    stock_label = f"In stock - {product.stock} available" if in_stock else "Out of stock"

    st.markdown(
        f"""
        <div class="product-card">
          <p class="product-kicker">{product.category.upper()} &nbsp;-&nbsp; {product.sku}</p>
          <p class="product-title">{product.name}</p>
          <p class="product-price">${product.price:,.2f}</p>
          <p class="{stock_class}">{stock_label}</p>
          <p class="detail-hint">Open product details below</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("View details", key=f"dtl_{product.sku}", use_container_width=True):
        _product_detail_dialog(product.sku)

    if in_stock:
        if product.sku in st.session_state.cart:
            st.markdown('<p class="in-cart-label">In cart</p>', unsafe_allow_html=True)
            _render_cart_quantity_controls(product)
        else:
            minus_col, qty_col, plus_col, add_col = st.columns(
                [0.14, 0.18, 0.14, 0.54],
                gap="small",
            )
            qty_key = f"qty_{product.sku}"
            qty = _quantity_value(qty_key, product.stock)
            if minus_col.button("−", key=f"{qty_key}_minus", disabled=qty <= 1, use_container_width=True):
                st.session_state[qty_key] = max(1, qty - 1)
                st.rerun()
            qty_col.markdown(f'<div class="qty-pill">{qty}</div>', unsafe_allow_html=True)
            if plus_col.button("＋", key=f"{qty_key}_plus", disabled=qty >= product.stock, use_container_width=True):
                st.session_state[qty_key] = min(product.stock, qty + 1)
                st.rerun()
            if add_col.button("Add to cart", key=f"add_{product.sku}", use_container_width=True):
                _add_to_cart(product, int(qty))
                st.session_state[qty_key] = 1
                st.toast(f"Added {product.name} to cart.")
                st.rerun()
    else:
        st.button("Out of stock", key=f"add_{product.sku}", disabled=True, use_container_width=True)


# ---------------------------------------------------------------------------
# Cart tab
# ---------------------------------------------------------------------------

def _render_cart(tools: MeridianTools) -> None:
    st.markdown('<h2 class="section-title">Your Cart</h2>', unsafe_allow_html=True)
    cart = st.session_state.cart

    if not cart:
        st.markdown(
            '<p class="empty-state">Your cart is empty.<br>Browse the Shop tab to find products you love.</p>',
            unsafe_allow_html=True,
        )
        return

    total = 0.0
    for sku, item in list(cart.items()):
        subtotal = item["price"] * item["quantity"]
        total += subtotal
        st.markdown(
            f"""
            <div class="cart-item-card">
                <div>
                    <p class="cart-item-title">{item['name']}</p>
                    <p class="cart-item-meta">{sku} · ${item['price']:,.2f} each</p>
                </div>
                <div class="cart-item-subtotal">
                    <span>Subtotal</span>
                    <strong>${subtotal:,.2f}</strong>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        controls = st.columns([0.08, 0.10, 0.08, 0.52, 0.16], vertical_alignment="center")
        if controls[0].button("−", key=f"cart_tab_dec_{sku}", use_container_width=True):
            _decrement_cart(sku)
            st.rerun()
        controls[1].markdown(f'<div class="qty-pill cart-qty-pill">{cart[sku]["quantity"]}</div>', unsafe_allow_html=True)
        if controls[2].button(
            "＋",
            key=f"cart_tab_inc_{sku}",
            disabled=cart[sku]["quantity"] >= cart[sku]["stock"],
            use_container_width=True,
        ):
            _increment_cart(sku)
            st.rerun()
        controls[3].markdown('<div class="cart-control-spacer"></div>', unsafe_allow_html=True)
        if controls[4].button("Remove", key=f"rm_{sku}", use_container_width=True):
            del cart[sku]
            _persist_cart()
            st.rerun()

    st.divider()
    st.markdown(
        f'<p class="cart-total">Total &nbsp;&nbsp;<span class="cart-total-price">${total:,.2f}</span></p>',
        unsafe_allow_html=True,
    )

    if not st.session_state.customer_id:
        _notice("Sign in to securely attach this order to your account before checking out.", "info")
        return

    st.caption("Orders are submitted with pending payment status for processing.")
    confirmed = st.checkbox("I've reviewed my cart and would like to place this order.")
    if st.button("Place order", type="primary", disabled=not confirmed):
        _submit_order(tools)


def _submit_order(tools: MeridianTools) -> None:
    cart = st.session_state.cart
    items = [
        {
            "sku": sku,
            "quantity": item["quantity"],
            "unit_price": f"{item['price']:.2f}",
            "currency": "USD",
        }
        for sku, item in cart.items()
    ]
    try:
        with st.spinner("Submitting your order securely..."):
            result = tools.create_order(st.session_state.customer_id, items)
        st.session_state.cart = {}
        _persist_cart()
        _notice("Your order has been submitted successfully.", "success")
        with st.expander("Order confirmation"):
            st.code(result)
    except Exception as exc:
        _notice(f"We could not place the order: {exc}", "error")


# ---------------------------------------------------------------------------
# Orders tab
# ---------------------------------------------------------------------------

def _render_orders(tools: MeridianTools) -> None:
    st.markdown('<h2 class="section-title">Order History</h2>', unsafe_allow_html=True)

    if not st.session_state.customer_id:
        _notice("Sign in to view your order history and track your purchases.", "info")
        return

    try:
        with st.spinner("Loading your order history..."):
            raw_orders = tools.list_orders(st.session_state.customer_id)
            orders = parse_orders(raw_orders)
    except Exception as exc:
        _notice(f"We could not load your orders: {exc}", "error")
        return

    if not orders:
        st.markdown(
            '<p class="empty-state">No orders found for this account.</p>',
            unsafe_allow_html=True,
        )
        return

    for order in orders[:20]:
        status_color = {
            "delivered": _GREEN,
            "shipped": _GOLD,
            "confirmed": "#1D4ED8",
            "pending": _MUTED,
            "cancelled": _RED,
        }.get(order.status.lower(), _MUTED)

        c = st.columns([0.40, 0.16, 0.16, 0.16, 0.12], vertical_alignment="center")
        c[0].markdown(f"**{order.order_id[:8]}...**  \n`{order.order_id}`")
        c[1].markdown(
            f'<span style="color:{status_color};font-weight:600">{order.status.title()}</span>',
            unsafe_allow_html=True,
        )
        c[2].markdown(order.payment.title())
        c[3].markdown(f"**{order.total}**")
        if c[4].button("Details", key=f"det_{order.order_id}"):
            st.session_state.order_detail_id = (
                None if st.session_state.order_detail_id == order.order_id else order.order_id
            )

    if st.session_state.order_detail_id:
        st.divider()
        st.markdown("**Order details**")
        try:
            with st.spinner("Loading order details..."):
                st.code(tools.get_order(st.session_state.order_detail_id))
        except Exception as exc:
            _notice(f"Could not load order: {exc}", "error")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _add_to_cart(product: Product, quantity: int) -> None:
    cart = st.session_state.cart
    if product.sku not in cart:
        cart[product.sku] = {
            "name": product.name,
            "category": product.category,
            "price": product.price,
            "stock": product.stock,
            "quantity": 0,
        }
    cart[product.sku]["quantity"] = min(
        cart[product.sku]["quantity"] + quantity,
        product.stock,
    )
    _persist_cart()


def _render_cart_quantity_controls(product: Product) -> None:
    quantity = _cart_quantity(product.sku)
    minus_col, qty_col, plus_col = st.columns([0.22, 0.56, 0.22], gap="small")

    if minus_col.button("−", key=f"cart_dec_{product.sku}", use_container_width=True):
        _decrement_cart(product.sku)
        st.rerun()

    qty_col.markdown(f'<div class="qty-pill">{quantity}</div>', unsafe_allow_html=True)

    if plus_col.button(
        "＋",
        key=f"cart_inc_{product.sku}",
        disabled=quantity >= product.stock,
        use_container_width=True,
    ):
        _increment_cart(product.sku)
        st.rerun()


def _cart_quantity(sku: str) -> int:
    item = st.session_state.cart.get(sku)
    return int(item["quantity"]) if item else 0


def _increment_cart(sku: str) -> None:
    item = st.session_state.cart.get(sku)
    if not item:
        return
    item["quantity"] = min(int(item["quantity"]) + 1, int(item["stock"]))
    _persist_cart()


def _decrement_cart(sku: str) -> None:
    item = st.session_state.cart.get(sku)
    if not item:
        return
    new_quantity = int(item["quantity"]) - 1
    if new_quantity < 1:
        del st.session_state.cart[sku]
    else:
        item["quantity"] = new_quantity
    _persist_cart()


def _persist_cart() -> None:
    cart = st.session_state.get("cart", {})
    if not cart:
        st.query_params.pop("cart", None)
        return

    safe_cart = {
        sku: {
            "name": str(item["name"]),
            "category": str(item["category"]),
            "price": float(item["price"]),
            "stock": int(item["stock"]),
            "quantity": int(item["quantity"]),
        }
        for sku, item in cart.items()
        if int(item.get("quantity", 0)) > 0
    }
    st.query_params["cart"] = quote(json.dumps(safe_cart, separators=(",", ":")))


def _cart_from_query_param() -> dict[str, dict[str, Any]]:
    raw_cart = st.query_params.get("cart")
    if not raw_cart:
        return {}

    try:
        parsed = json.loads(unquote(raw_cart))
    except (json.JSONDecodeError, TypeError):
        return {}

    if not isinstance(parsed, dict):
        return {}

    restored = {}
    for sku, item in parsed.items():
        if not isinstance(item, dict):
            continue
        try:
            quantity = max(1, int(item["quantity"]))
            stock = max(1, int(item["stock"]))
            restored[str(sku)] = {
                "name": str(item["name"]),
                "category": str(item["category"]),
                "price": float(item["price"]),
                "stock": stock,
                "quantity": min(quantity, stock),
            }
        except (KeyError, TypeError, ValueError):
            continue
    return restored


def _quantity_value(key: str, max_value: int) -> int:
    if key not in st.session_state:
        st.session_state[key] = 1

    current = max(1, min(int(st.session_state[key]), max_value))
    st.session_state[key] = current
    return current


def _add_to_cart_and_toast(product: Product, quantity: int) -> None:
    """on_click callback: runs before rerender so the tab label updates correctly."""
    _add_to_cart(product, quantity)
    st.toast(f"Added {product.name} to cart.")


def _cart_count() -> int:
    return len(st.session_state.get("cart", {}))


def _product_to_dict(product: Product) -> dict[str, Any]:
    return {
        "sku": product.sku,
        "name": product.name,
        "category": product.category,
        "price": product.price,
        "stock": product.stock,
    }


def _product_from_dict(data: dict[str, Any]) -> Product:
    return Product(
        sku=str(data["sku"]),
        name=str(data["name"]),
        category=str(data["category"]),
        price=float(data["price"]),
        stock=int(data["stock"]),
    )


def _notice(text: str, kind: str = "info") -> None:
    """Render a notice box with guaranteed text visibility (no CSS specificity fights)."""
    styles = {
        "info":    ("background:#EFF6FF;border-left:3px solid #3B82F6;color:#1E3A5F"),
        "warning": ("background:#FFFBEB;border-left:3px solid #F59E0B;color:#78350F"),
        "success": ("background:#F0FDF4;border-left:3px solid #22C55E;color:#14532D"),
        "error":   ("background:#FEF2F2;border-left:3px solid #EF4444;color:#7F1D1D"),
    }
    style = styles.get(kind, styles["info"])
    st.markdown(
        f'<div style="{style};border-radius:6px;padding:12px 16px;'
        f'font-size:0.88rem;line-height:1.5;margin:8px 0">{text}</div>',
        unsafe_allow_html=True,
    )


def _extract_customer_id(result: str) -> str:
    return extract_customer_id(result)


def _looks_like_pin_submission(prompt: str) -> bool:
    if st.session_state.customer_id:
        return False
    lowered = prompt.lower()
    has_pending_auth = any(
        bool(msg.get("auth_challenge") or msg.get("auth_email_entry") or msg.get("auth_prompt"))
        for msg in st.session_state.get("messages", [])
    )
    if has_pending_auth and re.fullmatch(r"\D*\d{4}\D*", prompt.strip()):
        return True
    return bool(re.search(r"\bpin\b", lowered) and re.search(r"\b\d{4}\b", prompt))


def _mask_email(email: str) -> str:
    if "@" not in email:
        return "****"
    local, domain = email.split("@", 1)
    masked = local[:2] + "***" if len(local) > 2 else "***"
    return f"{masked}@{domain}"


def _parse_add_to_cart_intent(prompt: str) -> tuple[str | None, int]:
    """Return (sku, quantity) if the prompt is clearly an add-to-cart request."""
    sku_match = re.search(r"\b([A-Z]{3}-\d{4})\b", prompt.upper())
    if not sku_match:
        return None, 0
    lowered = prompt.lower()
    if not any(w in lowered for w in ["add", "put", "cart", "buy", "order"]):
        return None, 0
    sku = sku_match.group(1)
    qty_match = re.search(r"\b(\d+)\b", re.sub(r"\b[A-Z]{3}-\d{4}\b", "", prompt.upper()))
    qty = max(1, int(qty_match.group(1))) if qty_match else 1
    return sku, qty


def _is_named_add_to_cart(prompt: str) -> bool:
    lowered = prompt.lower()
    return (
        any(word in lowered for word in ["add", "put", "buy"])
        and "cart" in lowered
        and not any(word in lowered for word in [" it ", " that ", " this "])
    )


def _is_pronoun_add_to_cart(prompt: str) -> bool:
    lowered = prompt.lower()
    return (
        any(word in lowered for word in ["add", "put", "buy"])
        and "cart" in lowered
        and any(word in lowered for word in ["it", "that", "this"])
    )


def _is_product_detail_prompt(prompt: str) -> bool:
    lowered = prompt.lower()
    return "order" not in lowered and any(
        phrase in lowered for phrase in ["tell me about", "details", "detail", "more about"]
    )


def _is_product_search_prompt(prompt: str) -> bool:
    lowered = prompt.lower()
    if any(word in lowered for word in ["order history", "my orders", "checkout"]):
        return False
    return any(
        word in lowered
        for word in [
            "show me",
            "search",
            "find",
            "do you have",
            "available",
            "in stock",
            "what keyboards",
            "what monitors",
            "what printers",
            "what networking",
        ]
    )


def _is_order_history_prompt(prompt: str) -> bool:
    lowered = prompt.lower()
    return "order" in lowered and any(
        phrase in lowered
        for phrase in ["recent", "history", "past", "previous", "show", "list", "my"]
    )


def _requires_chat_auth(prompt: str) -> bool:
    lowered = prompt.lower()
    sign_in_intent = any(
        phrase in lowered
        for phrase in [
            "sign in",
            "signin",
            "log in",
            "login",
            "authenticate",
            "my account",
            "my profile",
        ]
    )
    protected_request = any(
        word in lowered
        for word in ["order", "orders", "history", "purchase", "shipment", "checkout"]
    )
    return sign_in_intent or protected_request


def _is_auth_only_action_prompt(prompt: str) -> bool:
    lowered = prompt.lower()
    return any(
        word in lowered
        for word in ["order", "orders", "history", "purchase", "shipment", "checkout", "profile", "account"]
    )


def _handle_product_search_prompt(prompt: str, tools: MeridianTools) -> tuple[str, list[Product]]:
    query = _search_query_from_prompt(prompt)
    category = _category_from_query(query)
    if category:
        raw = tools.list_products(category=category, is_active=True)
    else:
        raw = tools.search_products(query)
    products = parse_products(raw)

    if not products:
        st.session_state.shop_search = ""
        if category:
            st.session_state.shop_category = category
        st.session_state.last_products = []
        return (
            f"I could not find products matching **{query}**. I cleared the Shop search so you can browse everything.",
            [],
        )

    if category:
        st.session_state.shop_search = ""
        st.session_state.shop_category = category
    else:
        st.session_state.shop_search = query
    st.session_state.last_product = _product_to_dict(products[0])
    st.session_state.last_products = [_product_to_dict(product) for product in products[:8]]
    return (
        f"I found {len(products)} matching product{'s' if len(products) != 1 else ''} "
        f"and updated the Shop tab {'category' if category else 'search'} to **{category or query}**. "
        "You can add any of these directly from here.",
        products[:8],
    )


def _handle_product_detail_prompt(
    prompt: str,
    tools: MeridianTools,
) -> tuple[str, Product | None, list[Product]]:
    product = _resolve_product_from_prompt(prompt, tools)
    if not product:
        candidates = _candidate_products_from_prompt(prompt, tools)
        if candidates:
            st.session_state.last_products = [_product_to_dict(item) for item in candidates[:5]]
            st.session_state.shop_search = _search_query_from_prompt(prompt)
            return (
                "I could not find an exact match. Did you mean one of these?",
                None,
                candidates[:5],
            )

        st.session_state.shop_search = ""
        st.session_state.last_products = []
        return (
            "I could not find that product. I cleared the Shop search so you can browse the catalog.",
            None,
            [],
        )

    st.session_state.shop_search = product.name
    return _product_detail_text(product), product, []


def _product_detail_text(product: Product) -> str:
    return (
        f"**{product.name}** is available as SKU `{product.sku}`.\n\n"
        f"- Category: {product.category}\n"
        f"- Price: ${product.price:,.2f}\n"
        f"- Stock: {product.stock} units\n\n"
        "You can add it to your cart from here or from the Shop tab."
    )


def _resolve_product_from_prompt(prompt: str, tools: MeridianTools) -> Product | None:
    sku_match = re.search(r"\b([A-Z]{3}-\d{4})\b", prompt.upper())
    if sku_match:
        products = parse_products(tools.get_product(sku_match.group(1)))
        return products[0] if products else None

    product_from_history = _resolve_from_last_products(prompt)
    if product_from_history:
        return product_from_history

    for query in _product_query_candidates(prompt):
        products = parse_products(tools.search_products(query))
        if products:
            exact = _best_name_match(query, products)
            return exact or products[0]
    return None


def _resolve_from_last_products(prompt: str) -> Product | None:
    products = [_product_from_dict(item) for item in st.session_state.get("last_products", [])]
    if not products:
        return None

    model_match = re.search(r"\bmodel\s+([a-z])\b", prompt, flags=re.IGNORECASE)
    if model_match:
        model_letter = model_match.group(1).upper()
        for product in products:
            if f"MODEL {model_letter}" in product.name.upper():
                return product

    normalized_prompt = _normalize_text(prompt)
    best_product = None
    best_score = 0.0
    for product in products:
        score = _similarity(normalized_prompt, _normalize_text(product.name))
        if score > best_score:
            best_product = product
            best_score = score

    return best_product if best_score >= 0.45 else None


def _candidate_products_from_prompt(prompt: str, tools: MeridianTools) -> list[Product]:
    history_products = [_product_from_dict(item) for item in st.session_state.get("last_products", [])]
    if history_products:
        model_match = re.search(r"\bmodel\s+([a-z])\b", prompt, flags=re.IGNORECASE)
        if model_match:
            model_letter = model_match.group(1).upper()
            matches = [product for product in history_products if f"MODEL {model_letter}" in product.name.upper()]
            if matches:
                return matches

    for query in _product_query_candidates(prompt):
        products = parse_products(tools.search_products(query))
        if products:
            return products[:5]
    return history_products[:5]


def _product_query_candidates(prompt: str) -> list[str]:
    cleaned = re.sub(
        r"\b(add|put|buy|tell me about|details? for|details? of|more about|to|my|cart|please)\b",
        " ",
        prompt,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")

    candidates = [cleaned]
    model_match = re.search(r"(.+?)\s+model\s+([a-z])\b", cleaned, flags=re.IGNORECASE)
    if model_match:
        candidates.insert(0, f"{model_match.group(1).strip()} - Model {model_match.group(2).upper()}")

    for keyword in ["laptop", "keyboard", "monitor", "printer", "router", "networking", "mouse", "cable"]:
        if keyword in cleaned.lower():
            candidates.append(keyword)

    unique = []
    for candidate in candidates:
        if candidate and candidate.lower() not in [item.lower() for item in unique]:
            unique.append(candidate)
    return unique


def _best_name_match(query: str, products: list[Product]) -> Product | None:
    normalized_query = _normalize_text(query)
    best_product = None
    best_score = 0.0
    for product in products:
        normalized_name = _normalize_text(product.name)
        if normalized_query == normalized_name:
            return product
        score = _similarity(normalized_query, normalized_name)
        if score > best_score:
            best_product = product
            best_score = score
    return best_product if best_score >= 0.72 else None


def _normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _similarity(left: str, right: str) -> float:
    left_words = set(left.split())
    right_words = set(right.split())
    if not left_words or not right_words:
        return 0.0
    overlap = len(left_words & right_words) / max(len(left_words), len(right_words))
    substring_bonus = 0.25 if left in right or right in left else 0.0
    return min(1.0, overlap + substring_bonus)


def _search_query_from_prompt(prompt: str) -> str:
    lowered = prompt.lower()
    phrase_map = {
        "4k": "4K monitor",
        "wireless keyboard": "Wireless Keyboard",
        "mechanical keyboard": "Mechanical Keyboard",
        "keyboard": "keyboard",
        "monitor": "monitor",
        "printer": "printer",
        "networking": "Networking",
        "network": "Networking",
        "router": "router",
        "laptop": "laptop",
        "mouse": "mouse",
    }
    for needle, query in phrase_map.items():
        if needle in lowered:
            return query
    return re.sub(r"\s+", " ", prompt).strip()


def _category_from_query(query: str) -> str | None:
    normalized = query.strip().lower()
    category_map = {
        "computer": "Computers",
        "computers": "Computers",
        "monitor": "Monitors",
        "monitors": "Monitors",
        "printer": "Printers",
        "printers": "Printers",
        "network": "Networking",
        "networking": "Networking",
        "accessory": "Accessories",
        "accessories": "Accessories",
    }
    return category_map.get(normalized)


def _quantity_from_prompt(prompt: str) -> int:
    cleaned = re.sub(r"\b[A-Z]{3}-\d{4}\b", "", prompt.upper())
    match = re.search(r"\b(\d+)\b", cleaned)
    return max(1, int(match.group(1))) if match else 1


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

def _apply_styles() -> None:
    st.markdown(
        f"""
        <style>
        /* Global */
        #MainMenu, footer, header {{visibility: hidden;}}
        .stApp {{background-color: {_PAGE_BG} !important;}}
        .main .block-container {{padding: 2rem 2.5rem 3rem; max-width: 1240px;}}

        /* Sidebar */
        [data-testid="stSidebar"] {{
            background-color: {_CARD_BG} !important;
            border-right: 1px solid {_BORDER};
        }}
        [data-testid="stSidebar"] .block-container {{padding: 1.75rem 1.25rem 1rem;}}

        /* Concierge sidebar text */
        .concierge-label {{
            font-size: 0.70rem !important;
            font-weight: 700 !important;
            letter-spacing: 0.14em;
            color: {_MUTED} !important;
            margin: 0 0 4px;
        }}
        .concierge-user {{
            font-size: 0.76rem !important;
            color: {_GREEN} !important;
            font-weight: 500;
            margin: 0 0 2px;
        }}
        .concierge-welcome {{
            font-size: 0.88rem !important;
            color: {_MUTED} !important;
            line-height: 1.65;
            padding: 8px 0 14px;
        }}
        .secure-auth-box {{
            background: #F8FAFC;
            border: 1px solid {_BORDER};
            border-left: 3px solid {_GOLD};
            border-radius: 8px;
            margin: 10px 0 8px;
            padding: 10px 12px;
        }}
        .secure-auth-box p {{
            color: {_DARK} !important;
            font-size: 0.82rem !important;
            line-height: 1.45;
            margin: 0 !important;
        }}

        /* Brand header */
        .brand-wordmark {{
            font-size: 2.5rem !important;
            font-weight: 700 !important;
            letter-spacing: -0.03em;
            color: {_DARK} !important;
            margin: 0;
            line-height: 1;
        }}
        .brand-tagline {{
            font-size: 0.85rem !important;
            color: {_MUTED} !important;
            margin: 4px 0 0;
        }}
        .header-cart {{
            font-size: 0.82rem !important;
            color: {_DARK} !important;
            font-weight: 500;
            margin: 0;
        }}
        .auth-badge {{
            font-size: 0.78rem !important;
            color: {_GREEN} !important;
            font-weight: 600;
            margin: 0;
        }}

        /* Section headings */
        .section-title {{
            font-size: 1.35rem !important;
            font-weight: 700 !important;
            color: {_DARK} !important;
            letter-spacing: -0.02em;
            margin: 0 0 1.25rem;
        }}
        .result-count {{font-size: 0.78rem !important; color: {_MUTED} !important; margin: -0.5rem 0 1rem;}}
        .empty-state {{font-size: 0.92rem !important; color: {_MUTED} !important; line-height: 1.7; padding: 1rem 0;}}

        /* Product card */
        .product-card {{
            background: {_CARD_BG};
            border: 1px solid {_BORDER};
            border-radius: 12px;
            padding: 20px 18px 16px;
            min-height: 172px;
            margin-bottom: 2px;
            box-shadow: 0 1px 4px rgba(0,0,0,0.05);
        }}
        .product-kicker {{
            font-size: 0.67rem !important;
            font-weight: 600;
            letter-spacing: 0.12em;
            color: #78716C !important;
            margin: 0 0 8px;
        }}
        .product-title {{
            font-size: 0.93rem !important;
            font-weight: 600;
            color: {_DARK} !important;
            line-height: 1.35;
            min-height: 40px;
            margin: 0 0 12px;
        }}
        .product-price {{
            font-size: 1.22rem !important;
            font-weight: 700;
            color: {_GOLD} !important;
            margin: 0 0 5px;
        }}
        .stock-in  {{font-size: 0.74rem !important; font-weight: 500; color: {_GREEN} !important; margin: 0;}}
        .stock-out {{font-size: 0.74rem !important; font-weight: 500; color: {_RED}   !important; margin: 0;}}
        .in-cart-label {{
            color: {_GREEN} !important;
            font-size: 0.76rem !important;
            font-weight: 700;
            margin: 8px 0 4px;
        }}
        .detail-hint {{
            border-top: 1px solid {_BORDER};
            color: {_MUTED} !important;
            font-size: 0.72rem !important;
            margin: 12px 0 0;
            padding-top: 10px;
        }}
        .qty-pill {{
            background: #FFFFFF;
            border: 1px solid #A8A29E;
            border-radius: 8px;
            color: {_DARK} !important;
            font-size: 0.86rem;
            font-weight: 650;
            height: 38px;
            line-height: 36px;
            text-align: center;
            width: 100%;
        }}

        /* Cart items */
        .cart-item-card {{
            align-items: center;
            background: {_CARD_BG};
            border: 1px solid {_BORDER};
            border-radius: 12px;
            display: grid;
            gap: 16px;
            grid-template-columns: minmax(0, 1fr) auto;
            margin: 0 0 10px;
            padding: 18px 20px;
        }}
        .cart-item-title {{
            color: {_DARK} !important;
            font-size: 1rem !important;
            font-weight: 700 !important;
            line-height: 1.3;
            margin: 0 0 6px !important;
        }}
        .cart-item-meta {{
            color: {_MUTED} !important;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.78rem !important;
            margin: 0 !important;
        }}
        .cart-item-subtotal {{
            min-width: 140px;
            text-align: right;
        }}
        .cart-item-subtotal span {{
            color: {_MUTED} !important;
            display: block;
            font-size: 0.72rem;
            font-weight: 600;
            margin-bottom: 3px;
            text-transform: uppercase;
        }}
        .cart-item-subtotal strong {{
            color: {_DARK} !important;
            display: block;
            font-size: 1.05rem;
        }}
        .cart-qty-pill {{
            max-width: 72px;
        }}
        .cart-control-spacer {{
            height: 38px;
        }}

        /* Cart total */
        .cart-total       {{font-size: 0.95rem !important; color: {_MUTED} !important; font-weight: 500; margin: 0;}}
        .cart-total-price {{font-size: 1.4rem  !important; font-weight: 700; color: {_DARK} !important;}}

        /* Tabs */
        .stTabs [data-baseweb="tab-list"] {{
            gap: 0;
            border-bottom: 1px solid {_BORDER};
            background: transparent !important;
        }}
        .stTabs [data-baseweb="tab"] {{
            font-size: 0.88rem !important;
            font-weight: 500 !important;
            color: {_MUTED} !important;
            padding: 10px 22px !important;
            background: transparent !important;
        }}
        .stTabs [data-baseweb="tab"][aria-selected="true"] {{
            color: {_DARK} !important;
            border-bottom: 2px solid {_GOLD} !important;
        }}
        .stTabs [data-baseweb="tab-panel"] {{padding-top: 1.5rem;}}

        /* Buttons */
        div.stButton button {{
            border-radius: 8px !important;
            font-weight: 500 !important;
            font-size: 1rem !important;
            border: 1px solid #A8A29E !important;
            background-color: {_CARD_BG} !important;
            color: {_DARK} !important;
            transition: background 0.15s, border-color 0.15s;
            min-height: 38px !important;
            line-height: 1 !important;
            text-align: center !important;
        }}
        div.stButton button p {{
            line-height: 1 !important;
            margin: 0 !important;
            padding: 0 !important;
            text-align: center !important;
        }}
        div.stButton button *,
        div.stButton button p,
        div.stButton button span {{
            color: {_DARK} !important;
            opacity: 1 !important;
        }}
        div.stButton button:hover {{
            background-color: #F5F0E8 !important;
            border-color: {_GOLD} !important;
        }}
        /* Primary buttons */
        div.stButton button[data-testid="baseButton-primary"],
        div.stButton button[kind="primary"] {{
            background-color: {_GOLD} !important;
            border-color: {_GOLD} !important;
            color: #FFFFFF !important;
        }}
        div.stButton button[data-testid="baseButton-primary"] *,
        div.stButton button[kind="primary"] * {{
            color: #FFFFFF !important;
            opacity: 1 !important;
        }}
        div.stButton button[data-testid="baseButton-primary"]:hover,
        div.stButton button[kind="primary"]:hover {{
            background-color: #B8972E !important;
            border-color: #B8972E !important;
            color: #FFFFFF !important;
        }}
        /* Disabled buttons */
        div.stButton button:disabled {{
            color: #57534E !important;
            background-color: #F5F4F2 !important;
            border-color: #D6D3D1 !important;
            opacity: 1 !important;
        }}
        div.stButton button:disabled *,
        div.stButton button:disabled p,
        div.stButton button:disabled span {{
            color: #57534E !important;
            opacity: 1 !important;
        }}

        /* Chat messages */
        [data-testid="stChatMessage"] {{
            border-radius: 10px !important;
            border: 1px solid {_BORDER} !important;
            background: {_CARD_BG} !important;
            box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        }}
        /* Make sure chat text is always dark */
        [data-testid="stChatMessage"] p,
        [data-testid="stChatMessage"] span {{color: {_DARK} !important;}}

        /* Inputs */
        .stTextInput > div > div > input {{
            border-radius: 8px !important;
            background: {_CARD_BG} !important;
            color: {_DARK} !important;
            border: 1px solid #A8A29E !important;
        }}
        .stTextInput > div > div > input::placeholder {{color: #A8A29E !important;}}
        .stTextInput > div > div > input:focus {{
            border-color: {_GOLD} !important;
            box-shadow: 0 0 0 2px rgba(201,168,76,0.15) !important;
        }}

        /* Number input */
        .stNumberInput > div > div > input {{
            color: {_DARK} !important;
            background: {_CARD_BG} !important;
            border: 1px solid #A8A29E !important;
        }}

        /* Selectbox */
        .stSelectbox [data-baseweb="select"] {{
            background: {_CARD_BG} !important;
            border: 1px solid #A8A29E !important;
            border-radius: 8px !important;
        }}
        .stSelectbox [data-baseweb="select"] * {{
            color: {_DARK} !important;
            fill: {_DARK} !important;
        }}
        [data-baseweb="popover"],
        [data-baseweb="menu"],
        [role="listbox"] {{
            background: {_CARD_BG} !important;
            color: {_DARK} !important;
        }}
        [data-baseweb="menu"] li,
        [role="option"] {{
            color: {_DARK} !important;
            background: {_CARD_BG} !important;
        }}
        [data-baseweb="menu"] li:hover,
        [role="option"]:hover {{
            color: {_DARK} !important;
            background: #F5F0E8 !important;
        }}

        /* Streamlit status/spinner text */
        [data-testid="stSpinner"] *,
        [data-testid="stStatusWidget"] * {{
            color: {_DARK} !important;
        }}

        /* Captions and markdown text */
        .stMarkdown p {{color: {_DARK};}}
        [data-testid="stSidebar"] .stMarkdown p {{color: {_DARK};}}
        [data-testid="stCaption"] {{color: {_MUTED} !important;}}

        /* Divider */
        hr {{border-color: {_BORDER} !important; margin: 1.25rem 0;}}

        /* Checkbox */
        .stCheckbox span {{font-size: 0.88rem; color: {_DARK};}}

        /* Scrollable container background */
        [data-testid="stVerticalBlockBorderWrapper"] {{background: transparent !important;}}

        @media (max-width: 900px) {{
            .main .block-container {{
                padding: 1.25rem 1rem 2rem;
            }}
            [data-testid="stSidebar"] {{
                box-shadow: 0 8px 30px rgba(28, 25, 23, 0.18);
                z-index: 999;
            }}
            .brand-wordmark {{
                font-size: 2rem !important;
            }}
            .stTabs [data-baseweb="tab"] {{
                padding: 9px 12px !important;
            }}
            .product-card {{
                min-height: auto;
            }}
            .cart-item-card {{
                grid-template-columns: 1fr;
            }}
            .cart-item-subtotal {{
                min-width: 0;
                text-align: left;
            }}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )
