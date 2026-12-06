"""Dashboard sessions: a random id in an HttpOnly cookie, a row in the database."""

import hashlib
import secrets
from dataclasses import dataclass

from fastapi import Request, Response

from app.config import settings
from app.db import tenants as db
from app.errors import ApiError

COOKIE = "agentx_session"
SESSION_DAYS = 7


@dataclass(frozen=True)
class Session:
    hash: str
    tenant_id: int
    operator_id: int
    operator_name: str
    operator_email: str


def _hash(value: str) -> str:
    # Only the hash is stored, so a copy of the table cannot be used to log in.
    return hashlib.sha256(value.encode()).hexdigest()


def start_session(response: Response, tenant_id: int, operator_id: int, conn=None) -> str:
    value = secrets.token_urlsafe(32)
    db.create_session(_hash(value), tenant_id, operator_id, SESSION_DAYS, conn)
    response.set_cookie(
        COOKIE,
        value,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        secure=settings().cookie_secure,
        samesite="lax",
        path="/",
    )
    return _hash(value)


def end_session(request: Request, response: Response) -> None:
    value = request.cookies.get(COOKIE)
    if value:
        db.delete_session(_hash(value))
    response.delete_cookie(COOKIE, path="/")


def require_session(request: Request) -> Session:
    """FastAPI dependency. The operator and the tenant come from the session row and nowhere else."""
    value = request.cookies.get(COOKIE)
    found = db.get_session(_hash(value)) if value else None
    if not found:
        raise ApiError(401, "not_logged_in", "Please log in.")
    return Session(
        found["id"],
        found["tenant_id"],
        found["operator_id"],
        found["operator_name"],
        found["operator_email"],
    )
