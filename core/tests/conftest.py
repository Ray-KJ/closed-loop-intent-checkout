"""Fixtures for tests that need the database.

Nothing here is autouse and nothing connects at import, so the pure tests run with
Postgres stopped. With Postgres down, a database test errors with a message naming the
host and port; it never skips (Q5). No fixture changes the environment: the test database's
URL is DATABASE_URL with only the database name swapped, passed explicitly.
"""

import socket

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
