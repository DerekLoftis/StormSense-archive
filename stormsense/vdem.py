"""Water level sensors on VDEM's Virginia Flood Monitoring System map (VFMS, https://vdem.greenstream.io):
VDEM's own gauges and the ones GreenStream runs for HRPDC, Virginia Beach, Newport News and VIMS.

The map page gets its sensors over a WebSocket, its own public feed with no key: {"action": "init"} is
answered with every site as GeoJSON (base64 of zlib), {"action": "history", "siteID": id, "hours": n} with
one site's readings. A stage sensor's record is the distance from the sensor down to the water, so the level
is the sensor's surveyed elevation (`sensorElev`, ft NAVD88: VDEM's requirement for every VFMS sensor, Derek
2026-11-29) minus the reading; `latest` is that level already. A reading of no distance at all (the level
equal to the sensor's elevation) is the sensor before it was set up, not water. The same no-distance reading is
what a sensor sends when it gets no echo at all: GreenStream's packet then carries an error value for the control
box's temperature as well (`stage.sensorTemp` -40 F at East River and Winter Harbor, 30.2 F at Roane Point; the
sensor search's STREAM and ODD lines, 1 Dec 2026). In the Thanksgiving nor'easter of 26 Nov 2026 East River's
and Winter Harbor's gaps at the peak were such readings, and Roane Point's 8.27 ft spikes too: dropping them takes
out no water, and no real level is ever dropped for being high.

stations.csv names a sensor as vdem:<site id without its "SITE#">. One run asks for all of its sensors at
once (`prefetch`, a few lines in parallel); anything else asks for one site at a time. Needs the
`websockets` package and a network that carries WebSockets (GitHub Actions does; a Claude session does not).
"""
import asyncio
import base64
import json
import re
import threading
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timezone

import numpy as np

PAGE = "https://vdem.greenstream.io/"
AGENT = "StormSense (VIMS)"
LINES = 4            # WebSocket lines a prefetch keeps open at once
_lock = threading.Lock()
_state = {"url": None, "sites": None, "records": {}}


def unpack(text):
    """The feed's packed fields: base64 of a zlib (or gzip) stream holding JSON."""
    return json.loads(zlib.decompress(base64.b64decode(text), 47).decode())


def feed_url(page=PAGE):
    """The WebSocket address the map page itself connects to (read from its script)."""
    def get(u):
        return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": AGENT}), timeout=120).read().decode("utf-8", "replace")
    html = get(page)
    found = []
    for src in re.findall(r'<script[^>]+src="([^"]+\.js)"', html):
        found += re.findall(r'wss://[A-Za-z0-9.-]+/[A-Za-z0-9_-]+/?', get(urllib.parse.urljoin(page, src)))
    prod = [u for u in found if "/prod" in u] or found
    if not prod:
        raise RuntimeError("no WebSocket address in the map page's script")
    return prod[0]


class Line:
    """One line to the feed: `ask` sends a request and returns the reply that answers it; a line the feed
    dropped is opened again (it closes a line now and then, and after a request it cannot answer)."""

    def __init__(self, url, opens=8, quiet=True):
        self.url, self.ws, self.opened, self.opens, self.quiet = url, None, 0, opens, quiet

    async def ask(self, message, answer, wait):
        import websockets
        for attempt in (1, 2):
            try:
                if self.ws is None:
                    if self.opened >= self.opens:
                        raise ValueError("the feed keeps closing the line")
                    self.ws = await websockets.connect(self.url, max_size=None, open_timeout=60, user_agent_header=AGENT)
                    self.opened += 1
                await self.ws.send(json.dumps(message))
                loop = asyncio.get_running_loop()
                end = loop.time() + wait
                while True:  # the feed also sends every site's new readings as they come in
                    m = json.loads(await asyncio.wait_for(self.ws.recv(), max(end - loop.time(), 0.1)))
                    if answer(m):
                        return m
                    if "action" not in m:  # the gateway's own reply when the request failed behind it
                        raise ValueError(str(m)[:200])
                    if m.get("action") != "siteReadings" and not self.quiet:
                        print("other message:", str(m)[:300])
            except websockets.ConnectionClosed as e:
                self.ws = None
                if attempt == 2:
                    raise ValueError(f"line closed: {e}")

    async def sites(self):
        """(the map's GeoJSON with its features unpacked, the reading categories)."""
        m = await self.ask({"action": "init"}, lambda m: m.get("action") == "init", 120)
        gj = m["geoJson"]
        gj["features"] = unpack(gj["features"]) if isinstance(gj["features"], str) else gj["features"]
        return gj, m.get("readingCategories")

    async def history(self, sid, days, wait=90):
        """One site's readings of the last `days` days as the feed packs them."""
        g = (await self.ask({"action": "history", "siteID": sid, "hours": int(round(24 * days))},
                            lambda m: m.get("action") == "history" and m.get("id") == sid, wait))["graphData"]
        return unpack(g) if isinstance(g, str) else g

    async def close(self):
        if self.ws is not None:
            await self.ws.close()
            self.ws = None


FAILED = (asyncio.TimeoutError, KeyError, ValueError, zlib.error, OSError)


def stage(feature):
    """A site's stage sensor as the map describes it ({} when it has none)."""
    d = (((feature.get("properties") or {}).get("devices") or {}).get("stage") or {}).get("stage")
    return d if isinstance(d, dict) else {}


def levels(feature, data):
    """(times, ft NAVD88) of a site's stage record: the sensor's elevation minus each reading, without the
    readings of no distance (the sensor before it was set up) and the empty ones."""
    elev = stage(feature).get("sensorElev")
    if not isinstance(elev, (int, float)):
        raise ValueError("the map gives no sensor elevation for this site")
    stamps = data.get("timestamps") or []
    vals = ((data.get("stage") or {}).get("stage")) or []
    pts = [(datetime.fromtimestamp(ts, timezone.utc), round(elev - x, 3)) for ts, x in zip(stamps, vals)
           if isinstance(x, (int, float)) and x > 0.005]
    pts.sort()
    return np.array([p[0] for p in pts]), np.array([p[1] for p in pts], float)


def site_id(sid):
    return sid if sid.startswith("SITE#") else "SITE#" + sid


async def _read(url, sids, days, lines=LINES, known=None):
    """({site id: (times, ft NAVD88)}, {site id: error}, the map's features by id) for the sites asked for."""
    first = Line(url)
    out, errors = {}, {}
    try:
        feats = known or {f["properties"]["id"]: f for f in (await first.sites())[0]["features"]}
        todo = [s for s in dict.fromkeys(sids)]

        async def work(line):
            try:
                while todo:
                    sid = todo.pop()
                    if sid not in feats:
                        errors[sid] = "not on VDEM's map"
                        continue
                    for wait in (90, 150):
                        try:
                            out[sid] = levels(feats[sid], await line.history(sid, days, wait))
                            errors.pop(sid, None)
                            break
                        except FAILED as e:
                            errors[sid] = f"{type(e).__name__} {e}"[:160]
            finally:
                await line.close()
        await asyncio.gather(*[work(x) for x in [first] + [Line(url) for _ in range(max(0, min(lines, len(todo)) - 1))]])
    finally:
        await first.close()
    return out, errors, feats


def read(sids, days, url=None, lines=LINES):
    """({site id: (times, ft NAVD88)}, {site id: error}) for the sites asked for, their last `days` days."""
    with _lock:
        _state["url"] = url or _state["url"] or feed_url()
        out, errors, _state["sites"] = asyncio.run(_read(_state["url"], [site_id(s) for s in sids], days, lines, _state["sites"]))
    return out, errors


def prefetch(sids, a, b, url=None):
    """Read every sensor a run needs between a and b once, so that `record` answers from memory."""
    sids = [site_id(s) for s in sids]
    if not sids:
        return
    days = (datetime.now(timezone.utc) - a).total_seconds() / 86400 + 0.1
    try:
        out, errors = read(sids, days, url)
    except Exception as e:  # the page or the feed could not be reached: each station reports it for itself
        out, errors = {}, {s: f"{type(e).__name__} {e}"[:160] for s in sids}
    for s in sids:
        _state["records"][s] = (a, b, out.get(s), errors.get(s))


def record(sid, a, b):
    """(times, ft NAVD88) of one sensor between a and b: from the run's prefetch, or asked for now."""
    sid = site_id(sid)
    kept = _state["records"].get(sid)
    if kept and kept[0] <= a and kept[1] >= b:
        if kept[2] is None:
            raise RuntimeError(kept[3] or "no answer from VDEM's map")
        t, v = kept[2]
    else:
        out, errors = read([sid], (datetime.now(timezone.utc) - a).total_seconds() / 86400 + 0.1)
        if sid not in out:
            raise RuntimeError(errors.get(sid) or "no answer from VDEM's map")
        t, v = out[sid]
    if not len(t):
        return t, v
    sel = (t >= a) & (t <= b)
    return t[sel], v[sel]
