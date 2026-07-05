import json

from src.auth_flow import complete_auth_flow, has_pending_challenge, initiate_auth_flow
from src.chatbot import MeridianChatbot
from src.config import Settings


def test_auth_challenge_completes_without_returning_pin():
    challenge = initiate_auth_flow("customer@example.com")

    assert has_pending_challenge(challenge.session_token)

    result = complete_auth_flow(
        challenge.session_token,
        "1234",
        lambda email, pin: f"customer_id: 7b13c117-2af8-4dd4-83f2-fd37934664fb\nemail: {email}",
    )

    assert result.success
    assert result.customer_id == "7b13c117-2af8-4dd4-83f2-fd37934664fb"
    assert result.customer_email == "customer@example.com"
    assert "1234" not in (result.customer_profile or "")
    assert not has_pending_challenge(challenge.session_token)


def test_auth_challenge_is_single_use():
    challenge = initiate_auth_flow("customer@example.com")

    complete_auth_flow(challenge.session_token, "1234", lambda _email, _pin: "customer_id: abc")
    result = complete_auth_flow(challenge.session_token, "1234", lambda _email, _pin: "customer_id: abc")

    assert not result.success
    assert result.reason == "expired"


def test_llm_auth_tool_starts_challenge_without_pin_argument():
    settings = Settings(
        mcp_server_url="https://example.com/mcp",
        openrouter_api_key="",
        openrouter_model="openai/gpt-4o-mini",
        langfuse_public_key="",
        langfuse_secret_key="",
        langfuse_host="https://cloud.langfuse.com",
    )
    chatbot = MeridianChatbot(settings, tools=object())

    raw = chatbot._run_tool("initiate_auth_flow", '{"email":"Customer@Example.com"}', None)
    result = json.loads(raw)

    assert result["status"] == "pending"
    assert result["auth_session_token"]
    assert result["email"] == "customer@example.com"
    assert "pin" not in result
