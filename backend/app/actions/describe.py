"""The words for an action: on the confirmation card, in the dashboard and in fixed outcome messages."""

from app.money import money
from app.policy.values import REFUND_REASONS

PAID_TO = {
    "upi": "to your UPI account",
    "card": "to your card",
    "netbanking": "to your bank account",
}

APPROVAL_REASONS = {
    "above_approval_threshold": "Refund amount is above the store's approval threshold",
}


def summary(action: dict) -> str:
    d, order = action["details"], action["order_id"]
    if action["kind"] == "refund":
        reason = REFUND_REASONS.get(d.get("reason", ""), d.get("reason", "")).lower()
        return f"Refund {money(d['amount'], d['currency'])} for order {order} ({reason})"
    if action["kind"] == "cancel":
        return f"Cancel order {order}"
    a = d["address"]
    return (
        f"Change the delivery address of order {order} to: {a['name']}, {a['line1']}, {a['city']}, "
        f"{a['state']} {a['pincode']}, phone {a['phone']}"
    )


def labels(action: dict) -> tuple[str, str]:
    d = action["details"]
    if action["kind"] == "refund":
        amount = money(d["amount"], d["currency"])
        return (
            (f"Request refund {amount}", "Don't request")
            if action["needs_approval"]
            else (f"Refund {amount}", "Don't refund")
        )
    if action["kind"] == "cancel":
        return "Cancel order", "Keep order"
    return "Change address", "Keep current address"


def done_text(action: dict, payment_method: str = "") -> str:
    d, order = action["details"], action["order_id"]
    if action["kind"] == "refund":
        where = PAID_TO.get(payment_method, "to your original payment method")
        return f"Done. {money(d['amount'], d['currency'])} for order {order} has been refunded {where}."
    if action["kind"] == "cancel":
        return f"Done. Order {order} has been cancelled."
    a = d["address"]
    return (
        f"Done. Order {order} will now be delivered to {a['name']}, {a['line1']}, {a['city']}, "
        f"{a['state']} {a['pincode']}."
    )


def what(action: dict) -> str:
    return {"refund": "refund", "cancel": "cancellation", "address_change": "address change"}[
        action["kind"]
    ]
