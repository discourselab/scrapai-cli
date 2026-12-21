"""Fetch ONE page in the transport and route you name: no escalation, no retry.

The review skills' fetch tool (spider-review, spider-slow, subset-portal
checks). `./scrapai inspect` is for building spiders: when refused it
escalates on its own (http -> curl_cffi -> browser), and its browser step
ignores --proxy-type, so a page meant to go through a proxy can go out from
our own IP. This tool makes one request in the transport and route you name,
and stops there.

usage: [<NAME>_PROXY_PORT=<port>] \\
         .venv/bin/python .claude/tools/review_inspect.py \\
           <http|cffi|browser> <url> <proxy_name|none> <outfile.html>
  transport: the spider's own, except in spider-review step 2c (the
             transport check), which names the transport under test.
             http = plain HTTP, cffi = CURL_CFFI_ENABLED,
             browser = CLOUDFLARE_ENABLED / BROWSER_ENABLED: the shared
             browser service only if it was started with --proxy-type none
             (its own proxy chain would escalate a refused direct fetch to
             the datacenter and residential proxies); otherwise one cold
             browser, direct only, under xvfb-run on a headless server.
             A browser fetch is one page, but the Cloudflare check inside it
             can take more than one navigation.
  route: the spider's own, except in spider-review step 2d (the route
         ladder), which names the proxy under test. none = direct, our own
         IP (a spider with no PROXY_TYPE); a named proxy from .env
         (docs/proxies.md) for http/cffi. Rotating residential only with
         the user's go-ahead.
         browser + a proxy is refused: this tool fetches browser pages direct.
  On a failed fetch it exits non-zero with FETCH FAILED and writes no file.
  The optional port override picks another sticky IP. It is a shell variable
  (load_dotenv does not override it) and works only for a proxy configured
  from component variables, not <NAME>_PROXY_URL. Never edit .env.
"""

import asyncio
import datetime
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

# core.config loads .env without overriding shell variables.
from core import config  # noqa: F401,E402
from core import proxy  # noqa: E402
from core.block_signals import is_blocked  # noqa: E402
from utils.inspector import (  # noqa: E402
    _fetch_browser,
    _fetch_browser_cold,
    _fetch_curl_cffi,
    _fetch_http,
)

if len(sys.argv) != 5 or sys.argv[1] not in ("http", "cffi", "browser"):
    sys.exit(__doc__)
mode, url, ptype, out = sys.argv[1:5]
ptype = proxy._ALIASES.get(ptype.lower(), ptype.lower())
if ptype in ("auto", ""):
    sys.exit("ABORT: name the spider's route: none, or a named proxy")

purl, port = None, "-"
if ptype != "none":
    if mode == "browser":
        sys.exit(
            "ABORT: browser + proxy refused; the browser service ignores "
            "the proxy and would fetch from our own IP"
        )
    purl = proxy.select(ptype)[0]
    if not purl:
        sys.exit(f"ABORT: proxy '{ptype}' not configured; won't fetch direct")
    # A port override only takes effect for a proxy built from component
    # vars; with <NAME>_PROXY_URL set it is ignored, and the log would name
    # the wrong IP.
    url_var = os.getenv(ptype.upper() + "_PROXY_URL")
    port = os.getenv(ptype.upper() + "_PROXY_PORT")
    if url_var and port:
        sys.exit(
            f"ABORT: {ptype.upper()}_PROXY_URL is set, so the port override "
            "is ignored; configure this proxy from component variables"
        )
    port = port or ("(in URL)" if url_var else "(default)")

if mode == "browser":
    from utils import browser_client
    from utils.display_helper import has_xvfb, needs_xvfb

    state = browser_client.read_state() or {}
    direct_service = state.get("proxy_type") == "none"
    use_service = browser_client.is_running() and direct_service
    if not use_service and needs_xvfb() and not os.getenv("_RI_XVFB"):
        if not has_xvfb():
            sys.exit("ABORT: headless server and xvfb-run is not installed")
        # Re-run this same command under a virtual display, once.
        env = dict(os.environ, _RI_XVFB="1")
        cmd = ["xvfb-run", "-a", sys.executable, os.path.abspath(__file__)]
        sys.exit(subprocess.call(cmd + sys.argv[1:], env=env))

now = datetime.datetime.now(datetime.timezone.utc)
stamp = now.strftime("%Y-%m-%d %H:%M:%S UTC")
print(stamp, "mode", mode, "proxy", ptype, "port", port)
status, html = None, None
try:
    if mode == "http":
        status, html = asyncio.run(_fetch_http(url, purl))
    elif mode == "cffi":
        status, html = _fetch_curl_cffi(url, purl)
    elif use_service:
        html = asyncio.run(_fetch_browser(url, "none"))
    else:
        html = asyncio.run(_fetch_browser_cold(url, "none"))
except Exception as e:  # decode errors, timeouts, transport errors
    sys.exit(f"FETCH FAILED: {type(e).__name__}: {e}")
if not html:
    sys.exit(f"FETCH FAILED: status {status}, no page body; no file written")
with open(out, "w", encoding="utf-8") as f:
    f.write(html)
t = re.findall(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
title = t[0].strip()[:100] if t else None
print("status", status, "bytes", len(html), "title", title)
# is_blocked can be a false alarm: Cloudflare's passive
# /cdn-cgi/challenge-platform script sits on real pages.
# Judge by status + title + whether the page body is there.
# Browser mode has no HTTP status; judge it by title and body.
print(
    "is_blocked",
    is_blocked(status, html) if status else "n/a",
    "(a hint only: judge by status, title and body)",
)
