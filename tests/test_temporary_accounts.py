"""Story 8.2: demo accounts are marked as temporary, and real accounts are unaffected.

A temporary account has an expiry time in users.expires_at; a real account's is empty.
"""

from datetime import UTC, datetime, timedelta

import pytest

import app as app_module
from app import app as flask_app
from tests.conftest import columns, connect, demo_connect


@pytest.fixture(autouse=True)
def _allowlist(monkeypatch):
    monkeypatch.setattr(app_module, "ALLOWED_EMAILS", {"you@example.com"})


def _sign_in_with_google(monkeypatch, client, sub="sub-real-1"):
    token = {"userinfo": {"sub": sub, "email": "you@example.com", "name": "Real", "picture": "http://pic"}}
    monkeypatch.setattr(app_module.oauth.google, "authorize_access_token", lambda: token)
    return client.get("/auth/google/callback", follow_redirects=False)


def test_users_have_a_nullable_expiry(test_db):
    conn = connect()
    cols = columns(conn, "users")
    conn.close()
    assert cols.get("expires_at") == "YES"


def test_new_google_account_is_not_temporary(unauthenticated_client, monkeypatch):
    _sign_in_with_google(monkeypatch, unauthenticated_client)
    conn = connect()
    row = conn.execute("SELECT expires_at FROM users WHERE google_sub = 'sub-real-1'").fetchone()
    conn.close()
    assert row["expires_at"] is None


def test_returning_google_account_stays_not_temporary(unauthenticated_client, monkeypatch):
    _sign_in_with_google(monkeypatch, unauthenticated_client)
    _sign_in_with_google(monkeypatch, flask_app.test_client())
    conn = connect()
    rows = conn.execute("SELECT expires_at FROM users").fetchall()
    conn.close()
    assert [r["expires_at"] for r in rows] == [None]


def test_demo_account_is_created_with_an_expiry(demo_client):
    with flask_app.test_request_context():
        app_module.session["demo"] = True
        conn = app_module.get_db()
        before = datetime.now(UTC)
        user_id = app_module.create_demo_user(conn)
        conn.close()

    conn = demo_connect()
    row = conn.execute("SELECT username, expires_at FROM users WHERE id = %s", (user_id,)).fetchone()
    conn.close()
    assert row["username"].startswith("demo-")
    lifetime = app_module.DEMO_SESSION_TIMEOUT
    assert before + lifetime - timedelta(minutes=1) < row["expires_at"] < before + lifetime + timedelta(minutes=1)


def test_two_demo_accounts_are_separate(demo_client):
    with flask_app.test_request_context():
        app_module.session["demo"] = True
        conn = app_module.get_db()
        first, second = app_module.create_demo_user(conn), app_module.create_demo_user(conn)
        conn.close()
    assert first != second


def test_demo_account_is_never_created_outside_a_demo_session(test_db):
    with flask_app.test_request_context():
        conn = app_module.get_db()
        try:
            with pytest.raises(RuntimeError):
                app_module.create_demo_user(conn)
        finally:
            conn.close()
    conn = connect()
    assert conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 0
    conn.close()


def test_google_sign_in_from_a_demo_session_creates_a_real_account(demo_client, monkeypatch):
    """Signing in with Google mid-demo must save the account to the main database, not the
    demo one where it would be wiped, and must end the demo session."""
    _sign_in_with_google(monkeypatch, demo_client, sub="sub-from-demo")

    main = connect()
    row = main.execute("SELECT expires_at FROM users WHERE google_sub = 'sub-from-demo'").fetchone()
    main.close()
    demo = demo_connect()
    in_demo = demo.execute("SELECT COUNT(*) AS c FROM users WHERE google_sub = 'sub-from-demo'").fetchone()["c"]
    demo.close()
    assert row is not None and row["expires_at"] is None
    assert in_demo == 0
    with demo_client.session_transaction() as sess:
        assert "demo" not in sess
