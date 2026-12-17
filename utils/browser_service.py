"""Persistent browser service daemon.

Owns ONE warm browser process and a pool of "lanes" (isolated context + page
that solves Cloudflare on its own). Requests are routed to a lane by their URL
domain: the same site reuses its lane (and its solved CF session), different
sites get different lanes and run concurrently. This lets several agents inspect
different sites at once through a single browser instead of one browser each.

Run as: python -m utils.browser_service --port N [--proxy-type auto] [--pool 5]
"""

import argparse
import asyncio
import json
import os
from urllib.parse import urlparse

from utils.cf_browser import CloudflareBrowserClient
from utils.inspector import _capture_screenshot
from utils.lane_pool import LanePool, ReservedLane
from core import proxy as proxy_mod
from core.block_signals import challenge_vendor
from settings import USER_AGENT


def _domain(url):
    return urlparse(url).netloc


def _orphaned_browser_pids(procs, cache_dir):
    """Pids of CloakBrowser Chromes whose owner died without cleanup.

    An orphan is a process running the binary from ``cache_dir`` whose parent
    is gone (reparented to init/launchd, ppid 1) — left behind when whatever
    launched it was SIGKILLed/OOMed, so ``browser.close()`` never ran. Only
    our own binaries qualify; the user's Chrome is never touched.
    ``procs``: [{"pid", "ppid", "cmdline"}] — injected so this is pure.
    """
    return [
        p["pid"]
        for p in procs
        if p.get("ppid") == 1 and cache_dir in (p.get("cmdline") or "")
    ]


def _sweep_orphans():
    """SIGTERM leftover CloakBrowser Chromes at service startup. Best-effort:
    a failed sweep must never block the service from starting."""
    import signal

    try:
        import psutil
        from cloakbrowser.config import get_cache_dir

        procs = [
            {
                "pid": p.info["pid"],
                "ppid": p.info["ppid"],
                "cmdline": " ".join(p.info["cmdline"] or []),
            }
            for p in psutil.process_iter(["pid", "ppid", "cmdline"])
        ]
        for pid in _orphaned_browser_pids(procs, str(get_cache_dir())):
            try:
                os.kill(pid, signal.SIGTERM)
                print(f"Swept orphaned browser process {pid}")
            except OSError:
                pass
    except Exception as e:
        print(f"Orphan sweep skipped: {e}")


# Per-domain navigation locks: a lane has one page, so two requests for the same
# domain (e.g. two crawls verifying the same host) must not page.goto at once.
_nav_locks = {}


def _nav_lock(domain):
    lock = _nav_locks.get(domain)
    if lock is None:
        lock = _nav_locks[domain] = asyncio.Lock()
    return lock


async def _lane_cookies(lane, url):
    """Cookies the lane's context holds for ``url``'s host (scoped, flat dict)."""
    cookies_list = await lane.context.cookies(url)
    return {c["name"]: c["value"] for c in cookies_list if c.get("name")}


async def _lane_user_agent(lane):
    try:
        return await lane.page.evaluate("navigator.userAgent")
    except Exception:
        return USER_AGENT


def _session_file(req):
    """Resolve a request's session NAME to its storage_state file (or None)."""
    name = req.get("session")
    if not name:
        return None
    from core.sessions import session_path

    p = session_path(name)
    return str(p) if p.exists() else None


# On-challenge renders (docs/requests/48): a render may take this long in
# all (two loads and one challenge solve), the challenge solve within it at
# most RESERVED_VERIFY_BUDGET (the pool's lanes wait up to 120 s).
RESERVED_RENDER_BUDGET = 90
RESERVED_VERIFY_BUDGET = 45


async def _render_on_challenge(reserved, req, client_gone=None, proxied=None):
    """Render one challenged page on the reserved lane (docs/requests/48).

    Renders queue first in, first out on the lane's lock, held across the
    whole fetch, challenge check and status/URL read, so two sites never
    cross. A render whose client has gone (it timed out while queued) is
    skipped. The lane's challenge state is lane-wide, so every render checks
    the page itself and solves a challenge it finds; a failed solve fails
    this render only and never relaunches the browser.
    """
    if reserved is None:
        return {"ok": False, "error": "no reserved lane"}
    # A crawl asks for a render from our own IP (it refuses proxied requests
    # itself); a service whose browser runs via a proxy cannot give one.
    # Checked again once the lane is ours: lane 0 may escalate meanwhile.
    via_proxy = {"ok": False, "error": "the browser service runs via a proxy"}
    if proxied is not None and proxied():
        return via_proxy
    if reserved.waiting >= reserved.max_waiting:
        return {"ok": False, "error": "reserved lane busy"}
    reserved.waiting += 1
    try:
        await reserved.lock.acquire()
    finally:
        reserved.waiting -= 1
    try:
        if client_gone is not None and client_gone():
            return {"ok": False, "error": "client gone"}
        if proxied is not None and proxied():
            return via_proxy
        lane = await reserved.get()
        if proxied is not None and proxied():
            return via_proxy  # escalated while the lane was (re)opened
        try:
            return await asyncio.wait_for(
                _render_on_lane(lane, req), RESERVED_RENDER_BUDGET
            )
        except asyncio.TimeoutError:
            # Stop the cut-off navigation, so the next render starts clean.
            try:
                await asyncio.wait_for(lane.page.goto("about:blank"), 10)
            except Exception:
                pass
            return {"ok": False, "error": "render timed out"}
    finally:
        reserved.lock.release()


async def _open_reserved_lane(parent):
    """The lane for challenged pages: never lane 0 (the parent), a tab of its
    own. fetch() is told the lane is verified, so it never verifies or
    relaunches the shared browser itself; _render_on_lane solves any
    challenge it finds."""
    lane = await parent.attach_lane()
    lane.cf_verified = True
    lane.verify_budget = RESERVED_VERIFY_BUDGET
    lane.all_vendors = True  # verify waits out any vendor's challenge
    return lane


def _reserved_lane_stale(lane, parent):
    """The reserved lane's tab is gone: closed, or its browser relaunched."""
    page = getattr(lane, "page", None)
    return (
        page is None
        or page.is_closed()
        or getattr(lane, "browser", None) is not parent.browser
    )


async def _render_on_lane(lane, req):
    url = req["url"]

    def fetch():
        # Cleared first: the lane is shared by sites, a value left by the
        # previous one must never be read for this one.
        lane.last_status = lane.last_url = None
        return lane.fetch(
            url,
            wait_selector=req.get("wait_selector"),
            wait_timeout=req.get("wait_timeout", 10),
        )

    html = await fetch()
    if html and challenge_vendor(html):
        if not await lane.verify_cloudflare(url):
            return {"ok": False, "error": "challenge not passed"}
        html = await fetch()
    if not html:
        return {"ok": False, "error": "render failed"}
    return {
        "ok": True,
        "html": html,
        "status": getattr(lane, "last_status", None) or 200,
        "url": getattr(lane, "last_url", None) or url,
    }


async def handle_request(
    pool, req, stop, reserved=None, client_gone=None, proxied=None
):
    """Route one request to a lane and return the response dict.

    Pure of socket I/O so it can be tested with a fake pool/lane.
    ``reserved``: the ReservedLane for on-challenge renders; ``client_gone``:
    returns True once the requesting client has disconnected; ``proxied``:
    returns True while the browser runs via a proxy.
    """
    action = req.get("action")

    if action == "cf_verify" and req.get("on_challenge"):
        return await _render_on_challenge(reserved, req, client_gone, proxied)

    if action == "ping":
        return {"ok": True, "pid": os.getpid()}

    if action == "shutdown":
        stop.set()
        return {"ok": True}

    if action == "fetch":
        domain = _domain(req["url"])
        lane = await pool.acquire(domain, _session_file(req))
        async with _nav_lock(domain):
            html = await lane.fetch(req["url"])
        return {"ok": html is not None, "bytes": len(html or "")}

    if action == "cf_verify":
        # Drive the central browser to clear CF for this host, then return the
        # HTML + host-scoped cookies + UA so the crawl can do fast HTTP itself.
        # In browser_only mode the handler calls cf_verify for every URL, so
        # wait_selector / wait_timeout are honoured here to let React apps finish
        # rendering before the DOM is captured.
        domain = _domain(req["url"])
        lane = await pool.acquire(domain, _session_file(req))
        async with _nav_lock(domain):
            html = await lane.fetch(
                req["url"],
                wait_selector=req.get("wait_selector"),
                wait_timeout=req.get("wait_timeout", 10),
            )
            if not html:
                return {"ok": False, "error": "verify failed"}
            cookies = await _lane_cookies(lane, req["url"])
            user_agent = await _lane_user_agent(lane)
        return {
            "ok": True,
            "html": html,
            "cookies": cookies,
            "user_agent": user_agent,
        }

    if action == "screenshot":
        lane = await pool.acquire(_domain(req["url"]), _session_file(req))
        html = await lane.fetch(req["url"])
        if html:
            await _capture_screenshot(lane.page, req["path"], req.get("screens", 2))
            return {"ok": True, "bytes": len(html)}
        return {"ok": False, "error": "fetch failed"}

    if action == "inspect":
        # Like screenshot but returns the HTML so `inspect` can save page.html
        # and report the title. Screenshots only when a path is given.
        lane = await pool.acquire(_domain(req["url"]), _session_file(req))
        html = await lane.fetch(req["url"])
        if html and req.get("path"):
            await _capture_screenshot(lane.page, req["path"], req.get("screens", 2))
        return {"ok": html is not None, "html": html or ""}

    return {"ok": False, "error": "unknown action"}


async def _run(port, proxy_type, pool_size):
    _sweep_orphans()  # clean up Chromes a SIGKILLed/OOMed predecessor left behind
    parent = CloudflareBrowserClient(
        headless=False, proxy_chain=proxy_mod.chain(proxy_type)
    )
    await parent.start()

    parent_used = False

    async def _open_lane(session_file=None):
        # Reuse the browser's first tab as lane 0 so no idle tab is left over;
        # every later lane is a new tab in the same (one-window) context. A
        # sessioned lane always goes through attach_lane (its own context with
        # the saved login), never the shared parent.
        nonlocal parent_used
        if not session_file and not parent_used:
            parent_used = True
            return parent
        return await parent.attach_lane(session_file=session_file)

    async def _close_lane(lane):
        await lane.close_lane()

    pool = LanePool(_open_lane, _close_lane, max_lanes=pool_size)

    reserved = ReservedLane(
        lambda: _open_reserved_lane(parent),
        _close_lane,
        stale=lambda lane: _reserved_lane_stale(lane, parent),
    )
    print(
        f"[browser-service] browser ready, {pool_size}-lane pool "
        "+ 1 lane for challenged pages, "
        f"listening on 127.0.0.1:{port}",
        flush=True,
    )

    stop = asyncio.Event()

    async def handle(reader, writer):
        resp = {"ok": False, "error": "unknown action"}
        try:
            line = await reader.readline()
            req = json.loads(line.decode())
            if req.get("on_challenge"):
                # The client sends nothing more: a read completes only when
                # it disconnects (gave up waiting).
                eof = asyncio.ensure_future(reader.read(1))
                # A reset connection must not log "exception never retrieved".
                eof.add_done_callback(lambda f: f.cancelled() or f.exception())
                try:
                    resp = await handle_request(
                        pool,
                        req,
                        stop,
                        reserved=reserved,
                        client_gone=eof.done,
                        proxied=lambda: parent.launched_proxy is not None,
                    )
                finally:
                    eof.cancel()
            else:
                resp = await handle_request(pool, req, stop)
        except Exception as e:
            resp = {"ok": False, "error": str(e)}

        try:
            writer.write((json.dumps(resp) + "\n").encode())
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", port)
    async with server:
        await stop.wait()

    await pool.close()
    await reserved.close()
    await parent.close()
    print("[browser-service] stopped", flush=True)


def main():
    parser = argparse.ArgumentParser(description="scrapai persistent browser service")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--proxy-type", default="auto")
    parser.add_argument("--pool", type=int, default=5, help="Max concurrent lanes")
    args = parser.parse_args()
    asyncio.run(_run(args.port, args.proxy_type, args.pool))


if __name__ == "__main__":
    main()
