"""The chat API the widget talks to.

    GET  /api/chat/stores/{public_id}                          is chat available for this store?
    POST /api/chat/conversations                               start a conversation
    GET  /api/chat/conversations/{id}                          read it (the widget polls this)
    POST /api/chat/conversations/{id}/identify                 the customer signed in to the store
    POST /api/chat/conversations/{id}/messages                 the customer sent a message
    POST /api/chat/conversations/{id}/actions/{id}/confirm     the confirm button
    POST /api/chat/conversations/{id}/actions/{id}/decline     the decline button

There is no log in here. A conversation is reached with its id and its random secret,
and the tenant is read from the conversation row. Starting a new chat is the only
request that names a store.
"""

import hashlib
import hmac
import secrets
import uuid
from typing import Annotated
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

# The X-Conversation-Secret header, sent by the widget with every request.
ConversationSecret = Annotated[str | None, Header(alias="X-Conversation-Secret")]


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class NewConversation(BaseModel):
    storeId: str = Field(max_length=100)
    embedOrigin: str = Field(max_length=300)
    identityToken: str | None = Field(default=None, max_length=4000)


class Identify(BaseModel):
    identityToken: str = Field(max_length=4000)


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


# ---------------------------------------------------------------------------
# Starting and reading a conversation
# ---------------------------------------------------------------------------


@router.get("/stores/{public_id}")
def store_info(public_id: str):
    tenant = find_active_store(public_id)
    return {
        "name": tenant["name"],
        "currency": tenant["currency"],
        "allowedOrigin": tenant["allowed_origin"],
    }


@router.post("/conversations")
def start_conversation(body: NewConversation):
    tenant = find_active_store(body.storeId)

    # The chat works only when embedded in the store's own website.
    if origin_of(body.embedOrigin) != tenant["allowed_origin"]:
        raise ApiError(403, "origin_not_allowed", "Chat is not available on this website.")

    # The browser keeps the secret; we keep only its hash.
    secret = secrets.token_urlsafe(32)
    conversation = chat_db.create_conversation(tenant["id"], uuid.uuid4(), hash_secret(secret))

    # A signed-in customer arrives with a token from the store. A bad token is ignored:
    # the conversation simply starts unverified.
    if body.identityToken:
        verify_with_token(tenant, conversation, body.identityToken)

    return {
        "conversationId": str(conversation["id"]),
        "secret": secret,
        **current_state(conversation),
    }


@router.get("/conversations/{conversation_id}")
def read_conversation(conversation_id: str, secret: ConversationSecret = None):
    conversation = load_conversation(conversation_id, secret)
    return serialize.conversation(conversation)


@router.post("/conversations/{conversation_id}/identify")
def identify(conversation_id: str, body: Identify, secret: ConversationSecret = None):
    conversation = load_conversation(conversation_id, secret)
    tenant = tenants_db.get_tenant(conversation["tenant_id"])

    if not verify_with_token(tenant, conversation, body.identityToken):
        raise ApiError(401, "invalid_token", "The identity token is not valid.")
    return current_state(conversation)


# ---------------------------------------------------------------------------
# A customer message
# ---------------------------------------------------------------------------


@router.post("/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, body: NewMessage, secret: ConversationSecret = None):
    conversation = load_conversation(conversation_id, secret)
    tenant_id = conversation["tenant_id"]
    text = body.text.strip()

    if not text:
        raise ApiError(422, "empty_message", "Type a message first.", "text")
    if conversation["status"] == "closed":
        raise ApiError(409, "closed", "This conversation is closed.")
    if tenants_db.get_tenant(tenant_id)["status"] != "active":
        raise ApiError(404, "store_not_found", "Chat is not available for this store.")

    with conversation_lock(conversation):
        # Read again now that we hold the lock: the status may have just changed.
        conversation = chat_db.require_conversation(tenant_id, conversation["id"])
        chat_db.add_message(tenant_id, conversation["id"], "customer", text)

        # A handed-off chat is answered by the operator, so the agent does not run.
        if conversation["status"] == "open":
            run_agent_safely(tenant_id, conversation["id"], text)

    return current_state(conversation)


def run_agent_safely(tenant_id: int, conversation_id: UUID, text: str) -> None:
    """Runs the agent. If it crashes, the customer still gets a reply."""
    try:
        loop.run_agent(tenant_id, conversation_id, text)
    except Exception as error:
        log_activity(
            tenant_id,
            tool="agent",
            decision="error",
            result=repr(error)[:300],
            conversation_id=conversation_id,
        )
        chat_db.append_transcript(tenant_id, conversation_id, model_text(loop.TROUBLE))
        chat_db.add_message(tenant_id, conversation_id, "agent", loop.TROUBLE)


# ---------------------------------------------------------------------------
# The buttons on a confirmation card
# ---------------------------------------------------------------------------


@router.post("/conversations/{conversation_id}/actions/{action_id}/confirm")
def confirm_action(conversation_id: str, action_id: str, secret: ConversationSecret = None):
    """The confirm button. No model is involved: the proposal goes straight to the executor."""
    conversation = load_conversation(conversation_id, secret)
    tenant_id = conversation["tenant_id"]

    with conversation_lock(conversation):
        conversation = chat_db.require_conversation(tenant_id, conversation["id"])
        action = find_card_action(conversation, action_id)

        if action["status"] == "proposed":
            confirm_label, _ = describe.labels(action)

            # The press is saved as the customer's latest message. That makes the proposal
            # older than the customer's latest message, which the executor requires.
            chat_db.add_message(tenant_id, conversation["id"], "customer", confirm_label)

            tenant = tenants_db.get_tenant(tenant_id)
            outcome = executor.confirm(tenant, conversation, action["id"], via="button")

            record_event(
                tenant_id,
                conversation["id"],
                note=(
                    f"The customer pressed the [{confirm_label}] button on the confirmation "
                    f"card for: {describe.summary(action)}. Result: {outcome.facts}"
                ),
                agent_text=outcome.customer_text,
            )

    return current_state(conversation)


@router.post("/conversations/{conversation_id}/actions/{action_id}/decline")
def decline_action(conversation_id: str, action_id: str, secret: ConversationSecret = None):
    conversation = load_conversation(conversation_id, secret)
    tenant_id = conversation["tenant_id"]

    with conversation_lock(conversation):
        action = find_card_action(conversation, action_id)
        withdrawn = actions_db.cancel_action(tenant_id, conversation["id"], action["id"])

        if withdrawn:
            _, decline_label = describe.labels(action)
            chat_db.add_message(tenant_id, conversation["id"], "customer", decline_label)
            log_activity(
                tenant_id,
                tool="decline_action",
                inputs={"orderId": action["order_id"]},
                decision="cancelled",
                result="the customer declined",
                conversation_id=conversation["id"],
                action_id=action["id"],
                customer_id=conversation["customer_id"],
            )
            record_event(
                tenant_id,
                conversation["id"],
                note=(
                    f"The customer pressed the [{decline_label}] button. The request "
                    f"({describe.summary(action)}) was withdrawn and nothing was changed."
                ),
                agent_text="No problem, I've left the order as it is.",
            )

    return current_state(conversation)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def origin_of(url: str) -> str | None:
    """The origin of a web address: scheme://host[:port], in lower case.
    Returns None if it is not an http or https address."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None

    default_port = 80 if parsed.scheme == "http" else 443
    if parsed.port and parsed.port != default_port:
        return f"{parsed.scheme}://{parsed.hostname.lower()}:{parsed.port}"
    return f"{parsed.scheme}://{parsed.hostname.lower()}"


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def find_active_store(public_id: str) -> dict:
    """A store still in setup has no chat, so it looks the same as an unknown store."""
    tenant = tenants_db.get_tenant_by_public_id(public_id)
    if not tenant or tenant["status"] != "active":
        raise ApiError(404, "store_not_found", "Chat is not available for this store.")
    return tenant


def load_conversation(conversation_id: str, secret: str | None) -> dict:
    """Finds the conversation and checks its secret.
    A wrong id and a wrong secret give the same error, so neither can be guessed apart."""
    not_found = ApiError(404, "conversation_not_found", "This conversation was not found.")

    try:
        conversation = chat_db.find_conversation(UUID(conversation_id))
    except ValueError:
        raise not_found

    if not conversation or not secret:
        raise not_found
    if not hmac.compare_digest(conversation["secret_hash"], hash_secret(secret)):
        raise not_found
    return conversation


def current_state(conversation: dict) -> dict:
    """The conversation as it is now, in the form the widget shows."""
    fresh = chat_db.require_conversation(conversation["tenant_id"], conversation["id"])
    return serialize.conversation(fresh)


def find_card_action(conversation: dict, action_id: str) -> dict:
    """The action behind a card. It must belong to this conversation."""
    try:
        action = actions_db.get_action(conversation["tenant_id"], UUID(action_id))
    except ValueError:
        action = None

    if not action or action["conversation_id"] != conversation["id"]:
        raise ApiError(404, "action_not_found", "That request was not found.")
    return action


def verify_with_token(tenant: dict, conversation: dict, token: str) -> bool:
    """Checks the store's identity token and, if it is valid, records who the customer is.
    Returns False for a token that is malformed, wrongly signed or expired."""
    identity_secret = decrypt(tenant["identity_secret_encrypted"])
    identity = verify_identity_token(token, identity_secret)
    if identity is None:
        return False

    already_verified_as = conversation["customer_id"]
    if already_verified_as and already_verified_as != identity.customer_id:
        raise ApiError(
            409, "different_customer", "This conversation belongs to a different customer."
        )

    chat_db.set_verified(
        tenant["id"], conversation["id"], identity.customer_id, identity.name, "token"
    )
    log_activity(
        tenant["id"],
        tool="identity_token",
        decision="verified",
        result="signed in to the store",
        conversation_id=conversation["id"],
        customer_id=identity.customer_id,
    )
    return True


class conversation_lock:
    """Holds the conversation lock for the length of a `with` block, so two requests for
    one conversation are never processed at the same time. A second request gets "busy"."""

    def __init__(self, conversation: dict):
        self.tenant_id = conversation["tenant_id"]
        self.conversation_id = conversation["id"]

    def __enter__(self):
        if not chat_db.try_lock(self.tenant_id, self.conversation_id):
            raise ApiError(
                409, "busy", "I'm still working on your previous message. Please wait a moment."
            )

    def __exit__(self, *_):
        chat_db.unlock(self.tenant_id, self.conversation_id)
