"""Story 8.5: a demo in a real browser keeps going through refreshes and page changes,
is wiped on log out, and returns to sign-in once it has lapsed. Saved settings never
carry over from another account in the same browser."""

import pytest
from playwright.sync_api import expect

from tests.conftest import demo_connect

PHONE = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True, "device_scale_factor": 3}
TABLET = {"viewport": {"width": 820, "height": 1180}, "has_touch": True, "is_mobile": True, "device_scale_factor": 2}

START_DEMO = """async () => {
    const res = await fetch('/api/demo/start', { method: 'POST', headers: { 'X-Requested-With': 'fetch' } });
    return res.status;
}"""


def _demo_accounts():
    conn = demo_connect()
    rows = conn.execute("SELECT id, expires_at - now() AS left FROM users").fetchall()
    conn.close()
    return rows


def _expire_all_demos():
    conn = demo_connect()
    conn.execute("UPDATE users SET expires_at = now() - interval '1 second'")
    conn.commit()
    conn.close()


@pytest.fixture()
def demo_page(demo_db, page):
    """A browser that has started a demo the way the landing page will, then opened Home."""
    page.goto("/login")
    assert page.evaluate(START_DEMO) == 200
    page.goto("/")
    page.wait_for_load_state("networkidle")
    return page


def _press(page, selector, touch):
    if touch:
        page.locator(selector).tap()
    else:
        page.locator(selector).click()


class _DemoEnds:
    touch = False

    @pytest.mark.flow("end-demo")
    def test_logging_out_wipes_the_demo(self, demo_page):
        assert len(_demo_accounts()) == 1
        _press(demo_page, "#profile-btn", self.touch)
        expect(demo_page.locator("#menu-modal")).to_be_visible()
        _press(demo_page, "#menu-logout-btn", self.touch)  # End Demo, story 8.7
        _press(demo_page, "#app-confirm-ok", self.touch)
        demo_page.wait_for_url("**/login")
        expect(demo_page.get_by_role("button", name="Try the demo")).to_be_visible()
        assert _demo_accounts() == []

    @pytest.mark.flow("end-demo")
    @pytest.mark.allow_page_errors  # the lapsed demo's 401 is the point of the test
    def test_a_lapsed_demo_returns_to_sign_in_on_the_next_action(self, demo_page):
        _expire_all_demos()
        demo_page.evaluate("() => fetch('/api/weights')")
        demo_page.wait_for_url("**/login")
        expect(demo_page.get_by_role("button", name="Try the demo")).to_be_visible()


class TestDesktop(_DemoEnds):
    def test_a_demo_keeps_going_through_refreshes_and_page_changes(self, demo_page):
        conn = demo_connect()
        conn.execute("UPDATE users SET expires_at = now() + interval '20 seconds'")  # nearly lapsed
        conn.commit()
        conn.close()

        demo_page.reload()
        demo_page.locator('a[href="/weights"]').first.click()
        demo_page.wait_for_url("**/weights")
        demo_page.goto("/workouts")
        demo_page.wait_for_load_state("networkidle")
        assert demo_page.url.endswith("/workouts")

        (account,) = _demo_accounts()
        assert account["left"].total_seconds() > 4 * 60  # each request pushed the expiry back

    def test_settings_from_another_account_dont_carry_over(self, demo_db, page):
        page.goto("/login")
        page.evaluate("""() => {
            localStorage.setItem('fight_dob', '1970-01-01');       // the demo has its own
            localStorage.setItem('pref_unit', 'kg');               // the demo has none
            localStorage.setItem('pref_section_goals', '0');       // this device's own
        }""")
        assert page.evaluate(START_DEMO) == 200
        page.goto("/")
        page.wait_for_load_state("networkidle")
        stored = page.evaluate("() => ({ ...localStorage })")
        assert stored["fight_dob"] == "1990-04-12"
        assert "pref_unit" not in stored
        assert stored["pref_section_goals"] == "0"


@pytest.mark.browser_context_args(**PHONE)
class TestPhone(_DemoEnds):
    touch = True


@pytest.mark.browser_context_args(**TABLET)
class TestTablet(_DemoEnds):
    touch = True
