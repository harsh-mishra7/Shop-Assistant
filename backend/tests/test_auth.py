"""Register, log in, sessions and secrets at rest."""

from app.db.core import one, row
from tests.conftest import login, register


def test_register_tests_the_connection(client, stores):
    body = {
        "name": "O",
        "email": "x1@example.com",
        "password": "password123",
        "storeName": "S",
        "website": "shop.example",
        "currency": "INR",
        "apiBaseUrl": "http://store-z.test/api",
        "apiKey": "wrong",
    }
    refused = client.post("/api/auth/register", json=body)
    assert refused.status_code == 422 and refused.json()["error"]["field"] == "apiKey"
    assert row("SELECT 1 FROM operators WHERE email = 'x1@example.com'") is None
    ok = client.post("/api/auth/register", json={**body, "apiKey": "store-key"})
    assert ok.status_code == 201 and ok.json()["store"]["status"] == "setup"
    assert client.get("/api/store").json()["website"] == "https://shop.example"


def test_one_email_one_store_and_field_errors(client, stores):
    store = register(client)
    body = {
        "name": "O",
        "email": store["email"],
        "password": "password123",
        "storeName": "S",
        "website": "https://s.example",
        "currency": "INR",
        "apiBaseUrl": "http://store-a.test/api",
        "apiKey": "store-key",
    }
    assert client.post("/api/auth/register", json=body).json()["error"]["code"] == "email_taken"
    assert (
        client.post(
            "/api/auth/register", json={**body, "email": "new@example.com", "password": "short"}
        ).json()["error"]["field"]
        == "password"
    )
    assert (
        client.post(
            "/api/auth/register", json={**body, "email": "new@example.com", "currency": "XXX"}
        ).json()["error"]["field"]
        == "currency"
    )


def test_secrets_are_encrypted_and_passwords_hashed(client, stores):
    store = register(client)
    saved = one(
        """SELECT t.api_key_encrypted, t.identity_secret_encrypted, o.password_hash
                     FROM tenants t JOIN operators o ON o.tenant_id = t.id WHERE t.public_id = %s""",
        (store["publicId"],),
    )
    assert (
        "store-key" not in saved["api_key_encrypted"]
        and store["identitySecret"] not in saved["identity_secret_encrypted"]
    )
    assert saved["password_hash"].startswith("$argon2id$")
    login(client, store)
    assert (
        "store-key" not in client.get("/api/store").text
        and store["identitySecret"] not in client.get("/api/store").text
    )


def test_identity_secret_shown_once_then_replaceable(client, stores):
    from tests.conftest import POLICY, Chat, identity_token

    store = register(client)
    login(client, store)
    assert "identitySecret" not in client.put("/api/store/policy", json=POLICY).json()
    new = client.post("/api/store/identity-secret").json()["identitySecret"]
    assert Chat(client, store, identity_token(store["identitySecret"])).state["verified"] is False
    assert Chat(client, store, identity_token(new)).state["verified"] is True


def test_login_lock_logout_and_password_change(client, stores):
    store = register(client)
    wrong = {"email": store["email"], "password": "nope-nope"}
    unknown = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "nope-nope"}
    )
    first = client.post("/api/auth/login", json=wrong)
    assert first.status_code == unknown.status_code == 401 and first.json() == unknown.json()
    for _ in range(4):
        client.post("/api/auth/login", json=wrong)
    assert (
        client.post(
            "/api/auth/login", json={"email": store["email"], "password": "password123"}
        ).status_code
        == 429
    )

    other = register(client, site="https://o.example")
    login(client, other)
    old_cookies = dict(client.cookies)
    login(client, other)  # a second session
    assert (
        client.post(
            "/api/auth/password", json={"currentPassword": "bad", "newPassword": "new-password-1"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/auth/password",
            json={"currentPassword": "password123", "newPassword": "new-password-1"},
        ).status_code
        == 204
    )
    assert client.get("/api/auth/me").status_code == 200  # this session stays
    kept = dict(client.cookies)
    client.cookies.clear()
    client.cookies.update(old_cookies)
    assert client.get("/api/auth/me").status_code == 401  # every other session ended
    client.cookies.clear()
    client.cookies.update(kept)
    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.clear()
    client.cookies.update(kept)
    assert client.get("/api/auth/me").status_code == 401  # log out deleted the row


def test_invalid_policy_is_rejected_with_its_field(client, stores):
    from tests.conftest import POLICY

    store = register(client, activate=False)
    login(client, store)
    bad = client.put(
        "/api/store/policy", json={**POLICY, "refund": {**POLICY["refund"], "windowDays": 0}}
    )
    assert bad.status_code == 422 and bad.json()["error"]["field"] == "refund.windowDays"
    assert client.get("/api/store").json()["status"] == "setup"
