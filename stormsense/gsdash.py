"""Water levels of the VIMS sensors on GreenStream's public dashboard (https://dashboard.greenstream.cloud/,
VIMS section): Chickahominy River at Mamanahunt (CRAM) and Pamunkey River at Lay Landing Rd (PRLL). Neither is
on VDEM's map, and GreenStream's own API needs a key, so the run reads the dashboard page the way a visitor
sees it: each site's page (Detail?id=SITE#<site id>) draws its water level record in an ApexCharts chart
(`stageChart`), and its Filter panel takes a start and an end date. The chart's points are the readings, in
ft NAVD88 (Chickahominy's matched Tidewatch's GS01/GS02 NAVD88 record to the hundredth, 5 Dec 2026), every 6
minutes at Chickahominy and every 12 at Pamunkey.

stations.csv names a sensor as gsdash:<site id without its "SITE#">. One run reads all of its sensors in one
browser (`prefetch`). Needs the `playwright` package and its Chromium (`python -m playwright install
chromium`, or a browser at STORMSENSE_CHROMIUM); a Claude session cannot reach the dashboard, GitHub Actions
can.

    python -m stormsense.gsdash <site id> [--days 3]     prints the record's span and its last readings
"""
import os
import sys
import threading
from datetime import datetime, timedelta, timezone

import numpy as np

PAGE = "https://dashboard.greenstream.cloud/Detail?id=SITE#{sid}"
WAIT_MS = 90000
_lock = threading.Lock()
_state = {"records": {}}

# The chart's points as [ms since 1970 UTC, value]; null until the page has drawn it.
SERIES = """() => {
  const c = ((window.Apex && window.Apex._chartInstances) || []).find(x => x.id === 'stageChart');
  if (!c) return null;
  const s = c.chart.w.config.series || [];
  return s.length ? (s[0].data || []).map(p => [p.x, p.y]) : null;
}"""

# Sets the Filter panel's two dates (React inputs: the native setter, then input and change) and presses OK.
RANGE = """([start, end]) => {
  const d = [...document.querySelectorAll('input[type=date]')];
  if (d.length < 2) return 'no date fields';
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  [[d[0], start], [d[1], end]].forEach(([el, v]) => {
    set.call(el, v);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  });
  const ok = [...document.querySelectorAll('.drawer div')].find(e => !e.children.length && e.innerText.trim() === 'OK');
  if (!ok) return 'no OK button';
  ok.click();
  return 'ok';
}"""

# True once the chart reaches back to ms (the range has loaded).
REACHES = """(ms) => {
  const c = ((window.Apex && window.Apex._chartInstances) || []).find(x => x.id === 'stageChart');
  const d = c && c.chart.w.config.series[0] && c.chart.w.config.series[0].data;
  return !!(d && d.length && Math.min(...d.map(p => p.x)) <= ms);
}"""


def site_id(sid):
    return sid[5:] if sid.startswith("SITE#") else sid


def points(raw):
    """{datetime UTC: ft NAVD88} of the chart's [ms, value] points, without the empty ones."""
    out = {}
    for x, y in raw or []:
        try:
            v = float(y)
        except (TypeError, ValueError):
            continue
        if isinstance(x, (int, float)) and np.isfinite(v):
            out[datetime.fromtimestamp(x / 1000, timezone.utc).replace(microsecond=0)] = round(v, 3)
    return out


def arrays(pts):
    keys = sorted(pts)
    return np.array(keys), np.array([pts[k] for k in keys], float)


def _one(page, sid, a, b):
    """{time: ft NAVD88} of one site from a (with a day to spare) to its newest reading."""
    page.goto(PAGE.format(sid=sid), wait_until="domcontentloaded", timeout=WAIT_MS)
    page.wait_for_function(f"({SERIES})() !== null && ({SERIES})().length > 0", timeout=WAIT_MS)
    pts = points(page.evaluate(SERIES))  # the page's own view: its last 7 days, up to the newest reading
    start = (a - timedelta(days=1)).strftime("%Y-%m-%d")
    end = (max(b, datetime.now(timezone.utc)) + timedelta(days=1)).strftime("%Y-%m-%d")
    if not pts or min(pts) > a:
        said = page.evaluate(RANGE, [start, end])
        if said != "ok":
            raise RuntimeError(f"dashboard filter: {said}")
        reach = int((a + timedelta(hours=12)).timestamp() * 1000)
        try:
            page.wait_for_function(REACHES, arg=reach, timeout=WAIT_MS)
        except Exception:  # the site's record may start later: take what the chart holds now
            page.wait_for_timeout(5000)
        pts.update(points(page.evaluate(SERIES)))
    if not pts:
        raise RuntimeError("the dashboard drew no water levels")
    return pts


def read(sids, a, b):
    """({site id: (times, ft NAVD88)}, {site id: error}) for the sites asked for, from a to their newest reading."""
    from playwright.sync_api import sync_playwright
    out, errors = {}, {}
    with _lock, sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("STORMSENSE_CHROMIUM") or None)
        try:
            for sid in dict.fromkeys(site_id(s) for s in sids):
                for attempt in (1, 2):
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    try:
                        out[sid] = arrays(_one(page, sid, a, b))
                        errors.pop(sid, None)
                        break
                    except Exception as e:
                        errors[sid] = f"{type(e).__name__} {e}"[:160]
                    finally:
                        page.close()
        finally:
            browser.close()
    return out, errors


def prefetch(sids, a, b):
    """Read every dashboard sensor a run needs between a and b once, so that `record` answers from memory."""
    sids = [site_id(s) for s in sids]
    if not sids:
        return
    try:
        out, errors = read(sids, a, b)
    except Exception as e:  # no browser, or the dashboard could not be reached: each station says so itself
        out, errors = {}, {s: f"{type(e).__name__} {e}"[:160] for s in sids}
    for s in sids:
        _state["records"][s] = (a, b, out.get(s), errors.get(s))


def record(sid, a, b):
    """(times, ft NAVD88) of one sensor between a and b: from the run's prefetch, or read now."""
    sid = site_id(sid)
    kept = _state["records"].get(sid)
    if kept and kept[0] <= a and kept[1] >= b:
        if kept[2] is None:
            raise RuntimeError(kept[3] or "no answer from the GreenStream dashboard")
        t, v = kept[2]
    else:
        out, errors = read([sid], a, b)
        if sid not in out:
            raise RuntimeError(errors.get(sid) or "no answer from the GreenStream dashboard")
        t, v = out[sid]
    if not len(t):
        return t, v
    sel = (t >= a) & (t <= b)
    return t[sel], v[sel]


def main(argv):
    sid = argv[0]
    days = float(argv[argv.index("--days") + 1]) if "--days" in argv else 3.0
    b = datetime.now(timezone.utc)
    t, v = record(sid, b - timedelta(days=days), b)
    print(f"{sid}: {len(t)} readings, {t[0]:%Y-%m-%dT%H:%MZ} to {t[-1]:%Y-%m-%dT%H:%MZ}, "
          f"{v.min():.2f} to {v.max():.2f} ft NAVD88")
    for x, y in list(zip(t, v))[-5:]:
        print(f"  {x:%Y-%m-%dT%H:%MZ} {y:.2f}")


if __name__ == "__main__":
    main(sys.argv[1:])
