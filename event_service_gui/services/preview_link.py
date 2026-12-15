"""Preview links: let a guest see an unpublished event's public pages (#251).

A preview token holds an event id and an expiry time, signed with
HMAC-SHA256. Nothing is stored: the token cannot be made or changed without
the key, so it only gives access to its own event until it expires. The key
is derived from JWT_SECRET, which the GUI already gets, so no new setting is
needed. Changing JWT_SECRET cancels all preview links (and logs everyone out).
"""

import base64
import binascii
import hashlib
import hmac
import os
import time

PREVIEW_SECONDS = 7 * 24 * 60 * 60
# Gives the preview key its own value, different from JWT_SECRET itself:
KEY_LABEL = b"langrenn-sprint event-preview"


class PreviewNotAvailableError(Exception):
    """Preview links cannot be made: JWT_SECRET is not set."""


def is_available() -> bool:
    """Return True if preview links can be made and checked."""
    return bool(os.getenv("JWT_SECRET", ""))


def _key() -> bytes:
    secret = os.getenv("JWT_SECRET", "")
    if not secret:
        msg = "JWT_SECRET is not set, so preview links cannot be made."
        raise PreviewNotAvailableError(msg)
    return hmac.new(secret.encode(), KEY_LABEL, hashlib.sha256).digest()


def _sign(payload: bytes) -> bytes:
    return hmac.new(_key(), payload, hashlib.sha256).digest()


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(event_id: str, now: float | None = None) -> tuple[str, int]:
    """Return a preview token for the event, and when it expires (epoch seconds)."""
    expires = int((time.time() if now is None else now) + PREVIEW_SECONDS)
    payload = f"{event_id}.{expires}".encode()
    return f"{_encode(payload)}.{_encode(_sign(payload))}", expires


def verify_token(token: str, now: float | None = None) -> tuple[str, int] | None:
    """Return (event id, expiry) of a valid token, or None.

    None for a token that is changed, made with another key, expired or
    not a token at all.
    """
    try:
        payload_text, signature_text = token.split(".")
        payload = _decode(payload_text)
        signature = _decode(signature_text)
        if not hmac.compare_digest(signature, _sign(payload)):
            return None
        event_id, expires_text = payload.decode().rsplit(".", 1)
        expires = int(expires_text)
    except (ValueError, binascii.Error, UnicodeDecodeError, PreviewNotAvailableError):
        return None
    if not event_id or expires <= (time.time() if now is None else now):
        return None
    return event_id, expires
