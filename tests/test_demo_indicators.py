"""Story 8.7: demo accounts see a DEMO badge and End Demo on every page; real accounts
see no change."""

import re

import pytest

PAGES = ["/", "/weights", "/workouts"]


@pytest.mark.parametrize("path", PAGES)
def test_demo_accounts_get_the_badge_and_end_demo(demo_client, path):
    html = demo_client.get(path).get_data(as_text=True)
    assert re.search(r'<button[^>]*id="demo-badge"[^>]*>DEMO</button>', html)
    assert re.search(r'<button[^>]*id="menu-logout-btn"[^>]*data-end-demo', html)
    assert ">End Demo</span>" in html
    assert ">Log Out</span>" not in html


@pytest.mark.parametrize("path", PAGES)
def test_real_accounts_see_no_change(client, path):
    html = client.get(path).get_data(as_text=True)
    assert "demo-badge" not in html.split("</style>")[-1]  # the CSS rule may stay; no element
    assert "site-title-wrap" not in html.split("</style>")[-1]
    assert "data-end-demo" not in html
    assert ">Log Out</span>" in html
    assert ">End Demo</span>" not in html


def test_the_badge_names_what_it_does(demo_client):
    """Screen readers hear what the badge does, and the label still contains the visible
    word, so voice users can say "click demo" (WCAG 2.5.3)."""
    html = demo_client.get("/").get_data(as_text=True)
    badge = re.search(r'<button[^>]*id="demo-badge"[^>]*>', html).group(0)
    assert 'aria-label="Demo account: end demo"' in badge
    assert 'aria-haspopup="dialog"' in badge
    assert 'type="button"' in badge
