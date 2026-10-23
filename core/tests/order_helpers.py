"""Shared setup for the wallet, order and revoke tests: a paid order, the response reader,
row locks held by the test, calls that run in a thread, and triggers that make one write fail.

Everything uses fresh random ids, as checkout_helpers does. A paid order is made by
`checkout.checkout`, the existing payment path, never by inserting rows. Triggers are made on
the test database only, each with its own name, and dropped in a `finally`.
"""

import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

import psycopg
from checkout_helpers import Scenario, connect, scenario
from conftest import T0
from psycopg import sql

from core import checkout, payment


def answer(r) -> tuple:
    """Status and body; a body that is not JSON (a crash's 500) comes back as its text, so a
    rule's own assert message is reached instead of a decoding error."""
    try:
        return (r.status_code, r.json())
    except ValueError:
        return (r.status_code, r.text)


def refused(status: int, reason: str) -> tuple:
    return (status, {"detail": {"reasons": [reason]}})


@dataclass
class Paid:
    s: Scenario
    order_id: str


def paid(
    url: str,
    fresh_user,
    *,
    user_id: str | None = None,
    now: datetime = T0,
    prices: tuple[int, ...] = (5000,),
    funds: int = 50000,
) -> Paid:
    """An autonomous mandate with a passing cart, paid by checkout.checkout at `now`."""
    s = scenario(url, fresh_user, user_id=user_id, prices=prices, funds=funds)
    with connect(url) as conn:
        order_id = checkout.checkout(conn, s.intent_id, now=now)
    return Paid(s, order_id)


def escrow_of(url: str, order_id: str) -> str | None:
    with connect(url) as conn:
        return payment.escrow_status(conn, order_id)


def balance_of(url: str, user_id: str) -> int:
    with connect(url) as conn:
        return payment.wallet_balance(conn, user_id)


def shipped_at_of(url: str, order_id: str) -> datetime | None:
    with connect(url) as conn:
        query = "SELECT shipped_at FROM orders WHERE order_id = %s"
        return conn.execute(query, [order_id]).fetchone()[0]


def log_of(url: str, intent_id: str) -> list[tuple]:
    """The mandate's log entries, oldest first: (from, to, actor, reason)."""
    with connect(url) as conn:
        rows = conn.execute(
            "SELECT from_status, to_status, actor, reason FROM mandate_log"
            " WHERE intent_id = %s ORDER BY log_id",
            [intent_id],
        )
        return rows.fetchall()


def wallet_entries(url: str, user_id: str) -> int:
    with connect(url) as conn:
        query = "SELECT count(*) FROM ledger_entries WHERE account = %s"
        return conn.execute(query, [payment.wallet_account(user_id)]).fetchone()[0]


@contextmanager
def held_lock(url: str, query: str, params: list) -> Iterator[psycopg.Connection]:
    """Hold the rows `query` locks in the test's own transaction; commit on leaving."""
    with connect(url) as conn, conn.transaction():
        assert conn.execute(query, params).fetchall(), "the lock query found no row"
        yield conn


@contextmanager
def failing_trigger(url: str, table: str, column: str, value: str) -> Iterator[None]:
    """A trigger that raises on an insert into `table` whose `column` equals `value`."""
    name = "t_fail_" + secrets.token_hex(6)
    function = sql.SQL(
        "CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN"
        " IF NEW.{column} = {value} THEN RAISE EXCEPTION 'test trigger'; END IF;"
        " RETURN NEW; END $$"
    ).format(name=sql.Identifier(name), column=sql.Identifier(column), value=sql.Literal(value))
    trigger = sql.SQL(
        "CREATE TRIGGER {name} BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION {name}()"
    ).format(name=sql.Identifier(name), table=sql.Identifier(table))
    with connect(url) as conn:
        conn.execute(function)
        try:
            conn.execute(trigger)
            yield
        finally:
            drop = sql.SQL("DROP TRIGGER IF EXISTS {name} ON {table}")
            conn.execute(drop.format(name=sql.Identifier(name), table=sql.Identifier(table)))
            conn.execute(sql.SQL("DROP FUNCTION {name}()").format(name=sql.Identifier(name)))


class Call:
    """A request run in its own thread; `response` is set when it returns."""

    def __init__(self, fn: Callable[[], object]) -> None:
        self.response = None
        self._fn = fn
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self.response = self._fn()

    def waiting(self) -> bool:
        return self._thread.is_alive()

    def join(self) -> object:
        self._thread.join(15)
        assert not self._thread.is_alive(), "the request did not return within 15 s"
        return self.response
