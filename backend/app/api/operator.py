"""The operator's screens: approvals, conversations and the activity log. Always the session's own tenant."""

from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.actions import executor
from app.api import serialize
from app.auth.sessions import Session, require_session
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.db import tenants as tenants_db
from app.db.log import list_activity, log_activity
from app.errors import ApiError

router = APIRouter(prefix="/api/operator")


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise ApiError(404, "not_found", "Not found.")


def _conversation(session: Session, conversation_id: str) -> dict:
    found = chat_db.get_conversation(session.tenant_id, _uuid(conversation_id))
    if not found:
        raise ApiError(404, "not_found", "That conversation was not found.")
    return found


@router.get("/approvals")
def approvals(session: Session = Depends(require_session)):
    waiting = actions_db.list_pending_approvals(session.tenant_id)
    return {"approvals": [serialize.approval(action) for action in waiting]}


class Decision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


def _decide(session: Session, action_id: str, approve: bool, note: str | None) -> dict:
    # The action row must belong to the operator's tenant: the executor looks it up by tenant id.
    tenant = tenants_db.get_tenant(session.tenant_id)
    outcome, message = executor.decide(
        tenant, _uuid(action_id), session.operator_id, approve, (note or "").strip() or None
    )
    if outcome.code == "not_waiting":
        raise ApiError(409, "not_waiting", message)
    return {"status": outcome.status, "message": message}


@router.post("/approvals/{action_id}/approve")
def approve(action_id: str, body: Decision, session: Session = Depends(require_session)):
    return _decide(session, action_id, True, body.note)


@router.post("/approvals/{action_id}/reject")
def reject(action_id: str, body: Decision, session: Session = Depends(require_session)):
    return _decide(session, action_id, False, body.note)


@router.get("/conversations")
def conversations(filter: str = "all", session: Session = Depends(require_session)):
    found = chat_db.list_conversations(session.tenant_id, only_needs_human=filter == "needs_human")
    return {
        "conversations": [
            {
                "id": str(c["id"]),
                "status": c["status"],
                "customerName": c["customer_name"],
                "customerId": c["customer_id"],
                "lastMessage": c["last_message"],
                "updatedAt": c["updated_at"].isoformat(),
                "handoffSummary": c["handoff_summary"],
            }
            for c in found
        ]
    }


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, session: Session = Depends(require_session)):
    return serialize.conversation_detail(_conversation(session, conversation_id))


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/conversations/{conversation_id}/reply")
def reply(conversation_id: str, body: Reply, session: Session = Depends(require_session)):
    found = _conversation(session, conversation_id)
    if found["status"] != "needs_human":
        raise ApiError(
            409, "not_handed_off", "You can reply only in chats that were handed to you."
        )
    chat_db.add_message(session.tenant_id, found["id"], "operator", body.text.strip())
    return serialize.conversation_detail(_conversation(session, conversation_id))


@router.post("/conversations/{conversation_id}/close")
def close(conversation_id: str, session: Session = Depends(require_session)):
    found = _conversation(session, conversation_id)
    if found["status"] != "closed":
        chat_db.set_status(session.tenant_id, found["id"], "closed")
        chat_db.add_message(
            session.tenant_id,
            found["id"],
            "system",
            "This conversation was closed by our support team.",
        )
        log_activity(
            session.tenant_id,
            tool="conversation_closed",
            result="closed by the operator",
            conversation_id=found["id"],
            customer_id=found["customer_id"],
        )
    return serialize.conversation_detail(_conversation(session, conversation_id))


@router.get("/activity")
def activity(
    limit: int = 100, before: int | None = None, session: Session = Depends(require_session)
):
    entries = list_activity(session.tenant_id, max(1, min(limit, 200)), before)
    return {
        "entries": [
            {
                "id": e["id"],
                "createdAt": e["created_at"].isoformat(),
                "conversationId": str(e["conversation_id"]) if e["conversation_id"] else None,
                "customerId": e["customer_id"],
                "tool": e["tool"],
                "inputs": e["inputs"],
                "decision": e["decision"],
                "result": e["result"],
            }
            for e in entries
        ]
    }
