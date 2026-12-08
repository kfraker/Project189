"""Story 8.1: demo sessions use their own database and can never reach the main one."""

import os
import subprocess
import sys

import psycopg
import pytest

import app as app_module
from app import _same_database
from app import app as flask_app
from tests.conftest import connect, demo_connect, seed_weight

MAIN_USER_WEIGHT = 180.0


def _seed_main_user_1_weight():
    """Give real user 1 in the main database a weigh-in a demo user must never see."""
    conn = connect()
    conn.execute("INSERT INTO users (id, username, password_hash) VALUES (1, 'real', '') ON CONFLICT (id) DO NOTHING")
    conn.execute(
        "INSERT INTO weights (user_id, date, weight_lbs, weight_kg) VALUES (1, '2026-12-01', %s, %s)",
        (MAIN_USER_WEIGHT, round(MAIN_USER_WEIGHT * 0.45359237, 2)),
    )
    conn.commit()
    conn.close()


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]


def test_demo_save_goes_to_demo_database_only(demo_client):
    resp = seed_weight(demo_client, "2026-12-02", 175.5)
    assert resp.status_code in (200, 201)

    demo = demo_connect()
    assert _count(demo, "weights") == 1
    demo.close()

    main = connect()
    assert _count(main, "weights") == 0
    main.close()


def test_demo_user_cannot_see_main_database_user_with_same_id(demo_client):
    _seed_main_user_1_weight()
    resp = demo_client.get("/api/weights")
    assert resp.status_code == 200
    assert str(MAIN_USER_WEIGHT) not in resp.get_data(as_text=True)


def test_real_session_still_uses_main_database(client):
    seed_weight(client, "2026-12-02", 190.0)
    main = connect()
    assert _count(main, "weights") == 1
    main.close()


@pytest.fixture()
def demo_mode_off(monkeypatch, test_db):
    """Demo mode switched off, and every connection the app opens recorded."""
    opened = []
    real_connect = psycopg.connect

    def recording_connect(url, *args, **kwargs):
        opened.append(url)
        return real_connect(url, *args, **kwargs)

    monkeypatch.setattr(app_module, "DEMO_DATABASE_URL", None)
    monkeypatch.setattr(app_module.psycopg, "connect", recording_connect)
    flask_app.config["TESTING"] = True
    c = flask_app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = 1
        sess["demo"] = True
    return c, opened


def test_demo_api_is_refused_without_falling_back_when_demo_mode_is_off(demo_mode_off):
    c, opened = demo_mode_off
    resp = c.get("/api/weights")
    assert resp.status_code == 503
    assert resp.get_json() == {"error": "demo unavailable"}
    assert opened == []
    with c.session_transaction() as sess:
        assert "user_id" not in sess


def test_demo_page_returns_to_sign_in_when_demo_mode_is_off(demo_mode_off):
    c, opened = demo_mode_off
    resp = c.get("/weights")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")
    assert opened == []


def test_demo_database_is_migrated_once_on_first_use(demo_client, monkeypatch):
    calls = []
    monkeypatch.setattr(app_module, "_demo_migrated", False)
    monkeypatch.setattr(app_module, "run_migrations", lambda conn: calls.append(conn))
    demo_client.get("/api/weights")
    demo_client.get("/api/weights")
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("postgresql://u:p@h1/db", "postgresql://u:p@h1/db", True),
        ("postgresql://u:p@h1/db?sslmode=require", "postgresql://other:x@h1/db", True),
        ("postgresql://u:p@h1/db", "postgresql://u:p@h2/db", False),
        ("postgresql://u:p@h1/db", "postgresql://u:p@h1/demo", False),
        ("postgresql://u:p@h1:5432/db", "postgresql://u:p@h1:5433/db", False),
    ],
)
def test_same_database(a, b, same):
    assert _same_database(a, b) is same


def test_app_refuses_to_start_when_demo_url_is_the_main_database():
    url = app_module.DATABASE_URL  # both set, as the tests' URL differs from .env's pooled one
    env = dict(os.environ, DATABASE_URL=url, DEMO_DATABASE_URL=url)
    result = subprocess.run(
        [sys.executable, "-c", "import app"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert "DEMO_DATABASE_URL must point at a separate database" in result.stderr
    assert app_module.DATABASE_URL not in result.stderr
