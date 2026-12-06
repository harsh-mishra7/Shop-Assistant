"""Proposals and what became of them."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from app.db.core import Conn, one, row, rows, run


def create_action(
    tenant_id: int,
    *,
    action_id: UUID,
    conversation_id: UUID,
    customer_id: str,
    kind: str,
    order_id: str,
    details: dict,
    needs_approval: bool,
    approval_reason: str | None,
    policy_decision: dict,
) -> dict[str, Any]:
    """Saves a proposal and withdraws any older one still open in the conversation."""
    from app.db.core import tx

    with tx() as conn:
        conn.execute(
            """UPDATE actions SET status = 'cancelled', updated_at = clock_timestamp()
                         WHERE tenant_id = %s AND conversation_id = %s AND status = 'proposed'""",
            (tenant_id, conversation_id),
        )
        return one(
            """INSERT INTO actions (id, tenant_id, conversation_id, customer_id, kind, order_id, details,
                                    needs_approval, approval_reason, policy_decision)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (
                action_id,
                tenant_id,
                conversation_id,
                customer_id,
                kind,
                order_id,
                Jsonb(details),
                needs_approval,
                approval_reason,
                Jsonb(policy_decision),
            ),
            conn,
        )


def get_action(
    tenant_id: int, action_id: UUID, conn: Conn | None = None, lock: bool = False
) -> dict[str, Any] | None:
    sql = "SELECT * FROM actions WHERE tenant_id = %s AND id = %s" + (
        " FOR NO KEY UPDATE" if lock else ""
    )
    return row(sql, (tenant_id, action_id), conn)


def update_action(
    conn: Conn,
    tenant_id: int,
    action_id: UUID,
    *,
    status: str,
    result: dict | None = None,
    policy_decision: dict | None = None,
    decided_by: int | None = None,
    operator_note: str | None = None,
) -> None:
    run(
        """UPDATE actions SET status = %s, updated_at = clock_timestamp(),
                  result = COALESCE(%s, result), policy_decision = COALESCE(%s, policy_decision),
                  decided_by = COALESCE(%s, decided_by), operator_note = COALESCE(%s, operator_note)
            WHERE tenant_id = %s AND id = %s""",
        (
            status,
            Jsonb(result) if result is not None else None,
            Jsonb(policy_decision) if policy_decision is not None else None,
            decided_by,
            operator_note,
            tenant_id,
            action_id,
        ),
        conn,
    )


def cancel_action(tenant_id: int, conversation_id: UUID, action_id: UUID) -> bool:
    return (
        run(
            """UPDATE actions SET status = 'cancelled', updated_at = clock_timestamp()
                   WHERE tenant_id = %s AND conversation_id = %s AND id = %s AND status = 'proposed'""",
            (tenant_id, conversation_id, action_id),
        )
        == 1
    )


def expire_old_proposals(tenant_id: int, conversation_id: UUID, minutes: int) -> None:
    run(
        """UPDATE actions SET status = 'expired', updated_at = clock_timestamp()
            WHERE tenant_id = %s AND conversation_id = %s AND status = 'proposed'
              AND created_at < clock_timestamp() - make_interval(mins => %s)""",
        (tenant_id, conversation_id, minutes),
    )


def list_actions(tenant_id: int, conversation_id: UUID) -> list[dict[str, Any]]:
    return rows(
        "SELECT * FROM actions WHERE tenant_id = %s AND conversation_id = %s ORDER BY created_at",
        (tenant_id, conversation_id),
    )


def list_pending_approvals(tenant_id: int) -> list[dict[str, Any]]:
    return rows(
        """SELECT a.*, c.customer_name FROM actions a
             JOIN conversations c ON c.id = a.conversation_id AND c.tenant_id = a.tenant_id
            WHERE a.tenant_id = %s AND a.status = 'pending_approval' ORDER BY a.created_at""",
        (tenant_id,),
    )
