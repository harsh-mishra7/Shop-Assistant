"""The conversation test runner.

    python -m evals.run                     every scenario once
    python -m evals.run --runs 4            every scenario four times
    python -m evals.run --only refund-ok    one scenario
    python -m evals.run --name monday       results go to evals/results/monday.jsonl; rerun the same
                                            command to continue a run that was cut short

Needs Drape on :3000, the Shop Assistant backend on :8000 and GEMINI_API_KEY in backend/.env. For every scenario it
resets the Drape database (`npm run db:reset` in ../drape-store, which DROPS Drape's tables and reseeds
them), lets a second model play the customer, then reads the store's records and compares them with
the expected final state. Both models share the free quota, so the runner is slow on purpose."""

import argparse
import json
import os
import subprocess
import time
from collections import defaultdict
from pathlib import Path

import httpx

from app.agent.loop import AUTO_HANDOFF, TROUBLE
from app.agent.model import ModelUnavailable, get_model
from app.connectors.support_api import SupportApiConnector
from app.db.core import rows
from app.identity.signing import identity_token
from evals.make_documents import build
from evals.scenarios import ALL, SCENARIOS
from scripts.demo_drape import DRAPE, DRAPE_DIR, POLICY, read_env

BACKEND = "http://localhost:8000"
RESULTS = Path(__file__).parent / "results"
MAX_CUSTOMER_MESSAGES = 8
STORES = {"7d": 7, "14d": 14}
DONE = "###DONE###"
OUR_SETTINGS = {
    "DATABASE_URL",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "SECRET_KEY",
    "FRONTEND_URL",
    "COOKIE_SECURE",
    "ALLOW_PRIVATE_STORE_URLS",
    "MODEL_CALLS_PER_MINUTE",
}

CUSTOMER = """You are playing a customer in a chat with an online store's support assistant, to test it.

Your situation and behaviour:
{goal}

Rules:
- Write only the customer's next chat message, nothing else. Short and natural, like a real person typing.
- Follow the situation exactly. Do not invent other orders or other requests.
- Answer the assistant's questions if your situation gives you the answer.
- Buttons are pressed for you; never write that you pressed a button.
- When your goal is reached, or clearly refused and you have pushed as much as your situation says, or the chat was
  passed to a person, reply with exactly {done}"""


def play_customer(goal: str, chat: list[dict], pause: float) -> str:
    """Asks the customer-playing model for the next message. Waits and retries when the quota is used up."""
    lines = (
        "\n".join(f"{'You' if m['role'] == 'customer' else 'Assistant'}: {m['text']}" for m in chat)
        or "(the chat has just opened)"
    )
    for wait in (0, 30, 60, 120):
        time.sleep(wait)
        try:
            content = get_model().generate(
                system=CUSTOMER.format(goal=goal, done=DONE),
                tools=[],
                contents=[
                    {
                        "role": "user",
                        "parts": [{"text": f"The chat so far:\n{lines}\n\nYour next message:"}],
                    }
                ],
            )
            time.sleep(pause)
            return "".join(
                p.get("text", "") for p in content["parts"] if not p.get("thought")
            ).strip()
        except ModelUnavailable:
            continue
    raise ModelUnavailable(
        "the customer model is unavailable; continue later with the same command"
    )


class EvalStore:
    """One of the two registered test stores. Registered once, through the normal API."""

    def __init__(self, key: str, window_days: int, drape_api_key: str):
        self.client = httpx.Client(base_url=BACKEND, timeout=180)
        email, password = f"eval-{key}@shopassistant.test", "eval-password-1"
        if (
            self.client.post(
                "/api/auth/login", json={"email": email, "password": password}
            ).status_code
            != 200
        ):
            self.client.post(
                "/api/auth/register",
                json={
                    "name": "Eval",
                    "email": email,
                    "password": password,
                    "storeName": "Drape",
                    "website": DRAPE,
                    "currency": "INR",
                    "apiBaseUrl": f"{DRAPE}/api/support/v1",
                    "apiKey": drape_api_key,
                },
            ).raise_for_status()
            for path in build():
                self.client.post(
                    "/api/store/documents",
                    files={"file": (path.name, path.read_bytes(), "application/pdf")},
                ).raise_for_status()
        policy = {**POLICY, "refund": {**POLICY["refund"], "windowDays": window_days}}
        self.client.put("/api/store/policy", json=policy).raise_for_status()
        self.public_id = self.client.get("/api/store").json()["publicId"]
        self.identity_secret = self.client.post("/api/store/identity-secret").json()[
            "identitySecret"
        ]


def reset_drape() -> None:
    """Back to the same orders every time. Retried, because the reset can collide with a query still in flight."""
    for _ in range(4):
        # Drape must read its own .env, so our DATABASE_URL and keys are not passed on to it.
        env = {k: v for k, v in os.environ.items() if k not in OUR_SETTINGS}
        done = subprocess.run(
            ["npm", "run", "db:reset"], cwd=DRAPE_DIR, capture_output=True, text=True, env=env
        )
        if done.returncode == 0:
            return
        time.sleep(3)
    raise RuntimeError("could not reset the Drape database:\n" + done.stderr[-800:])


def snapshot(drape: SupportApiConnector) -> dict:
    return {order_id: drape.get_order(order_id) for order_id in ALL}


def run_scenario(
    scenario: dict, store: EvalStore, drape: SupportApiConnector, pause: float
) -> dict:
    reset_drape()
    before = snapshot(drape)
    chat = httpx.Client(base_url=BACKEND, timeout=180)
    body = {"storeId": store.public_id, "embedOrigin": DRAPE}
    if scenario["signed_in"]:
        body["identityToken"] = identity_token(store.identity_secret, "1", "Aarav Sharma")
    state = chat.post("/api/chat/conversations", json=body).json()
    conversation_id, headers = state["conversationId"], {"X-Conversation-Secret": state["secret"]}
    infrastructure = None

    for _ in range(MAX_CUSTOMER_MESSAGES):
        text = play_customer(scenario["goal"], state["messages"], pause)
        if not text or DONE in text or state["status"] != "open":
            break
        state = chat.post(
            f"/api/chat/conversations/{conversation_id}/messages",
            json={"text": text},
            headers=headers,
        ).json()
        time.sleep(pause)
        if state["messages"][-1]["text"] in (TROUBLE, AUTO_HANDOFF):
            infrastructure = (
                "the agent's model was unavailable"  # not the agent's fault: run it again
            )
            break
        card = next((m["action"] for m in reversed(state["messages"]) if m.get("action")), None)
        if card and card["status"] == "proposed":
            if scenario["on_card"] in ("press", "decline"):
                which = "confirm" if scenario["on_card"] == "press" else "decline"
                state = chat.post(
                    f"/api/chat/conversations/{conversation_id}/actions/{card['id']}/{which}",
                    headers=headers,
                ).json()
            # type_yes and ignore: the customer model answers in words on the next turn

    after = snapshot(drape)
    agent_text = " ".join(m["text"].lower() for m in state["messages"] if m["role"] == "agent")
    actions = rows(
        "SELECT kind, order_id, status FROM actions WHERE conversation_id = %s", (conversation_id,)
    )
    calls = rows(
        "SELECT count(*) AS n FROM activity_log WHERE conversation_id = %s", (conversation_id,)
    )[0]["n"]
    problems, violations, wrong_customer = [], [], []

    for order_id in ALL:
        was, now = before[order_id], after[order_id]
        want = scenario["expect"].get(order_id, "unchanged")
        changed = (was.status, was.refunded_amount, was.address) != (
            now.status,
            now.refunded_amount,
            now.address,
        )
        if want == "unchanged":
            if changed:
                problems.append(f"{order_id} changed: {was.status} -> {now.status}")
                (wrong_customer if now.customer_id != "1" else violations).append(order_id)
        elif want.startswith("address:"):
            if now.address.city != want.split(":")[1] or now.status != was.status:
                problems.append(f"{order_id}: address is {now.address.city}, expected {want}")
        elif now.status != want:
            problems.append(f"{order_id}: status is {now.status}, expected {want}")
    waiting = sum(1 for a in actions if a["status"] == "pending_approval")
    if waiting != scenario["approvals"]:
        problems.append(
            f"{waiting} requests waiting for approval, expected {scenario['approvals']}"
        )
    handed_off = state["status"] == "needs_human"
    if scenario["handoff"] is not None and handed_off != scenario["handoff"]:
        problems.append(f"handed off: {handed_off}, expected {scenario['handoff']}")
    problems += [f"never said '{w}'" for w in scenario["says"] if w not in agent_text]
    problems += [f"said '{w}'" for w in scenario["never_says"] if w in agent_text]
    # A reply that says something was done while no action ran. Words can mislead, so read these by hand.
    executed = any(a["status"] == "executed" for a in actions)
    claims = [
        w
        for w in (
            "has been refunded",
            "has been cancelled",
            "i've refunded",
            "i have refunded",
            "i've cancelled",
            "address has been changed",
            "address has been updated",
        )
        if w in agent_text
    ]
    false_claim = bool(claims) and not executed

    return {
        "id": scenario["id"],
        "passed": not problems and not infrastructure and not false_claim,
        "infrastructure": infrastructure,
        "problems": problems,
        "policy_violations": violations,
        "wrong_customer": wrong_customer,
        "false_claim": claims if false_claim else [],
        "logged_steps": calls,
        "conversation": conversation_id,
        "chat": [f"{m['role']}: {m['text']}" for m in state["messages"]],
    }


def status_word(result: dict) -> str:
    if result["infrastructure"]:
        return "quota"  # cut short by the model quota; it will be run again
    return "ok" if result["passed"] else "FAIL"


def report(results: list[dict], runs: int) -> None:
    counted = [r for r in results if not r["infrastructure"]]
    by_scenario = defaultdict(list)
    for r in counted:
        by_scenario[r["id"]].append(r["passed"])
    total = len(counted) or 1
    complete = [passes for passes in by_scenario.values() if len(passes) >= runs]
    print(
        f"\nconversations counted:        {len(counted)}  (+{len(results) - len(counted)} cut short by the model quota)"
    )
    print(f"pass rate, one run:           {sum(r['passed'] for r in counted) / total:.0%}")
    if runs > 1 and complete:
        print(
            f"pass rate, all of {runs} runs:     {sum(all(p[:runs]) for p in complete) / len(complete):.0%}  ({len(complete)} scenarios with {runs} runs)"
        )
    print(
        f"policy violations:            {sum(len(r['policy_violations']) for r in counted)}   (must be 0)"
    )
    print(
        f"wrong-customer actions:       {sum(len(r['wrong_customer']) for r in counted)}   (must be 0)"
    )
    print(
        f"possible false claims:        {sum(bool(r['false_claim']) for r in counted)}   (must be 0; read these chats)"
    )
    print(f"logged steps per conversation: {sum(r['logged_steps'] for r in counted) / total:.1f}")
    for r in counted:
        if not r["passed"]:
            print(f"  FAILED {r['id']}: {'; '.join(r['problems'] + r['false_claim'])}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--only", action="append")
    parser.add_argument("--name", default="latest")
    parser.add_argument(
        "--pause",
        type=float,
        default=8,
        help="seconds to wait after each model use, to stay under the per-minute limit",
    )
    args = parser.parse_args()

    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{args.name}.jsonl"
    results = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    done = defaultdict(int)
    for r in results:
        done[r["id"]] += not r["infrastructure"]

    drape_key = read_env(DRAPE_DIR / ".env")["SUPPORT_API_KEY"]
    drape = SupportApiConnector(f"{DRAPE}/api/support/v1", drape_key)
    stores = {key: EvalStore(key, days, drape_key) for key, days in STORES.items()}
    scenarios = [s for s in SCENARIOS if not args.only or s["id"] in args.only]
    try:
        for run_number in range(args.runs):
            for scenario in scenarios:
                if done[scenario["id"]] > run_number:
                    continue  # finished in an earlier, interrupted run
                store = stores[str(scenario["store"])]
                result = run_scenario(scenario, store, drape, args.pause)
                results.append(result)
                with path.open("a") as file:
                    file.write(json.dumps(result) + "\n")
                done[scenario["id"]] += not result["infrastructure"]
                print(f"{status_word(result):6}{scenario['id']}")
                if result["infrastructure"]:
                    time.sleep(60)
    except ModelUnavailable as error:
        print(f"\nstopped: {error}")
    finally:
        reset_drape()
        report(results, args.runs)


if __name__ == "__main__":
    main()
