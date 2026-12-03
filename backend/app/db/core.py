"""Connection pool and small query helpers."""

from contextlib import contextmanager
from typing import Any, Iterator

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings().database_url, min_size=1, max_size=10, kwargs={"row_factory": dict_row}, open=True
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def tx() -> Iterator[Connection]:
    """One transaction. Commits on exit, rolls back on an exception."""
    with pool().connection() as conn:
        yield conn


def rows(sql: str, params: tuple | dict = (), conn: Connection | None = None) -> list[dict[str, Any]]:
    if conn is not None:
        return conn.execute(sql, params).fetchall()
    with tx() as c:
        return c.execute(sql, params).fetchall()


def row(sql: str, params: tuple | dict = (), conn: Connection | None = None) -> dict[str, Any] | None:
    if conn is not None:
        return conn.execute(sql, params).fetchone()
    with tx() as c:
        return c.execute(sql, params).fetchone()


def run(sql: str, params: tuple | dict = (), conn: Connection | None = None) -> int:
    if conn is not None:
        return conn.execute(sql, params).rowcount
    with tx() as c:
        return c.execute(sql, params).rowcount
