"""Story 8.5: ending a demo and wiping it.

Logging out wipes the account straight away. Every request pushes its expiry back, so
refreshing and changing pages keep working. A visitor who just closes the page never
logs out: their demo lapses DEMO_SESSION_TIMEOUT after their last request, and its
account is wiped the next time anyone starts a demo or logs out of one.
"""

from datetime import timedelta

import pytest

import app as app_module
import demo_data
from app import app as flask_app
from tests.conftest import TEST_SCHEMA, connect, demo_connect

FETCH = {"X-Requested-With": "fetch", "User-Agent": "Mozilla/5.0 Chrome/131.0"}


def _start_demo():
    flask_app.config["TESTING"] = True
    client = flask_app.test_client()
    assert client.post("/api/demo/start", headers=FETCH).status_code == 200
    with client.session_transaction() as sess:
        user_id = sess["user_id"]
    return client, user_id


def _user_tables():
    """Every table in the schema with a user_id column: where an account's data lives."""
    conn = demo_connect()
    rows = conn.execute(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = %s AND column_name = 'user_id'",
        (TEST_SCHEMA,),
    ).fetchall()
    conn.close()
    return {r["table_name"] for r in rows}


def _rows_owned_by(user_id):
    conn = demo_connect()
    counts = {
        t: conn.execute(f"SELECT COUNT(*) AS c FROM {t} WHERE user_id = %s", (user_id,)).fetchone()["c"]
        for t in _user_tables()
    }
    counts["users"] = conn.execute("SELECT COUNT(*) AS c FROM users WHERE id = %s", (user_id,)).fetchone()["c"]
    conn.close()
    return counts


def _set_expiry(user_id, interval):
    conn = demo_connect()
    conn.execute(f"UPDATE users SET expires_at = now() + interval '{interval}' WHERE id = %s", (user_id,))
    conn.commit()
    conn.close()


def _seconds_left(user_id):
    conn = demo_connect()
    left = conn.execute("SELECT expires_at - now() AS left FROM users WHERE id = %s", (user_id,)).fetchone()["left"]
    conn.close()
    return left.total_seconds()


def test_the_wipe_covers_every_data_table(demo_db):
    """A table added later must be added to the wipe too, or this fails."""
    assert _user_tables() == set(demo_data.TABLES)


# ── Logging out ──────────────────────────────────────────────────────────────


def test_logging_out_wipes_the_demo_immediately(demo_db):
    client, user_id = _start_demo()
    before = _rows_owned_by(user_id)
    assert all(before[t] > 0 for t in (*demo_data.TABLES, "users"))

    res = client.get("/logout")
    assert res.status_code == 302 and res.headers["Location"].endswith("/login")
    assert set(_rows_owned_by(user_id).values()) == {0}
    with client.session_transaction() as sess:
        assert dict(sess) == {}


def test_logging_out_leaves_other_visitors_demos_alone(demo_db):
    leaving, leaving_id = _start_demo()
    staying, staying_id = _start_demo()
    leaving.get("/logout")
    assert _rows_owned_by(staying_id)["weights"] > 90
    assert staying.get("/api/weights?range=all").status_code == 200


def test_logging_out_of_a_lapsed_demo_still_signs_out(demo_db):
    client, user_id = _start_demo()
    _set_expiry(user_id, "-1 second")
    res = client.get("/logout")
    assert res.status_code == 302 and res.headers["Location"].endswith("/login")
    with client.session_transaction() as sess:
        assert dict(sess) == {}


def test_logging_out_sweeps_lapsed_demos(demo_db):
    _, gone_id = _start_demo()
    client, _ = _start_demo()
    _set_expiry(gone_id, "-1 second")
    client.get("/logout")
    assert set(_rows_owned_by(gone_id).values()) == {0}


# ── Staying active ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", ["/", "/weights", "/workouts", "/api/weights", "/api/home-stats"])
def test_each_request_keeps_the_demo_alive(demo_db, path):
    client, user_id = _start_demo()
    _set_expiry(user_id, "20 seconds")  # nearly lapsed
    assert client.get(path).status_code == 200
    assert _seconds_left(user_id) > app_module.DEMO_SESSION_TIMEOUT.total_seconds() - 60


def test_refreshing_and_changing_pages_keep_working(demo_db):
    client, _ = _start_demo()
    for path in ["/", "/", "/weights", "/workouts", "/", "/api/workouts"]:
        assert client.get(path).status_code == 200


# ── Leaving without logging out ──────────────────────────────────────────────


def test_a_lapsed_demo_ends_on_the_next_api_request(demo_db):
    client, user_id = _start_demo()
    _set_expiry(user_id, "-1 second")
    res = client.get("/api/weights")
    assert res.status_code == 401
    assert res.get_json() == {"error": "demo ended"}
    with client.session_transaction() as sess:
        assert dict(sess) == {}


def test_a_lapsed_demo_page_returns_to_sign_in(demo_db):
    client, user_id = _start_demo()
    _set_expiry(user_id, "-1 second")
    res = client.get("/weights")
    assert res.status_code == 302 and res.headers["Location"].endswith("/login")


def test_a_lapsed_demo_cant_be_revived(demo_db):
    client, user_id = _start_demo()
    _set_expiry(user_id, "-1 second")
    client.get("/api/weights")
    assert _seconds_left(user_id) < 0


def test_lapsed_demos_are_wiped_when_the_next_demo_starts(demo_db):
    _, gone_id = _start_demo()
    _, alive_id = _start_demo()
    _set_expiry(gone_id, "-1 second")
    _start_demo()
    assert set(_rows_owned_by(gone_id).values()) == {0}
    assert _rows_owned_by(alive_id)["weights"] > 90


def test_starting_over_replaces_the_old_demo(demo_db):
    client, old_id = _start_demo()
    assert client.post("/api/demo/start", headers=FETCH).status_code == 200
    with client.session_transaction() as sess:
        assert sess["user_id"] != old_id
    assert set(_rows_owned_by(old_id).values()) == {0}


def test_demo_lifetime_is_five_minutes():
    assert timedelta(minutes=5) == app_module.DEMO_SESSION_TIMEOUT


# ── Safety ───────────────────────────────────────────────────────────────────


def test_wiping_never_touches_accounts_without_an_expiry(demo_db):
    conn = demo_connect()
    real_id = conn.execute("INSERT INTO users (username) VALUES ('permanent') RETURNING id").fetchone()["id"]
    conn.execute("INSERT INTO weights (user_id, date, weight_lbs) VALUES (%s, '2026-01-01', 200)", (real_id,))
    conn.commit()
    conn.close()

    with flask_app.test_request_context():
        app_module.session["demo"] = True
        conn = app_module.get_db()
        try:
            assert app_module.wipe_demo_account(conn, real_id) == 0
            assert app_module.sweep_expired_demos(conn) == 0
        finally:
            conn.close()
    assert _rows_owned_by(real_id) == {**{t: 0 for t in demo_data.TABLES}, "weights": 1, "users": 1}


@pytest.mark.parametrize("wipe", ["wipe_demo_account", "sweep_expired_demos"])
def test_wiping_is_refused_outside_a_demo_session(test_db, wipe):
    """The main database holds real accounts: nothing there is ever wiped this way."""
    with flask_app.test_request_context():
        conn = app_module.get_db()
        try:
            args = (conn, 1) if wipe == "wipe_demo_account" else (conn,)
            with pytest.raises(RuntimeError):
                getattr(app_module, wipe)(*args)
        finally:
            conn.close()


def test_real_sessions_are_never_expired(client):
    """Real accounts have no expiry, and requests don't give them one."""
    assert client.get("/api/weights").status_code == 200
    conn = connect()
    assert conn.execute("SELECT expires_at FROM users WHERE id = 1").fetchone()["expires_at"] is None
    conn.close()
