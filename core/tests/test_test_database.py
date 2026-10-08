"""Test databases: one per branch, never the dev database (Q4).

Expected names are written out here, never computed with the helper, so a wrong rule in
testdb cannot pass its own test. The hash parts are the first 8 hex characters of
sha256(branch), worked out once by hand with hashlib.
"""

import re
from urllib.parse import urlsplit

import psycopg
import pytest

from core import testdb
from core.testdb import NoBranchError, NotATestDatabaseError, branch_database_name

VALID = re.compile(r"^[a-z_][a-z0-9_]*$")
LONG = "feature/" + "a" * 80  # sha256 starts 288dabbf


def test_tests_use_branch_database_not_dev(client, dev_url, branch):
    pool = client.app.state.pool
    conn = pool.getconn()
    try:
        with conn.transaction():
            name = conn.execute("SELECT current_database()").fetchone()[0]
    finally:
        pool.putconn(conn)

    assert name == branch_database_name(branch)
    assert name.startswith("checkout_test_")
    assert name != urlsplit(dev_url).path.lstrip("/")


def test_branch_name_becomes_valid_database_name():
    assert branch_database_name("core/skeleton") == "checkout_test_core_skeleton"
    assert branch_database_name("feat/Foo-Bar.2") == "checkout_test_feat_foo_bar_2"
    # Five non-ASCII or punctuation characters, five underscores.
    assert branch_database_name("功能/测试") == "checkout_test______"

    long_name = branch_database_name(LONG)
    assert long_name == "checkout_test_feature_" + "a" * 32 + "_288dabbf"
    assert len(long_name.encode()) == 63
    assert VALID.match(long_name)
    assert long_name.endswith("_288dabbf")

    one = branch_database_name("x" * 80 + "/one")
    two = branch_database_name("x" * 80 + "/two")
    assert one == "checkout_test_" + "x" * 40 + "_638c979a"
    assert two == "checkout_test_" + "x" * 40 + "_d5f9d116"
    assert one != two

    mig = branch_database_name(LONG, "_mig")
    assert mig == "checkout_test_feature_" + "a" * 28 + "_288dabbf_mig"
    assert len(mig.encode()) == 63
    assert VALID.match(mig)

    with pytest.raises(NoBranchError):
        branch_database_name("HEAD")


def test_drop_refuses_non_test_database(dev_url):
    dev_name = urlsplit(dev_url).path.lstrip("/")
    for name in (dev_name, "postgres", "my_checkout_test_x"):
        with pytest.raises(NotATestDatabaseError):
            testdb.drop_test_database(dev_url, name)

    # The guard runs before any connection: against a server that refuses every connect,
    # the refusal is still the guard's, not a connection error.
    with pytest.raises(NotATestDatabaseError):
        testdb.drop_test_database("postgresql://postgres:dev@127.0.0.1:1/x", dev_name)

    with psycopg.connect(testdb.with_database(dev_url, "postgres"), connect_timeout=3) as conn:
        row = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dev_name,))
        assert row.fetchone() is not None, f"dev database {dev_name!r} is gone"
