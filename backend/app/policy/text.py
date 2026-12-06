"""Turns a store's policy values into the sentences shown to the model.
Generated from the same values the engine checks, so the two cannot disagree."""

from app.money import money
from app.policy.values import REFUND_REASONS, Policy


def policy_sentences(policy: Policy, currency: str) -> str:
    lines: list[str] = []
    refund = policy.refund
    if refund.enabled:
        reasons = ", ".join(f"{REFUND_REASONS[r].lower()} ({r})" for r in refund.reasons)
        lines += [
            f"- Refunds: allowed for a delivered order within {refund.windowDays} days of delivery. "
            f"Day {refund.windowDays} is still allowed; after that it is not.",
            "- A refund is always the full remaining amount of the order. Partial refunds are handled by a person: hand off.",
            f"- Accepted refund reasons: {reasons}. Ask the customer for the reason before proposing.",
            f"- A refund above {money(refund.approvalAbove, currency)} needs approval from the store's team. "
            "After the customer confirms it is 'under review', never 'done'.",
            "- An order that is already refunded cannot be refunded again.",
            "- An order paid in cash on delivery cannot be refunded here: hand off.",
        ]
    else:
        lines.append("- Refunds: not offered through this chat. Offer a handoff to a person.")
    lines += [
        "- An order that has not shipped (pending) cannot be refunded; it can be cancelled instead.",
        f"- An order that shipped but has not arrived cannot be refunded. If it shipped "
        f"{policy.undelivered.handoffAfterDaysShipped} days ago or less, give the shipping date and ask the customer "
        f"to wait a little longer. If it shipped more than {policy.undelivered.handoffAfterDaysShipped} days ago, "
        "apologise and hand off to a person.",
    ]
    if policy.cancel.enabled:
        lines.append(
            "- Cancellations: allowed only while the order is pending (not yet shipped). A shipped or "
            "delivered order cannot be cancelled; a refund can be requested after delivery."
        )
    else:
        lines.append("- Cancellations: not offered through this chat. Offer a handoff to a person.")
    if policy.addressChange.enabled:
        lines.append(
            "- Address changes: allowed only while the order is pending (not yet shipped). Collect the "
            "full new address first: recipient name, phone, street address, city, state and postal code."
        )
    else:
        lines.append(
            "- Address changes: not offered through this chat. Offer a handoff to a person."
        )
    return "\n".join(lines)
