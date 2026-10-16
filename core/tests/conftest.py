"""Fixtures for tests that need the database.

Nothing here is autouse and nothing connects at import, so the pure tests run with
Postgres stopped. With Postgres down, a database test errors with a message naming the
host and port; it never skips (Q5). No fixture changes the environment: the test database's
URL is DATABASE_URL with only the database name swapped, passed explicitly.
"""

import secrets
import socket
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from core import settings, testdb
from core.app import create_app


def _unreachable(url: str, error: Exception) -> None:
    pytest.fail(
        f"Postgres at {testdb.host_and_port(url)} is not reachable ({error}). "
        "Start it: docker start checkout-db",
        pytrace=False,
    )


@pytest.fixture(scope="session")
def dev_url() -> str:
    return settings.database_url()


@pytest.fixture(scope="session")
def branch() -> str:
    try:
        return testdb.current_branch()
    except testdb.NoBranchError as e:
        pytest.exit(str(e), returncode=1)


@pytest.fixture(scope="session")
def test_database_url(dev_url: str, branch: str) -> str:
    """This branch's test database: dropped, created and migrated once per session.

    It is left in place after the run for inspection and dropped at the next run's start.
    """
    name = testdb.branch_database_name(branch)
    try:
        url = testdb.recreate_test_database(dev_url, name)
    except psycopg.OperationalError as e:
        _unreachable(dev_url, e)
    testdb.migrate(url)
    return url


@pytest.fixture
def client(test_database_url: str):
    """The app on the test database, with its lifespan run (the `with`)."""
    with TestClient(create_app(test_database_url)) as c:
        yield c


@pytest.fixture
def scratch_database_url(dev_url: str, branch: str) -> str:
    """An empty database for one migration test, recreated before every test."""
    name = testdb.branch_database_name(branch, "_mig")
    try:
        return testdb.recreate_test_database(dev_url, name)
    except psycopg.OperationalError as e:
        _unreachable(dev_url, e)


@pytest.fixture
def silent_url():
    """A URL whose server accepts TCP but never answers, so a connect hangs until its timeout.

    A closed port would refuse at once and prove nothing about the timeout. It binds
    127.0.0.1, not localhost: psycopg applies connect_timeout per address it tries.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        yield f"postgresql://postgres:dev@127.0.0.1:{silent.getsockname()[1]}/x"


T0 = datetime(2030, 1, 1, tzinfo=UTC)


class Clock:
    """A settable clock for create_app: `clock.now = ...` moves the time every route sees."""

    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeLLM:
    """The LLM service, faked: records each request and answers `status` with `body` as JSON,
    or raises `error` (an httpx exception) when set."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: object = {"slots": [], "max_total": None}
        self.error: Exception | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status, json=self.body)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def api(test_database_url: str, fake_llm: FakeLLM, clock: Clock):
    """The app on the test database with the fake LLM and the settable clock. A route crash
    is a 500 response, so a test's own status assert catches it."""
    app = create_app(
        test_database_url, llm_transport=httpx.MockTransport(fake_llm.handle), clock=clock
    )
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def fresh_user(test_database_url: str):
    """A function that inserts a new user `usr_t<16 hex>` and returns its id."""

    def _fresh_user(name: str = "Test User") -> str:
        user_id = "usr_t" + secrets.token_hex(8)
        with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as conn:
            conn.execute("INSERT INTO users (user_id, name) VALUES (%s, %s)", [user_id, name])
        return user_id

    return _fresh_user
