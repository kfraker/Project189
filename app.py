import hashlib
import math
import os
import re
import secrets
from datetime import date, timedelta
from functools import wraps

import psycopg
from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv
from flask import Flask, g, has_request_context, jsonify, redirect, render_template, request, session, url_for
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

import demo_data
from db_migrations import run_migrations

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]


def _served_over_https() -> bool:
    """True on Vercel (production and previews), which serves only HTTPS and sets VERCEL."""
    return bool(os.environ.get("VERCEL"))


# Story 8.9: the demo lets anyone in, so requests are capped and the session cookie is
# locked down. Local runs are plain HTTP, so the cookie is HTTPS-only on Vercel.
app.config.update(
    MAX_CONTENT_LENGTH=16 * 1024,  # the largest real request (a 500-character note) is ~3 KB
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",  # Lax, not Strict: Google's sign-in redirect must carry it
    SESSION_COOKIE_SECURE=_served_over_https(),
)
DATABASE_URL = os.environ["DATABASE_URL"]
# Demo visitors' accounts live in their own database (see the decision log, 2026-10-31),
# so a bug in a per-user check can only ever expose other temporary demo accounts.
# Unset means demo mode is off.
DEMO_DATABASE_URL = os.environ.get("DEMO_DATABASE_URL") or None


def _same_database(a: str, b: str) -> bool:
    """True when two connection strings name the same database on the same server."""
    da, db = conninfo_to_dict(a), conninfo_to_dict(b)
    return all(da.get(k) == db.get(k) for k in ("host", "port", "dbname"))


if DEMO_DATABASE_URL and _same_database(DEMO_DATABASE_URL, DATABASE_URL):
    raise RuntimeError("DEMO_DATABASE_URL must point at a separate database from DATABASE_URL")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Input limits (story 8.9). Wide enough for any real entry, tight enough that one visitor
# can't fill the database or break a column.
EARLIEST_DATE = date(1900, 1, 1)
WEIGHT_MAX_LBS = 1500.0
KCAL_MAX = 20000
NOTE_MAX = 500
WORKOUTS_MAX_PER_DAY = 50
SETTING_KEYS = {"goal_weight", "starting_weight"}
PREF_KEY_RE = re.compile(r"[a-z0-9_]{1,64}")
PREF_VALUE_MAX = 500
PREFS_MAX_PER_USER = 100


def _valid_date(s: str) -> bool:
    if not isinstance(s, str) or not _DATE_RE.match(s):
        return False
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _json_body() -> dict:
    """The request's JSON object, or {} for anything else (a list, a number, bad JSON)."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _number(value):
    """A finite number from a JSON value, or None. true/false, NaN and infinity are refused
    (Python's float() accepts "nan" and "inf", and JSON true would read as 1)."""
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _date_in_range(s: str) -> bool:
    """A date that can be saved: from 1900 to tomorrow on the server's clock (the visitor's
    date can be a day ahead of UTC). The pages never offer a future date."""
    return EARLIEST_DATE <= date.fromisoformat(s) <= _server_today() + timedelta(days=1)


DATE_RANGE_ERROR = "date must be between 1900-01-01 and today"


def _server_today() -> date:
    """The server's own date: UTC on Vercel. Tests pin it to a fixed day."""
    return date.today()


def _visitor_today() -> date:
    """The visitor's date, sent by the page as ?today=YYYY-MM-DD. The server's UTC date
    is already tomorrow for US visitors in the evening. Every time zone's date is within
    a day of UTC, so anything further off is ignored and the server's own date is used."""
    server = _server_today()
    sent = request.args.get("today", "")
    if _valid_date(sent) and abs((date.fromisoformat(sent) - server).days) <= 1:
        return date.fromisoformat(sent)
    return server


class DemoUnavailable(Exception):
    """A demo session asked for the database while demo mode is off."""


class DemoEnded(Exception):
    """A demo session's account has expired or been wiped."""


def is_demo_session() -> bool:
    return has_request_context() and bool(session.get("demo"))


_demo_migrated = False

# How long a demo account lives without activity. Browsers can't reliably report that a
# visitor left, so an idle demo ends this long after its last request (story 8.5).
DEMO_SESSION_TIMEOUT = timedelta(minutes=5)


def create_demo_user(conn) -> int:
    """Create a temporary demo account and return its id. It's marked with an expiry time
    (real accounts have none), and only ever created in the demo database."""
    if not is_demo_session():
        raise RuntimeError("Demo accounts can only be created in a demo session")
    row = conn.execute(
        "INSERT INTO users (username, password_hash, expires_at) "
        "VALUES (%s, '', now() + make_interval(secs => %s)) RETURNING id",
        (f"demo-{secrets.token_hex(8)}", DEMO_SESSION_TIMEOUT.total_seconds()),
    ).fetchone()
    conn.commit()
    return row["id"]


def _delete_demo_users(conn, condition, params=()):
    """Delete matching temporary accounts and every row they own. Accounts with no expiry
    (real ones) are never matched."""
    ids = [
        r["id"]
        for r in conn.execute(
            f"SELECT id FROM users WHERE expires_at IS NOT NULL AND ({condition})",  # noqa: S608 - fixed conditions
            params,
        ).fetchall()
    ]
    if ids:
        for table in demo_data.TABLES:
            conn.execute(f"DELETE FROM {table} WHERE user_id = ANY(%s)", (ids,))  # noqa: S608 - fixed table names
        conn.execute("DELETE FROM users WHERE id = ANY(%s)", (ids,))
    conn.commit()
    return len(ids)


def wipe_demo_account(conn, user_id) -> int:
    """Delete one demo account and all its data, straight away (logging out)."""
    if not is_demo_session():
        raise RuntimeError("Demo accounts can only be wiped in a demo session")
    return _delete_demo_users(conn, "id = %s", (user_id,))


def sweep_expired_demos(conn) -> int:
    """Delete every demo account that has passed its expiry, with all its data. Visitors
    who close the page never log out, so their accounts are cleared this way, the next
    time someone starts a demo or logs out of one."""
    if not is_demo_session():
        raise RuntimeError("Demo accounts can only be swept in a demo session")
    return _delete_demo_users(conn, "expires_at <= now()")


def get_db():
    """A connection to the database this request may use: the demo database for demo
    sessions, the main one for everyone else. A demo session never falls back to the
    main database."""
    global _demo_migrated
    demo = is_demo_session()
    if demo and not DEMO_DATABASE_URL:
        raise DemoUnavailable
    conn = psycopg.connect(DEMO_DATABASE_URL if demo else DATABASE_URL, row_factory=dict_row)
    schema = app.config.get("DB_SCHEMA", "public")
    conn.execute(f"SET search_path TO {schema}")
    if demo and not _demo_migrated:
        # Migrated on first use rather than at startup, so app cold starts don't wake
        # the demo database when nobody is using it.
        run_migrations(conn)
        _demo_migrated = True
    if demo and "user_id" in session:
        # Every request a demo visitor makes keeps their account alive for another
        # DEMO_SESSION_TIMEOUT. Once it has lapsed it can't be revived: the demo is over.
        alive = conn.execute(
            "UPDATE users SET expires_at = now() + make_interval(secs => %s) "
            "WHERE id = %s AND expires_at > now() RETURNING id",
            (DEMO_SESSION_TIMEOUT.total_seconds(), session["user_id"]),
        ).fetchone()
        conn.commit()
        if not alive:
            conn.close()
            raise DemoEnded
    return conn


@app.errorhandler(DemoEnded)
def _demo_ended(_error):
    session.clear()
    if request.path.startswith("/api/"):
        return jsonify({"error": "demo ended"}), 401
    return redirect(url_for("login_page"))


@app.errorhandler(DemoUnavailable)
def _demo_unavailable(_error):
    session.clear()
    if request.path.startswith("/api/"):
        return jsonify({"error": "demo unavailable"}), 503
    return redirect(url_for("login_page"))


def init_db():
    conn = get_db()
    run_migrations(conn)
    conn.close()


init_db()


_static_versions = {}


@app.context_processor
def _static_url_helper():
    """static_url('js/shell.js') -> /static/js/shell.js?v=<content hash>.

    The hash changes whenever the file's contents change, so browsers never run a
    stale cached copy after a deploy. Cached per process; recomputed every time in
    debug mode so local edits show up on refresh.
    """

    def static_url(filename):
        version = None if app.debug else _static_versions.get(filename)
        if version is None:
            with open(os.path.join(app.static_folder, filename), "rb") as f:
                version = hashlib.md5(f.read(), usedforsecurity=False).hexdigest()[:10]
            _static_versions[filename] = version
        return url_for("static", filename=filename, v=version)

    return {"static_url": static_url}


@app.context_processor
def _env_badge():
    """Which database this copy of the app uses: 'sandbox', or a warning when running in
    debug mode without APP_ENV=sandbox (assume real data). The live site never runs in
    debug mode, so it shows nothing."""
    if os.environ.get("APP_ENV") == "sandbox":
        return {"env_badge": "sandbox"}
    return {"env_badge": "production-warning" if app.debug else None}


@app.context_processor
def _demo_indicators():
    """Story 8.7: a signed-in demo account sees a DEMO badge and End Demo; real accounts
    see the page exactly as before."""
    return {"is_demo": is_demo_session() and "user_id" in session}


@app.after_request
def _cache_static_files(response):
    """Let browsers and the CDN reuse static files. URLs with a content hash (?v=) never
    change, so they keep for a year; other images keep for a day."""
    if request.path.startswith("/static/") and not app.debug and response.status_code == 200:
        age = "public, max-age=31536000, immutable" if request.args.get("v") else "public, max-age=86400"
        response.headers["Cache-Control"] = age
    return response


@app.errorhandler(413)
def _too_large(_error):
    return jsonify({"error": "request too large"}), 413


def csp_nonce() -> str:
    """A fresh random value per response that marks the page's own inline script as allowed."""
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


@app.context_processor
def _inject_csp_nonce():
    return {"csp_nonce": csp_nonce}


# Content Security Policy (story 8.9): scripts only from this site, the page's one inline
# script (by nonce) and the pinned Chart.js file. Inline styles stay allowed because the
# templates and page scripts use style attributes throughout; styles can't run code.
CHART_JS_URL = "https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"


def _content_security_policy() -> str:
    return "; ".join(
        [
            "default-src 'self'",
            f"script-src 'self' 'nonce-{csp_nonce()}' {CHART_JS_URL}",
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
            "font-src 'self' https://fonts.gstatic.com",
            "img-src 'self' data:",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    )


@app.after_request
def _security_headers(response):
    """Headers that stop other sites framing the app, browsers guessing file types, and
    injected scripts running."""
    h = response.headers
    h["Content-Security-Policy"] = _content_security_policy()
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "strict-origin-when-cross-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    if app.config["SESSION_COOKIE_SECURE"]:
        h["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


def current_user_id():
    return session["user_id"]


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"error": "authentication required"}), 401
            return redirect(url_for("login_page", next=request.path))
        return view(*args, **kwargs)

    return wrapped


oauth = OAuth(app)
oauth.register(
    name="google",
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_id=os.environ["GOOGLE_CLIENT_ID"],
    client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
    client_kwargs={"scope": "openid email profile"},
)
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()}


@app.route("/login")
def login_page():
    if "user_id" in session:
        return redirect(url_for("home"))
    return render_template("login.html")


@app.route("/health")
def health():
    """For the daily uptime check: 200 "ok" if the app can reach its database, otherwise
    503. Open to anyone, so it says nothing more; the reason goes to the server log."""
    try:
        conn = get_db()
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
        body, status = "ok", 200
    except Exception:
        app.logger.exception("Health check: database unreachable")
        body, status = "unavailable", 503
    return body, status, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}


@app.route("/auth/google")
def auth_google():
    return oauth.google.authorize_redirect(url_for("auth_google_callback", _external=True))


@app.route("/auth/google/callback")
def auth_google_callback():
    token = oauth.google.authorize_access_token()
    userinfo = token["userinfo"]
    sub, email = userinfo["sub"], (userinfo.get("email") or "").lower()
    name, picture = userinfo.get("name"), userinfo.get("picture")

    if email not in ALLOWED_EMAILS:
        return render_template("access_denied.html", owner_email=os.environ.get("OWNER_EMAIL", "")), 403

    # A real sign-in ends any demo first, so the account is saved to the main database
    # rather than the demo one, where it would be wiped.
    session.clear()
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM users WHERE google_sub = %s", (sub,)).fetchone()
        if row:
            user_id = row["id"]
            conn.execute(
                "UPDATE users SET email=%s, name=%s, picture=%s WHERE id=%s",
                (email, name, picture, user_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, google_sub, email, name, picture) "
                "VALUES (%s, '', %s, %s, %s, %s) RETURNING id",
                (email or sub, sub, email, name, picture),
            )
            user_id = cur.fetchone()["id"]
        conn.commit()
    finally:
        conn.close()

    session["user_id"] = user_id
    session.permanent = True
    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    if is_demo_session() and "user_id" in session:
        try:
            conn = get_db()
            try:
                wipe_demo_account(conn, session["user_id"])
                sweep_expired_demos(conn)
            finally:
                conn.close()
        except (DemoEnded, DemoUnavailable):
            pass  # already expired (the next sweep clears it), or demo mode is off
    session.clear()
    return redirect(url_for("login_page"))


# ── Demo mode (story 8.4) ───────────────────────────────────────────────────

# At most this many demo accounts can be active at once, to protect the demo database's
# free compute allowance. Override with DEMO_MAX_ACTIVE.
DEMO_MAX_ACTIVE = int(os.environ.get("DEMO_MAX_ACTIVE", "20"))
DEMO_FULL_MESSAGE = "The demo is busy right now. Please try again in a few minutes."
_DEMO_LOCK = 189_804  # pg_advisory_xact_lock key: one demo start at a time checks the limit
_BOT_AGENT = re.compile(r"bot|crawl|spider|slurp|facebookexternalhit|preview|curl|wget|python-requests", re.I)


@app.route("/robots.txt")
def robots_txt():
    """Polite crawlers stay out of the API, including starting a demo."""
    return "User-agent: *\nDisallow: /api/\n", 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.route("/api/demo/start", methods=["POST"])
def start_demo():
    """Start a demo: a fresh temporary account filled with mock data, in the demo database.

    Only the landing page's script can call it: a POST with the X-Requested-With header,
    which links, crawlers and other sites' forms can't send. Self-declared bots are turned
    away too. The page sends the visitor's date as ?today=, so the history ends yesterday
    on their clock."""
    if request.headers.get("X-Requested-With") != "fetch" or _BOT_AGENT.search(request.user_agent.string or ""):
        return jsonify({"error": "forbidden"}), 403

    previous = session.get("user_id") if session.get("demo") else None
    session.clear()
    session["demo"] = True
    conn = get_db()
    try:
        if previous:
            wipe_demo_account(conn, previous)  # starting over replaces the old demo
        sweep_expired_demos(conn)  # commits, so it runs before the lock is taken
        # The lock lasts until create_demo_user commits, so two visitors arriving at once
        # can't both take the last place.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_DEMO_LOCK,))
        active = conn.execute("SELECT COUNT(*) AS c FROM users WHERE expires_at > now()").fetchone()["c"]
        if active >= DEMO_MAX_ACTIVE:
            conn.rollback()
            session.clear()
            return jsonify({"error": "demo full", "message": DEMO_FULL_MESSAGE}), 503, {"Retry-After": "300"}
        user_id = create_demo_user(conn)
        try:
            demo_data.seed_account(conn, user_id, _visitor_today())
        except Exception:
            conn.rollback()
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
            conn.commit()
            session.clear()
            raise
    finally:
        conn.close()

    session["user_id"] = user_id
    return jsonify({"redirect": url_for("home")})


@app.route("/")
def home():
    if "user_id" not in session:
        return render_template("login.html")
    conn = get_db()
    try:
        rows = conn.execute("SELECT key, value FROM preferences WHERE user_id = %s", (current_user_id(),)).fetchall()
        prefs = {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()
    return render_template("index.html", prefs=prefs)


@app.route("/workouts")
@login_required
def workouts_page():
    conn = get_db()
    try:
        rows = conn.execute("SELECT key, value FROM preferences WHERE user_id = %s", (current_user_id(),)).fetchall()
        prefs = {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()
    return render_template("workouts.html", prefs=prefs)


@app.route("/weights")
@login_required
def weights_page():
    conn = get_db()
    try:
        rows = conn.execute("SELECT key, value FROM preferences WHERE user_id = %s", (current_user_id(),)).fetchall()
        prefs = {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()
    return render_template("weights.html", prefs=prefs)


@app.route("/api/weight", methods=["POST"])
@login_required
def save_weight():
    data = _json_body()

    if "weight_lbs" not in data or "date" not in data:
        return jsonify({"error": "Missing required fields: weight_lbs, date"}), 400

    weight_lbs = _number(data["weight_lbs"])
    if weight_lbs is None:
        return jsonify({"error": "weight_lbs must be a number"}), 400

    if weight_lbs <= 0:
        return jsonify({"error": "weight_lbs must be greater than zero"}), 400
    if weight_lbs > WEIGHT_MAX_LBS:
        return jsonify({"error": "weight_lbs must be at most 1500"}), 400

    entry_date = data["date"]
    if not _valid_date(entry_date):
        return jsonify({"error": "date must be a valid ISO date (YYYY-MM-DD)"}), 400
    if not _date_in_range(entry_date):
        return jsonify({"error": DATE_RANGE_ERROR}), 400

    overwrite = data.get("overwrite", False)
    notes = str(data.get("notes", "")).strip()[:NOTE_MAX]
    weight_kg = round(weight_lbs / 2.2046, 1)

    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT id, weight_lbs FROM weights WHERE user_id = %s AND date = %s",
            (current_user_id(), entry_date),
        ).fetchone()

        note_only = existing and existing["weight_lbs"] is None
        if existing and not note_only and not overwrite:
            return jsonify({"conflict": True, "date": entry_date})

        if existing:
            conn.execute(
                "UPDATE weights SET weight_lbs = %s, weight_kg = %s WHERE user_id = %s AND date = %s",
                (weight_lbs, weight_kg, current_user_id(), entry_date),
            )
        else:
            conn.execute(
                "INSERT INTO weights (user_id, date, weight_lbs, weight_kg, notes) VALUES (%s, %s, %s, %s, %s)",
                (current_user_id(), entry_date, weight_lbs, weight_kg, notes),
            )
        conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()


@app.route("/api/weights")
@login_required
def get_weights():
    range_param = request.args.get("range", "all")
    custom_days = request.args.get("days", type=int)

    conn = get_db()
    try:
        if range_param == "all":
            rows = conn.execute(
                "SELECT date, weight_lbs, weight_kg, notes FROM weights WHERE user_id = %s ORDER BY date",
                (current_user_id(),),
            ).fetchall()
        else:
            if range_param == "7d":
                days = 7
            elif range_param == "30d":
                days = 30
            elif range_param == "90d":
                days = 90
            elif range_param == "1y":
                days = 365
            else:
                days = min(custom_days or 30, 1095)

            latest = conn.execute(
                "SELECT MAX(date) as d FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL",
                (current_user_id(),),
            ).fetchone()["d"]
            anchor = date.fromisoformat(latest) if latest else _server_today()
            start = (anchor - timedelta(days=days - 1)).isoformat()
            rows = conn.execute(
                "SELECT date, weight_lbs, weight_kg, notes FROM weights "
                "WHERE user_id = %s AND date >= %s ORDER BY date",
                (current_user_id(), start),
            ).fetchall()

        return jsonify([dict(r) for r in rows])
    finally:
        conn.close()


@app.route("/api/latest-weight")
@login_required
def latest_weight():
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT weight_lbs, weight_kg FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL ORDER BY date DESC LIMIT 1",
            (current_user_id(),),
        ).fetchone()
        oldest = conn.execute("SELECT MIN(date) as d FROM weights WHERE user_id = %s", (current_user_id(),)).fetchone()[
            "d"
        ]
        if row:
            return jsonify(
                {
                    "weight_lbs": row["weight_lbs"],
                    "weight_kg": row["weight_kg"],
                    "oldest_date": oldest,
                }
            )
        return jsonify({})
    finally:
        conn.close()


@app.route("/api/weight/stats")
@login_required
def weight_stats():
    conn = get_db()
    try:
        today = _visitor_today()

        seven_days_ago = (today - timedelta(days=6)).isoformat()
        week_rows = conn.execute(
            "SELECT weight_lbs FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL AND date >= %s AND date <= %s ORDER BY date ASC",
            (current_user_id(), seven_days_ago, today.isoformat()),
        ).fetchall()
        week_change = (
            round(week_rows[-1]["weight_lbs"] - week_rows[0]["weight_lbs"], 1) if len(week_rows) >= 2 else None
        )

        avg_row = conn.execute(
            "SELECT AVG(weight_lbs) as a FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL AND date >= %s AND date <= %s",
            (current_user_id(), seven_days_ago, today.isoformat()),
        ).fetchone()
        avg_7d = round(avg_row["a"], 1) if avg_row["a"] is not None else None

        # Streak: count consecutive days backwards from today with weight logged
        logged_dates = set(
            r["date"]
            for r in conn.execute(
                "SELECT date FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL ORDER BY date DESC",
                (current_user_id(),),
            ).fetchall()
        )
        streak = 0
        check = today
        while check.isoformat() in logged_dates:
            streak += 1
            check -= timedelta(days=1)

        return jsonify({"week_change": week_change, "avg_7d": avg_7d, "streak": streak})
    finally:
        conn.close()


@app.route("/api/weight/<string:entry_date>", methods=["DELETE"])
@login_required
def delete_weight(entry_date):
    if not _valid_date(entry_date):
        return jsonify({"error": "date must be a valid ISO date (YYYY-MM-DD)"}), 400
    conn = get_db()
    try:
        cursor = conn.execute("DELETE FROM weights WHERE user_id = %s AND date = %s", (current_user_id(), entry_date))
        conn.commit()
        if cursor.rowcount == 0:
            return jsonify({"error": "No entry found for that date"}), 404
        row = conn.execute(
            "SELECT weight_lbs, weight_kg FROM weights WHERE user_id = %s ORDER BY date DESC LIMIT 1",
            (current_user_id(),),
        ).fetchone()
        latest = {"weight_lbs": row["weight_lbs"], "weight_kg": row["weight_kg"]} if row else {}
        return jsonify({"success": True, "latest": latest})
    finally:
        conn.close()


@app.route("/api/weight/<string:entry_date>/weight", methods=["DELETE"])
@login_required
def clear_weight(entry_date):
    if not _valid_date(entry_date):
        return jsonify({"error": "date must be a valid ISO date (YYYY-MM-DD)"}), 400
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT notes FROM weights WHERE user_id = %s AND date = %s",
            (current_user_id(), entry_date),
        ).fetchone()
        if not row:
            return jsonify({"error": "No entry found for that date"}), 404
        if row["notes"]:
            conn.execute(
                "UPDATE weights SET weight_lbs = NULL, weight_kg = NULL WHERE user_id = %s AND date = %s",
                (current_user_id(), entry_date),
            )
        else:
            conn.execute(
                "DELETE FROM weights WHERE user_id = %s AND date = %s",
                (current_user_id(), entry_date),
            )
        conn.commit()
        latest_row = conn.execute(
            "SELECT weight_lbs, weight_kg FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL ORDER BY date DESC LIMIT 1",
            (current_user_id(),),
        ).fetchone()
        latest = {"weight_lbs": latest_row["weight_lbs"], "weight_kg": latest_row["weight_kg"]} if latest_row else {}
        return jsonify({"success": True, "latest": latest})
    finally:
        conn.close()


@app.route("/api/weight/<string:entry_date>/note", methods=["PATCH"])
@login_required
def save_note(entry_date):
    if not _valid_date(entry_date):
        return jsonify({"error": "date must be a valid ISO date (YYYY-MM-DD)"}), 400
    data = _json_body()
    notes = str(data.get("notes", "")).strip()[:NOTE_MAX]
    if notes and not _date_in_range(entry_date):
        return jsonify({"error": DATE_RANGE_ERROR}), 400
    conn = get_db()
    try:
        cursor = conn.execute(
            "UPDATE weights SET notes = %s WHERE user_id = %s AND date = %s",
            (notes, current_user_id(), entry_date),
        )
        conn.commit()
        if cursor.rowcount == 0:
            if notes:
                conn.execute(
                    "INSERT INTO weights (user_id, date, weight_lbs, weight_kg, notes) VALUES (%s, %s, NULL, NULL, %s)",
                    (current_user_id(), entry_date, notes),
                )
                conn.commit()
            return jsonify({"success": True})
        if not notes:
            conn.execute(
                "DELETE FROM weights WHERE user_id = %s AND date = %s AND weight_lbs IS NULL",
                (current_user_id(), entry_date),
            )
            conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()


@app.route("/api/settings")
@login_required
def get_settings():
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT key, value_lbs, value_kg FROM settings WHERE user_id = %s", (current_user_id(),)
        ).fetchall()
        return jsonify({r["key"]: {"value_lbs": r["value_lbs"], "value_kg": r["value_kg"]} for r in rows})
    finally:
        conn.close()


@app.route("/api/setting", methods=["POST"])
@login_required
def save_setting():
    data = _json_body()

    if "key" not in data or "value_lbs" not in data:
        return jsonify({"error": "Missing required fields: key, value_lbs"}), 400

    value_lbs = _number(data["value_lbs"])
    if value_lbs is None:
        return jsonify({"error": "value_lbs must be a number"}), 400

    if value_lbs <= 0:
        return jsonify({"error": "value_lbs must be greater than zero"}), 400
    if value_lbs > WEIGHT_MAX_LBS:
        return jsonify({"error": "value_lbs must be at most 1500"}), 400

    key = data["key"]
    if not isinstance(key, str) or key not in SETTING_KEYS:
        return jsonify({"error": "key must be goal_weight or starting_weight"}), 400
    overwrite = data.get("overwrite", False)
    value_kg = round(value_lbs / 2.2046, 1)

    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT key FROM settings WHERE user_id = %s AND key = %s", (current_user_id(), key)
        ).fetchone()

        if existing and not overwrite:
            return jsonify({"conflict": True, "key": key})

        if existing:
            conn.execute(
                "UPDATE settings SET value_lbs = %s, value_kg = %s WHERE user_id = %s AND key = %s",
                (value_lbs, value_kg, current_user_id(), key),
            )
        else:
            conn.execute(
                "INSERT INTO settings (user_id, key, value_lbs, value_kg) VALUES (%s, %s, %s, %s)",
                (current_user_id(), key, value_lbs, value_kg),
            )
        conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()


@app.route("/api/preferences")
@login_required
def get_preferences():
    conn = get_db()
    try:
        rows = conn.execute("SELECT key, value FROM preferences WHERE user_id = %s", (current_user_id(),)).fetchall()
        return jsonify({r["key"]: r["value"] for r in rows})
    finally:
        conn.close()


@app.route("/api/preference", methods=["POST"])
@login_required
def save_preference():
    data = _json_body()

    if "key" not in data or "value" not in data:
        return jsonify({"error": "Missing required fields: key, value"}), 400

    key = str(data["key"]).strip()
    value = str(data["value"])

    if not key:
        return jsonify({"error": "key must not be empty"}), 400
    if not PREF_KEY_RE.fullmatch(key):
        return jsonify({"error": "key must be up to 64 lowercase letters, digits or underscores"}), 400
    if len(value) > PREF_VALUE_MAX:
        return jsonify({"error": "value must be at most 500 characters"}), 400

    conn = get_db()
    try:
        others = conn.execute(
            "SELECT COUNT(*) AS n FROM preferences WHERE user_id = %s AND key <> %s", (current_user_id(), key)
        ).fetchone()["n"]
        if others >= PREFS_MAX_PER_USER:
            return jsonify({"error": "too many saved settings"}), 400
        conn.execute(
            "INSERT INTO preferences (user_id, key, value) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value",
            (current_user_id(), key, value),
        )
        conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()


@app.route("/api/home-stats")
@login_required
def home_stats():
    conn = get_db()
    try:
        today = _visitor_today()

        # Active streak: union of weight-logged and workout dates
        weight_dates = {
            r["date"]
            for r in conn.execute(
                "SELECT DISTINCT date FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL", (current_user_id(),)
            ).fetchall()
        }
        workout_dates = {
            r["date"]
            for r in conn.execute(
                "SELECT DISTINCT date FROM workouts WHERE user_id = %s", (current_user_id(),)
            ).fetchall()
        }
        active_dates = weight_dates | workout_dates
        streak = 0
        d = today
        if d.isoformat() not in active_dates:
            d -= timedelta(days=1)
        while d.isoformat() in active_dates:
            streak += 1
            d -= timedelta(days=1)

        # Kcal this week (last 7 calendar days)
        week_ago = (today - timedelta(days=6)).isoformat()
        kcal_week = conn.execute(
            "SELECT COALESCE(SUM(kcal), 0) as total FROM workouts WHERE user_id = %s AND date >= %s",
            (current_user_id(), week_ago),
        ).fetchone()["total"]

        # 7-day weight trend (avg last 7 days vs avg prior 7 days)
        d7 = (today - timedelta(days=7)).isoformat()
        d14 = (today - timedelta(days=14)).isoformat()
        last7 = conn.execute(
            "SELECT weight_lbs, weight_kg FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL AND date > %s",
            (current_user_id(), d7),
        ).fetchall()
        prev7 = conn.execute(
            "SELECT weight_lbs, weight_kg FROM weights WHERE user_id = %s AND weight_lbs IS NOT NULL AND date > %s AND date <= %s",
            (current_user_id(), d14, d7),
        ).fetchall()
        trend_lbs = trend_kg = None
        if last7 and prev7:
            trend_lbs = round(
                sum(r["weight_lbs"] for r in last7) / len(last7) - sum(r["weight_lbs"] for r in prev7) / len(prev7), 1
            )
            trend_kg = round(
                sum(r["weight_kg"] for r in last7) / len(last7) - sum(r["weight_kg"] for r in prev7) / len(prev7), 1
            )

        return jsonify({"streak": streak, "kcal_week": kcal_week, "trend_lbs": trend_lbs, "trend_kg": trend_kg})
    finally:
        conn.close()


@app.route("/api/workouts")
@login_required
def get_workouts():
    date_filter = request.args.get("date", "").strip()
    conn = get_db()
    try:
        if date_filter and _valid_date(date_filter):
            rows = conn.execute(
                "SELECT id, date, type, duration_min, kcal, note FROM workouts "
                "WHERE user_id = %s AND date = %s ORDER BY id DESC",
                (current_user_id(), date_filter),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, date, type, duration_min, kcal, note FROM workouts "
                "WHERE user_id = %s ORDER BY date DESC, id DESC",
                (current_user_id(),),
            ).fetchall()
        return jsonify([dict(r) for r in rows])
    finally:
        conn.close()


@app.route("/api/workout", methods=["POST"])
@login_required
def save_workout():
    data = _json_body()
    date_val = data.get("date", "")
    workout_type = str(data.get("type", "")).strip()[:100]
    duration = data.get("duration_min")
    kcal = data.get("kcal")
    note = str(data.get("note", "")).strip()[:NOTE_MAX]

    if not _valid_date(date_val) or not _date_in_range(date_val):
        return jsonify({"error": "Invalid date"}), 400
    if not workout_type:
        return jsonify({"error": "Invalid workout type"}), 400
    # bool is a subclass of int, so JSON true/false must be refused by name.
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1 or duration > 600:
        return jsonify({"error": "Invalid duration"}), 400
    if isinstance(kcal, bool) or not isinstance(kcal, int) or kcal < 0 or kcal > KCAL_MAX:
        return jsonify({"error": "Invalid kcal"}), 400

    conn = get_db()
    try:
        on_day = conn.execute(
            "SELECT COUNT(*) AS n FROM workouts WHERE user_id = %s AND date = %s", (current_user_id(), date_val)
        ).fetchone()["n"]
        if on_day >= WORKOUTS_MAX_PER_DAY:
            return jsonify({"error": "at most 50 workouts a day"}), 400
        cur = conn.execute(
            "INSERT INTO workouts (user_id, date, type, duration_min, kcal, note) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (current_user_id(), date_val, workout_type, duration, kcal, note),
        )
        new_id = cur.fetchone()["id"]
        conn.commit()
        return jsonify({"success": True, "id": new_id})
    finally:
        conn.close()


@app.route("/api/workout/<int:workout_id>", methods=["DELETE"])
@login_required
def delete_workout(workout_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM workouts WHERE id = %s AND user_id = %s", (workout_id, current_user_id()))
        conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()


@app.route("/api/workout-day-note")
@login_required
def get_workout_day_note():
    date_str = request.args.get("date", "").strip()
    if not date_str or not _valid_date(date_str):
        return jsonify({"error": "invalid date"}), 400
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT note FROM workout_day_notes WHERE user_id = %s AND date = %s", (current_user_id(), date_str)
        ).fetchone()
        return jsonify({"note": row["note"] if row else ""})
    finally:
        conn.close()


@app.route("/api/workout-day-note", methods=["POST"])
@login_required
def save_workout_day_note():
    data = _json_body()
    date_str = str(data.get("date", "")).strip()
    note = str(data.get("note", "")).strip()[:NOTE_MAX]
    if not date_str or not _valid_date(date_str) or not _date_in_range(date_str):
        return jsonify({"error": "invalid date"}), 400
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO workout_day_notes (user_id, date, note) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id, date) DO UPDATE SET note = EXCLUDED.note",
            (current_user_id(), date_str, note),
        )
        conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()


@app.route("/api/workout-day-notes")
@login_required
def get_workout_day_notes():
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT date, note FROM workout_day_notes WHERE user_id = %s AND note != ''", (current_user_id(),)
        ).fetchall()
        return jsonify({r["date"]: r["note"] for r in rows})
    finally:
        conn.close()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
