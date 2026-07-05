import secrets
from dataclasses import dataclass
from time import monotonic
from typing import Callable


AUTH_CHALLENGE_TTL_SECONDS = 120
_AUTH_CHALLENGES: dict[str, dict[str, float | str]] = {}


@dataclass(frozen=True)
class AuthChallenge:
    email: str
    session_token: str
    expires_in: int = AUTH_CHALLENGE_TTL_SECONDS


@dataclass(frozen=True)
class AuthResult:
    success: bool
    reason: str | None = None
    customer_id: str | None = None
    customer_email: str | None = None
    customer_profile: str | None = None


def initiate_auth_flow(email: str) -> AuthChallenge:
    """Create a short-lived auth challenge without collecting the customer's PIN."""
    _expire_old_challenges()
    token = secrets.token_urlsafe(32)
    _AUTH_CHALLENGES[token] = {
        "email": email,
        "expires_at": monotonic() + AUTH_CHALLENGE_TTL_SECONDS,
    }
    return AuthChallenge(email=email, session_token=token)


def complete_auth_flow(
    session_token: str,
    pin: str,
    verify_pin: Callable[[str, str], str],
) -> AuthResult:
    """Complete a challenge through the direct UI path. The PIN is never returned."""
    challenge = _AUTH_CHALLENGES.get(session_token)
    if not challenge:
        return AuthResult(success=False, reason="expired")

    if monotonic() > float(challenge["expires_at"]):
        _AUTH_CHALLENGES.pop(session_token, None)
        return AuthResult(success=False, reason="expired")

    email = str(challenge["email"])
    try:
        profile = verify_pin(email, pin)
    except Exception:
        _AUTH_CHALLENGES.pop(session_token, None)
        return AuthResult(success=False, reason="invalid")

    _AUTH_CHALLENGES.pop(session_token, None)
    customer_id = extract_customer_id(profile)
    if not customer_id:
        return AuthResult(success=False, reason="invalid")

    return AuthResult(
        success=True,
        customer_id=customer_id,
        customer_email=email,
        customer_profile=profile,
    )


def has_pending_challenge(session_token: str) -> bool:
    challenge = _AUTH_CHALLENGES.get(session_token)
    if not challenge:
        return False
    if monotonic() > float(challenge["expires_at"]):
        _AUTH_CHALLENGES.pop(session_token, None)
        return False
    return True


def extract_customer_id(result: str) -> str:
    import re

    match = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", result)
    if match:
        return match.group(0)
    for line in result.splitlines():
        if "customer" in line.lower() and "id" in line.lower():
            return line.split(":", 1)[-1].strip()
    return result.splitlines()[0].strip() if result.splitlines() else ""


def _expire_old_challenges() -> None:
    now = monotonic()
    for token, challenge in list(_AUTH_CHALLENGES.items()):
        if now > float(challenge["expires_at"]):
            _AUTH_CHALLENGES.pop(token, None)
