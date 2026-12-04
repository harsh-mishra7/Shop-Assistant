"""The action executor: the single place where a change is really carried out.

Three paths end here and pass the same checks: the customer's button, a typed yes (the model's
confirm_action tool), and an operator's approval."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.actions import describe
from app.connectors import connector_for
from app.connectors.base import Address, Order, StoreError
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.db import tenants as tenants_db
from app.db.core import tx
from app.db.log import log_activity
from app.policy import engine
from app.policy.values import Policy

PROPOSAL_MINUTES = 10


@dataclass(frozen=True)
class Outcome:
    status: str            # executed | pending_approval | failed | refused | retry
    code: str
    customer_text: str     # fixed wording, safe to show the customer as it is
    facts: str             # the same outcome stated for the model


def _refused(code: str, customer_text: str, facts: str) -> Outcome:
    return Outcome("refused", code, customer_text, facts)


CHANGED = "I couldn't complete that because the order has changed since I checked it. Nothing was changed."
UNREACHABLE = "I couldn't reach the store's system just now, so nothing was changed. Please try again in a moment."


def check_policy(policy: Policy, action: dict, order: Order, now: datetime) -> engine.Decision:
    if action["kind"] == "refund":
        return engine.check_refund(policy, order, action["details"]["reason"], now)
    if action["kind"] == "cancel":
        return engine.check_cancel(policy, order, now)
    return engine.check_address_change(policy, order, now)


def confirm(tenant: dict, conversation: dict, action_id: UUID, via: str) -> Outcome:
    """The customer said yes to a proposal, by button or in words. Refuses unless every condition holds."""
    tenant_id = tenant["id"]
    action = actions_db.get_action(tenant_id, action_id)

    def refuse(code: str, customer_text: str, facts: str) -> Outcome:
        log_activity(tenant_id, tool="confirm_action", inputs={"proposalId": str(action_id), "via": via},
                     decision="refused", result=code, conversation_id=conversation["id"],
                     action_id=action_id if action else None, customer_id=conversation["customer_id"])
        return _refused(code, customer_text, facts)

    if (not action or action["conversation_id"] != conversation["id"]
            or not conversation["customer_id"] or action["customer_id"] != conversation["customer_id"]):
        return refuse("proposal_not_found", "I couldn't find that request. Nothing was changed.",
                      "No such proposal in this conversation. Nothing was changed.")
    if action["status"] != "proposed":
        return refuse("proposal_not_open", "That request is no longer open. Nothing was changed.",
                      f"That proposal is no longer open (status: {action['status']}). Nothing was changed. "
                      "If the customer still wants it, make a new proposal.")
    if datetime.now(timezone.utc) - action["created_at"] > timedelta(minutes=PROPOSAL_MINUTES):
        actions_db.expire_old_proposals(tenant_id, conversation["id"], PROPOSAL_MINUTES)
        return refuse("proposal_expired", "That request has expired. Ask me again if you still want it.",
                      "The proposal expired (older than 10 minutes). Nothing was changed. Make a new proposal if the customer still wants it.")
    latest = chat_db.latest_customer_message_time(tenant_id, conversation["id"])
    if latest is None or action["created_at"] >= latest:
        # The yes must come after the proposal. This is what stops propose-and-confirm in one turn.
        return refuse("not_confirmed_yet", "Nothing was changed.",
                      "The customer has not confirmed this proposal yet: it was created after their latest message. "
                      "Nothing was changed. Wait for the customer to press the button or clearly say yes.")
    return execute(tenant, action_id)


def execute(tenant: dict, action_id: UUID, approval: dict | None = None) -> Outcome:
    """Runs one action. `approval` is {"operator_id", "note"} when an operator approved it."""
    tenant_id = tenant["id"]
    tenant = tenants_db.get_tenant(tenant_id)             # the policy as it is right now
    policy = Policy.model_validate(tenant["policy"])
    connector = connector_for(tenant)
    expected = "pending_approval" if approval else "proposed"

    with tx() as conn:
        # 1. Lock the row, so a double click cannot run it twice.
        action = actions_db.get_action(tenant_id, action_id, conn, lock=True)
        if not action or action["status"] != expected:
            return _refused("proposal_not_open", "That request is no longer open. Nothing was changed.",
                            "That proposal is no longer open. Nothing was changed.")

        def finish(status: str, code: str, customer_text: str, facts: str, result: dict | None = None,
                   decision: engine.Decision | None = None) -> Outcome:
            if status != "retry":
                actions_db.update_action(
                    conn, tenant_id, action_id, status=status, result=result or {"code": code},
                    policy_decision=decision.as_dict() if decision else None,
                    decided_by=approval["operator_id"] if approval else None,
                    operator_note=approval.get("note") if approval else None)
            log_activity(tenant_id, tool="execute_" + action["kind"],
                         inputs={"orderId": action["order_id"], **action["details"],
                                 "approvedByOperator": bool(approval)},
                         decision=decision.outcome if decision else None, result=f"{status}: {code}",
                         conversation_id=action["conversation_id"], action_id=action_id,
                         customer_id=action["customer_id"])
            return Outcome(status, code, customer_text, facts)

        # 2. Fetch the order again and rerun the ownership and policy checks.
        try:
            order = connector.get_order(action["order_id"])
        except StoreError as error:
            return finish("retry", error.code, UNREACHABLE, "The store's system did not respond. Nothing was changed. The customer can try again.")
        if order is None or order.customer_id != action["customer_id"]:
            return finish("failed", "order_not_found", CHANGED, "The order could not be found any more. Nothing was changed.")
        decision = check_policy(policy, action, order, datetime.now(timezone.utc))
        if decision.outcome == engine.DENY:
            return finish("failed", decision.code, CHANGED,
                          f"Not done. The policy no longer allows this: {engine.EXPLANATIONS.get(decision.code, decision.code)} Nothing was changed.",
                          decision=decision)
        if action["kind"] == "refund" and engine.refund_amount(order) != action["details"]["amount"]:
            return finish("failed", "amount_changed", CHANGED,
                          "Not done. The refundable amount of the order changed since the proposal. Nothing was changed. Look the order up again.",
                          decision=decision)

        # 3. Needs approval: stop here until an operator approves.
        if decision.outcome == engine.NEEDS_APPROVAL and not approval:
            return finish("pending_approval", decision.code,
                          f"I've sent this {describe.what(action)} for review by our team. It isn't approved yet. "
                          "You'll see the decision here in this chat.",
                          "Sent to the store's team for review. It is NOT approved or done yet. Tell the customer it is under review "
                          "and that the decision will appear in this chat.", decision=decision)

        # 4. Call the store. The idempotency key is built from the action id, so a retry cannot repeat it.
        try:
            if action["kind"] == "refund":
                after = connector.refund_order(action["order_id"], action["details"]["amount"],
                                               action["details"]["reason"], f"agentx-{action_id}")
            elif action["kind"] == "cancel":
                after = connector.cancel_order(action["order_id"])
            else:
                after = connector.update_address(action["order_id"], Address(**action["details"]["address"]))
        except StoreError as error:
            if error.code == "store_unavailable":
                return finish("retry", error.code, UNREACHABLE,
                              "The store's system did not respond. It is not known to be done. The customer can try again.",
                              decision=decision)
            return finish("failed", error.code, "The store's system refused that, so nothing was changed.",
                          f"Not done. The store refused: {error.message} Nothing was changed.", decision=decision)

        # 5. Save the result.
        result = {"orderStatus": after.status, "refundedAmount": after.refunded_amount}
        text = describe.done_text(action, order.payment_method)
        return finish("executed", "ok", text,
                      f"Done and confirmed by the store. {describe.summary(action)}. The order status is now '{after.status}'.",
                      result=result, decision=decision)


def decide(tenant: dict, action_id: UUID, operator_id: int, approve: bool, note: str | None) -> tuple[Outcome, str]:
    """An operator's decision on a waiting request. Returns the outcome and a line for the operator.
    The customer is told with a fixed template, not by the model."""
    from app.agent.transcript import record_event

    tenant_id = tenant["id"]
    action = actions_db.get_action(tenant_id, action_id)
    if not action or action["status"] != "pending_approval":
        outcome = _refused("not_waiting", "", "")
        return outcome, "This request is no longer waiting for a decision."
    what, order = describe.what(action), action["order_id"]
    note_line = f" Note from our team: {note}" if note else ""

    if not approve:
        with tx() as conn:
            locked = actions_db.get_action(tenant_id, action_id, conn, lock=True)
            if locked["status"] != "pending_approval":
                return _refused("not_waiting", "", ""), "This request is no longer waiting for a decision."
            actions_db.update_action(conn, tenant_id, action_id, status="rejected", result={"code": "rejected"},
                                     decided_by=operator_id, operator_note=note)
        log_activity(tenant_id, tool="operator_decision", inputs={"orderId": order, "note": note or ""},
                     decision="rejected", result="rejected", conversation_id=action["conversation_id"],
                     action_id=action_id, customer_id=action["customer_id"])
        text = f"Your {what} request for order {order} was not approved.{note_line}"
        record_event(tenant_id, action["conversation_id"],
                     f"The store's team rejected the {what} request for order {order}. The customer was told.", text)
        return Outcome("rejected", "rejected", text, ""), "Rejected. The customer has been told."

    outcome = execute(tenant, action_id, approval={"operator_id": operator_id, "note": note})
    if outcome.status == "executed":
        amount = ""
        if action["kind"] == "refund":
            from app.money import money
            amount = f" of {money(action['details']['amount'], action['details']['currency'])}"
        text = f"Your {what}{amount} for order {order} has been approved and issued.{note_line}"
        operator_line = "Approved and carried out. The customer has been told."
    elif outcome.status == "retry":
        return outcome, "The store's system did not respond, so nothing was done. The request is still waiting; try again."
    elif outcome.status == "refused":
        return outcome, "This request is no longer waiting for a decision."
    else:
        reason = engine.EXPLANATIONS.get(outcome.code, "the order has changed since the request was made")
        text = (f"Your {what} request for order {order} was approved, but it could not be carried out because the "
                f"order has changed since you asked. Nothing was changed.{note_line}")
        operator_line = f"Approved, but it did not run: {reason} Nothing was changed. The customer has been told."
    record_event(tenant_id, action["conversation_id"],
                 f"The store's team approved the {what} request for order {order}. Result: {outcome.facts or outcome.status} "
                 "The customer was told.", text)
    return outcome, operator_line
