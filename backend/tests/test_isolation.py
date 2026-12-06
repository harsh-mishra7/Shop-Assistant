"""Two stores registered: nothing of one is reachable from the other. No model."""

from tests.conftest import Chat, identity_token, login, register


def two_stores(client):
    a = register(client, site="https://a.example", api="http://store-a.test/api")
    b = register(client, site="https://b.example", api="http://store-b.test/api")
    return a, b


def waiting_refund(client, fake_model, store):
    chat = Chat(client, store, identity_token(store["identitySecret"]))
    fake_model.say(
        [("propose_refund", {"order_number": "DR-10003", "reason": "damaged"})], "Confirm?"
    )
    chat.send("refund DR-10003")
    chat.press("confirm")
    return chat


def test_operator_sees_only_their_own_store(client, fake_model, stores):
    a, b = two_stores(client)
    chat = waiting_refund(client, fake_model, a)
    login(client, b)
    assert client.get("/api/operator/approvals").json()["approvals"] == []
    assert client.get("/api/operator/conversations").json()["conversations"] == []
    assert client.get("/api/operator/activity").json()["entries"] == [] or all(
        e["conversationId"] != chat.id
        for e in client.get("/api/operator/activity").json()["entries"]
    )
    assert client.get(f"/api/operator/conversations/{chat.id}").status_code == 404
    assert (
        client.post(f"/api/operator/conversations/{chat.id}/reply", json={"text": "hi"}).status_code
        == 404
    )
    assert client.post(f"/api/operator/conversations/{chat.id}/close").status_code == 404


def test_operator_cannot_approve_another_stores_request(client, fake_model, stores):
    a, b = two_stores(client)
    waiting_refund(client, fake_model, a)
    login(client, a)
    action_id = client.get("/api/operator/approvals").json()["approvals"][0]["id"]
    login(client, b)
    assert client.post(f"/api/operator/approvals/{action_id}/approve", json={}).status_code == 409
    assert client.post(f"/api/operator/approvals/{action_id}/reject", json={}).status_code == 409
    assert stores[a["api"]].orders["DR-10003"].status == "delivered"
    login(client, a)
    assert len(client.get("/api/operator/approvals").json()["approvals"]) == 1


def test_conversation_needs_its_own_secret(client, stores):
    a, b = two_stores(client)
    chat_a, chat_b = Chat(client, a), Chat(client, b)
    wrong = {"X-Conversation-Secret": chat_b.secret}
    assert client.get(f"/api/chat/conversations/{chat_a.id}", headers=wrong).status_code == 404
    assert (
        client.post(
            f"/api/chat/conversations/{chat_a.id}/messages", json={"text": "hi"}, headers=wrong
        ).status_code
        == 404
    )
    assert client.get(f"/api/chat/conversations/{chat_a.id}").status_code == 404


def test_identity_token_of_one_store_is_worthless_in_another(client, stores):
    a, b = two_stores(client)
    assert Chat(client, a, identity_token(a["identitySecret"])).state["verified"] is True
    assert Chat(client, b, identity_token(a["identitySecret"])).state["verified"] is False
    assert Chat(client, a, identity_token(a["identitySecret"], ttl=-10)).state["verified"] is False
    assert Chat(client, a, identity_token("guess")).state["verified"] is False


def test_chat_only_from_the_stores_own_website(client, stores):
    a, b = two_stores(client)
    body = {"storeId": a["publicId"], "embedOrigin": "https://evil.example"}
    assert client.post("/api/chat/conversations", json=body).status_code == 403
    assert (
        client.post("/api/chat/conversations", json={**body, "embedOrigin": b["site"]}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/chat/conversations", json={**body, "embedOrigin": "https://A.example/"}
        ).status_code
        == 200
    )


def test_store_in_setup_has_no_chat(client, stores):
    pending = register(
        client, site="https://c.example", api="http://store-c.test/api", activate=False
    )
    assert client.get(f"/api/chat/stores/{pending['publicId']}").status_code == 404
    body = {"storeId": pending["publicId"], "embedOrigin": pending["site"]}
    assert client.post("/api/chat/conversations", json=body).status_code == 404


def test_each_store_applies_its_own_policy(client, fake_model, stores):
    from tests.conftest import POLICY

    a = register(client, site="https://a.example", api="http://store-a.test/api")
    wide = register(
        client,
        site="https://b.example",
        api="http://store-b.test/api",
        policy={**POLICY, "refund": {**POLICY["refund"], "windowDays": 14}},
    )
    for store, expect_card in ((a, False), (wide, True)):
        chat = Chat(client, store, identity_token(store["identitySecret"]))
        fake_model.say([("propose_refund", {"order_number": "DR-10002", "reason": "other"})], "ok")
        chat.send("refund DR-10002")  # delivered 12 days ago
        assert (chat.card() is not None) is expect_card


def test_dashboard_needs_a_session(client, stores):
    for path in (
        "/api/store",
        "/api/operator/approvals",
        "/api/operator/conversations",
        "/api/operator/activity",
        "/api/store/documents",
        "/api/auth/me",
    ):
        assert client.get(path).status_code == 401
