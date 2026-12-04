"""Signs an identity token the way a store's server does. Used by the tests and the conversation test runner."""

import base64
import hashlib
import hmac
import json
import time


def identity_token(secret: str, customer_id: str = "1", name: str = "Aarav Sharma", ttl: int = 300) -> str:
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps({"sub": customer_id, "name": name, "exp": int(time.time()) + ttl}).encode())
    signature = b64(hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{signature}"
