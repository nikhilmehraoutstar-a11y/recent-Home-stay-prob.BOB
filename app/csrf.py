"""Signed double-submit CSRF protection for browser requests.

The signed CSRF cookie is HttpOnly and scoped to the browser session. Its raw
random token is rendered into same-origin forms or supplied in an X-CSRF-Token
header by scripts. The signature prevents attackers from planting a chosen
cookie value.
"""

import hmac
import secrets
from typing import Optional

from fastapi import HTTPException, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import settings

CSRF_COOKIE_NAME = "staylocal_csrf"
CSRF_MAX_AGE = 60 * 60 * 24 * 7
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

_serializer = URLSafeTimedSerializer(settings.secret_key, salt="staylocal-csrf")


def _load_signed_cookie(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        payload = _serializer.loads(value, max_age=CSRF_MAX_AGE)
    except (BadSignature, SignatureExpired, TypeError, ValueError):
        return None
    token = payload.get("token") if isinstance(payload, dict) else None
    return token if isinstance(token, str) else None


def prepare_csrf_request(request: Request, *, allow_issue: bool = True) -> None:
    """Attach a raw token to the request and stage a signed cookie if needed."""
    token = _load_signed_cookie(request.cookies.get(CSRF_COOKIE_NAME))
    if token is None:
        request.state.csrf_token = ""
        if not allow_issue:
            return
        token = secrets.token_urlsafe(32)
        request.state.csrf_cookie_value = _serializer.dumps({"token": token})
    request.state.csrf_token = token


def rotate_csrf_cookie(request: Request) -> None:
    """Clear the browser token after a successful authentication/role change."""
    request.state.rotate_csrf_cookie = True
    request.state.csrf_cookie_value = None
    request.state.csrf_token = ""


def set_csrf_cookie(response, value: str) -> None:
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=value,
        max_age=CSRF_MAX_AGE,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )


def clear_csrf_cookie(response) -> None:
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )


async def csrf_protect(request: Request) -> None:
    """Validate every unsafe browser request except the signed Stripe webhook."""
    if request.method.upper() not in UNSAFE_METHODS:
        # The legacy Stripe success return is the only state-changing GET. Its
        # handler independently checks booking ownership, the stored Checkout
        # session ID, and the session status through Stripe's server API.
        return

    # Stripe authenticates this exact external endpoint with its webhook
    # signature. No router-wide or prefix-wide exemptions are used.
    if request.method.upper() == "POST" and request.url.path == "/webhooks/stripe":
        return

    expected = _load_signed_cookie(request.cookies.get(CSRF_COOKIE_NAME))
    supplied = request.headers.get("x-csrf-token")
    if supplied is None:
        try:
            form = await request.form()
            supplied = form.get("csrf_token")
        except Exception:
            supplied = None

    if (
        not isinstance(expected, str)
        or not isinstance(supplied, str)
        or not hmac.compare_digest(expected, supplied)
    ):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid.")
