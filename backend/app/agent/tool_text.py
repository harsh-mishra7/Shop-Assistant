"""Turning orders into the short text a tool returns to the model.

Tool results state the facts the model needs for its reply: status, dates, amounts.
Dates are given with "N days ago" worked out by code, so the model never does date maths.
"""

from datetime import datetime

from app.agent.turn import Turn
from app.connectors.base import Order
from app.money import money
from app.policy import engine


def day(when: datetime | None, now: datetime) -> str:
    """For example "2026-12-03 (3 days ago)"."""
    if when is None:
        return "not yet"
    days = (now - when).days
    if days <= 0:
        ago = "today"
    elif days == 1:
        ago = "1 day ago"
    else:
        ago = f"{days} days ago"
    return f"{when.date().isoformat()} ({ago})"


def order_line(turn: Turn, order: Order) -> str:
    """One line per order, for the order list."""
    items = "; ".join(order.items) or "items unknown"
    total = money(order.total, turn.currency)
    return f"{order.id}: {order.status}, placed {day(order.placed_at, turn.now)}, total {total}, {items}"


def order_details(turn: Turn, order: Order) -> str:
    """Everything about one order, ending with what the policy allows for it right now."""
    now, currency = turn.now, turn.currency

    dates = (
        f"Placed: {day(order.placed_at, now)}. "
        f"Shipped: {day(order.shipped_at, now)}. "
        f"Delivered: {day(order.delivered_at, now)}."
    )
    if order.cancelled_at:
        dates += f" Cancelled: {day(order.cancelled_at, now)}."

    amounts = (
        f"Total: {money(order.total, currency)}. "
        f"Already refunded: {money(order.refunded_amount, currency)}. "
        f"Refundable now: {money(order.refundable_amount, currency)}. "
        f"Paid by: {order.payment_method or 'unknown'}."
    )

    lines = [
        f"Order {order.id}. Status: {order.status}.",
        dates,
        amounts,
        "Items: " + ("; ".join(order.items) or "unknown"),
    ]
    if order.address:
        lines.append("Delivery address: " + order.address.one_line())
    for refund in order.refunds:
        amount = money(refund.amount, currency)
        lines.append(
            f"Refund on record: {amount} on {day(refund.created_at, now)} ({refund.reason})."
        )

    lines.append("Right now, by the store's policy:")
    lines.append(what_is_possible(turn, order))
    return "\n".join(lines)


def what_is_possible(turn: Turn, order: Order) -> str:
    """What the policy engine would say about this order right now.

    This is a hint that helps the model answer correctly. It is not the decision:
    the real check runs again when a proposal is made and again when it is executed.
    """
    policy, now = turn.policy, turn.now

    # The refund check needs a reason. Any accepted reason gives the same answer here.
    any_accepted_reason = policy.refund.reasons[0]

    checks = [
        ("refund", engine.check_refund(policy, order, any_accepted_reason, now)),
        ("cancel", engine.check_cancel(policy, order, now)),
        ("address change", engine.check_address_change(policy, order, now)),
    ]
    return "\n".join(_possible_line(label, decision) for label, decision in checks)


def _possible_line(label: str, decision: engine.Decision) -> str:
    explanation = engine.EXPLANATIONS.get(decision.code, decision.code)
    if decision.outcome == engine.ALLOW:
        return f"{label}: possible"
    if decision.outcome == engine.NEEDS_APPROVAL:
        return f"{label}: possible, but needs the store team's approval ({explanation})"
    return f"{label}: not possible. {explanation}"
