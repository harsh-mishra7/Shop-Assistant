"""AES-256-GCM encryption for the two secrets we hold per store."""

import base64
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import settings


def encrypt(plain: str) -> str:
    nonce = os.urandom(12)
    sealed = AESGCM(settings().secret_key).encrypt(nonce, plain.encode(), None)
    return base64.b64encode(nonce + sealed).decode()


def decrypt(stored: str) -> str:
    raw = base64.b64decode(stored)
    return AESGCM(settings().secret_key).decrypt(raw[:12], raw[12:], None).decode()


def new_public_id() -> str:
    return "st_" + secrets.token_urlsafe(12)


def new_identity_secret() -> str:
    return secrets.token_urlsafe(32)
