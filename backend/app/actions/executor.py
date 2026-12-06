"""The action executor: the single place where a change is really carried out.

Three paths end here and pass the same checks:

  1. the customer presses the confirm button      -> confirm() -> execute()
  2. the customer types yes (confirm_action tool)  -> confirm() -> execute()
  3. an operator approves a waiting request        -> decide()  -> execute()

Reading order: Outcome, confirm(), execute() and its three steps, then decide().
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.actions import describe
from app.connectors import connector_for
from app.connectors.base import Address, Order, StoreConnector, StoreError
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.db import tenants as tenants_db
from app.db.core import tx
from app.db.log import log_activity
from app.money import money
from app.policy import engine
from app.policy.values import Policy

PROPOSAL_MINUTES = 10


@dataclass(frozen=True)
class Outcome:
    """What happened to an action.

    status         executed | pending_approval | failed | rejected | refused | retry
                   "refused" means the action was not touched at all.
                   "retry" means the store did not answer, so the action stays as it was.
    code           a short machine-readable reason, saved in the activity log
    customer_text  fixed wording, safe to show the customer as it is
    facts          the same outcome stated for the model
    """

    status: str
    code: str
    customer_text: str
    facts: str


# Fixed sentences shown to the customer.
ORDER_CHANGED = (
    "I couldn't complete that because the order has changed since I checked it. "
    "Nothing was changed."
)
STORE_UNREACHABLE = (
    "I couldn't reach the store's system just now, so nothing was changed. "
    "Please try again in a moment."
)
NOT_OPEN = Outcome(
    status="refused",
    code="proposal_not_open",
    customer_text="That request is no longer open. Nothing was changed.",
    facts="That proposal is no longer open. Nothing was changed.",
)


# ---------------------------------------------------------------------------
# Confirmation: the customer said yes
# ---------------------------------------------------------------------------


def confirm(tenant: dict, conversation: dict, action_id: UUID, via: str) -> Outcome:
    """The customer said yes to a proposal. `via` is "button" or "typed_yes".

    Refuses unless all of these are true:
      - the proposal belongs to this conversation and this verified customer
      - its status is still "proposed"
      - it is less than 10 minutes old
      - it was created before the customer's latest message
    """
    tenant_id = tenant["id"]
    action = actions_db.get_action(tenant_id, action_id)

    refusal = _reason_to_refuse(tenant_id, conversation, action)
    if refusal is not None:
        log_activity(
            tenant_id,
            tool="confirm_action",
            inputs={"proposalId": str(action_id), "via": via},
            decision="refused",
            result=refusal.code,
            conversation_id=conversation["id"],
            action_id=action_id if action else None,
            customer_id=conversation["customer_id"],
        )
        return refusal

    return execute(tenant, action_id)


def _reason_to_refuse(tenant_id: int, conversation: dict, action: dict | None) -> Outcome | None:
    """Returns the refusal if the confirmation is not valid, or None if it is."""
    customer_id = conversation["customer_id"]

    belongs_here = (
        action is not None
        and action["conversation_id"] == conversation["id"]
        and customer_id is not None
        and action["customer_id"] == customer_id
    )
    if action is None or not belongs_here:
        return Outcome(
            status="refused",
            code="proposal_not_found",
            customer_text="I couldn't find that request. Nothing was changed.",
            facts="No such proposal in this conversation. Nothing was changed.",
        )

    if action["status"] != "proposed":
        return Outcome(
            status="refused",
            code="proposal_not_open",
            customer_text="That request is no longer open. Nothing was changed.",
            facts=(
                f"That proposal is no longer open (status: {action['status']}). "
                "Nothing was changed. If the customer still wants it, make a new proposal."
            ),
        )

    age = datetime.now(timezone.utc) - action["created_at"]
    if age > timedelta(minutes=PROPOSAL_MINUTES):
        actions_db.expire_old_proposals(tenant_id, conversation["id"], PROPOSAL_MINUTES)
        return Outcome(
            status="refused",
            code="proposal_expired",
            customer_text="That request has expired. Ask me again if you still want it.",
            facts=(
                "The proposal expired (older than 10 minutes). Nothing was changed. "
                "Make a new proposal if the customer still wants it."
            ),
        )

    # The yes must come after the proposal. This is the rule that stops the model from
    # proposing and confirming in the same turn: a proposal made in this turn is newer
    # than the customer's latest message.
    latest_message = chat_db.latest_customer_message_time(tenant_id, conversation["id"])
    if latest_message is None or action["created_at"] >= latest_message:
        return Outcome(
            status="refused",
            code="not_confirmed_yet",
            customer_text="Nothing was changed.",
            facts=(
                "The customer has not confirmed this proposal yet: it was created after "
                "their latest message. Nothing was changed. Wait for the customer to press "
                "the button or clearly say yes."
            ),
        )

    return None


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def execute(tenant: dict, action_id: UUID, approval: dict | None = None) -> Outcome:
    """Runs one action.

    `approval` is None when the customer confirmed, and {"operator_id", "note"} when an
    operator approved a waiting request.
    """
    tenant_id = tenant["id"]
    tenant = tenants_db.get_tenant(tenant_id)  # read again: the policy as it is right now
    policy = Policy.model_validate(tenant["policy"])
    connector = connector_for(tenant)
    expected_status = "pending_approval" if approval else "proposed"

    with tx() as conn:
        # Step 1: lock the row, so a double click cannot run the action twice.
        action = actions_db.get_action(tenant_id, action_id, conn, lock=True)
        if not action or action["status"] != expected_status:
            return NOT_OPEN

        # Step 2: fetch the order again and rerun the ownership and policy checks.
        # Step 3: if the policy says "needs approval" and nobody approved, stop there.
        outcome, decision = _check_again(policy, connector, action, approved=approval is not None)

        # Step 4: call the store.
        result = None
        if outcome is None:
            outcome, result = _call_store(connector, action)

        # Step 5: save the result and write the activity log.
        _save(conn, action, outcome, decision, result, approval)
        return outcome


def _check_again(
    policy: Policy, connector: StoreConnector, action: dict, approved: bool
) -> tuple[Outcome | None, engine.Decision | None]:
    """Steps 2 and 3. Returns (None, decision) when the action may run, or (outcome, decision)
    when it must stop here."""
    try:
        order = connector.get_order(action["order_id"])
    except StoreError as error:
        return _store_did_not_answer(error), None

    if order is None or order.customer_id != action["customer_id"]:
        outcome = Outcome(
            status="failed",
            code="order_not_found",
            customer_text=ORDER_CHANGED,
            facts="The order could not be found any more. Nothing was changed.",
        )
        return outcome, None

    decision = check_policy(policy, action, order, datetime.now(timezone.utc))

    if decision.outcome == engine.DENY:
        explanation = engine.EXPLANATIONS.get(decision.code, decision.code)
        outcome = Outcome(
            status="failed",
            code=decision.code,
            customer_text=ORDER_CHANGED,
            facts=f"Not done. The policy no longer allows this: {explanation} Nothing was changed.",
        )
        return outcome, decision

    # The amount was fixed in the proposal. If the order's remaining amount is different
    # now, the customer agreed to something that no longer exists.
    if action["kind"] == "refund" and engine.refund_amount(order) != action["details"]["amount"]:
        outcome = Outcome(
            status="failed",
            code="amount_changed",
            customer_text=ORDER_CHANGED,
            facts=(
                "Not done. The refundable amount of the order changed since the proposal. "
                "Nothing was changed. Look the order up again."
            ),
        )
        return outcome, decision

    if decision.outcome == engine.NEEDS_APPROVAL and not approved:
        outcome = Outcome(
            status="pending_approval",
            code=decision.code,
            customer_text=(
                f"I've sent this {describe.what(action)} for review by our team. "
                "It isn't approved yet. You'll see the decision here in this chat."
            ),
            facts=(
                "Sent to the store's team for review. It is NOT approved or done yet. "
                "Tell the customer it is under review and that the decision will appear "
                "in this chat."
            ),
        )
        return outcome, decision

    return None, decision


def check_policy(policy: Policy, action: dict, order: Order, now: datetime) -> engine.Decision:
    if action["kind"] == "refund":
        return engine.check_refund(policy, order, action["details"]["reason"], now)
    if action["kind"] == "cancel":
        return engine.check_cancel(policy, order, now)
    return engine.check_address_change(policy, order, now)


def _call_store(connector: StoreConnector, action: dict) -> tuple[Outcome, dict | None]:
    """Step 4. Returns the outcome and, on success, the result to save."""
    order_id = action["order_id"]
    details = action["details"]

    try:
        if action["kind"] == "refund":
            # The idempotency key is built from the action id, so a retry after a timeout
            # cannot refund twice.
            idempotency_key = f"agentx-{action['id']}"
            order = connector.refund_order(
                order_id, details["amount"], details["reason"], idempotency_key
            )
        elif action["kind"] == "cancel":
            order = connector.cancel_order(order_id)
        else:
            order = connector.update_address(order_id, Address(**details["address"]))
    except StoreError as error:
        if error.code == "store_unavailable":
            return _store_did_not_answer(error), None
        outcome = Outcome(
            status="failed",
            code=error.code,
            customer_text="The store's system refused that, so nothing was changed.",
            facts=f"Not done. The store refused: {error.message} Nothing was changed.",
        )
        return outcome, None

    outcome = Outcome(
        status="executed",
        code="ok",
        customer_text=describe.done_text(action, order.payment_method),
        facts=(
            f"Done and confirmed by the store. {describe.summary(action)}. "
            f"The order status is now '{order.status}'."
        ),
    )
    result = {"orderStatus": order.status, "refundedAmount": order.refunded_amount}
    return outcome, result


def _store_did_not_answer(error: StoreError) -> Outcome:
    """The action keeps its status, so the customer or the operator can try again."""
    return Outcome(
        status="retry",
        code=error.code,
        customer_text=STORE_UNREACHABLE,
        facts=(
            "The store's system did not respond. It is not known to be done. "
            "The customer can try again."
        ),
    )


def _save(
    conn,
    action: dict,
    outcome: Outcome,
    decision: engine.Decision | None,
    result: dict | None,
    approval: dict | None,
) -> None:
    """Step 5. Updates the action row (unless the outcome is "retry") and logs what happened."""
    tenant_id = action["tenant_id"]

    if outcome.status != "retry":
        actions_db.update_action(
            conn,
            tenant_id,
            action["id"],
            status=outcome.status,
            result=result or {"code": outcome.code},
            policy_decision=decision.as_dict() if decision else None,
            decided_by=approval["operator_id"] if approval else None,
            operator_note=approval.get("note") if approval else None,
        )

    log_activity(
        tenant_id,
        tool="execute_" + action["kind"],
        inputs={
            "orderId": action["order_id"],
            **action["details"],
            "approvedByOperator": approval is not None,
        },
        decision=decision.outcome if decision else None,
        result=f"{outcome.status}: {outcome.code}",
        conversation_id=action["conversation_id"],
        action_id=action["id"],
        customer_id=action["customer_id"],
    )


# ---------------------------------------------------------------------------
# The operator's decision on a waiting request
# ---------------------------------------------------------------------------

NOT_WAITING = Outcome(status="refused", code="not_waiting", customer_text="", facts="")
NOT_WAITING_LINE = "This request is no longer waiting for a decision."


def decide(
    tenant: dict, action_id: UUID, operator_id: int, approve: bool, note: str | None
) -> tuple[Outcome, str]:
    """An operator approves or rejects a waiting request.

    Returns the outcome and one line to show the operator. The customer is told with a
    fixed template posted into the chat, not by the model.
    """
    action = actions_db.get_action(tenant["id"], action_id)
    if not action or action["status"] != "pending_approval":
        return NOT_WAITING, NOT_WAITING_LINE

    if approve:
        return _approve(tenant, action, operator_id, note)
    return _reject(tenant, action, operator_id, note)


def _reject(tenant: dict, action: dict, operator_id: int, note: str | None) -> tuple[Outcome, str]:
    tenant_id = tenant["id"]

    with tx() as conn:
        locked = actions_db.get_action(tenant_id, action["id"], conn, lock=True)
        if locked is None or locked["status"] != "pending_approval":
            return NOT_WAITING, NOT_WAITING_LINE
        actions_db.update_action(
            conn,
            tenant_id,
            action["id"],
            status="rejected",
            result={"code": "rejected"},
            decided_by=operator_id,
            operator_note=note,
        )

    log_activity(
        tenant_id,
        tool="operator_decision",
        inputs={"orderId": action["order_id"], "note": note or ""},
        decision="rejected",
        result="rejected",
        conversation_id=action["conversation_id"],
        action_id=action["id"],
        customer_id=action["customer_id"],
    )

    what = describe.what(action)
    order_id = action["order_id"]
    customer_text = f"Your {what} request for order {order_id} was not approved." + _note_line(note)
    _tell_customer(
        action,
        note_for_model=f"The store's team rejected the {what} request for order {order_id}.",
        customer_text=customer_text,
    )

    outcome = Outcome(status="rejected", code="rejected", customer_text=customer_text, facts="")
    return outcome, "Rejected. The customer has been told."


def _approve(tenant: dict, action: dict, operator_id: int, note: str | None) -> tuple[Outcome, str]:
    outcome = execute(tenant, action["id"], approval={"operator_id": operator_id, "note": note})

    if outcome.status == "refused":
        return outcome, NOT_WAITING_LINE
    if outcome.status == "retry":
        line = (
            "The store's system did not respond, so nothing was done. "
            "The request is still waiting; try again."
        )
        return outcome, line

    what = describe.what(action)
    order_id = action["order_id"]

    if outcome.status == "executed":
        amount = ""
        if action["kind"] == "refund":
            amount = " of " + money(action["details"]["amount"], action["details"]["currency"])
        customer_text = f"Your {what}{amount} for order {order_id} has been approved and issued."
        operator_line = "Approved and carried out. The customer has been told."
    else:
        # The order changed between the request and the approval, so the recheck stopped it.
        reason = engine.EXPLANATIONS.get(
            outcome.code, "the order has changed since the request was made"
        )
        customer_text = (
            f"Your {what} request for order {order_id} was approved, but it could not be "
            "carried out because the order has changed since you asked. Nothing was changed."
        )
        operator_line = (
            f"Approved, but it did not run: {reason} Nothing was changed. "
            "The customer has been told."
        )

    customer_text += _note_line(note)
    _tell_customer(
        action,
        note_for_model=(
            f"The store's team approved the {what} request for order {order_id}. "
            f"Result: {outcome.facts}"
        ),
        customer_text=customer_text,
    )
    return outcome, operator_line


def _note_line(note: str | None) -> str:
    return f" Note from our team: {note}" if note else ""


def _tell_customer(action: dict, note_for_model: str, customer_text: str) -> None:
    # Imported here because app.agent imports this module.
    from app.agent.transcript import record_event

    record_event(
        action["tenant_id"],
        action["conversation_id"],
        note=note_for_model + " The customer was told.",
        agent_text=customer_text,
    )
