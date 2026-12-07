"""Creates the database if it is missing and applies db/schema.sql.

python -m app.db.setup            create tables (keeps data)
python -m app.db.setup --reset    drop every table first
"""

import sys
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.config import BACKEND_DIR, settings

TABLES = [
    "model_calls",
    "activity_log",
    "document_passages",
    "documents",
    "transcript_entries",
    "messages",
    "actions",
    "conversations",
    "login_attempts",
    "sessions",
    "operators",
    "tenants",
]


def ensure_database(url: str) -> None:
    """Creates the database named in the URL if it does not exist yet."""
    try:
        psycopg.connect(url).close()
        return
    except psycopg.OperationalError:
        pass

    name = str(conninfo_to_dict(url).get("dbname") or "")
    admin_url = make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    print(f"created database {name}")


def ensure_vector_extension(url: str) -> None:
    """Turns on pgvector in this database. Postgres lets only a superuser do that, so if
    we are not one, stop with the one command that is needed."""
    name = str(conninfo_to_dict(url).get("dbname") or "")
    with psycopg.connect(url) as conn:
        if conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone():
            return
        try:
            conn.execute("CREATE EXTENSION vector")
        except (psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedFile) as error:
            raise SystemExit(
                f"The database {name} needs the pgvector extension, and this user may not turn "
                f"it on ({str(error).splitlines()[0]}).\n"
                "Install pgvector if it is missing (https://github.com/pgvector/pgvector), "
                "then run this once as the Postgres superuser:\n\n"
                f'    sudo -u postgres psql -d {name} -c "CREATE EXTENSION IF NOT EXISTS vector"\n'
            ) from error


def apply_schema(url: str, reset: bool = False) -> None:
    ensure_database(url)
    ensure_vector_extension(url)
    schema = (BACKEND_DIR / "db" / "schema.sql").read_text()

    with psycopg.connect(url) as conn:
        if reset:
            for table in TABLES:
                conn.execute(
                    sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(table))
                )
        # The schema is our own file, not user input.
        conn.execute(cast(LiteralString, schema))


if __name__ == "__main__":
    apply_schema(settings().database_url, reset="--reset" in sys.argv)
    print("schema applied")
