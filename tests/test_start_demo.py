"""Story 8.4: starting a demo.

Each visitor gets their own temporary account, filled with mock data, in the demo
database. Crawlers can't create accounts, and a limit on active demos turns visitors away
with a friendly message when it's reached.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

import app as app_module
import demo_data
from app import app as flask_app
from tests.conftest import connect, demo_connect

START = "/api/demo/start"
FETCH = {"X-Requested-With": "fetch", "User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/131.0"}


def _new_client():
    flask_app.config["TESTING"] = True
    return flask_app.test_client()


def _start(client, headers=FETCH, query=""):
    return client.post(START + query, headers=headers)


def _demo_users():
    conn = demo_connect()
    rows = conn.execute("SELECT id, expires_at FROM users ORDER BY id").fetchall()
    conn.close()
    return rows


def test_starting_a_demo_signs_in_to_a_new_account_full_of_data(demo_db):
    client = _new_client()
    res = _start(client)
    assert res.status_code == 200
    assert res.get_json() == {"redirect": "/"}

    users = _demo_users()
    assert len(users) == 1 and users[0]["expires_at"] is not None
    with client.session_transaction() as sess:
        assert sess["demo"] is True and sess["user_id"] == users[0]["id"]
        assert not sess.permanent  # the cookie ends when the browser closes
    assert len(client.get("/api/weights?range=all").get_json()) > 90
    assert client.get("/").status_code == 200


def test_two_visitors_get_separate_accounts_and_cant_see_each_others_changes(demo_db):
    first, second = _new_client(), _new_client()
    _start(first)
    _start(second)
    with first.session_transaction() as a, second.session_transaction() as b:
        assert a["user_id"] != b["user_id"]

    today = app_module._server_today().isoformat()
    first.post("/api/weight", json={"date": today, "weight_lbs": 199.5})
    first.post("/api/workout", json={"date": today, "type": "Swimming", "duration_min": 30, "kcal": 300})

    assert today not in {w["date"] for w in second.get("/api/weights?range=all").get_json()}
    assert second.get(f"/api/workouts?date={today}").get_json() == []
    assert today in {w["date"] for w in first.get("/api/weights?range=all").get_json()}


def test_demo_data_never_reaches_the_main_database(demo_db):
    _start(_new_client())
    main = connect()
    counts = {t: main.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"] for t in demo_data.TABLES}
    users = main.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    main.close()
    assert users == 0 and set(counts.values()) == {0}


def test_history_ends_yesterday_on_the_visitors_clock(demo_db, monkeypatch):
    monkeypatch.setattr(app_module, "_server_today", lambda: date(2030, 1, 2))  # 1am UTC ...
    client = _new_client()
    _start(client, query="?today=2030-01-01")  # ... is still Jan 1 in New York
    dates = [w["date"] for w in client.get("/api/weights?range=all").get_json()]
    assert max(dates) == "2029-12-31"


def test_starting_a_demo_ends_a_real_session(client, demo_db):
    _start(client)
    with client.session_transaction() as sess:
        assert sess["demo"] is True and sess["user_id"] == _demo_users()[0]["id"]


# ── Crawlers ─────────────────────────────────────────────────────────────────


def test_a_link_cant_start_a_demo(demo_db):
    assert _new_client().get(START).status_code == 405
    assert _demo_users() == []


def test_a_plain_form_post_cant_start_a_demo(demo_db):
    """Without the header only the page's script sends (a crawler, or another site's form)."""
    client = _new_client()
    res = _start(client, headers={"User-Agent": FETCH["User-Agent"]})
    assert res.status_code == 403
    assert _demo_users() == []
    with client.session_transaction() as sess:
        assert "demo" not in sess


@pytest.mark.parametrize(
    "agent",
    [
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
        "facebookexternalhit/1.1",
        "curl/8.4.0",
        "python-requests/2.32",
    ],
)
def test_bots_cant_start_a_demo(demo_db, agent):
    res = _start(_new_client(), headers={"X-Requested-With": "fetch", "User-Agent": agent})
    assert res.status_code == 403
    assert _demo_users() == []


def test_robots_txt_keeps_crawlers_out_of_the_api(unauthenticated_client):
    res = unauthenticated_client.get("/robots.txt")
    assert res.status_code == 200
    assert "Disallow: /api/" in res.get_data(as_text=True)


# ── The limit on active demos ────────────────────────────────────────────────


def test_a_full_demo_turns_visitors_away_with_a_friendly_message(demo_db, monkeypatch):
    monkeypatch.setattr(app_module, "DEMO_MAX_ACTIVE", 2)
    _start(_new_client())
    _start(_new_client())

    late = _new_client()
    res = _start(late)
    assert res.status_code == 503
    assert res.get_json()["message"] == app_module.DEMO_FULL_MESSAGE
    assert res.headers["Retry-After"] == "300"
    assert len(_demo_users()) == 2
    with late.session_transaction() as sess:
        assert "demo" not in sess and "user_id" not in sess


def test_expired_demos_dont_count_toward_the_limit(demo_db, monkeypatch):
    monkeypatch.setattr(app_module, "DEMO_MAX_ACTIVE", 1)
    conn = demo_connect()
    conn.execute("INSERT INTO users (username, expires_at) VALUES ('demo-old', now() - interval '1 minute')")
    conn.commit()
    conn.close()
    assert _start(_new_client()).status_code == 200


def test_visitors_arriving_at_once_cant_go_over_the_limit(demo_db, monkeypatch):
    monkeypatch.setattr(app_module, "DEMO_MAX_ACTIVE", 3)
    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(lambda _: _start(_new_client()).status_code, range(6)))
    assert sorted(codes) == [200, 200, 200, 503, 503, 503]
    assert len(_demo_users()) == 3


# ── Failures ─────────────────────────────────────────────────────────────────


def test_demo_unavailable_when_demo_mode_is_off(test_db, monkeypatch):
    monkeypatch.setattr(app_module, "DEMO_DATABASE_URL", None)
    client = _new_client()
    res = _start(client)
    assert res.status_code == 503
    assert res.get_json() == {"error": "demo unavailable"}
    with client.session_transaction() as sess:
        assert "demo" not in sess


def test_a_failed_setup_leaves_no_half_made_account(demo_db, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("seeding failed")

    monkeypatch.setattr(demo_data, "seed_account", broken)
    client = _new_client()
    with pytest.raises(RuntimeError):
        _start(client)
    assert _demo_users() == []
    with client.session_transaction() as sess:
        assert "demo" not in sess and "user_id" not in sess


def test_demo_accounts_expire_about_five_minutes_after_starting(demo_db):
    _start(_new_client())
    conn = demo_connect()
    left = conn.execute("SELECT expires_at - now() AS left FROM users").fetchone()["left"]
    conn.close()
    assert timedelta(minutes=4) < left <= timedelta(minutes=5)
