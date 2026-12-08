"""
Shared fixtures for all test modules.

Strategy: tests run against the same Neon Postgres database as production,
but inside an isolated "test" schema (via app.config['DB_SCHEMA']) that's
truncated before every test. get_db() reads DB_SCHEMA from app.config at
call time, so the override takes effect for every route handler called
through the test client.
"""

import os
import re

import psycopg
import pytest
from psycopg.rows import dict_row

import app as app_module
from app import app as flask_app
from db_migrations import run_migrations

pytest_plugins = ["tests.flow_coverage"]

TEST_SCHEMA = "test"


def _direct(url):
    """Neon's direct endpoint for a pooled URL. The pooler hands each transaction to any
    free server connection, which drops SET search_path after a commit, so tests could
    leave the test schema mid-request (see test_test_connections.py). Production always
    uses public, the default, so only tests need this."""
    return url.replace("-pooler.", ".", 1) if url else url


app_module.DATABASE_URL = _direct(app_module.DATABASE_URL)
app_module.DEMO_DATABASE_URL = _direct(app_module.DEMO_DATABASE_URL)

_TABLES = ("workout_day_notes", "workouts", "preferences", "settings", "weights", "users")


def connect(schema=TEST_SCHEMA):
    """Open a direct connection scoped to the test schema, for setup/verification."""
    conn = psycopg.connect(app_module.DATABASE_URL, row_factory=dict_row)
    conn.execute(f"SET search_path TO {schema}")
    return conn


def table_names(conn, schema=TEST_SCHEMA):
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s", (schema,)).fetchall()
    return {r["tablename"] for r in rows}


def columns(conn, table, schema=TEST_SCHEMA):
    rows = conn.execute(
        "SELECT column_name, is_nullable FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
        (schema, table),
    ).fetchall()
    return {r["column_name"]: r["is_nullable"] for r in rows}


def pk_columns(conn, table, schema=TEST_SCHEMA):
    rows = conn.execute(
        "SELECT kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu "
        "  ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema "
        "WHERE tc.table_schema = %s AND tc.table_name = %s AND tc.constraint_type = 'PRIMARY KEY' "
        "ORDER BY kcu.ordinal_position",
        (schema, table),
    ).fetchall()
    return [r["column_name"] for r in rows]


def seed_user(conn, user_id=1, username="default"):
    conn.execute(
        "INSERT INTO users (id, username, password_hash) VALUES (%s, %s, '') ON CONFLICT (id) DO NOTHING",
        (user_id, username),
    )


@pytest.fixture(scope="session", autouse=True)
def _test_schema():
    """Create a clean 'test' schema once per test session and migrate it."""
    admin = psycopg.connect(app_module.DATABASE_URL, autocommit=True)
    admin.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE")
    admin.execute(f"CREATE SCHEMA {TEST_SCHEMA}")
    admin.close()

    conn = connect()
    run_migrations(conn)
    conn.close()


@pytest.fixture()
def test_db():
    """Wipe all rows in the test schema and point the app at it for one test."""
    conn = connect()
    conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
    conn.commit()
    conn.close()

    flask_app.config["DB_SCHEMA"] = TEST_SCHEMA
    yield
    flask_app.config["DB_SCHEMA"] = "public"


@pytest.fixture()
def client(test_db):
    """Flask test client wired to the isolated test schema, pre-authenticated as user 1.

    Deliberately not opened via `with flask_app.test_client() as c:` — that
    form preserves the request context after each response, which corrupts
    Werkzeug's context stack when two such clients (see `other_client`) make
    interleaved requests within the same test.
    """
    conn = connect()
    conn.execute(
        "INSERT INTO users (id, username, password_hash) VALUES (1, 'default', '') ON CONFLICT (id) DO NOTHING"
    )
    conn.commit()
    conn.close()

    flask_app.config["TESTING"] = True
    c = flask_app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 1
    yield c


@pytest.fixture()
def other_client(test_db):
    """A second authenticated client (user 2) sharing the same test schema as `client`."""
    conn = connect()
    conn.execute("INSERT INTO users (id, username, password_hash) VALUES (2, 'user2', '') ON CONFLICT (id) DO NOTHING")
    conn.commit()
    conn.close()

    flask_app.config["TESTING"] = True
    c = flask_app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 2
    yield c


@pytest.fixture()
def unauthenticated_client(test_db):
    """A client with no session at all, for testing the login-required gate."""
    flask_app.config["TESTING"] = True
    yield flask_app.test_client()


# ── Demo database ────────────────────────────────────────────────────────────
# Demo sessions use a separate database (DEMO_DATABASE_URL). CI creates one in its
# Postgres container. Locally, point DEMO_DATABASE_URL at the demo project's dev branch;
# until it's set, tests that need it are skipped locally but fail in CI.


def demo_connect(schema=TEST_SCHEMA):
    conn = psycopg.connect(app_module.DEMO_DATABASE_URL, row_factory=dict_row)
    conn.execute(f"SET search_path TO {schema}")
    return conn


@pytest.fixture(scope="session")
def _demo_test_schema():
    if not app_module.DEMO_DATABASE_URL:
        if os.environ.get("CI"):
            pytest.fail("DEMO_DATABASE_URL must be set in CI")
        pytest.skip("DEMO_DATABASE_URL isn't set, so demo database tests can't run locally")
    admin = psycopg.connect(app_module.DEMO_DATABASE_URL, autocommit=True)
    admin.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE")
    admin.execute(f"CREATE SCHEMA {TEST_SCHEMA}")
    admin.close()
    conn = demo_connect()
    run_migrations(conn)
    conn.close()


@pytest.fixture()
def demo_db(test_db, _demo_test_schema):
    """Both the main and the demo database's test schemas wiped."""
    conn = demo_connect()
    conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
    conn.commit()
    conn.close()


@pytest.fixture()
def demo_client(demo_db):
    """A client signed in to a demo session as demo user 1, with both the main and the
    demo database's test schemas wiped."""
    conn = demo_connect()
    conn.execute(
        "INSERT INTO users (id, username, password_hash, expires_at) "
        "VALUES (1, 'demo', '', now() + interval '5 minutes')"
    )
    conn.execute("SELECT setval(pg_get_serial_sequence('users', 'id'), 1)")  # new accounts start at 2
    conn.commit()
    conn.close()

    flask_app.config["TESTING"] = True
    c = flask_app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 1
        sess["demo"] = True
    yield c


# ── Seed helpers ─────────────────────────────────────────────────────────────


def seed_weight(client, entry_date: str, weight_lbs: float, overwrite: bool = False):
    return client.post(
        "/api/weight",
        json={"date": entry_date, "weight_lbs": weight_lbs, "overwrite": overwrite},
        content_type="application/json",
    )


def seed_setting(client, key: str, value_lbs: float, overwrite: bool = False):
    return client.post(
        "/api/setting",
        json={"key": key, "value_lbs": value_lbs, "overwrite": overwrite},
        content_type="application/json",
    )


# ── Page source helper ───────────────────────────────────────────────────────

_SCRIPT_SRC = re.compile(r'<script\b[^>]*\bsrc="/static/([^"?]+)(?:\?[^"]*)?"[^>]*></script>')


def page_source(client, path):
    """A page's HTML plus the source of every app script it links, as one string.

    Page code lives in static/js/*.js, so tests that look for a code snippet
    "on the page" should find it whichever file it's loaded from.
    """
    html = client.get(path).data.decode()
    for rel in _SCRIPT_SRC.findall(html):
        with open(os.path.join(flask_app.static_folder, rel), encoding="utf-8") as f:
            html += "\n" + f.read()
    return html
