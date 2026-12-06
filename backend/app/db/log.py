"""The activity log and the per-store count of model calls."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from app.db.core import one, rows, run


def log_activity(
    tenant_id: int,
    *,
    tool: str,
    inputs: dict | None = None,
    decision: str | None = None,
    result: str | None = None,
    conversation_id: UUID | None = None,
    action_id: UUID | None = None,
    customer_id: str | None = None,
) -> None:
    run(
        """INSERT INTO activity_log (tenant_id, conversation_id, action_id, customer_id, tool, inputs, decision, result)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            tenant_id,
            conversation_id,
            action_id,
            customer_id,
            tool,
            Jsonb(inputs or {}),
            decision,
            result[:2000] if result else result,
        ),
    )


def list_activity(tenant_id: int, limit: int, before: int | None) -> list[dict[str, Any]]:
    return rows(
        """SELECT * FROM activity_log WHERE tenant_id = %s AND (%s::bigint IS NULL OR id < %s)
                    ORDER BY id DESC LIMIT %s""",
        (tenant_id, before, before, limit),
    )


def take_model_call(tenant_id: int, per_minute: int) -> bool:
    """Counts one model call for this store. False if the store has used its share of this minute."""
    recent = one(
        """SELECT count(*) AS n FROM model_calls
                     WHERE tenant_id = %s AND created_at > clock_timestamp() - interval '60 seconds'""",
        (tenant_id,),
    )
    if recent["n"] >= per_minute:
        return False
    run("INSERT INTO model_calls (tenant_id) VALUES (%s)", (tenant_id,))
    run(
        "DELETE FROM model_calls WHERE tenant_id = %s AND created_at < clock_timestamp() - interval '1 hour'",
        (tenant_id,),
    )
    return True
