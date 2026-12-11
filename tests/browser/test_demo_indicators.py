"""Story 8.7: a demo account shows a DEMO badge by the page title on every page, at every
size, and both the badge and the menu's End Demo ask before wiping the demo. Real
accounts see no badge and keep Log Out."""

import pytest
from playwright.sync_api import expect

from tests.browser.test_demo_session import PHONE, START_DEMO, TABLET, _demo_accounts
from tests.browser.test_landing import SMALL_PHONE


@pytest.fixture()
def demo_page(demo_db, page):
    page.goto("/login")
    assert page.evaluate(START_DEMO) == 200
    page.goto("/")
    page.wait_for_load_state("networkidle")
    return page


def _press(page, locator, touch):
    if touch:
        locator.tap()
    else:
        locator.click()


def _overlaps(a, b):
    return not (
        a["x"] + a["width"] <= b["x"]
        or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"]
        or b["y"] + b["height"] <= a["y"]
    )


class _Indicators:
    touch = False

    def _badge_fits(self, page):
        badge = page.locator("#demo-badge")
        expect(badge).to_be_visible()
        box = badge.bounding_box()
        width = page.viewport_size["width"]
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
        assert box["height"] >= 24 and box["width"] >= 24  # WCAG 2.5.8 target size
        header = page.locator(".site-header").bounding_box()
        assert box["y"] >= header["y"] and box["y"] + box["height"] <= header["y"] + header["height"]
        title = page.locator(".site-title")
        assert not _overlaps(box, title.bounding_box())
        # The title stays on one line, whole, and clear of the page buttons.
        assert title.evaluate("t => t.scrollWidth <= t.clientWidth")
        assert title.evaluate("t => t.getClientRects().length") == 1
        assert title.bounding_box()["height"] < 48
        for nav in page.locator(".site-header .site-nav-btn").all():
            assert not _overlaps(box, nav.bounding_box())
            assert not _overlaps(title.bounding_box(), nav.bounding_box())
        for stat in page.locator(".site-header-stats .site-stat").all():
            if stat.is_visible():
                assert not _overlaps(box, stat.bounding_box())

    def test_the_badge_shows_on_every_page_without_crowding_the_header(self, demo_page):
        self._badge_fits(demo_page)
        for path in ("/weights", "/workouts", "/"):
            _press(demo_page, demo_page.locator(f'.site-header a[href="{path}"]'), self.touch)
            demo_page.wait_for_url(f"**{path}")
            demo_page.wait_for_load_state("networkidle")
            self._badge_fits(demo_page)

    @pytest.mark.flow("end-demo")
    def test_ending_the_demo_from_the_badge(self, demo_page):
        _press(demo_page, demo_page.locator("#demo-badge"), self.touch)
        dialog = demo_page.locator("#app-confirm-modal")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("End the demo?")
        _press(demo_page, demo_page.get_by_role("button", name="End Demo", exact=True), self.touch)
        demo_page.wait_for_url("**/login")
        expect(demo_page.get_by_role("button", name="Try the demo")).to_be_visible()
        assert _demo_accounts() == []

    @pytest.mark.flow("end-demo")
    @pytest.mark.flow("use-the-menu")
    def test_ending_the_demo_from_the_menu(self, demo_page):
        _press(demo_page, demo_page.locator("#profile-btn"), self.touch)
        end = demo_page.locator("#menu-logout-btn")
        expect(end).to_have_text("End Demo")
        _press(demo_page, end, self.touch)
        expect(demo_page.locator("#menu-modal")).to_be_hidden()
        expect(demo_page.locator("#app-confirm-modal")).to_be_visible()
        _press(demo_page, demo_page.get_by_role("button", name="End Demo", exact=True), self.touch)
        demo_page.wait_for_url("**/login")
        assert _demo_accounts() == []

    def test_keep_exploring_leaves_the_demo_running(self, demo_page):
        _press(demo_page, demo_page.locator("#demo-badge"), self.touch)
        _press(demo_page, demo_page.get_by_role("button", name="Keep exploring"), self.touch)
        expect(demo_page.locator("#app-confirm-modal")).to_be_hidden()
        assert demo_page.url.endswith("/")
        assert len(_demo_accounts()) == 1
        expect(demo_page.locator("#demo-badge")).to_be_visible()


class TestDesktop(_Indicators):
    def test_the_keyboard_can_end_or_keep_the_demo(self, demo_page):
        badge = demo_page.locator("#demo-badge")
        badge.focus()
        demo_page.keyboard.press("Enter")
        keep = demo_page.locator("#app-confirm-cancel")
        expect(keep).to_be_focused()  # the safe choice gets focus
        expect(keep).to_have_text("Keep exploring")

        demo_page.keyboard.press("Escape")
        expect(demo_page.locator("#app-confirm-modal")).to_be_hidden()
        expect(badge).to_be_focused()  # back where the visitor was
        assert len(_demo_accounts()) == 1

        demo_page.keyboard.press("Enter")
        expect(keep).to_be_focused()
        demo_page.keyboard.press("Tab")
        expect(demo_page.locator("#app-confirm-ok")).to_be_focused()
        demo_page.keyboard.press("Tab")
        expect(keep).to_be_focused()  # focus stays inside the question
        demo_page.keyboard.press("Shift+Tab")
        demo_page.keyboard.press("Enter")
        demo_page.wait_for_url("**/login")
        assert _demo_accounts() == []

    def test_cancelling_from_the_menu_returns_focus_to_the_menu_button(self, demo_page):
        demo_page.locator("#profile-btn").click()
        demo_page.locator("#menu-logout-btn").click()
        demo_page.keyboard.press("Escape")
        expect(demo_page.locator("#app-confirm-modal")).to_be_hidden()
        expect(demo_page.locator("#menu-modal")).to_be_hidden()
        expect(demo_page.locator("#profile-btn")).to_be_focused()
        assert len(_demo_accounts()) == 1

    def test_other_confirm_prompts_keep_their_own_wording(self, demo_page):
        """The shared confirm dialog is reused, so End Demo's wording must not stick."""
        demo_page.locator("#demo-badge").click()
        demo_page.get_by_role("button", name="Keep exploring").click()
        demo_page.evaluate("() => window.showAppConfirm('Delete entry?', 'Gone for good.', 'Delete', null)")
        expect(demo_page.locator("#app-confirm-title")).to_have_text("Delete entry?")
        expect(demo_page.locator("#app-confirm-cancel")).to_have_text("Cancel")
        expect(demo_page.locator("#app-confirm-ok")).to_have_text("Delete")

    def test_real_accounts_see_no_badge_and_keep_log_out(self, signed_in_page):
        signed_in_page.goto("/")
        signed_in_page.wait_for_load_state("networkidle")
        expect(signed_in_page.locator("#demo-badge")).to_have_count(0)
        signed_in_page.locator("#profile-btn").click()
        expect(signed_in_page.locator("#menu-logout-btn")).to_have_text("Log Out")
        signed_in_page.locator("#menu-logout-btn").click()
        signed_in_page.wait_for_url("**/login")  # straight out, no question


@pytest.mark.browser_context_args(**PHONE)
class TestPhone(_Indicators):
    touch = True


@pytest.mark.browser_context_args(**SMALL_PHONE)
class TestSmallPhone(_Indicators):
    touch = True


@pytest.mark.browser_context_args(**TABLET)
class TestTablet(_Indicators):
    touch = True
