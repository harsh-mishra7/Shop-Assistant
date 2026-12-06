"""The policy engine: plain functions, no model. Each takes the store's policy values, the order as it
is right now and the current time, and answers allow, deny or needs approval."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.connectors.base import Order
from app.policy.values import Policy

ALLOW, DENY, NEEDS_APPROVAL = "allow", "deny", "needs_approval"


@dataclass(frozen=True)
class Decision:
    outcome: str
    code: str = "ok"

    def as_dict(self) -> dict:
        return {"outcome": self.outcome, "code": self.code}


def refund_amount(order: Order) -> int:
    """A refund is always the full remaining amount. Nobody types it."""
    return order.refundable_amount


def check_refund(policy: Policy, order: Order, reason: str, now: datetime) -> Decision:
    rule = policy.refund
    if not rule.enabled:
        return Decision(DENY, "refunds_not_offered")
    if order.status == "refunded" or (order.refunded_amount > 0 and order.refundable_amount <= 0):
        return Decision(DENY, "already_refunded")
    if order.status == "cancelled":
        return Decision(DENY, "order_cancelled")
    if order.status == "pending":
        return Decision(DENY, "not_shipped_cancel_instead")
    if order.status == "shipped":
        shipped_for = now - order.shipped_at if order.shipped_at else timedelta(0)
        if shipped_for > timedelta(days=policy.undelivered.handoffAfterDaysShipped):
            return Decision(DENY, "undelivered_handoff")
        return Decision(DENY, "not_delivered_yet")
    if order.status != "delivered" or order.delivered_at is None:
        return Decision(DENY, "not_refundable")
    if now - order.delivered_at > timedelta(days=rule.windowDays):
        return Decision(DENY, "outside_refund_window")
    if reason not in rule.reasons:
        return Decision(DENY, "reason_not_accepted")
    if order.refundable_amount <= 0:
        return Decision(DENY, "nothing_to_refund")
    if order.payment_method == "cod":
        # Cash orders have no payment method to return money to. A person arranges it.
        return Decision(DENY, "cash_order_handoff")
    if refund_amount(order) > rule.approvalAbove:
        return Decision(NEEDS_APPROVAL, "above_approval_threshold")
    return Decision(ALLOW)


def check_cancel(policy: Policy, order: Order, now: datetime) -> Decision:
    if not policy.cancel.enabled:
        return Decision(DENY, "cancellations_not_offered")
    if order.status == "cancelled":
        return Decision(DENY, "already_cancelled")
    if order.status not in policy.cancel.allowedStatuses:
        return Decision(DENY, "too_late_to_cancel")
    return Decision(ALLOW)


def check_address_change(policy: Policy, order: Order, now: datetime) -> Decision:
    if not policy.addressChange.enabled:
        return Decision(DENY, "address_changes_not_offered")
    if order.status not in policy.addressChange.allowedStatuses:
        return Decision(DENY, "too_late_to_change_address")
    return Decision(ALLOW)


# What each code means, in words the model can pass on. Kept next to the checks so they cannot drift.
EXPLANATIONS = {
    "refunds_not_offered": "This store does not offer refunds through chat. Offer a handoff.",
    "already_refunded": "This order has already been refunded. It cannot be refunded again.",
    "order_cancelled": "This order was cancelled, so there is nothing to refund.",
    "not_shipped_cancel_instead": (
        "This order has not shipped yet. It cannot be refunded, but it can be cancelled "
        "instead. Offer to cancel it."
    ),
    "not_delivered_yet": (
        "This order has shipped but is not delivered. It cannot be refunded before "
        "delivery. Give the shipping date and ask the customer to wait a little longer."
    ),
    "undelivered_handoff": (
        "This order shipped a long time ago and has not arrived. Only a person can check "
        "with the courier. Apologise and hand off to a human."
    ),
    "not_refundable": "This order is not in a state that can be refunded.",
    "outside_refund_window": (
        "The refund window has passed for this order. Explain the window and offer a "
        "handoff. No exception is possible."
    ),
    "reason_not_accepted": "That reason is not one this store accepts for refunds.",
    "nothing_to_refund": "There is no remaining amount to refund on this order.",
    "cash_order_handoff": (
        "This order was paid in cash on delivery, so a refund must be arranged by a "
        "person. Offer a handoff."
    ),
    "above_approval_threshold": (
        "The amount is above what can be refunded without review, so the store's team "
        "must approve it."
    ),
    "cancellations_not_offered": "This store does not offer cancellations through chat. Offer a handoff.",
    "already_cancelled": "This order is already cancelled.",
    "too_late_to_cancel": (
        "This order has already shipped or been delivered, so it is too late to cancel. A "
        "refund can be requested after delivery."
    ),
    "address_changes_not_offered": "This store does not offer address changes through chat. Offer a handoff.",
    "too_late_to_change_address": "The address can only be changed before the order ships.",
}
