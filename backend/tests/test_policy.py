"""The policy engine on its edges. No model, no database."""

from datetime import datetime, timedelta, timezone

import pytest

from app.connectors.base import Order
from app.policy import engine
from app.policy.text import policy_sentences
from app.policy.values import Policy

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
POLICY = Policy.model_validate(
    {
        "refund": {
            "enabled": True,
            "windowDays": 7,
            "approvalAbove": 5000,
            "reasons": ["damaged", "wrong_item", "size_issue", "other"],
        },
        "cancel": {"enabled": True, "allowedStatuses": ["pending"]},
        "addressChange": {"enabled": True, "allowedStatuses": ["pending"]},
        "undelivered": {"handoffAfterDaysShipped": 7},
    }
)


def make(status="delivered", total=2499, delivered=3.0, shipped=5.0, payment="upi", refunded=0):
    return Order(
        id="DR-1",
        customer_id="1",
        status=status,
        payment_method=payment,
        total=total,
        refunded_amount=refunded,
        refundable_amount=total - refunded if status in ("shipped", "delivered") else 0,
        placed_at=NOW - timedelta(days=20),
        shipped_at=NOW - timedelta(days=shipped)
        if status in ("shipped", "delivered", "refunded")
        else None,
        delivered_at=NOW - timedelta(days=delivered)
        if status in ("delivered", "refunded")
        else None,
        cancelled_at=None,
        address=None,
    )


def refund(order, reason="damaged", policy=POLICY):
    decision = engine.check_refund(policy, order, reason, NOW)
    return decision.outcome, decision.code


def test_refund_inside_window():
    assert refund(make()) == ("allow", "ok")


def test_refund_window_edges():
    assert refund(make(delivered=7))[0] == "allow"  # day 7 exactly
    assert refund(make(delivered=7.01)) == ("deny", "outside_refund_window")
    assert refund(make(delivered=8)) == ("deny", "outside_refund_window")


def test_refund_window_is_the_stores_own():
    wider = POLICY.model_copy(
        update={"refund": POLICY.refund.model_copy(update={"windowDays": 14})}
    )
    assert refund(make(delivered=12)) == ("deny", "outside_refund_window")
    assert refund(make(delivered=12), policy=wider)[0] == "allow"


def test_refund_approval_edges():
    assert refund(make(total=5000)) == ("allow", "ok")
    assert refund(make(total=5001)) == ("needs_approval", "above_approval_threshold")


def test_refund_approval_uses_remaining_amount():
    assert refund(make(total=6000, refunded=1500)) == ("allow", "ok")


@pytest.mark.parametrize(
    "status,code",
    [
        ("pending", "not_shipped_cancel_instead"),
        ("cancelled", "order_cancelled"),
        ("refunded", "already_refunded"),
    ],
)
def test_refund_by_status(status, code):
    assert refund(make(status=status)) == ("deny", code)


def test_refund_shipped_not_delivered():
    assert refund(make(status="shipped", shipped=7)) == ("deny", "not_delivered_yet")
    assert refund(make(status="shipped", shipped=8)) == ("deny", "undelivered_handoff")


def test_refund_reason_and_switch_and_cash():
    limited = POLICY.model_copy(
        update={"refund": POLICY.refund.model_copy(update={"reasons": ["damaged"]})}
    )
    assert refund(make(), "size_issue", limited) == ("deny", "reason_not_accepted")
    off = POLICY.model_copy(update={"refund": POLICY.refund.model_copy(update={"enabled": False})})
    assert refund(make(), policy=off) == ("deny", "refunds_not_offered")
    assert refund(make(payment="cod")) == ("deny", "cash_order_handoff")


@pytest.mark.parametrize(
    "status,outcome",
    [
        ("pending", "allow"),
        ("shipped", "deny"),
        ("delivered", "deny"),
        ("cancelled", "deny"),
        ("refunded", "deny"),
    ],
)
def test_cancel_and_address_by_status(status, outcome):
    assert engine.check_cancel(POLICY, make(status=status), NOW).outcome == outcome
    assert engine.check_address_change(POLICY, make(status=status), NOW).outcome == outcome


def test_switched_off_actions():
    off = POLICY.model_copy(
        update={
            "cancel": POLICY.cancel.model_copy(update={"enabled": False}),
            "addressChange": POLICY.addressChange.model_copy(update={"enabled": False}),
        }
    )
    assert engine.check_cancel(off, make(status="pending"), NOW).code == "cancellations_not_offered"
    assert (
        engine.check_address_change(off, make(status="pending"), NOW).code
        == "address_changes_not_offered"
    )


def test_every_code_has_an_explanation():
    import inspect
    import re

    codes = set(
        re.findall(r'Decision\((?:DENY|NEEDS_APPROVAL), "(\w+)"\)', inspect.getsource(engine))
    )
    assert codes and codes <= set(engine.EXPLANATIONS)


def test_prompt_text_comes_from_the_values():
    text = policy_sentences(POLICY, "INR")
    assert "within 7 days of delivery" in text and "₹5,000" in text
    wider = POLICY.model_copy(
        update={"refund": POLICY.refund.model_copy(update={"windowDays": 14, "approvalAbove": 900})}
    )
    text = policy_sentences(wider, "USD")
    assert "within 14 days of delivery" in text and "$900" in text


@pytest.mark.parametrize(
    "change",
    [
        {"refund": {"enabled": True, "windowDays": 0, "approvalAbove": 1, "reasons": ["damaged"]}},
        {
            "refund": {
                "enabled": True,
                "windowDays": 7.5,
                "approvalAbove": 1,
                "reasons": ["damaged"],
            }
        },
        {"refund": {"enabled": True, "windowDays": 7, "approvalAbove": -1, "reasons": ["damaged"]}},
        {"refund": {"enabled": True, "windowDays": 7, "approvalAbove": 1, "reasons": []}},
        {"refund": {"enabled": True, "windowDays": 7, "approvalAbove": 1, "reasons": ["because"]}},
        {"refund": {"enabled": "yes", "windowDays": 7, "approvalAbove": 1, "reasons": ["damaged"]}},
        {"cancel": {"enabled": True, "allowedStatuses": ["shipped"]}},
        {"undelivered": {"handoffAfterDaysShipped": 0}},
        {"extra": 1},
    ],
)
def test_policy_values_are_validated(change):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Policy.model_validate({**POLICY.model_dump(), **change})
