from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import User, UserRole
from app.db.session import get_db

_ph = PasswordHasher()
_bearer = HTTPBearer(auto_error=False)

# Simple in-memory sliding-window rate limiter for login/signup protection (single-node).
# For multi-replica production deployments, move this counter to Redis.
_login_attempts: dict[str, deque[float]] = defaultdict(deque)
_signup_attempts: dict[str, deque[float]] = defaultdict(deque)
_public_attempts: dict[str, deque[float]] = defaultdict(deque)


def _check_rate_limit(
    store: dict[str, deque[float]],
    key: str,
    max_attempts: int,
    window_seconds: int,
    detail: str,
) -> None:
    now = time.monotonic()
    bucket = store[key]
    while bucket and now - bucket[0] > window_seconds:
        bucket.popleft()
    if len(bucket) >= max_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail,
        )
    bucket.append(now)


def check_login_rate_limit(key: str, max_attempts: int = 10, window_seconds: int = 300) -> None:
    _check_rate_limit(
        _login_attempts,
        key,
        max_attempts,
        window_seconds,
        "Too many login attempts. Please wait a few minutes and try again.",
    )


def reset_login_rate_limit(key: str | None = None) -> None:
    if key is None:
        _login_attempts.clear()
    else:
        _login_attempts.pop(key, None)


def check_signup_rate_limit(key: str, max_attempts: int = 5, window_seconds: int = 300) -> None:
    _check_rate_limit(
        _signup_attempts,
        key,
        max_attempts,
        window_seconds,
        "Too many sign-up attempts. Please wait a few minutes and try again.",
    )


def reset_signup_rate_limit(key: str | None = None) -> None:
    if key is None:
        _signup_attempts.clear()
    else:
        _signup_attempts.pop(key, None)


def get_client_ip(request: Request) -> str:
    """Extract client IP safely behind Caddy/Render without trusting spoofed leftmost XFF."""
    peer = request.client.host if request.client else ""
    is_trusted_proxy = False
    if peer:
        try:
            ip_obj = ipaddress.ip_address(peer)
            is_trusted_proxy = ip_obj.is_private or ip_obj.is_loopback
        except ValueError:
            is_trusted_proxy = False

    if is_trusted_proxy:
        for hdr in ("CF-Connecting-IP", "True-Client-IP", "X-Real-IP"):
            val = (request.headers.get(hdr) or "").strip()
            if val:
                return val
        xff = (request.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                return parts[-1]

    return peer or "unknown"


def check_public_rate_limit(key: str, max_attempts: int = 30, window_seconds: int = 60) -> None:
    _check_rate_limit(
        _public_attempts,
        key,
        max_attempts,
        window_seconds,
        "Too many requests. Please slow down and try again shortly.",
    )


def reset_public_rate_limit(key: str | None = None) -> None:
    if key is None:
        _public_attempts.clear()
    else:
        _public_attempts.pop(key, None)


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_token(subject: str, role: str, token_type: str, expires_delta: timedelta) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": token_type,
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(user_id: uuid.UUID, role: str) -> str:
    settings = get_settings()
    return create_token(
        str(user_id), role, "access", timedelta(minutes=settings.access_token_expire_minutes)
    )


def create_refresh_token(user_id: uuid.UUID, role: str) -> str:
    settings = get_settings()
    return create_token(
        str(user_id), role, "refresh", timedelta(days=settings.refresh_token_expire_days)
    )


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc
    if payload.get("type") != expected_type or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
        )
    return payload


async def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    token = creds.credentials if creds else request.cookies.get("access_token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    payload = decode_token(token, expected_type="access")
    try:
        user_id = uuid.UUID(payload["sub"])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject") from exc

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User inactive or not found")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user


def normalize_phone_e164(phone: str, default_country_code: str = "+91") -> str:
    """Normalize Indian/international numbers to E.164 (e.g. +919876543210)."""
    cleaned = re.sub(r"[^\d+]", "", (phone or "").strip())
    if not cleaned:
        raise ValueError("Phone number is required")
    if cleaned.startswith("+"):
        digits = cleaned[1:]
        if not (8 <= len(digits) <= 15):
            raise ValueError(f"Invalid E.164 phone number: {phone}")
        return f"+{digits}"
    if cleaned.startswith("00") and len(cleaned) > 10:
        return f"+{cleaned[2:]}"
    if cleaned.startswith("0") and len(cleaned) == 11:
        cleaned = cleaned[1:]
    if len(cleaned) == 10 and default_country_code == "+91":
        return f"+91{cleaned}"
    if len(cleaned) == 12 and cleaned.startswith("91"):
        return f"+{cleaned}"
    if 8 <= len(cleaned) <= 15:
        return f"{default_country_code}{cleaned}" if not cleaned.startswith("91") else f"+{cleaned}"
    raise ValueError(f"Invalid phone number: {phone}")


def reconstruct_public_url(request_url: str, headers: dict[str, str], public_base_url: str = "") -> str:
    """Reconstruct exact public URL behind reverse proxies/ngrok for Plivo signature checks."""
    lower_headers = {k.lower(): v for k, v in headers.items()}
    parsed = urlsplit(request_url)
    proto = lower_headers.get("x-forwarded-proto", parsed.scheme).split(",")[0].strip()
    host = lower_headers.get("x-forwarded-host", lower_headers.get("host", parsed.netloc)).split(",")[0].strip()
    if public_base_url:
        base = urlsplit(public_base_url)
        if proto in ("http", "https") and base.scheme in ("http", "https"):
            proto = base.scheme
            host = base.netloc
        elif proto in ("ws", "wss") and base.scheme in ("http", "https"):
            proto = "wss" if base.scheme == "https" else "ws"
            host = base.netloc
    return urlunsplit((proto, host, parsed.path, parsed.query, ""))


def _compute_plivo_v3_signature(method: str, uri: str, nonce: str, auth_token: str, params: dict[str, Any] | None = None) -> str:
    """Compute Plivo Signature V3 per official spec (HMAC-SHA256 base64)."""
    parsed = urlsplit(uri)
    base_uri = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    items: list[tuple[str, str]] = list(parse_qsl(parsed.query, keep_blank_values=True))
    if params:
        for k, v in params.items():
            items.append((str(k), "" if v is None else str(v)))
    method_upper = method.upper()
    if method_upper == "GET":
        if items:
            sorted_qs = urlencode(sorted(items))
            base_uri = f"{base_uri}?{sorted_qs}"
    else:
        # POST: sorted key+value pairs concatenated without '=' or '&'
        query_items = sorted(parse_qsl(parsed.query, keep_blank_values=True))
        if query_items:
            base_uri = f"{base_uri}?{urlencode(query_items)}"
        if params:
            post_part = "".join(f"{k}{'' if v is None else v}" for k, v in sorted((str(k), v) for k, v in params.items()))
            base_uri = f"{base_uri}{post_part}"
    payload = f"{base_uri}.{nonce}".encode()
    digest = hmac.new(auth_token.encode("utf-8"), payload, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_plivo_v3_signature(
    method: str,
    uri: str,
    nonce: str,
    signature_header: str,
    auth_token: str,
    params: dict[str, Any] | None = None,
) -> bool:
    """Verify X-Plivo-Signature-V3 (supports comma-separated tokens for rotation)."""
    if not auth_token or not nonce or not signature_header:
        return False
    # Prefer official Plivo SDK helper when installed; only fall back on ImportError.
    try:
        import plivo.utils  # type: ignore

        validate_fn = getattr(plivo.utils, "validate_v3_signature", None)
    except ImportError:
        validate_fn = None

    if validate_fn is not None:
        try:
            # Handle SDK signature differences across plivo-python versions cleanly
            return bool(
                validate_fn(
                    method.upper(),
                    uri,
                    nonce,
                    auth_token,
                    signature_header,
                    params or {},
                )
            )
        except TypeError:
            pass
        except Exception:
            return False

    expected = _compute_plivo_v3_signature(method, uri, nonce, auth_token, params)
    candidates = [s.strip() for s in signature_header.split(",") if s.strip()]
    return any(hmac.compare_digest(expected, cand) for cand in candidates)
