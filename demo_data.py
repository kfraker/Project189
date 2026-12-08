"""Realistic mock history for demo accounts and the local sandbox (story 8.3).

About four months ending yesterday: steady weight loss with a plateau in the middle, a
few missed days and one 3-day gap early on, an unbroken streak over the last 3 weeks,
varied workouts with the odd note, and a complete fighter profile. Today is left empty
so the visitor can log it.

The data is written straight to the database in one transaction, a few batched
statements in all, so a demo is ready in well under the 2-second target. Going
through the API instead meant one round trip per row, which took over a minute.
"""

import random
from datetime import date, timedelta

LBS_PER_KG = 2.2046  # the same conversion the API uses
HISTORY_DAYS = 120
STEADY_DAYS = 21  # the last 3 weeks have no gaps, so the streak looks good
START_WEIGHT = 231.4
TABLES = ("weights", "workouts", "workout_day_notes", "settings", "preferences")

SETTINGS = {"starting_weight": 232.0, "goal_weight": 189.0}
PREFERENCES = {
    "fight_name": "The Comeback Kid",
    "fight_goal_mode": "lean",
    "fight_sex": "male",
    "fight_dob": "1990-04-12",
    "fight_height_ft": "5",
    "fight_height_in": "11",
    "fight_activity": "1.375",
    "pref_height_unit": "us",
}

WEIGH_IN_NOTES = {
    9: "Weekend BBQ, felt bloated",
    23: "Slept badly",
    38: "New deadlift PR!",
    51: "Travel, hotel scale",
    64: "Cheat day",
    80: "Back on track",
    97: "Sore from leg day",
    110: "Feeling lighter",
}
# (type label, MET, typical minutes)
WORKOUTS = [
    ("Running (6.0 mph)", 9.8, 30),
    ("Cycling (14.0 mph)", 8.0, 45),
    ("HIIT", 9.5, 25),
    ("Basketball", 6.5, 60),
    ("Yoga", 2.5, 40),
    ("Rowing Machine (moderate)", 7.0, 30),
    ("Hiking", 6.0, 90),
    ("Pickleball", 4.1, 60),
    ("Kettlebell Training", 9.8, 20),
]
WORKOUT_NOTES = ["Felt great", "Tough one", "New route", "With a friend", "Pushed the pace"]
DAY_NOTES = ["Leg day + cardio", "Long hike with friends", "Double session", "Felt strong", "Quick one before work"]


def to_kg(lbs):
    return round(lbs / LBS_PER_KG, 1)


def plan_weigh_ins(today, days=HISTORY_DAYS, seed=189):
    """[{date, weight_lbs, notes?}] ending yesterday: today is left for the visitor to log."""
    rng = random.Random(seed)  # noqa: S311 - mock data, repeatable on purpose; not security
    start = today - timedelta(days=days)
    weight, rows = START_WEIGHT, []
    for n in range(days):
        weight += -0.22 if not 55 <= n <= 66 else 0.02  # a plateau in the middle
        steady = n >= days - STEADY_DAYS
        if not steady and (rng.random() < 0.15 or 40 <= n <= 42):  # missed days, and a 3-day gap
            continue
        row = {"date": (start + timedelta(days=n)).isoformat(), "weight_lbs": round(weight + rng.uniform(-1.2, 1.2), 1)}
        if n in WEIGH_IN_NOTES:
            row["notes"] = WEIGH_IN_NOTES[n]
        rows.append(row)
    return rows


def plan_workouts(today, days=HISTORY_DAYS, seed=189):
    """([workout, ...], [day note, ...]) ending yesterday."""
    rng = random.Random(seed + 1)  # noqa: S311 - mock data, repeatable on purpose; not security
    start = today - timedelta(days=days)
    workouts, notes = [], []
    for n in range(days):
        if rng.random() > 0.55:
            continue
        day = (start + timedelta(days=n)).isoformat()
        for _ in range(2 if rng.random() < 0.12 else 1):
            label, met, minutes = rng.choice(WORKOUTS)
            minutes = max(10, minutes + rng.choice([-10, -5, 0, 5, 10]))
            kg = (START_WEIGHT - 0.2 * n) / LBS_PER_KG
            workouts.append(
                {
                    "date": day,
                    "type": label,
                    "duration_min": minutes,
                    "kcal": round(met * kg * minutes / 60),
                    "note": rng.choice(WORKOUT_NOTES) if rng.random() < 0.1 else "",
                }
            )
        if rng.random() < 0.08:
            notes.append({"date": day, "note": rng.choice(DAY_NOTES)})
    return workouts, notes


def seed_account(conn, user_id, today=None, days=HISTORY_DAYS):
    """Replace one account's data with the mock history, ending the day before `today`
    (the visitor's date). Commits, and returns the row counts."""
    today = today or date.today()
    weigh_ins = plan_weigh_ins(today, days)
    workouts, notes = plan_workouts(today, days)
    with conn.cursor() as cur:
        for table in TABLES:
            cur.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_id,))  # noqa: S608 - fixed table names
        cur.executemany(
            "INSERT INTO settings (user_id, key, value_lbs, value_kg) VALUES (%s, %s, %s, %s)",
            [(user_id, k, v, to_kg(v)) for k, v in SETTINGS.items()],
        )
        cur.executemany(
            "INSERT INTO preferences (user_id, key, value) VALUES (%s, %s, %s)",
            [(user_id, k, v) for k, v in PREFERENCES.items()],
        )
        cur.executemany(
            "INSERT INTO weights (user_id, date, weight_lbs, weight_kg, notes) VALUES (%s, %s, %s, %s, %s)",
            [(user_id, r["date"], r["weight_lbs"], to_kg(r["weight_lbs"]), r.get("notes", "")) for r in weigh_ins],
        )
        cur.executemany(
            "INSERT INTO workouts (user_id, date, type, duration_min, kcal, note) VALUES (%s, %s, %s, %s, %s, %s)",
            [(user_id, w["date"], w["type"], w["duration_min"], w["kcal"], w["note"]) for w in workouts],
        )
        cur.executemany(
            "INSERT INTO workout_day_notes (user_id, date, note) VALUES (%s, %s, %s)",
            [(user_id, n["date"], n["note"]) for n in notes],
        )
    conn.commit()
    return {"weigh_ins": len(weigh_ins), "workouts": len(workouts), "day_notes": len(notes)}
