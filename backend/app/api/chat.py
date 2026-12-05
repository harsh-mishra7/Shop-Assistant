"""The chat API the widget talks to: start a conversation, send a message, confirm or decline a card.

There is no log in here. A conversation is reached with its id and its random secret, and the tenant is
read from the conversation row. Starting a new chat is the only request that names a store."""

import hashlib
import hmac
import secrets
import uuid
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from app.actions import describe, executor
from app.agent import loop
from app.agent.transcript import model_text, record_event
from app.api import serialize
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.db import tenants as tenants_db
from app.db.log import log_activity
from app.errors import ApiError
from app.identity.token import verify_identity_token
from app.tenants.secrets import decrypt

router = APIRouter(prefix="/api/chat")


def origin_of(url: str) -> str | None:
    """scheme://host[:port], lower case. None if it is not a web address."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    default = {"http": 80, "https": 443}[parsed.scheme]
    port = f":{parsed.port}" if parsed.port and parsed.port != default else ""
    return f"{parsed.scheme}://{parsed.hostname.lower()}{port}"


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _load(conversation_id: str, secret: str | None) -> dict:
    """Finds the conversation and checks its secret. A wrong id and a wrong secret look the same."""
    missing = ApiError(404, "conversation_not_found", "This conversation was not found.")
    try:
        found = chat_db.find_conversation(UUID(conversation_id))
    except ValueError:
        raise missing
    if not found or not secret or not hmac.compare_digest(found["secret_hash"], _hash(secret)):
        raise missing
    return found


def _active_tenant(public_id: str) -> dict:
    tenant = tenants_db.get_tenant_by_public_id(public_id)
    if not tenant or tenant["status"] != "active":
        raise ApiError(404, "store_not_found", "Chat is not available for this store.")
    return tenant


def _identify(tenant: dict, conversation: dict, token: str) -> bool:
    identity = verify_identity_token(token, decrypt(tenant["identity_secret_encrypted"]))
    if not identity:
        return False
    if conversation["customer_id"] and conversation["customer_id"] != identity.customer_id:
        raise ApiError(409, "different_customer", "This conversation belongs to a different customer.")
    chat_db.set_verified(tenant["id"], conversation["id"], identity.customer_id, identity.name, "token")
    log_activity(tenant["id"], tool="identity_token", decision="verified", result="signed in to the store",
                 conversation_id=conversation["id"], customer_id=identity.customer_id)
    return True


def _fresh(conversation: dict) -> dict:
    return serialize.conversation(chat_db.get_conversation(conversation["tenant_id"], conversation["id"]))


class _Locked:
    """The conversation lock: two requests for one conversation are never processed at once."""

    def __init__(self, conversation: dict):
        self.tenant_id, self.id = conversation["tenant_id"], conversation["id"]

    def __enter__(self):
        if not chat_db.try_lock(self.tenant_id, self.id):
            raise ApiError(409, "busy", "I'm still working on your previous message. Please wait a moment.")

    def __exit__(self, *_):
        chat_db.unlock(self.tenant_id, self.id)


@router.get("/stores/{public_id}")
def store_info(public_id: str):
    tenant = _active_tenant(public_id)
    return {"name": tenant["name"], "currency": tenant["currency"], "allowedOrigin": tenant["allowed_origin"]}


class NewConversation(BaseModel):
    storeId: str = Field(max_length=100)
    embedOrigin: str = Field(max_length=300)
    identityToken: str | None = Field(default=None, max_length=4000)


@router.post("/conversations")
def start_conversation(body: NewConversation):
    tenant = _active_tenant(body.storeId)
    if origin_of(body.embedOrigin) != tenant["allowed_origin"]:
        raise ApiError(403, "origin_not_allowed", "Chat is not available on this website.")
    secret = secrets.token_urlsafe(32)
    conversation = chat_db.create_conversation(tenant["id"], uuid.uuid4(), _hash(secret))
    if body.identityToken:
        _identify(tenant, conversation, body.identityToken)
    return {"conversationId": str(conversation["id"]), "secret": secret, **_fresh(conversation)}


@router.get("/conversations/{conversation_id}")
def read_conversation(conversation_id: str, x_conversation_secret: str | None = Header(default=None)):
    return serialize.conversation(_load(conversation_id, x_conversation_secret))


class Identify(BaseModel):
    identityToken: str = Field(max_length=4000)


@router.post("/conversations/{conversation_id}/identify")
def identify(conversation_id: str, body: Identify, x_conversation_secret: str | None = Header(default=None)):
    conversation = _load(conversation_id, x_conversation_secret)
    tenant = tenants_db.get_tenant(conversation["tenant_id"])
    if not _identify(tenant, conversation, body.identityToken):
        raise ApiError(401, "invalid_token", "The identity token is not valid.")
    return _fresh(conversation)


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, body: NewMessage, x_conversation_secret: str | None = Header(default=None)):
    conversation = _load(conversation_id, x_conversation_secret)
    tenant_id, text = conversation["tenant_id"], body.text.strip()
    if not text:
        raise ApiError(422, "empty_message", "Type a message first.", "text")
    if conversation["status"] == "closed":
        raise ApiError(409, "closed", "This conversation is closed.")
    tenant = tenants_db.get_tenant(tenant_id)
    if tenant["status"] != "active":
        raise ApiError(404, "store_not_found", "Chat is not available for this store.")
    with _Locked(conversation):
        conversation = chat_db.get_conversation(tenant_id, conversation["id"])
        chat_db.add_message(tenant_id, conversation["id"], "customer", text)
        if conversation["status"] == "open":           # handed-off chats are answered by the operator
            try:
                loop.run_agent(tenant_id, conversation["id"], text)
            except Exception as error:                  # the customer always gets an answer
                log_activity(tenant_id, tool="agent", decision="error", result=repr(error)[:300],
                             conversation_id=conversation["id"])
                chat_db.append_transcript(tenant_id, conversation["id"], model_text(loop.TROUBLE))
                chat_db.add_message(tenant_id, conversation["id"], "agent", loop.TROUBLE)
    return _fresh(conversation)


def _card_action(conversation: dict, action_id: str) -> dict:
    try:
        action = actions_db.get_action(conversation["tenant_id"], UUID(action_id))
    except ValueError:
        action = None
    if not action or action["conversation_id"] != conversation["id"]:
        raise ApiError(404, "action_not_found", "That request was not found.")
    return action


@router.post("/conversations/{conversation_id}/actions/{action_id}/confirm")
def confirm_action(conversation_id: str, action_id: str, x_conversation_secret: str | None = Header(default=None)):
    """The confirm button. No model is involved: the proposal id goes straight to the executor."""
    conversation = _load(conversation_id, x_conversation_secret)
    tenant_id = conversation["tenant_id"]
    with _Locked(conversation):
        conversation = chat_db.get_conversation(tenant_id, conversation["id"])
        action = _card_action(conversation, action_id)
        if action["status"] == "proposed":
            label = describe.labels(action)[0]
            # The press is the customer's latest message, so the proposal is older than it.
            chat_db.add_message(tenant_id, conversation["id"], "customer", label)
            outcome = executor.confirm(tenants_db.get_tenant(tenant_id), conversation, action["id"], via="button")
            record_event(tenant_id, conversation["id"],
                         f"The customer pressed the [{label}] button on the confirmation card for: "
                         f"{describe.summary(action)}. Result: {outcome.facts}", outcome.customer_text)
    return _fresh(conversation)


@router.post("/conversations/{conversation_id}/actions/{action_id}/decline")
def decline_action(conversation_id: str, action_id: str, x_conversation_secret: str | None = Header(default=None)):
    conversation = _load(conversation_id, x_conversation_secret)
    tenant_id = conversation["tenant_id"]
    with _Locked(conversation):
        action = _card_action(conversation, action_id)
        if actions_db.cancel_action(tenant_id, conversation["id"], action["id"]):
            label = describe.labels(action)[1]
            chat_db.add_message(tenant_id, conversation["id"], "customer", label)
            log_activity(tenant_id, tool="decline_action", inputs={"orderId": action["order_id"]},
                         decision="cancelled", result="the customer declined", conversation_id=conversation["id"],
                         action_id=action["id"], customer_id=conversation["customer_id"])
            record_event(tenant_id, conversation["id"],
                         f"The customer pressed the [{label}] button. The request ({describe.summary(action)}) was "
                         "withdrawn and nothing was changed.", "No problem, I've left the order as it is.")
    return _fresh(conversation)
