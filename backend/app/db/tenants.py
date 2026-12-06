"""Tenants, their one operator, sessions and log in attempts."""

from typing import Any

from psycopg.types.json import Jsonb

from app.db.core import Conn, one, row, run, tx

# ---- tenants


def create_tenant(
    conn: Conn,
    *,
    public_id: str,
    name: str,
    currency: str,
    allowed_origin: str,
    api_base_url: str,
    api_key_encrypted: str,
    identity_secret_encrypted: str,
) -> dict[str, Any]:
    return one(
        """INSERT INTO tenants (public_id, name, currency, allowed_origin, api_base_url,
                                api_key_encrypted, identity_secret_encrypted)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (
            public_id,
            name,
            currency,
            allowed_origin,
            api_base_url,
            api_key_encrypted,
            identity_secret_encrypted,
        ),
        conn,
    )


def get_tenant(tenant_id: int, conn: Conn | None = None) -> dict[str, Any]:
    """The tenant with this id. The id always comes from a row we already trust (a session,
    a conversation), so a missing tenant is an error, not an expected case."""
    return one("SELECT * FROM tenants WHERE id = %s", (tenant_id,), conn)


def get_tenant_by_public_id(public_id: str) -> dict[str, Any] | None:
    """The one lookup that starts from a value the browser supplies (a new chat)."""
    return row("SELECT * FROM tenants WHERE public_id = %s", (public_id,))


def update_tenant_details(tenant_id: int, *, name: str, currency: str, allowed_origin: str) -> None:
    run(
        "UPDATE tenants SET name = %s, currency = %s, allowed_origin = %s WHERE id = %s",
        (name, currency, allowed_origin, tenant_id),
    )


def update_tenant_connection(tenant_id: int, *, api_base_url: str, api_key_encrypted: str) -> None:
    run(
        "UPDATE tenants SET api_base_url = %s, api_key_encrypted = %s WHERE id = %s",
        (api_base_url, api_key_encrypted, tenant_id),
    )


def update_identity_secret(tenant_id: int, identity_secret_encrypted: str) -> None:
    run(
        "UPDATE tenants SET identity_secret_encrypted = %s WHERE id = %s",
        (identity_secret_encrypted, tenant_id),
    )


def save_policy_suggestions(tenant_id: int, suggestions: dict) -> None:
    run("UPDATE tenants SET policy_suggestions = %s WHERE id = %s", (Jsonb(suggestions), tenant_id))


def confirm_policy(tenant_id: int, policy: dict, sources: dict) -> bool:
    """Saves the confirmed policy and makes the store active.
    Returns True if this was the first confirmation (the store was still in setup)."""
    with tx() as conn:
        before = row("SELECT status FROM tenants WHERE id = %s FOR UPDATE", (tenant_id,), conn)
        run(
            "UPDATE tenants SET policy = %s, policy_sources = %s, status = 'active' WHERE id = %s",
            (Jsonb(policy), Jsonb(sources), tenant_id),
            conn,
        )
    return before is not None and before["status"] == "setup"


# ---- operators


def create_operator(
    conn: Conn, *, tenant_id: int, name: str, email: str, password_hash: str
) -> dict[str, Any]:
    return one(
        "INSERT INTO operators (tenant_id, name, email, password_hash) VALUES (%s, %s, %s, %s) RETURNING *",
        (tenant_id, name, email, password_hash),
        conn,
    )


def get_operator_by_email(email: str) -> dict[str, Any] | None:
    """Log in starts from an email; the tenant comes from the row found."""
    return row("SELECT * FROM operators WHERE email = %s", (email,))


def get_operator(tenant_id: int, operator_id: int) -> dict[str, Any]:
    return one("SELECT * FROM operators WHERE tenant_id = %s AND id = %s", (tenant_id, operator_id))


def set_password(tenant_id: int, operator_id: int, password_hash: str) -> None:
    run(
        "UPDATE operators SET password_hash = %s WHERE tenant_id = %s AND id = %s",
        (password_hash, tenant_id, operator_id),
    )


# ---- sessions


def create_session(
    session_hash: str, tenant_id: int, operator_id: int, days: int, conn: Conn | None = None
) -> None:
    run(
        "INSERT INTO sessions (id, tenant_id, operator_id, expires_at) VALUES (%s, %s, %s, now() + make_interval(days => %s))",
        (session_hash, tenant_id, operator_id, days),
        conn,
    )


def get_session(session_hash: str) -> dict[str, Any] | None:
    return row(
        """SELECT s.id, s.tenant_id, s.operator_id, o.name AS operator_name, o.email AS operator_email
             FROM sessions s JOIN operators o ON o.id = s.operator_id AND o.tenant_id = s.tenant_id
            WHERE s.id = %s AND s.expires_at > now()""",
        (session_hash,),
    )


def delete_session(session_hash: str) -> None:
    run("DELETE FROM sessions WHERE id = %s", (session_hash,))


def delete_other_sessions(tenant_id: int, operator_id: int, keep_hash: str) -> None:
    run(
        "DELETE FROM sessions WHERE tenant_id = %s AND operator_id = %s AND id <> %s",
        (tenant_id, operator_id, keep_hash),
    )


# ---- log in attempts (keyed by email; no tenant is known yet)


def login_locked(email: str) -> bool:
    found = row("SELECT 1 FROM login_attempts WHERE email = %s AND locked_until > now()", (email,))
    return found is not None


def record_login_failure(email: str, max_failures: int, lock_minutes: int) -> None:
    run(
        """INSERT INTO login_attempts (email, failures) VALUES (%(e)s, 1)
           ON CONFLICT (email) DO UPDATE SET
             failures = CASE WHEN login_attempts.failures + 1 >= %(m)s THEN 0 ELSE login_attempts.failures + 1 END,
             locked_until = CASE WHEN login_attempts.failures + 1 >= %(m)s
                                 THEN now() + make_interval(mins => %(l)s) ELSE login_attempts.locked_until END""",
        {"e": email, "m": max_failures, "l": lock_minutes},
    )


def clear_login_failures(email: str) -> None:
    run("DELETE FROM login_attempts WHERE email = %s", (email,))
