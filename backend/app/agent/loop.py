"""The agent loop. One customer message in, one reply out.

Call the model; if it asks for tools, run them and call it again; stop when it replies with text only
or after ten model calls. Everything sent to and received from the model is appended to the transcript
and replayed unchanged on the next message."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.agent import prompt, tools
from app.agent.model import ModelUnavailable, get_model
from app.agent.transcript import customer_text_for_model, model_text
from app.config import settings
from app.connectors import connector_for
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.db import tenants as tenants_db
from app.db.log import log_activity, take_model_call
from app.policy.values import Policy

STEP_LIMIT = 10
TURN_SECONDS = 75          # no model call starts later than this into a turn; the browser waits 120
RETRY_WAIT_SECONDS = 3
TROUBLE = ("Sorry, I'm having trouble right now. Please send your message again in a moment. "
           "If it keeps happening, I'll pass this chat to our support team.")
STUCK = ("Sorry, I wasn't able to finish that. Could you tell me again what you need? "
         "I can also pass this chat to our support team if you'd like.")
AUTO_HANDOFF = "I'm still having trouble, so I've passed this chat to our support team. A person will reply here."


def _call_model(tenant_id: int, system: str, contents: list[dict], deadline: float) -> dict:
    """One model call, with one retry after a short wait. Raises ModelUnavailable if both fail,
    or if the turn has already used its time: no call is started after the deadline."""
    last: Exception | None = None
    for attempt in range(2):
        if attempt:
            time.sleep(RETRY_WAIT_SECONDS)
        if time.monotonic() > deadline:
            raise last or ModelUnavailable("the turn ran out of time")
        if not take_model_call(tenant_id, settings().model_calls_per_minute):
            last = ModelUnavailable("this store has reached its model calls for this minute")
            continue
        try:
            return get_model().generate(system=system, tools=tools.declarations(), contents=contents)
        except ModelUnavailable as error:
            last = error
    raise last or ModelUnavailable("unknown")


def _function_calls(content: dict) -> list[dict]:
    return [part["function_call"] for part in content.get("parts", []) if part.get("function_call")]


def _text(content: dict) -> str:
    return "".join(part["text"] for part in content.get("parts", [])
                   if part.get("text") and not part.get("thought")).strip()


def _run_calls(turn: tools.Turn, calls: list[dict]) -> list[str]:
    """Reads may run side by side. Anything else runs one at a time, in the order asked."""
    if len(calls) > 1 and all(call.get("name") in tools.READ_TOOLS for call in calls):
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(lambda call: tools.run_tool(turn, call.get("name", ""), call.get("args")), calls))
    return [tools.run_tool(turn, call.get("name", ""), call.get("args")) for call in calls]


def run_agent(tenant_id: int, conversation_id, customer_message: str) -> None:
    """Runs the agent for one customer message that is already saved in `messages`.
    The caller holds the conversation lock. The reply is saved as an agent message."""
    tenant = tenants_db.get_tenant(tenant_id)
    conversation = chat_db.get_conversation(tenant_id, conversation_id)
    policy = Policy.model_validate(tenant["policy"])
    actions_db.expire_old_proposals(tenant_id, conversation_id, 10)
    turn = tools.Turn(tenant=tenant, conversation=conversation, policy=policy, connector=connector_for(tenant))

    def append(content: dict) -> None:
        chat_db.append_transcript(tenant_id, conversation_id, content)
        contents.append(content)

    def reply(text: str, as_model_entry: bool) -> None:
        if as_model_entry:
            append(model_text(text))
        card = None
        if turn.new_action_id:
            action = actions_db.get_action(tenant_id, turn.new_action_id)
            card = action["id"] if action and action["status"] == "proposed" else None
        chat_db.add_message(tenant_id, conversation_id, "agent", text, card)

    contents = chat_db.load_transcript(tenant_id, conversation_id)
    deadline = time.monotonic() + TURN_SECONDS
    append(customer_text_for_model(customer_message))

    for _ in range(STEP_LIMIT):
        system = prompt.system_prompt(tenant, policy, turn.conversation, datetime.now(timezone.utc))
        try:
            content = _call_model(tenant_id, system, contents, deadline)
        except ModelUnavailable as error:
            log_activity(tenant_id, tool="model", decision="unavailable", result=str(error)[:300],
                         conversation_id=conversation_id, customer_id=turn.customer_id)
            return _model_down(tenant_id, conversation_id, customer_message, reply)
        append(content)
        calls = _function_calls(content)
        if not calls:
            text = _text(content)
            if text:
                reply(text, False)
                return
            # An empty reply. Ask again, within the step limit.
            append({"role": "user", "parts": [{"text": "[AgentX system note] Your last reply was empty. Reply to the customer."}]})
            continue
        results = _run_calls(turn, calls)
        append({"role": "user", "parts": [
            {"function_response": {**({"id": call["id"]} if call.get("id") else {}),
                                   "name": call.get("name", ""), "response": {"result": result}}}
            for call, result in zip(calls, results)]})

    log_activity(tenant_id, tool="model", decision="step_limit", result="ten model calls without a final reply",
                 conversation_id=conversation_id, customer_id=turn.customer_id)
    reply(STUCK, True)


def _model_down(tenant_id: int, conversation_id, customer_message: str, reply) -> None:
    """The customer always gets an answer. The second failure in a row hands the chat to a person,
    because an offer to hand off is no use if the model is not there to hear the answer."""
    agent_messages = [m for m in chat_db.list_messages(tenant_id, conversation_id) if m["role"] == "agent"]
    if agent_messages and agent_messages[-1]["text"] == TROUBLE:
        chat_db.set_status(tenant_id, conversation_id, "needs_human",
                           "The assistant was unavailable twice in a row.\n"
                           f"The customer's last message: {customer_message[:300]}\nNothing was done for it.")
        log_activity(tenant_id, tool="handoff_to_human", inputs={"automatic": True}, decision="handed_off",
                     result="model unavailable twice in a row", conversation_id=conversation_id)
        reply(AUTO_HANDOFF, True)
    else:
        reply(TROUBLE, True)
