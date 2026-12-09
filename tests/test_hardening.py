"""Story 8.9: hardening for public visitors. Request and input limits, the session
cookie's flags, and security headers on every response."""

import json
import re
from datetime import date, timedelta

import pytest
from flask import session

import app as app_module
from app import app as flask_app
from tests.conftest import connect

TODAY = date.today()
TOMORROW = (TODAY + timedelta(days=1)).isoformat()
TWO_DAYS_ON = (TODAY + timedelta(days=2)).isoformat()


def _workout(**overrides):
    body = {"date": TODAY.isoformat(), "type": "Run", "duration_min": 30, "kcal": 300}
    return {**body, **overrides}


def _rows(table, user_id=1):
    conn = connect()
    n = conn.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE user_id = %s", (user_id,)).fetchone()["n"]
    conn.close()
    return n


# ── Request size ──


def test_an_oversized_request_is_refused_before_it_is_read(client):
    big = {"date": TODAY.isoformat(), "weight_lbs": 180, "notes": "x" * (20 * 1024)}
    resp = client.post("/api/weight", json=big)
    assert resp.status_code == 413
    assert resp.get_json() == {"error": "request too large"}
    assert _rows("weights") == 0


def test_the_largest_real_request_fits(client):
    note = "é" * 500  # 500 characters at their widest in JSON (\\u00e9)
    resp = client.post("/api/weight", json={"date": TODAY.isoformat(), "weight_lbs": 180, "notes": note})
    assert resp.status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/weight"),
        ("post", "/api/setting"),
        ("post", "/api/preference"),
        ("post", "/api/workout"),
        ("post", "/api/workout-day-note"),
        ("patch", f"/api/weight/{TODAY.isoformat()}/note"),
    ],
)
@pytest.mark.parametrize("body", ["[1, 2]", '"text"', "42", "null", "{not json"])
def test_a_body_that_is_not_a_json_object_is_refused_not_crashed(client, method, path, body):
    resp = getattr(client, method)(path, data=body, content_type="application/json")
    assert resp.status_code in (200, 400)  # a note PATCH with no note is a harmless no-op
    for table in ("weights", "settings", "preferences", "workouts", "workout_day_notes"):
        assert _rows(table) == 0


# ── Numbers ──


@pytest.mark.parametrize("value", ["NaN", "nan", "Infinity", "-inf", "1e999", True, False])
def test_a_weight_must_be_a_finite_number(client, value):
    resp = client.post(
        "/api/weight",
        data=json.dumps({"date": TODAY.isoformat(), "weight_lbs": value}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert _rows("weights") == 0


def test_bare_nan_in_json_is_refused(client):
    """Python's JSON reader accepts the non-standard NaN literal."""
    body = '{"date": "' + TODAY.isoformat() + '", "weight_lbs": NaN}'
    resp = client.post("/api/weight", data=body, content_type="application/json")
    assert resp.status_code == 400
    assert _rows("weights") == 0


def test_a_weight_over_1500_lbs_is_refused(client):
    assert client.post("/api/weight", json={"date": TODAY.isoformat(), "weight_lbs": 1500}).status_code == 200
    resp = client.post("/api/weight", json={"date": TODAY.isoformat(), "weight_lbs": 1500.1, "overwrite": True})
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "weight_lbs must be at most 1500"}


@pytest.mark.parametrize("value", ["NaN", "Infinity", 1500.1, True])
def test_a_goal_must_be_a_sensible_weight(client, value):
    resp = client.post("/api/setting", json={"key": "goal_weight", "value_lbs": value})
    assert resp.status_code == 400
    assert _rows("settings") == 0


@pytest.mark.parametrize("kcal", [20001, 10**12, True, 1.5, "300"])
def test_workout_calories_are_limited(client, kcal):
    resp = client.post("/api/workout", json=_workout(kcal=kcal))
    assert resp.status_code == 400
    assert _rows("workouts") == 0


def test_20000_calories_is_allowed(client):
    assert client.post("/api/workout", json=_workout(kcal=20000)).status_code == 200


@pytest.mark.parametrize("duration", [True, 30.5, "30"])
def test_workout_duration_must_be_a_whole_number(client, duration):
    assert client.post("/api/workout", json=_workout(duration_min=duration)).status_code == 400


# ── Text ──


def test_a_workout_note_is_cut_to_500_characters(client):
    client.post("/api/workout", json=_workout(note="n" * 2000))
    saved = client.get("/api/workouts").get_json()[0]["note"]
    assert saved == "n" * 500


@pytest.mark.parametrize("key", ["goal", "x" * 64, "fight_name", ["goal_weight"]])
def test_only_the_two_known_settings_can_be_saved(client, key):
    resp = client.post("/api/setting", json={"key": key, "value_lbs": 170})
    assert resp.status_code == 400
    assert _rows("settings") == 0


@pytest.mark.parametrize("key", ["goal_weight", "starting_weight"])
def test_the_known_settings_still_save(client, key):
    assert client.post("/api/setting", json={"key": key, "value_lbs": 170}).get_json() == {"success": True}


@pytest.mark.parametrize("key", ["x" * 65, "Pref_Unit", "pref unit", "pref-unit", "<script>", "pref_unit\nx"])
def test_a_preference_key_must_be_short_lowercase_words(client, key):
    resp = client.post("/api/preference", json={"key": key, "value": "kg"})
    assert resp.status_code == 400
    assert _rows("preferences") == 0


def test_a_preference_value_is_limited_to_500_characters(client):
    assert client.post("/api/preference", json={"key": "fight_name", "value": "v" * 500}).status_code == 200
    resp = client.post("/api/preference", json={"key": "fight_name", "value": "v" * 501})
    assert resp.status_code == 400
    assert client.get("/api/preferences").get_json()["fight_name"] == "v" * 500


def test_an_account_can_keep_at_most_100_preferences(client):
    conn = connect()
    conn.cursor().executemany(
        "INSERT INTO preferences (user_id, key, value) VALUES (1, %s, 'x')", [(f"pref_{i}",) for i in range(100)]
    )
    conn.commit()
    conn.close()
    resp = client.post("/api/preference", json={"key": "pref_new", "value": "x"})
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "too many saved settings"}
    # Changing one already saved still works at the limit.
    assert client.post("/api/preference", json={"key": "pref_7", "value": "y"}).status_code == 200


# ── Dates ──


def test_a_day_can_hold_at_most_50_workouts(client):
    conn = connect()
    conn.cursor().executemany(
        "INSERT INTO workouts (user_id, date, type, duration_min, kcal) VALUES (1, %s, 'Run', 30, 300)",
        [(TODAY.isoformat(),)] * 50,
    )
    conn.commit()
    conn.close()
    resp = client.post("/api/workout", json=_workout())
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "at most 50 workouts a day"}
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    assert client.post("/api/workout", json=_workout(date=yesterday)).status_code == 200


@pytest.mark.parametrize("day", ["1899-12-31", TWO_DAYS_ON, "9999-12-31"])
def test_saves_refuse_dates_outside_1900_to_tomorrow(client, day):
    assert client.post("/api/weight", json={"date": day, "weight_lbs": 180}).status_code == 400
    assert client.patch(f"/api/weight/{day}/note", json={"notes": "hi"}).status_code == 400
    assert client.post("/api/workout", json=_workout(date=day)).status_code == 400
    assert client.post("/api/workout-day-note", json={"date": day, "note": "hi"}).status_code == 400
    for table in ("weights", "workouts", "workout_day_notes"):
        assert _rows(table) == 0


@pytest.mark.parametrize("day", ["1900-01-01", TOMORROW])
def test_saves_accept_dates_from_1900_to_tomorrow(client, day):
    """Tomorrow on the server's clock is today for visitors ahead of UTC."""
    assert client.post("/api/weight", json={"date": day, "weight_lbs": 180}).status_code == 200
    assert client.post("/api/workout", json=_workout(date=day)).status_code == 200
    assert client.post("/api/workout-day-note", json={"date": day, "note": "hi"}).status_code == 200


def test_a_day_note_with_a_non_text_date_is_refused_not_crashed(client):
    assert client.post("/api/workout-day-note", json={"date": 20261208, "note": "hi"}).status_code == 400


def test_deleting_a_weigh_in_needs_a_real_date(client):
    assert client.delete("/api/weight/not-a-date").status_code == 400


# ── Session cookie ──


def _session_cookie_header():
    with flask_app.test_request_context("/"):
        session["user_id"] = 1
        response = flask_app.response_class()
        flask_app.session_interface.save_session(flask_app, session, response)
        return response.headers["Set-Cookie"]


def test_the_session_cookie_is_hidden_from_scripts_and_other_sites():
    cookie = _session_cookie_header()
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_the_session_cookie_is_https_only_when_served_over_https(monkeypatch):
    monkeypatch.setitem(flask_app.config, "SESSION_COOKIE_SECURE", True)
    assert "Secure" in _session_cookie_header()


@pytest.mark.parametrize(("vercel", "https"), [("1", True), (None, False)])
def test_https_is_detected_on_vercel(monkeypatch, vercel, https):
    if vercel:
        monkeypatch.setenv("VERCEL", vercel)
    else:
        monkeypatch.delenv("VERCEL", raising=False)
    assert app_module._served_over_https() is https


# ── Security headers ──

PAGES = ["/login", "/", "/weights", "/workouts", "/api/weights", "/health", "/robots.txt", "/static/style.css"]


@pytest.mark.parametrize("path", PAGES)
def test_every_response_carries_the_security_headers(client, path):
    h = client.get(path).headers
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["X-Frame-Options"] == "DENY"
    assert h["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in h["Permissions-Policy"]
    assert h["Cross-Origin-Opener-Policy"] == "same-origin"
    csp = h["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp


def test_scripts_are_limited_to_this_site_the_pinned_chart_library_and_a_nonce(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    script_src = next(d for d in csp.split("; ") if d.startswith("script-src"))
    sources = script_src.split()[1:]
    assert "'unsafe-inline'" not in sources
    assert "'unsafe-eval'" not in sources
    assert sorted(s for s in sources if not s.startswith("'nonce-")) == sorted(["'self'", app_module.CHART_JS_URL])


def test_every_inline_script_carries_this_responses_nonce(client):
    resp = client.get("/")
    nonce = resp.headers["Content-Security-Policy"].split("'nonce-")[1].split("'")[0]
    tags = re.findall(r"<script\b[^>]*>", resp.get_data(as_text=True))
    inline = [t for t in tags if " src=" not in t]
    assert inline, "the page has its hydration script"
    assert all(f'nonce="{nonce}"' in t for t in inline)


def test_each_response_gets_a_new_nonce(client):
    first = client.get("/").headers["Content-Security-Policy"]
    second = client.get("/").headers["Content-Security-Policy"]
    assert first != second


def test_the_chart_library_url_matches_the_one_the_page_loads():
    with open("static/js/pages/weights.js", encoding="utf-8") as f:
        assert f"'{app_module.CHART_JS_URL}'" in f.read()


def test_hsts_is_sent_only_over_https(client, monkeypatch):
    assert "Strict-Transport-Security" not in client.get("/login").headers
    monkeypatch.setitem(flask_app.config, "SESSION_COOKIE_SECURE", True)
    assert client.get("/login").headers["Strict-Transport-Security"] == "max-age=63072000; includeSubDomains"
