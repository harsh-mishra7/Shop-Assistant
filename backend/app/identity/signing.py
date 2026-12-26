"""Signs an identity token the way a store's server does (HS256 JWT).

Shop Assistant itself never signs tokens; it only checks them (token.py). This is here for the
tests and the conversation test runner, which play the part of the store.
"""

import base64
import hashlib
import hmac
import json
import time


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def identity_token(
    secret: str, customer_id: str = "1", name: str = "Aarav Sharma", ttl: int = 300
) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": customer_id, "name": name, "exp": int(time.time()) + ttl}

    head = _b64url(json.dumps(header).encode())
    body = _b64url(json.dumps(payload).encode())
    signature = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64url(signature)}"
