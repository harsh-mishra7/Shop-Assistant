"""Conversations, the messages people see, and the transcript the model sees."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from app.db.core import Conn, one, row, rows, run


def create_conversation(tenant_id: int, conversation_id: UUID, secret_hash: str) -> dict[str, Any]:
    return one(
        "INSERT INTO conversations (id, tenant_id, secret_hash) VALUES (%s, %s, %s) RETURNING *",
        (conversation_id, tenant_id, secret_hash),
    )


def find_conversation(conversation_id: UUID) -> dict[str, Any] | None:
    """Chat requests carry only a conversation id; the tenant is read from this row.
    The caller must check the conversation secret before trusting it."""
    return row("SELECT * FROM conversations WHERE id = %s", (conversation_id,))


def get_conversation(
    tenant_id: int, conversation_id: UUID, conn: Conn | None = None
) -> dict[str, Any] | None:
    return row(
        "SELECT * FROM conversations WHERE tenant_id = %s AND id = %s",
        (tenant_id, conversation_id),
        conn,
    )


def require_conversation(tenant_id: int, conversation_id: UUID) -> dict[str, Any]:
    """Like get_conversation, for a conversation that is known to exist."""
    return one(
        "SELECT * FROM conversations WHERE tenant_id = %s AND id = %s",
        (tenant_id, conversation_id),
    )


def list_conversations(
    tenant_id: int, only_needs_human: bool, limit: int = 200
) -> list[dict[str, Any]]:
    return rows(
        """SELECT c.*, (SELECT m.text FROM messages m
                         WHERE m.tenant_id = c.tenant_id AND m.conversation_id = c.id
                         ORDER BY m.id DESC LIMIT 1) AS last_message
             FROM conversations c
            WHERE c.tenant_id = %s AND (NOT %s OR c.status = 'needs_human')
              AND EXISTS (SELECT 1 FROM messages m WHERE m.tenant_id = c.tenant_id AND m.conversation_id = c.id)
            ORDER BY c.updated_at DESC LIMIT %s""",
        (tenant_id, only_needs_human, limit),
    )


def set_verified(
    tenant_id: int, conversation_id: UUID, customer_id: str, name: str | None, how: str
) -> None:
    run(
        """UPDATE conversations SET customer_id = %s, customer_name = %s, verified_by = %s, updated_at = clock_timestamp()
            WHERE tenant_id = %s AND id = %s""",
        (customer_id, name, how, tenant_id, conversation_id),
    )


def add_failed_verification(tenant_id: int, conversation_id: UUID) -> int:
    found = row(
        """UPDATE conversations SET failed_verifications = failed_verifications + 1
                    WHERE tenant_id = %s AND id = %s RETURNING failed_verifications""",
        (tenant_id, conversation_id),
    )
    return found["failed_verifications"] if found else 0


def set_status(
    tenant_id: int, conversation_id: UUID, status: str, handoff_summary: str | None = None
) -> None:
    run(
        """UPDATE conversations SET status = %s, handoff_summary = COALESCE(%s, handoff_summary),
                  updated_at = clock_timestamp() WHERE tenant_id = %s AND id = %s""",
        (status, handoff_summary, tenant_id, conversation_id),
    )


def try_lock(tenant_id: int, conversation_id: UUID, seconds: int = 120) -> bool:
    """Takes the conversation lock. It frees itself after `seconds` if the server died mid-turn."""
    return (
        run(
            """UPDATE conversations SET busy_until = clock_timestamp() + make_interval(secs => %s)
            WHERE tenant_id = %s AND id = %s AND (busy_until IS NULL OR busy_until < clock_timestamp())""",
            (seconds, tenant_id, conversation_id),
        )
        == 1
    )


def unlock(tenant_id: int, conversation_id: UUID) -> None:
    run(
        "UPDATE conversations SET busy_until = NULL WHERE tenant_id = %s AND id = %s",
        (tenant_id, conversation_id),
    )


# ---- messages


def add_message(
    tenant_id: int,
    conversation_id: UUID,
    role: str,
    text: str,
    action_id: UUID | None = None,
    conn: Conn | None = None,
) -> dict[str, Any]:
    message = one(
        "INSERT INTO messages (tenant_id, conversation_id, role, text, action_id) VALUES (%s, %s, %s, %s, %s) RETURNING *",
        (tenant_id, conversation_id, role, text, action_id),
        conn,
    )
    run(
        "UPDATE conversations SET updated_at = clock_timestamp() WHERE tenant_id = %s AND id = %s",
        (tenant_id, conversation_id),
        conn,
    )
    return message


def list_messages(tenant_id: int, conversation_id: UUID) -> list[dict[str, Any]]:
    return rows(
        "SELECT * FROM messages WHERE tenant_id = %s AND conversation_id = %s ORDER BY id",
        (tenant_id, conversation_id),
    )


def latest_customer_message_time(tenant_id: int, conversation_id: UUID, conn: Conn | None = None):
    found = row(
        """SELECT max(created_at) AS at FROM messages
                    WHERE tenant_id = %s AND conversation_id = %s AND role = 'customer'""",
        (tenant_id, conversation_id),
        conn,
    )
    return found["at"] if found else None


# ---- transcript (insert and read only)


def append_transcript(tenant_id: int, conversation_id: UUID, content: dict) -> None:
    run(
        "INSERT INTO transcript_entries (tenant_id, conversation_id, content) VALUES (%s, %s, %s)",
        (tenant_id, conversation_id, Jsonb(content)),
    )


def load_transcript(tenant_id: int, conversation_id: UUID) -> list[dict]:
    found = rows(
        "SELECT content FROM transcript_entries WHERE tenant_id = %s AND conversation_id = %s ORDER BY id",
        (tenant_id, conversation_id),
    )
    return [entry["content"] for entry in found]
