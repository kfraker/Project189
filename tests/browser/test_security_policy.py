"""Story 8.9: the Content Security Policy blocks nothing the app itself uses. Every
page, in-page navigation and both weigh-in charts run with no policy violations.

The other browser tests bypass the policy (Playwright's wait_for_function needs eval),
so these pages get their own browser context with it enforced, and wait by polling."""

import time
from datetime import date, timedelta

import pytest

from app import app as flask_app
from tests.conftest import connect, seed_weight

WATCH = """
window.__cspViolations = [];
document.addEventListener('securitypolicyviolation', (e) => {
    window.__cspViolations.push(e.violatedDirective + ' ' + e.blockedURI);
});
"""


@pytest.fixture()
def strict_context(test_db, browser, app_server):
    """A browser context that enforces the policy, with every violation and error recorded."""
    context = browser.new_context(base_url=app_server)
    context.add_init_script(WATCH)
    yield context
    context.close()


def _sign_in(context, app_server):
    conn = connect()
    conn.execute(
        "INSERT INTO users (id, username, password_hash) VALUES (1, 'default', '') ON CONFLICT (id) DO NOTHING"
    )
    conn.commit()
    conn.close()
    cookie = flask_app.session_interface.get_signing_serializer(flask_app).dumps({"user_id": 1})
    context.add_cookies([{"name": flask_app.config["SESSION_COOKIE_NAME"], "value": cookie, "url": app_server}])


def _open(context):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: msg.type == "error" and errors.append(msg.text))
    return page, errors


def _wait(page, expression, timeout=15):
    """Poll a check with page.evaluate (which the policy allows) until it's true."""
    deadline = time.monotonic() + timeout
    while not page.evaluate(expression):
        assert time.monotonic() < deadline, f"timed out waiting for: {expression}"
        time.sleep(0.1)


def _violations(page):
    return page.evaluate("window.__cspViolations")


def test_the_policy_is_enforced_in_these_pages(strict_context):
    page, _ = _open(strict_context)
    page.goto("/login")
    # An injected inline script, as an attacker's would be, is blocked and reported.
    page.evaluate(
        "() => { const s = document.createElement('script');"
        " s.textContent = 'window.__injected = true'; document.head.appendChild(s); }"
    )
    _wait(page, "window.__cspViolations.length > 0")
    assert page.evaluate("window.__injected === undefined")
    assert any(v.startswith("script-src") for v in _violations(page))


def test_the_sign_in_page_runs_with_no_policy_violations(strict_context):
    page, errors = _open(strict_context)
    page.goto("/login")
    page.wait_for_load_state("networkidle")
    assert _violations(page) == []
    assert errors == []


def test_every_page_and_chart_runs_with_no_policy_violations(strict_context, app_server, client):
    for i in range(10):
        seed_weight(client, (date.today() - timedelta(days=i)).isoformat(), 200.0 - i / 2)
    _sign_in(strict_context, app_server)
    page, errors = _open(strict_context)
    for path in ("/", "/workouts", "/weights"):
        page.goto(path)
        page.wait_for_load_state("networkidle")
        assert _violations(page) == [], path

    # Both charts draw, so Chart.js loaded under the policy.
    _wait(page, "window.Chart && Chart.getChart('weight-chart')?.data.labels.length > 0")
    page.locator("#chart-type-btn").click()
    _wait(page, "Chart.getChart('weekly-chart')?.data.labels.length > 0")

    # In-page navigation swaps page scripts and styles without a reload.
    page.locator('.site-nav[aria-label="Pages"] a[href="/workouts"]').click()
    _wait(page, "location.pathname === '/workouts'")
    page.wait_for_load_state("networkidle")
    page.locator('.site-nav[aria-label="Pages"] a[href="/"]').click()
    _wait(page, "location.pathname === '/'")
    page.wait_for_load_state("networkidle")
    assert _violations(page) == []
    assert errors == []
