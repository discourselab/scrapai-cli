"""Domain-sticky pool of browser lanes over one shared browser.

A "lane" is an isolated browser context + page that solves Cloudflare on its
own. The pool keeps at most ``max_lanes`` of them and maps each domain to a
lane: the same domain reuses its lane (and its already-solved CF session),
different domains get different lanes (and can run in parallel), and when the
number of domains exceeds the cap the least-recently-used lane is closed.

Lane creation/teardown is injected (``open_lane`` / ``close_lane``) so the pool
logic can be tested without launching a browser.
"""

import asyncio


class LanePool:
    def __init__(self, open_lane, close_lane, max_lanes=5):
        """
        Args:
            open_lane: async callable () -> lane, creates a fresh lane.
            close_lane: async callable (lane) -> None, tears a lane down.
            max_lanes: maximum number of concurrent lanes.
        """
        self._open_lane = open_lane
        self._close_lane = close_lane
        self.max_lanes = max_lanes
        self._lanes = {}  # domain -> lane
        self._sessions = {}  # domain -> session_file the lane was opened with
        self._lru = []  # domains, least-recently-used first
        self._guard = asyncio.Lock()

    async def acquire(self, domain, session_file=None):
        """Return the lane for ``domain``, creating or evicting as needed.

        A lane is tied to the ``session_file`` it was opened with — if the same
        domain is later requested with a different session (or none), the lane is
        torn down and reopened, so a logged-in lane is never reused unlogged (or
        vice versa).
        """
        async with self._guard:
            if domain in self._lanes:
                if self._sessions.get(domain) == session_file:
                    self._lru.remove(domain)
                    self._lru.append(domain)
                    return self._lanes[domain]
                # Session changed for this domain — recreate the lane.
                self._lru.remove(domain)
                await self._close_lane(self._lanes.pop(domain))
                self._sessions.pop(domain, None)

            if len(self._lanes) >= self.max_lanes:
                victim = self._lru.pop(0)
                await self._close_lane(self._lanes.pop(victim))
                self._sessions.pop(victim, None)

            lane = await self._open_lane(session_file)
            self._lanes[domain] = lane
            self._sessions[domain] = session_file
            self._lru.append(domain)
            return lane

    async def close(self):
        """Close every lane and empty the pool."""
        async with self._guard:
            for lane in list(self._lanes.values()):
                await self._close_lane(lane)
            self._lanes.clear()
            self._sessions.clear()
            self._lru.clear()

    def domains(self):
        """Domains with a live lane, least-recently-used first."""
        return list(self._lru)


class ReservedLane:
    """The one lane kept for on-challenge renders (docs/requests/48).

    Lives outside the domain-sticky pool, so the pool never hands it out and
    its LRU eviction never closes it. Opened lazily on first use, serves every
    domain one render at a time: ``lock`` is held across a whole render and
    asyncio.Lock wakes waiters first in, first out. ``waiting`` counts the
    renders queued for it, so the service can refuse more than ``max_waiting``.
    ``stale(lane)`` (optional) says the lane's tab is gone (closed, or its
    browser relaunched); ``get()`` then opens a new one.
    """

    def __init__(self, open_lane, close_lane, max_waiting=8, stale=None):
        self._open_lane = open_lane
        self._close_lane = close_lane
        self.max_waiting = max_waiting
        self._stale = stale
        self.lock = asyncio.Lock()
        self.waiting = 0
        self._lane = None

    async def get(self):
        """The reserved lane, opened on first call. Call with ``lock`` held."""
        if self._lane is not None and self._stale and self._stale(self._lane):
            lane, self._lane = self._lane, None
            try:
                await self._close_lane(lane)
            except Exception:
                pass  # its browser is gone already
        if self._lane is None:
            self._lane = await self._open_lane()
        return self._lane

    async def close(self, timeout=30):
        """Close the lane, after the render under way (waits ``timeout`` s)."""
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout)
            held = True
        except asyncio.TimeoutError:
            held = False
        try:
            if self._lane is not None:
                lane, self._lane = self._lane, None
                await self._close_lane(lane)
        finally:
            if held:
                self.lock.release()
