"""Test setup: a separate database, a fake store behind every address, and a scripted model."""

import base64
import os
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql:///agentx_test")
os.environ["SECRET_KEY"] = base64.b64encode(b"k" * 32).decode()
os.environ["GEMINI_API_KEY"] = ""
os.environ["MODEL_CALLS_PER_MINUTE"] = "1000"
os.environ["ALLOW_PRIVATE_STORE_URLS"] = "true"

import pytest
from fastapi.testclient import TestClient

from app import connectors
from app.agent import loop, model
from app.config import settings
from app.connectors.base import Address, Order, StoreError, VerifiedCustomer
from app.db.setup import apply_schema


def NOW():
    return datetime.now(timezone.utc)


ADDRESS = Address("Aarav Sharma", "9876543210", "12 MG Road", "Pune", "Maharashtra", "411001")


def order(
    id,
    customer,
    status,
    total,
    *,
    delivered_days=None,
    shipped_days=None,
    payment="upi",
    refunded=0,
):
    now = NOW()
    return Order(
        id=id,
        customer_id=customer,
        status=status,
        payment_method=payment,
        total=total,
        refunded_amount=refunded,
        refundable_amount=(total - refunded) if status in ("shipped", "delivered") else 0,
        placed_at=now - timedelta(days=20),
        shipped_at=now - timedelta(days=shipped_days) if shipped_days is not None else None,
        delivered_at=now - timedelta(days=delivered_days) if delivered_days is not None else None,
        cancelled_at=None,
        address=ADDRESS,
        items=["1 x Slim Tapered Jeans"],
    )


class FakeStore:
    """Behaves like Drape's support API: no ownership check, no policy, only refuses the impossible."""

    def __init__(self):
        self.key = "store-key"
        self.down = False
        self.refund_calls: list[tuple] = []
        self.emails = {"aarav@example.com": "1", "bela@example.com": "2"}
        self.orders = {
            o.id: o
            for o in [
                order("DR-10001", "1", "delivered", 2499, delivered_days=3, shipped_days=6),
                order("DR-10002", "1", "delivered", 1799, delivered_days=12, shipped_days=15),
                order("DR-10003", "1", "delivered", 7999, delivered_days=2, shipped_days=5),
                order("DR-10004", "1", "pending", 1897),
                order("DR-10005", "1", "shipped", 2299, shipped_days=2),
                order("DR-10150", "2", "delivered", 999, delivered_days=1, shipped_days=3),
            ]
        }

    def _check(self):
        if self.down:
            raise StoreError("store_unavailable", "The store's system is not responding.")

    def _replace(self, order_id, **changes):
        self.orders[order_id] = Order(**{**self.orders[order_id].__dict__, **changes})
        return self.orders[order_id]

    def verify_customer(self, email, order_id):
        self._check()
        found = self.orders.get(order_id)
        if found and self.emails.get(email) == found.customer_id:
            return VerifiedCustomer(
                found.customer_id, "Aarav Sharma" if found.customer_id == "1" else "Bela"
            )
        return None

    def list_orders(self, customer_id):
        self._check()
        return [o for o in self.orders.values() if o.customer_id == customer_id]

    def get_order(self, order_id):
        self._check()
        return self.orders.get(order_id)

    def refund_order(self, order_id, amount, reason, key):
        self._check()
        found = self.orders[order_id]
        if any(call[3] == key for call in self.refund_calls):
            return found
        if found.status == "refunded":
            raise StoreError("already_refunded", "Already refunded.")
        if amount > found.refundable_amount:
            raise StoreError("amount_exceeds_refundable", "Too much.")
        self.refund_calls.append((order_id, amount, reason, key))
        return self._replace(
            order_id,
            status="refunded",
            refunded_amount=found.refunded_amount + amount,
            refundable_amount=0,
        )

    def cancel_order(self, order_id):
        self._check()
        if self.orders[order_id].status != "pending":
            raise StoreError("not_cancellable", "Only pending orders can be cancelled.")
        return self._replace(order_id, status="cancelled")

    def update_address(self, order_id, address):
        self._check()
        if self.orders[order_id].status != "pending":
            raise StoreError("address_locked", "Too late.")
        return self._replace(order_id, address=address)


class ScriptedModel:
    """Returns the next scripted reply on each call. A reply is text, a list of (tool, args), or an exception."""

    def __init__(self):
        self.script: list = []
        self.calls: list[dict] = []

    def say(self, *replies):
        self.script.extend(replies)

    def generate(self, *, system, tools, contents, json_schema=None):
        self.calls.append(
            {"system": system, "contents": [dict(c) for c in contents], "json_schema": json_schema}
        )
        if not self.script:
            raise AssertionError("the model was called more often than scripted")
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return {"role": "model", "parts": [{"text": reply}]}
        return {
            "role": "model",
            "parts": [{"function_call": {"name": name, "args": args}} for name, args in reply],
        }

    def tool_results(self) -> list[str]:
        """Every tool result the model has been shown so far, in order."""
        results = []
        for content in self.calls[-1]["contents"] if self.calls else []:
            for part in content.get("parts", []):
                if "function_response" in part:
                    results.append(part["function_response"]["response"]["result"])
        return results


class FakeEmbedder:
    """Stands in for the embedding service. A text becomes a count of the topics it mentions,
    so two texts on the same topic are close even when they share no word."""

    TOPICS = {
        "refund": 0,
        "returned": 0,
        "money": 0,
        "delivery": 1,
        "ship": 1,
        "parcel": 1,
        "arrive": 1,
    }

    def __init__(self):
        self.down = False
        self.calls: list[tuple[str, int]] = []

    def embed(self, texts, kind):
        from app.documents.embeddings import DIMENSIONS, EmbeddingUnavailable

        if self.down:
            raise EmbeddingUnavailable("down")
        self.calls.append((kind, len(texts)))
        vectors = []
        for text in texts:
            vector = [0.0] * DIMENSIONS
            for word in text.lower().split():
                for stem, topic in self.TOPICS.items():
                    if word.startswith(stem):
                        vector[topic] += 1.0
            if not any(vector):
                vector[-1] = 1.0  # about none of the topics
            vectors.append(vector)
        return vectors


POLICY = {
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


@pytest.fixture(scope="session", autouse=True)
def database():
    apply_schema(settings().database_url, reset=True)
    yield


@pytest.fixture
def stores():
    """One fake store per API address."""
    found: dict[str, FakeStore] = {}

    def factory(base_url, api_key):
        store = found.setdefault(base_url, FakeStore())
        if api_key != store.key:
            raise_key = StoreError("store_key_rejected", "bad key")

            class Rejecting:
                def __getattr__(self, _):
                    def fail(*a, **k):
                        raise raise_key

                    return fail

            return Rejecting()
        return store

    connectors.set_connector_factory(factory)
    yield found
    connectors.set_connector_factory(None)


@pytest.fixture
def fake_model(monkeypatch):
    scripted = ScriptedModel()
    model.set_model(scripted)
    monkeypatch.setattr(loop, "RETRY_WAIT_SECONDS", 0)
    yield scripted
    model.set_model(None)


@pytest.fixture
def fake_embedder():
    """Without this fixture there is no embedding service, and search goes by words alone."""
    from app.documents import embeddings

    fake = FakeEmbedder()
    embeddings.set_embedder(fake)
    yield fake
    embeddings.set_embedder(None)


def register(
    client: TestClient,
    *,
    site="https://drape.example",
    api="http://store-a.test/api",
    policy=POLICY,
    activate=True,
) -> dict:
    """Registers a store through the API, as an operator would. Returns what a test needs."""
    import uuid

    n = uuid.uuid4().hex[:8]
    email = f"owner{n}@example.com"
    response = client.post(
        "/api/auth/register",
        json={
            "name": "Owner",
            "email": email,
            "password": "password123",
            "storeName": f"Store {n}",
            "website": site,
            "currency": "INR",
            "apiBaseUrl": api,
            "apiKey": "store-key",
        },
    )
    assert response.status_code == 201, response.text
    info = {
        "email": email,
        "publicId": response.json()["store"]["publicId"],
        "site": site,
        "api": api,
        "cookies": dict(client.cookies),
    }
    if activate:
        confirmed = client.put("/api/store/policy", json=policy)
        assert confirmed.status_code == 200, confirmed.text
        info["identitySecret"] = confirmed.json()["identitySecret"]
    client.cookies.clear()
    return info


def login(client: TestClient, store: dict) -> None:
    client.cookies.clear()
    assert (
        client.post(
            "/api/auth/login", json={"email": store["email"], "password": "password123"}
        ).status_code
        == 200
    )


class Chat:
    """A customer's side of one conversation."""

    def __init__(self, client: TestClient, store: dict, token: str | None = None):
        self.client = client
        body = {"storeId": store["publicId"], "embedOrigin": store["site"]}
        if token:
            body["identityToken"] = token
        response = client.post("/api/chat/conversations", json=body)
        assert response.status_code == 200, response.text
        data = response.json()
        self.id, self.secret, self.state = data["conversationId"], data["secret"], data
        self.headers = {"X-Conversation-Secret": self.secret}

    def send(self, text: str):
        response = self.client.post(
            f"/api/chat/conversations/{self.id}/messages", json={"text": text}, headers=self.headers
        )
        assert response.status_code == 200, response.text
        self.state = response.json()
        return self.state

    def press(self, which: str = "confirm", action_id: str | None = None):
        action_id = action_id or self.open_card()["id"]
        response = self.client.post(
            f"/api/chat/conversations/{self.id}/actions/{action_id}/{which}", headers=self.headers
        )
        assert response.status_code == 200, response.text
        self.state = response.json()
        return self.state

    def card(self) -> dict | None:
        cards = [m["action"] for m in self.state["messages"] if m.get("action")]
        return cards[-1] if cards else None

    def open_card(self) -> dict:
        card = self.card()
        assert card is not None, "no confirmation card in this chat"
        return card

    def last(self) -> str:
        return self.state["messages"][-1]["text"]


from app.identity.signing import identity_token  # noqa: E402,F401


@pytest.fixture
def client(stores):
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def store(client):
    return register(client)


@pytest.fixture
def chat(client, store, fake_model):
    """A conversation with customer 1 signed in to the store."""
    return Chat(client, store, identity_token(store["identitySecret"]))
