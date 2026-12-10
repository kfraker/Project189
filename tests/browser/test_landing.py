"""Story 8.6: the landing card. Try the demo, or Sign in, which swaps the card to Google
sign-in with a Back link. Both views are the same size, so switching never jumps, and it
all works by mouse, touch and keyboard on desktop, phone and tablet."""

import json

import pytest
from playwright.sync_api import expect

from tests.conftest import demo_connect

PHONE = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True, "device_scale_factor": 3}
SMALL_PHONE = {"viewport": {"width": 320, "height": 568}, "has_touch": True, "is_mobile": True}
TABLET = {"viewport": {"width": 820, "height": 1180}, "has_touch": True, "is_mobile": True, "device_scale_factor": 2}


def _open(page):
    page.goto("/login")
    expect(page.locator("#try-demo-btn")).to_be_visible()
    # Measure once the pop-in has finished, so sizes don't depend on timing.
    page.wait_for_function("document.getAnimations().every(a => a.playState === 'finished')")
    page.wait_for_function("document.fonts.status === 'loaded'")
    return page


def _card(page):
    return page.locator(".login-card").bounding_box()


def _settled(page):
    page.wait_for_function("document.getAnimations().every(a => a.playState === 'finished')")


class _Landing:
    touch = False

    def _press(self, page, selector):
        if self.touch:
            page.locator(selector).tap()
        else:
            page.locator(selector).click()

    @pytest.mark.flow("sign-in")
    def test_sign_in_swaps_the_card_to_google_without_changing_its_size(self, signed_out_page):
        page = _open(signed_out_page)
        landing = _card(page)
        google = page.get_by_role("link", name="Sign in with Google")
        expect(google).to_be_hidden()

        self._press(page, "#show-sign-in-btn")
        expect(google).to_be_visible()
        expect(page.locator("#try-demo-btn")).to_be_hidden()
        _settled(page)
        assert _card(page) == landing
        assert google.get_attribute("href") == "/auth/google"

        self._press(page, "#back-btn")
        expect(page.locator("#try-demo-btn")).to_be_visible()
        expect(google).to_be_hidden()
        _settled(page)
        assert _card(page) == landing

    @pytest.mark.flow("try-demo")
    def test_try_the_demo_opens_home_as_a_demo_account(self, demo_db, signed_out_page):
        page = _open(signed_out_page)
        self._press(page, "#try-demo-btn")
        page.wait_for_url("**/")
        expect(page.locator("#profile-btn")).to_be_visible()
        conn = demo_connect()
        assert conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 1
        conn.close()


class TestDesktop(_Landing):
    def test_try_the_demo_shows_setting_up_while_it_works(self, signed_out_page):
        page = _open(signed_out_page)
        held = []
        page.route("**/api/demo/start*", lambda route: held.append(route))  # held open
        page.locator("#try-demo-btn").click()
        demo = page.locator("#try-demo-btn")
        expect(demo).to_have_text("Setting up…")
        expect(demo).to_have_attribute("aria-disabled", "true")
        expect(page.locator("#show-sign-in-btn")).to_have_attribute("aria-disabled", "true")

        # Pressing again, or Sign in, does nothing while it sets up.
        demo.click(force=True)
        page.locator("#show-sign-in-btn").click(force=True)
        expect(page.locator(".login-card")).to_have_attribute("data-view", "landing")
        assert len(held) == 1
        assert "today=" in held[0].request.url
        assert held[0].request.headers["x-requested-with"] == "fetch"
        held[0].fulfill(status=200, content_type="application/json", body=json.dumps({"redirect": "/login?ok"}))
        page.wait_for_url("**/login?ok")

    @pytest.mark.allow_page_errors  # the 503 is the point of the test
    def test_a_busy_demo_says_so_and_lets_the_visitor_try_again(self, signed_out_page):
        page = _open(signed_out_page)
        landing = _card(page)
        message = "The demo is busy right now. Please try again in a few minutes."
        page.route(
            "**/api/demo/start*",
            lambda route: route.fulfill(
                status=503, content_type="application/json", body=json.dumps({"error": "demo full", "message": message})
            ),
        )
        page.locator("#try-demo-btn").click()
        expect(page.get_by_role("alert")).to_have_text(message)
        expect(page.locator("#try-demo-btn")).to_have_text("Try the demo")
        expect(page.locator("#try-demo-btn")).not_to_have_attribute("aria-disabled", "true")
        # The message grows the card a little, but both views still match.
        grown = _card(page)
        assert grown["width"] == landing["width"]
        page.locator("#show-sign-in-btn").click()
        _settled(page)
        assert _card(page) == grown

    @pytest.mark.allow_page_errors  # the failed request is the point of the test
    def test_a_failed_demo_start_shows_a_general_error(self, signed_out_page):
        page = _open(signed_out_page)
        page.route("**/api/demo/start*", lambda route: route.abort())
        page.locator("#try-demo-btn").click()
        expect(page.get_by_role("alert")).to_have_text("Something went wrong starting the demo. Please try again.")
        expect(page.locator("#try-demo-btn")).to_have_text("Try the demo")

    @pytest.mark.flow("sign-in")
    def test_it_all_works_by_keyboard(self, signed_out_page):
        page = _open(signed_out_page)
        page.keyboard.press("Tab")
        expect(page.locator("#try-demo-btn")).to_be_focused()
        page.keyboard.press("Tab")
        expect(page.locator("#show-sign-in-btn")).to_be_focused()

        page.keyboard.press("Enter")
        expect(page.locator("#google-btn")).to_be_focused()  # focus follows the swap
        page.keyboard.press("Tab")
        expect(page.locator("#back-btn")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#show-sign-in-btn")).to_be_focused()

        page.keyboard.press("Enter")
        page.keyboard.press("Escape")  # Escape also goes back
        expect(page.locator("#try-demo-btn")).to_be_visible()
        expect(page.locator("#show-sign-in-btn")).to_be_focused()

    @pytest.mark.flow("try-demo")
    def test_try_the_demo_by_keyboard(self, demo_db, signed_out_page):
        page = _open(signed_out_page)
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.wait_for_url("**/")
        expect(page.locator("#profile-btn")).to_be_visible()

    def test_the_hidden_view_cannot_be_tabbed_to(self, signed_out_page):
        page = _open(signed_out_page)
        for _ in range(4):
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement.id") not in ("google-btn", "back-btn")
        page.locator("#show-sign-in-btn").click()
        for _ in range(4):
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement.id") not in ("try-demo-btn", "show-sign-in-btn")


@pytest.mark.browser_context_args(**PHONE)
class TestPhone(_Landing):
    touch = True


@pytest.mark.browser_context_args(**SMALL_PHONE)
class TestSmallPhone(_Landing):
    touch = True


@pytest.mark.browser_context_args(**TABLET)
class TestTablet(_Landing):
    touch = True


@pytest.mark.browser_context_args(java_script_enabled=False)
def test_sign_in_still_reaches_google_without_the_script(signed_out_page):
    page = signed_out_page
    page.goto("/login")
    assert page.locator("#show-sign-in-btn").get_attribute("href") == "/auth/google"
