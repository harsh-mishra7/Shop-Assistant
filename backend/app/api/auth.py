"""Register, log in, log out, change password."""

import re

from fastapi import APIRouter, Depends, Request, Response
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app.api import serialize
from app.api.chat import origin_of
from app.auth.passwords import hash_password, verify_password
from app.auth.sessions import Session, end_session, require_session, start_session
from app.connectors import build_connector
from app.connectors.base import StoreError
from app.connectors.support_api import check_store_url
from app.db import tenants as db
from app.db.core import tx
from app.errors import ApiError
from app.policy.values import CURRENCIES
from app.tenants.secrets import encrypt, new_identity_secret, new_public_id

router = APIRouter(prefix="/api/auth")

MAX_LOGIN_FAILURES = 5
LOCK_MINUTES = 15
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(value: str) -> str:
    email = value.strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 200:
        raise ApiError(422, "invalid_email", "Enter a valid email address.", "email")
    return email


def check_password(value: str, field: str = "password") -> str:
    if not 8 <= len(value) <= 200:
        raise ApiError(422, "weak_password", "The password must be at least 8 characters.", field)
    return value


def clean_store_details(name: str, website: str, currency: str) -> tuple[str, str, str]:
    name = name.strip()
    if not 1 <= len(name) <= 80:
        raise ApiError(422, "invalid_name", "Enter the store's name.", "storeName")
    origin = origin_of(website if "://" in website else "https://" + website)
    if not origin:
        raise ApiError(
            422,
            "invalid_website",
            "Enter the store's website address, for example https://shop.example.com",
            "website",
        )
    if currency not in CURRENCIES:
        raise ApiError(422, "invalid_currency", "Choose a currency from the list.", "currency")
    return name, origin, currency


def test_connection(api_base_url: str, api_key: str) -> str:
    """Calls the store's support API once. Returns the cleaned address, or raises if the call fails."""
    try:
        base = check_store_url(api_base_url)
    except ValueError as error:
        raise ApiError(422, "connection_failed", str(error), "apiBaseUrl")
    if not api_key.strip():
        raise ApiError(422, "connection_failed", "Enter the API key.", "apiKey")
    try:
        build_connector("support-api", base, api_key.strip()).verify_customer(
            "connection-test@shopassistant.invalid", "TEST-0"
        )
    except StoreError as error:
        field = "apiKey" if error.code == "store_key_rejected" else "apiBaseUrl"
        hint = (
            "The store rejected this key."
            if field == "apiKey"
            else "We could not reach a support API at this address. Check that it is the full address of the API "
            "and that the store is running."
        )
        raise ApiError(422, "connection_failed", hint, field)
    return base


class Register(BaseModel):
    name: str = Field(max_length=80)
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    storeName: str = Field(max_length=80)
    website: str = Field(max_length=300)
    currency: str = Field(max_length=10)
    apiBaseUrl: str = Field(max_length=500)
    apiKey: str = Field(max_length=500)


@router.post("/register", status_code=201)
def register(body: Register, response: Response):
    operator_name = body.name.strip()
    if not operator_name:
        raise ApiError(422, "invalid_name", "Enter your name.", "name")
    email = clean_email(body.email)
    password = check_password(body.password)
    store_name, origin, currency = clean_store_details(body.storeName, body.website, body.currency)
    if db.get_operator_by_email(email):
        raise ApiError(
            409,
            "email_taken",
            "This email has already registered a store. Log in instead.",
            "email",
        )
    base = test_connection(body.apiBaseUrl, body.apiKey)
    try:
        with tx() as conn:  # the store and its one login are created together
            tenant = db.create_tenant(
                conn,
                public_id=new_public_id(),
                name=store_name,
                currency=currency,
                allowed_origin=origin,
                api_base_url=base,
                api_key_encrypted=encrypt(body.apiKey.strip()),
                identity_secret_encrypted=encrypt(new_identity_secret()),
            )
            operator = db.create_operator(
                conn,
                tenant_id=tenant["id"],
                name=operator_name,
                email=email,
                password_hash=hash_password(password),
            )
            start_session(response, tenant["id"], operator["id"], conn)
    except UniqueViolation:
        raise ApiError(
            409,
            "email_taken",
            "This email has already registered a store. Log in instead.",
            "email",
        )
    return {
        "operator": {"name": operator_name, "email": email},
        "store": {
            "name": tenant["name"],
            "status": tenant["status"],
            "publicId": tenant["public_id"],
        },
    }


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@router.post("/login")
def login(body: Login, response: Response):
    email = body.email.strip().lower()
    if db.login_locked(email):
        raise ApiError(429, "locked", "Too many failed attempts. Try again in 15 minutes.")
    operator = db.get_operator_by_email(email)

    # The password check runs even when the email is unknown (against a dummy hash), so the
    # reply and the time taken are the same whether or not the email exists.
    password_hash = operator["password_hash"] if operator else None
    password_matches = verify_password(password_hash, body.password)

    if operator is None or not password_matches:
        db.record_login_failure(email, MAX_LOGIN_FAILURES, LOCK_MINUTES)
        raise ApiError(401, "invalid_credentials", "The email or password is not correct.")
    db.clear_login_failures(email)
    start_session(response, operator["tenant_id"], operator["id"])
    tenant = db.get_tenant(operator["tenant_id"])
    return {
        "operator": {"name": operator["name"], "email": operator["email"]},
        "store": {
            "name": tenant["name"],
            "status": tenant["status"],
            "publicId": tenant["public_id"],
        },
    }


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    end_session(request, response)
    response.status_code = 204


@router.get("/me")
def me(session: Session = Depends(require_session)):
    return serialize.me(session, db.get_tenant(session.tenant_id))


class ChangePassword(BaseModel):
    currentPassword: str = Field(max_length=200)
    newPassword: str = Field(max_length=200)


@router.post("/password", status_code=204)
def change_password(body: ChangePassword, session: Session = Depends(require_session)):
    operator = db.get_operator(session.tenant_id, session.operator_id)
    if not verify_password(operator["password_hash"], body.currentPassword):
        raise ApiError(
            422, "wrong_password", "The current password is not correct.", "currentPassword"
        )
    db.set_password(
        session.tenant_id,
        session.operator_id,
        hash_password(check_password(body.newPassword, "newPassword")),
    )
    db.delete_other_sessions(
        session.tenant_id, session.operator_id, session.hash
    )  # every other session ends
