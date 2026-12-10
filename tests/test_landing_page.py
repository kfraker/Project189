"""Story 8.6: signed-out visitors get the landing card, with Try the demo and Sign in, and
Google sign-in ready behind it."""

import re

import pytest


@pytest.mark.parametrize("path", ["/", "/login"])
def test_signed_out_visitors_get_the_landing_card(client, path):
    client.get("/logout")
    html = client.get(path).get_data(as_text=True)
    assert 'data-view="landing"' in html
    assert re.search(r'<button[^>]*id="try-demo-btn"[^>]*>Try the demo</button>', html)
    # Sign in links straight to Google, so it still works if the page's script doesn't run.
    assert re.search(r'<a[^>]*id="show-sign-in-btn"[^>]*href="/auth/google"[^>]*>Sign in</a>', html)
    assert re.search(r'<a[^>]*id="google-btn"[^>]*href="/auth/google"', html)
    assert 'id="back-btn"' in html


def test_the_landing_script_is_versioned_and_not_inline(client):
    client.get("/logout")
    html = client.get("/login").get_data(as_text=True)
    assert re.search(r'<script src="/static/js/login\.js\?v=[0-9a-f]{10}"></script>', html)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)  # nothing the policy would block


def test_the_landing_script_starts_demos_the_way_the_server_expects():
    with open("static/js/login.js", encoding="utf-8") as f:
        js = f.read()
    assert "'/api/demo/start?today='" in js
    assert "method: 'POST'" in js
    assert "'X-Requested-With': 'fetch'" in js
