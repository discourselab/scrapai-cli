"""Tests for the shared anti-bot block detector used by inspect escalation."""

import pytest

from core.block_signals import is_blocked

pytestmark = pytest.mark.unit

GOOD = "<html><body>" + ("x" * 6000) + "</body></html>"


class TestIsBlocked:
    def test_ok_page_not_blocked(self):
        assert is_blocked(200, GOOD) is False

    def test_403_blocked(self):
        assert is_blocked(403, GOOD) is True

    def test_429_blocked(self):
        assert is_blocked(429, "") is True

    def test_503_blocked(self):
        assert is_blocked(503, GOOD) is True

    def test_empty_body_on_200_blocked(self):
        assert is_blocked(200, "") is True
        assert is_blocked(200, "   ") is True

    def test_cloudflare_challenge_marker_blocked(self):
        assert is_blocked(200, "<html>Just a moment...</html>") is True

    def test_short_cloudflare_body_blocked(self):
        assert is_blocked(200, "<html>cloudflare ray id</html>") is True

    # docs/requests/36, trimmed from saved pages: Cloudflare's passive
    # bot-management script sits on ordinary pages; the challenge page
    # (here with a localised title) carries its own markers.
    def test_cloudflare_passive_script_not_blocked(self):
        page = (
            "<html><head><title>Annual report</title></head><body>"
            + ("x" * 6000)
            + "<script>(function(){var a=document.createElement('script');"
            "a.src='/cdn-cgi/challenge-platform/scripts/jsd/main.js';"
            "document.getElementsByTagName('head')[0].appendChild(a);})();"
            "</script></body></html>"
        )
        assert is_blocked(200, page) is False

    def test_cloudflare_challenge_page_blocked(self):
        page = (
            '<html lang="en-US"><head>'
            "<title>Nur einen Moment\u2026</title></head><body>"
            + ("x" * 6000)
            + "<script>(function(){window._cf_chl_opt={cType:'managed'};"
            "var a=document.createElement('script');"
            "a.src='/cdn-cgi/challenge-platform/h/g"
            "/orchestrate/chl_page/v1?ray=0';"
            "document.getElementsByTagName('head')[0].appendChild(a);})();"
            "</script></body></html>"
        )
        assert is_blocked(200, page) is True

    def test_genuine_404_not_blocked(self):
        # A real not-found won't be helped by a stronger transport.
        assert is_blocked(404, "<html>Not Found</html>") is False

    def test_normal_long_page_not_blocked(self):
        assert is_blocked(200, GOOD) is False

    def test_none_status_empty_blocked(self):
        assert is_blocked(None, None) is True
