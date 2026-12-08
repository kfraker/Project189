"""Story 8.3: a demo account gets about four months of realistic history in about 2 seconds."""

import time
from datetime import date, timedelta

import app as app_module
import demo_data
from tests.conftest import connect, demo_connect

TODAY = date(2026, 10, 31)


# ── The plan ─────────────────────────────────────────────────────────────────


def test_weigh_ins_end_yesterday_with_no_recent_gaps():
    rows = demo_data.plan_weigh_ins(TODAY)
    dates = {r["date"] for r in rows}
    assert TODAY.isoformat() not in dates
    assert all((TODAY - timedelta(days=i)).isoformat() in dates for i in range(1, demo_data.STEADY_DAYS + 1))
    assert len(rows) < demo_data.HISTORY_DAYS  # older history has gaps


def test_weigh_ins_trend_down_with_a_plateau_and_notes():
    rows = demo_data.plan_weigh_ins(TODAY)
    assert rows[-1]["weight_lbs"] < rows[0]["weight_lbs"] - 15
    assert sum("notes" in r for r in rows) >= 5
    start = TODAY - timedelta(days=demo_data.HISTORY_DAYS)
    plateau = [r["weight_lbs"] for r in rows if 56 <= (date.fromisoformat(r["date"]) - start).days <= 66]
    assert max(plateau) - min(plateau) < 3  # flat, give or take the daily noise


def test_workouts_are_varied_with_notes_and_never_on_today():
    workouts, day_notes = demo_data.plan_workouts(TODAY)
    assert len({w["type"] for w in workouts}) >= 5
    assert all(w["date"] < TODAY.isoformat() and w["kcal"] > 0 for w in workouts)
    assert any(w["note"] for w in workouts)
    assert day_notes and all(n["date"] < TODAY.isoformat() for n in day_notes)


def test_mock_data_is_the_same_every_time():
    assert demo_data.plan_weigh_ins(TODAY) == demo_data.plan_weigh_ins(TODAY)
    assert demo_data.plan_workouts(TODAY) == demo_data.plan_workouts(TODAY)


# ── Seeding an account ───────────────────────────────────────────────────────


def _seed(user_id=1, today=None):
    conn = connect()
    try:
        return demo_data.seed_account(conn, user_id, today or app_module._server_today())
    finally:
        conn.close()


def test_every_page_looks_fully_used(client):
    today = app_module._server_today()
    counts = _seed(today=today)
    q = f"?today={today.isoformat()}"

    weights = client.get("/api/weights?range=all").get_json()
    assert len(weights) == counts["weigh_ins"] > 90
    assert weights[-1]["weight_kg"] == round(weights[-1]["weight_lbs"] / 2.2046, 1)

    home = client.get(f"/api/home-stats{q}").get_json()
    assert home["streak"] >= demo_data.STEADY_DAYS
    assert home["kcal_week"] > 0
    assert home["trend_lbs"] < 0

    settings = client.get("/api/settings").get_json()
    assert settings["starting_weight"]["value_lbs"] == 232.0
    assert settings["goal_weight"]["value_lbs"] == 189.0
    prefs = client.get("/api/preferences").get_json()
    assert all(prefs.get(k) == v for k, v in demo_data.PREFERENCES.items())

    assert len(client.get("/api/workouts").get_json()) == counts["workouts"] > 40
    assert len(client.get("/api/workout-day-notes").get_json()) == counts["day_notes"] > 0


def test_today_is_left_open_to_log(client):
    today = app_module._server_today()
    _seed(today=today)
    assert client.get(f"/api/workouts?date={today.isoformat()}").get_json() == []
    dates = {w["date"] for w in client.get("/api/weights?range=all").get_json()}
    assert today.isoformat() not in dates
    assert (today - timedelta(days=1)).isoformat() in dates


def test_seeding_replaces_the_account_data_and_leaves_others_alone(client, other_client):
    client.post("/api/weight", json={"date": "2020-01-01", "weight_lbs": 300})
    other_client.post("/api/weight", json={"date": "2020-01-01", "weight_lbs": 150})
    first = _seed()
    second = _seed()
    assert first == second
    assert len(client.get("/api/weights?range=all").get_json()) == first["weigh_ins"]
    assert other_client.get("/api/weights?range=all").get_json()[0]["weight_lbs"] == 150


def test_demo_account_is_ready_in_about_two_seconds(demo_client):
    """Timed against the demo database: in CI a local Postgres, locally the demo dev branch."""
    conn = demo_connect()
    try:
        started = time.perf_counter()
        counts = demo_data.seed_account(conn, 1, TODAY)
        elapsed = time.perf_counter() - started
    finally:
        conn.close()
    assert counts["weigh_ins"] > 90
    assert elapsed < 2.0, f"seeding took {elapsed:.2f}s"
