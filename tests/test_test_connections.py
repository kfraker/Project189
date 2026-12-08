"""Tests must stay in the test schema for every query of a request, even after a commit.

The schema is chosen with SET search_path, which belongs to one server connection.
Neon's pooled URLs hand each transaction to whichever server connection is free, so
after a commit the next query can run on one still pointed at public. A demo request
commits straight away (get_db pushes its expiry back), so its page queries failed with
'relation "weights" does not exist' about one time in eight. Tests therefore connect
directly, never through the pooler. CI's plain Postgres has no pooler; this guards
local runs.
"""

import threading

import psycopg
import pytest

import app as app_module
from app import app as flask_app
from tests.conftest import TEST_SCHEMA

THREADS = 6
TRANSACTIONS = 15


def _schemas_seen(demo):
    """The search_path of every transaction after the first commit, across several
    requests at once, as a page's parallel fetches would make them."""
    seen, errors = [], []

    def request():
        try:
            with flask_app.test_request_context():
                app_module.session["demo"] = demo
                conn = app_module.get_db()
                try:
                    conn.commit()
                    for _ in range(TRANSACTIONS):
                        seen.append(conn.execute("SELECT current_setting('search_path') AS p").fetchone()["p"])
                        conn.commit()
                finally:
                    conn.close()
        except Exception as e:  # surfaced below, not lost in the thread
            errors.append(e)

    def neighbour():
        """Another connection using public at the same time, as setup code between tests does."""
        conn = psycopg.connect(app_module.DEMO_DATABASE_URL if demo else app_module.DATABASE_URL)
        try:
            for _ in range(TRANSACTIONS):
                conn.execute("SET search_path TO public")
                conn.commit()
        finally:
            conn.close()

    threads = [threading.Thread(target=request) for _ in range(THREADS)]
    threads += [threading.Thread(target=neighbour) for _ in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    return seen


def test_the_main_database_stays_in_the_test_schema_after_a_commit(test_db):
    seen = _schemas_seen(demo=False)
    assert len(seen) == THREADS * TRANSACTIONS
    assert set(seen) == {TEST_SCHEMA}


def test_the_demo_database_stays_in_the_test_schema_after_a_commit(demo_db):
    seen = _schemas_seen(demo=True)
    assert len(seen) == THREADS * TRANSACTIONS
    assert set(seen) == {TEST_SCHEMA}


@pytest.mark.parametrize("name", ["DATABASE_URL", "DEMO_DATABASE_URL"])
def test_tests_never_connect_through_the_pooler(name):
    pooled = "-pooler." in (getattr(app_module, name) or "")  # a bool, so a failure never prints the URL
    assert not pooled, f"{name} still goes through the pooler"
