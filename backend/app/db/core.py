"""Connection pool and small query helpers.

    rows(sql, params)   every row, as a list of dicts
    row(sql, params)    the first row, or None if there is none
    one(sql, params)    the first row; an error if there is none (INSERT ... RETURNING, counts)
    run(sql, params)    for statements that return nothing; gives the number of rows changed

Each helper takes an optional `conn`. Pass the connection of an open `with tx() as conn:`
block to make the query part of that transaction; leave it out to run the query by itself.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, LiteralString, cast

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

Row = dict[str, Any]
Conn = Connection[Row]
Params = tuple | dict

_pool: ConnectionPool[Conn] | None = None


def pool() -> ConnectionPool[Conn]:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings().database_url,
            connection_class=Conn,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            # A hosted database closes idle connections when it goes to sleep. Test each
            # connection before handing it out, so a dead one is replaced and not used.
            check=ConnectionPool.check_connection,
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def tx() -> Generator[Conn]:
    """One transaction. Commits on exit, rolls back on an exception."""
    with pool().connection() as conn:
        yield conn


def _execute(sql: str, params: Params, conn: Conn | None):
    # psycopg's types ask for SQL written as a literal in the code, to rule out SQL built
    # from user input. Ours is: every query is written in this package, and values always
    # travel separately as `params`.
    query = cast(LiteralString, sql)
    if conn is not None:
        return conn.execute(query, params)
    with tx() as own_connection:
        return own_connection.execute(query, params)


def rows(sql: str, params: Params = (), conn: Conn | None = None) -> list[Row]:
    return _execute(sql, params, conn).fetchall()


def row(sql: str, params: Params = (), conn: Conn | None = None) -> Row | None:
    return _execute(sql, params, conn).fetchone()


def one(sql: str, params: Params = (), conn: Conn | None = None) -> Row:
    found = _execute(sql, params, conn).fetchone()
    if found is None:
        raise LookupError("the query returned no row")
    return found


def run(sql: str, params: Params = (), conn: Conn | None = None) -> int:
    return _execute(sql, params, conn).rowcount
