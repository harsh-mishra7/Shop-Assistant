"""The agent loop. One customer message in, one reply out.

    call the model
    if it asks for tools: run them, show it the results, call it again
    if it replies with text only: that is the answer, stop
    stop anyway after ten model calls

Everything sent to and received from the model is appended to the transcript, and the
whole transcript is replayed unchanged on the next message. Nothing in it is ever edited.

The transcript is a list of "contents" in the Gemini API's JSON form:
    {"role": "user" | "model", "parts": [{"text": ...} | {"function_call": ...} | ...]}
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import UUID

from app.actions.executor import PROPOSAL_MINUTES
from app.agent import prompt
from app.agent.model import ModelUnavailable, get_model
from app.agent.tool_inputs import READ_TOOLS, declarations
from app.agent.tools import run_tool
from app.agent.transcript import NOTE_MARK, customer_text_for_model, model_text
from app.agent.turn import Turn
from app.config import settings
from app.connectors import connector_for
from app.db import actions as actions_db
from app.db import chat as chat_db
from app.db import tenants as tenants_db
from app.db.log import log_activity, take_model_call
from app.policy.values import Policy

STEP_LIMIT = 10  # model calls per customer message
RETRY_WAIT_SECONDS = 3
TURN_SECONDS = 75  # no model call starts later than this into a turn; the browser waits 120

# Fixed replies for when the model cannot give one.
TROUBLE = (
    "Sorry, I'm having trouble right now. Please send your message again in a moment. "
    "If it keeps happening, I'll pass this chat to our support team."
)
STUCK = (
    "Sorry, I wasn't able to finish that. Could you tell me again what you need? "
    "I can also pass this chat to our support team if you'd like."
)
AUTO_HANDOFF = (
    "I'm still having trouble, so I've passed this chat to our support team. "
    "A person will reply here."
)


class Conversation:
    """The transcript of one conversation during one turn: the list in memory that is sent
    to the model, kept in step with the rows in the database."""

    def __init__(self, tenant_id: int, conversation_id: UUID):
        self.tenant_id = tenant_id
        self.id = conversation_id
        self.contents: list[dict] = chat_db.load_transcript(tenant_id, conversation_id)

    def append(self, content: dict) -> None:
        chat_db.append_transcript(self.tenant_id, self.id, content)
        self.contents.append(content)


def run_agent(tenant_id: int, conversation_id: UUID, customer_message: str) -> None:
    """Runs the agent for one customer message.

    The caller has already saved the customer's message and holds the conversation lock.
    The reply is saved as an agent message; nothing is returned.
    """
    tenant = tenants_db.get_tenant(tenant_id)
    turn = Turn(
        tenant=tenant,
        conversation=chat_db.require_conversation(tenant_id, conversation_id),
        policy=Policy.model_validate(tenant["policy"]),
        connector=connector_for(tenant),
    )
    actions_db.expire_old_proposals(tenant_id, conversation_id, PROPOSAL_MINUTES)

    transcript = Conversation(tenant_id, conversation_id)
    transcript.append(customer_text_for_model(customer_message))
    deadline = time.monotonic() + TURN_SECONDS

    for _ in range(STEP_LIMIT):
        # Built again on every step: verify_customer may have just changed who the customer is.
        system = prompt.system_prompt(
            tenant, turn.policy, turn.conversation, datetime.now(timezone.utc)
        )

        try:
            reply = call_model(tenant_id, system, transcript.contents, deadline)
        except ModelUnavailable as error:
            log_step(turn, "unavailable", str(error))
            reply_when_model_is_down(turn, transcript, customer_message)
            return
        transcript.append(reply)

        tool_calls = function_calls_in(reply)

        if tool_calls:
            results = run_tool_calls(turn, tool_calls)
            transcript.append(tool_results_content(tool_calls, results))
            continue

        text = text_in(reply)
        if text:
            # Text and no tool calls: this is the answer.
            save_reply(turn, text)
            return

        # Neither text nor tool calls. Ask again, within the step limit.
        transcript.append(system_note("Your last reply was empty. Reply to the customer."))

    # Ten model calls and still no answer.
    log_step(turn, "step_limit", "ten model calls without a final reply")
    transcript.append(model_text(STUCK))
    save_reply(turn, STUCK)


# ---------------------------------------------------------------------------
# Calling the model
# ---------------------------------------------------------------------------


def call_model(tenant_id: int, system: str, contents: list[dict], deadline: float) -> dict:
    """One model call, retried once after a short wait.

    Raises ModelUnavailable if both attempts fail, or if the turn has used up its time.
    """
    last_error: ModelUnavailable | None = None

    for attempt in (1, 2):
        if attempt == 2:
            time.sleep(RETRY_WAIT_SECONDS)

        if time.monotonic() > deadline:
            raise last_error or ModelUnavailable("the turn ran out of time")

        # One Gemini key serves every store, so each store has a cap on calls per minute.
        if not take_model_call(tenant_id, settings().model_calls_per_minute):
            last_error = ModelUnavailable("this store has reached its model calls for this minute")
            continue

        try:
            return get_model().generate(system=system, tools=declarations(), contents=contents)
        except ModelUnavailable as error:
            last_error = error

    raise last_error or ModelUnavailable("the model could not be reached")


def function_calls_in(content: dict) -> list[dict]:
    """The tool calls the model asked for: [{"name": ..., "args": {...}, "id"?: ...}]."""
    return [part["function_call"] for part in content.get("parts", []) if "function_call" in part]


def text_in(content: dict) -> str:
    """The model's visible text. Parts marked as thoughts are not for the customer."""
    pieces = [
        part["text"]
        for part in content.get("parts", [])
        if part.get("text") and not part.get("thought")
    ]
    return "".join(pieces).strip()


def system_note(text: str) -> dict:
    return {"role": "user", "parts": [{"text": f"{NOTE_MARK} {text}"}]}


# ---------------------------------------------------------------------------
# Running the tools the model asked for
# ---------------------------------------------------------------------------


def run_tool_calls(turn: Turn, calls: list[dict]) -> list[str]:
    """Runs the calls and returns their results in the same order.

    Reads are independent, so several reads run side by side. Anything else runs one at
    a time, in the order the model asked.
    """

    def run_one(call: dict) -> str:
        return run_tool(turn, call.get("name", ""), call.get("args"))

    all_reads = all(call.get("name") in READ_TOOLS for call in calls)
    if len(calls) > 1 and all_reads:
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(run_one, calls))

    return [run_one(call) for call in calls]


def tool_results_content(calls: list[dict], results: list[str]) -> dict:
    """The tool results in the form the model API expects: one function_response per call."""
    parts = []
    for call, result in zip(calls, results, strict=True):
        response = {"name": call.get("name", ""), "response": {"result": result}}
        if call.get("id"):
            response["id"] = call["id"]  # ties the result to its call
        parts.append({"function_response": response})
    return {"role": "user", "parts": parts}


# ---------------------------------------------------------------------------
# Saving the reply
# ---------------------------------------------------------------------------


def save_reply(turn: Turn, text: str) -> None:
    """Saves the agent's message. If a proposal was made in this turn and is still open,
    its confirmation card is attached to the message."""
    card_action_id = None
    if turn.new_action_id:
        action = actions_db.get_action(turn.tenant_id, turn.new_action_id)
        if action and action["status"] == "proposed":
            card_action_id = action["id"]

    chat_db.add_message(turn.tenant_id, turn.conversation["id"], "agent", text, card_action_id)


def reply_when_model_is_down(turn: Turn, transcript: Conversation, customer_message: str) -> None:
    """The customer always gets an answer.

    First failure: a fixed apology asking them to send the message again.
    Second failure in a row: the chat is handed to an operator, because an offer to hand
    off is no use while the model is not there to hear the customer's reply.
    """
    messages = chat_db.list_messages(turn.tenant_id, transcript.id)
    agent_messages = [message for message in messages if message["role"] == "agent"]
    failed_last_time = bool(agent_messages) and agent_messages[-1]["text"] == TROUBLE

    if not failed_last_time:
        transcript.append(model_text(TROUBLE))
        save_reply(turn, TROUBLE)
        return

    summary = (
        "The assistant was unavailable twice in a row.\n"
        f"The customer's last message: {customer_message[:300]}\n"
        "Nothing was done for it."
    )
    chat_db.set_status(turn.tenant_id, transcript.id, "needs_human", summary)
    log_activity(
        turn.tenant_id,
        tool="handoff_to_human",
        inputs={"automatic": True},
        decision="handed_off",
        result="model unavailable twice in a row",
        conversation_id=transcript.id,
    )
    transcript.append(model_text(AUTO_HANDOFF))
    save_reply(turn, AUTO_HANDOFF)


def log_step(turn: Turn, decision: str, result: str) -> None:
    log_activity(
        turn.tenant_id,
        tool="model",
        decision=decision,
        result=result[:300],
        conversation_id=turn.conversation["id"],
        customer_id=turn.customer_id,
    )
