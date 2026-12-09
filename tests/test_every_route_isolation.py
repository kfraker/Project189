"""Story 8.9: every data route shows a user only their own data, and can't change anyone
else's. The route list is read from the app itself, so a new route fails
test_every_route_is_checked until it's added to one of the lists below.

User A (`client`, user 1) and user B (`other_client`, user 2) share one database, each
with a full 120-day history. A also has marker rows on one day."""

import re
from datetime import date, timedelta

import pytest

import demo_data
from app import app as flask_app
from tests.conftest import connect

TODAY = date.today()
DAY = (TODAY - timedelta(days=1)).isoformat()  # A's marker day, inside both histories
Q = f"?today={TODAY.isoformat()}"

# Routes that show or store no account data.
NO_ACCOUNT_DATA = {
    "static",
    "login_page",
    "health",
    "robots_txt",
    "auth_google",
    "auth_google_callback",  # finds the account by Google's verified email; covered in test_auth.py
    "logout",
    "start_demo",  # makes a new account; two visitors kept apart in test_start_demo.py
}

# Every route that reads account data, with a request that exercises it.
READS = {
    "home": "/" + Q,
    "weights_page": "/weights" + Q,
    "workouts_page": "/workouts" + Q,
    "get_weights": "/api/weights" + Q,
    "latest_weight": "/api/latest-weight" + Q,
    "weight_stats": "/api/weight/stats" + Q,
    "get_settings": "/api/settings",
    "get_preferences": "/api/preferences",
    "home_stats": "/api/home-stats" + Q,
    "get_workouts": "/api/workouts",
    "get_workout_day_note": f"/api/workout-day-note?date={DAY}",
    "get_workout_day_notes": "/api/workout-day-notes",
}
READS_FILTERED = {"get_workouts_on_day": f"/api/workouts?date={DAY}"}


def _a_workout_ids():
    conn = connect()
    ids = [r["id"] for r in conn.execute("SELECT id FROM workouts WHERE user_id = 1").fetchall()]
    conn.close()
    return ids


def _delete_a_workouts(b):
    for workout_id in _a_workout_ids():
        b.delete(f"/api/workout/{workout_id}")


# Every route that changes account data, with B aiming it at A's day, keys and ids.
WRITES = {
    "save_weight": lambda b: b.post("/api/weight", json={"date": DAY, "weight_lbs": 111, "overwrite": True}),
    "delete_weight": lambda b: b.delete(f"/api/weight/{DAY}"),
    "clear_weight": lambda b: b.delete(f"/api/weight/{DAY}/weight"),
    "save_note": lambda b: b.patch(f"/api/weight/{DAY}/note", json={"notes": ""}),
    "save_setting": lambda b: b.post("/api/setting", json={"key": "goal_weight", "value_lbs": 111, "overwrite": True}),
    "save_preference": lambda b: b.post("/api/preference", json={"key": "fight_name", "value": "B"}),
    "save_workout": lambda b: b.post("/api/workout", json={"date": DAY, "type": "Run", "duration_min": 5, "kcal": 1}),
    "delete_workout": _delete_a_workouts,
    "save_workout_day_note": lambda b: b.post("/api/workout-day-note", json={"date": DAY, "note": ""}),
}


def _seed(user_id):
    conn = connect()
    conn.execute(
        "INSERT INTO users (id, username, password_hash) VALUES (%s, %s, '') ON CONFLICT (id) DO NOTHING",
        (user_id, f"user{user_id}"),
    )
    conn.commit()
    demo_data.seed_account(conn, user_id, TODAY)
    conn.close()


def _add_a_markers():
    """Rows only A has, on a day both users have data, so a leak changes B's numbers."""
    conn = connect()
    conn.execute(
        "UPDATE weights SET weight_lbs = 999.9, weight_kg = 453.5, notes = 'A-SECRET' WHERE user_id = 1 AND date = %s",
        (DAY,),
    )
    conn.execute(
        "INSERT INTO workouts (user_id, date, type, duration_min, kcal, note) VALUES (1, %s, 'A-SECRET', 99, 9999, 'A-SECRET')",
        (DAY,),
    )
    conn.execute(
        "INSERT INTO workout_day_notes (user_id, date, note) VALUES (1, %s, 'A-SECRET') "
        "ON CONFLICT (user_id, date) DO UPDATE SET note = EXCLUDED.note",
        (DAY,),
    )
    conn.execute("UPDATE settings SET value_lbs = 999.9 WHERE user_id = 1")
    conn.execute(
        "INSERT INTO preferences (user_id, key, value) VALUES (1, 'pref_a_only', 'A-SECRET'), (1, 'fight_name', 'A-SECRET') "
        "ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value"
    )
    conn.commit()
    conn.close()


def _a_rows():
    """Everything A owns, in a fixed order."""
    conn = connect()
    rows = {
        table: conn.execute(f"SELECT * FROM {table} WHERE user_id = 1 ORDER BY 1, 2, 3").fetchall()
        for table in demo_data.TABLES
    }
    conn.close()
    return rows


def _view(c, path):
    resp = c.get(path)
    assert resp.status_code == 200
    # Each page has a fresh script nonce; nothing else differs between two identical requests.
    return re.sub(r"nonce-?[=\"']*[\w-]+", "nonce", resp.get_data(as_text=True))


def test_every_route_is_checked():
    routes = {rule.endpoint for rule in flask_app.url_map.iter_rules()}
    checked = NO_ACCOUNT_DATA | set(READS) | set(WRITES)
    assert routes - checked == set(), "new route: add it to NO_ACCOUNT_DATA, READS or WRITES"
    assert checked - routes == set(), "a listed route no longer exists"


@pytest.mark.parametrize("path", [*READS.values(), *READS_FILTERED.values()], ids=[*READS, *READS_FILTERED])
def test_a_user_sees_none_of_another_users_data(client, other_client, path):
    _seed(2)
    before = _view(other_client, path)
    _seed(1)
    _add_a_markers()
    after = _view(other_client, path)
    assert after == before
    assert "A-SECRET" not in after
    # The two histories are the same apart from A's markers, so A's view differing from B's
    # shows this route does display the markers: B would see them if they leaked.
    assert _view(client, path) != after


@pytest.mark.parametrize("endpoint", list(WRITES))
def test_a_user_cannot_change_another_users_data(client, other_client, endpoint):
    _seed(1)
    _seed(2)
    _add_a_markers()
    before = _a_rows()
    assert before["workouts"], "A has workouts for B to try to delete"
    WRITES[endpoint](other_client)
    assert _a_rows() == before
