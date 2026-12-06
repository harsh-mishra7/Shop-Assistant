"""Rows turned into the JSON the frontend expects."""

from datetime import timedelta

from app.actions import describe, executor
from app.config import settings
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.policy.values import CURRENCIES, REFUND_REASONS


def action_card(action: dict) -> dict:
    confirm_label, decline_label = describe.labels(action)
    return {
        "id": str(action["id"]),
        "kind": action["kind"],
        "status": action["status"],
        "summary": describe.summary(action),
        "confirmLabel": confirm_label,
        "declineLabel": decline_label,
        "expiresAt": (
            action["created_at"] + timedelta(minutes=executor.PROPOSAL_MINUTES)
        ).isoformat(),
    }


def messages(tenant_id: int, conversation_id) -> tuple[list[dict], list[dict]]:
    actions_db.expire_old_proposals(tenant_id, conversation_id, executor.PROPOSAL_MINUTES)
    actions = actions_db.list_actions(tenant_id, conversation_id)
    by_id = {action["id"]: action for action in actions}
    result = []
    for message in chat_db.list_messages(tenant_id, conversation_id):
        item = {
            "id": message["id"],
            "role": message["role"],
            "text": message["text"],
            "createdAt": message["created_at"].isoformat(),
        }
        if message["action_id"] in by_id:
            item["action"] = action_card(by_id[message["action_id"]])
        result.append(item)
    return result, actions


def conversation(conv: dict) -> dict:
    return {
        "status": conv["status"],
        "verified": conv["customer_id"] is not None,
        "verifiedBy": conv["verified_by"],
        "customerName": conv["customer_name"],
        "messages": messages(conv["tenant_id"], conv["id"])[0],
    }


def conversation_detail(conv: dict) -> dict:
    items, actions = messages(conv["tenant_id"], conv["id"])
    return {
        "id": str(conv["id"]),
        "status": conv["status"],
        "customerId": conv["customer_id"],
        "customerName": conv["customer_name"],
        "verifiedBy": conv["verified_by"],
        "handoffSummary": conv["handoff_summary"],
        "messages": items,
        "actions": [
            {
                "id": str(a["id"]),
                "kind": a["kind"],
                "orderId": a["order_id"],
                "status": a["status"],
                "summary": describe.summary(a),
                "createdAt": a["created_at"].isoformat(),
            }
            for a in actions
        ],
    }


def approval(action: dict) -> dict:
    """A request waiting for the operator, as shown on the Approvals screen."""
    details = action["details"]
    rule = action["approval_reason"] or ""
    return {
        "id": str(action["id"]),
        "conversationId": str(action["conversation_id"]),
        "customerId": action["customer_id"],
        "customerName": action["customer_name"],
        "orderId": action["order_id"],
        "kind": action["kind"],
        "amount": details.get("amount"),
        "currency": details.get("currency") or "",
        "reason": details.get("reason"),
        "approvalReason": describe.APPROVAL_REASONS.get(
            rule, "The store's policy requires approval"
        ),
        "summary": describe.summary(action),
        "createdAt": action["created_at"].isoformat(),
    }


def widget_snippet(tenant: dict) -> str:
    return (
        f'<script src="{settings().frontend_url}/widget.js" data-tenant="{tenant["public_id"]}" '
        'data-identity-endpoint="/api/support/identity-token" async></script>'
    )


def store(tenant: dict) -> dict:
    return {
        "name": tenant["name"],
        "website": tenant["allowed_origin"],
        "currency": tenant["currency"],
        "status": tenant["status"],
        "publicId": tenant["public_id"],
        "apiBaseUrl": tenant["api_base_url"],
        "widgetSnippet": widget_snippet(tenant),
        "policy": tenant["policy"],
        "policySources": tenant["policy_sources"],
        "suggestions": tenant["policy_suggestions"],
        "options": {
            "reasons": [
                {"value": value, "label": label} for value, label in REFUND_REASONS.items()
            ],
            "currencies": CURRENCIES,
        },
    }


def me(session, tenant: dict) -> dict:
    return {
        "operator": {"name": session.operator_name, "email": session.operator_email},
        "store": {
            "name": tenant["name"],
            "status": tenant["status"],
            "publicId": tenant["public_id"],
        },
    }
