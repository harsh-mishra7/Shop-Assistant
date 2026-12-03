"""Creates the database if it is missing and applies db/schema.sql.

    python -m app.db.setup            create tables (keeps data)
    python -m app.db.setup --reset    drop every table first
"""

import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.config import BACKEND_DIR, settings

TABLES = [
    "model_calls", "activity_log", "document_passages", "documents", "transcript_entries", "messages",
    "actions", "conversations", "login_attempts", "sessions", "operators", "tenants",
]


def ensure_database(url: str) -> None:
    name = conninfo_to_dict(url).get("dbname")
    try:
        psycopg.connect(url).close()
        return
    except psycopg.OperationalError:
        pass
    admin = make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    print(f"created database {name}")


def apply_schema(url: str, reset: bool = False) -> None:
    ensure_database(url)
    with psycopg.connect(url) as conn:
        if reset:
            for table in TABLES:
                conn.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(table)))
        conn.execute((BACKEND_DIR / "db" / "schema.sql").read_text())


if __name__ == "__main__":
    apply_schema(settings().database_url, reset="--reset" in sys.argv)
    print("schema applied")
