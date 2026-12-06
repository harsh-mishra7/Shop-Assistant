"""Checks the identity token a store's server signs for a signed-in customer (HS256 JWT)."""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class TokenIdentity:
    customer_id: str
    name: str | None


def _decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def verify_identity_token(
    token: str, secret: str, now: float | None = None
) -> TokenIdentity | None:
    """Returns who the token names, or None if it is malformed, wrongly signed or expired."""
    try:
        header_part, payload_part, signature_part = token.split(".")
        header = json.loads(_decode(header_part))
        if header.get("alg") != "HS256":  # never trust the token's own choice of algorithm
            return None
        expected = hmac.new(
            secret.encode(), f"{header_part}.{payload_part}".encode(), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, _decode(signature_part)):
            return None
        payload = json.loads(_decode(payload_part))
        expires = payload.get("exp")
        subject = payload.get("sub")
        if not isinstance(expires, (int, float)) or expires < (
            now if now is not None else time.time()
        ):
            return None
        if subject is None or str(subject) == "":
            return None
        name = payload.get("name")
        return TokenIdentity(str(subject), name if isinstance(name, str) else None)
    except Exception:
        return None
