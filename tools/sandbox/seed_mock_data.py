"""Fill one sandbox account with realistic mock data: the same history a demo account gets.

Usage (from the project folder):
    python tools/sandbox/seed_mock_data.py               # the OWNER_EMAIL account
    python tools/sandbox/seed_mock_data.py --user-id 2   # a specific account

It replaces that account's data, and refuses to run unless APP_ENV=sandbox. To undo it,
reset the Neon dev branch from its parent (see "Database sandbox" in the README).
"""

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


def refuse_unless_sandbox(env=os.environ):
    """Stop before touching any database unless this copy is marked as the sandbox."""
    if env.get("APP_ENV") != "sandbox" or env.get("VERCEL"):
        sys.exit("Refusing to run: this only works locally with APP_ENV=sandbox in .env.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user-id", type=int, help="account to fill (default: the OWNER_EMAIL account)")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    refuse_unless_sandbox()

    sys.path.insert(0, str(ROOT))
    from app import get_db  # only imported once we know this is the sandbox
    from demo_data import seed_account

    conn = get_db()
    try:
        if args.user_id:
            row = conn.execute("SELECT id FROM users WHERE id = %s", (args.user_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM users WHERE lower(email) = lower(%s)", (os.environ.get("OWNER_EMAIL", ""),)
            ).fetchone()
        if not row:
            sys.exit("No matching account in the sandbox: sign in once locally, or pass --user-id.")
        counts = seed_account(conn, row["id"])
    finally:
        conn.close()
    print(
        f"Sandbox account {row['id']} filled: {counts['weigh_ins']} weigh-ins, {counts['workouts']} workouts, "
        f"{counts['day_notes']} day notes. Start 232 lbs, goal 189 lbs. Today is left for you to log."
    )


if __name__ == "__main__":
    main()
