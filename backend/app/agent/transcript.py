"""Writing to a conversation: what people see (messages) and what the model sees (transcript).

Things that happen without the model (a button press, an operator's decision) are added to the transcript
as a system note followed by the fixed reply the customer was shown, so the model knows about them on
its next turn and the transcript still alternates between user and model."""

from uuid import UUID

from app.db import chat as db

NOTE_MARK = "[Shop Assistant system note]"


def customer_text_for_model(text: str) -> dict:
    # A customer must not be able to fake a system note, so the marker is removed from what they type.
    return {"role": "user", "parts": [{"text": text.replace(NOTE_MARK, "(removed)")}]}


def model_text(text: str) -> dict:
    return {"role": "model", "parts": [{"text": text}]}


def record_event(
    tenant_id: int, conversation_id: UUID, note: str, agent_text: str, action_id: UUID | None = None
) -> None:
    """Something happened outside the model. Tell the customer with fixed text and tell the model with a note."""
    db.append_transcript(
        tenant_id, conversation_id, {"role": "user", "parts": [{"text": f"{NOTE_MARK} {note}"}]}
    )
    db.append_transcript(tenant_id, conversation_id, model_text(agent_text))
    db.add_message(tenant_id, conversation_id, "agent", agent_text, action_id)
