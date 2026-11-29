"""List the sensors on VDEM's Virginia Flood Monitoring System map (https://vdem.greenstream.io), print the
record of the ones asked for and test the water level sensors for a tide.

The map page gets its sensors over a WebSocket, its own public feed with no key: {"action": "init"} is
answered with every site as GeoJSON (base64 of zlib), {"action": "history", "siteID": id, "hours": n}
with one site's readings. A stage sensor's `latest` is the water level in ft NAVD88 (the page adds the
site's `mllw` where its `referenceFrame` is MLLW); its history is the distance from the sensor down to the
water, so there the level is the sensor's elevation minus the reading (Chincoteague's record, read this
way, is NWPS CHIV2 less 1.54 ft to the hundredth). Run on GitHub Actions
(.github/workflows/vdem-sites.yml): a Claude session's network carries no WebSockets.

    python tools/vdem_sites.py [--history "ragged island"] [--days 730] [--tide .] [--box W,S,E,N] [--out vdem]

Writes sites.csv, sites.json, history_<id>.csv and tide.csv to --out and prints them, compactly, to the log:
SITE (one per sensor site), HISTORY/DAY/LEVELS (a record; LEVELS is every reading of a day as HHMM:level),
TIDE (the tide test of one stage sensor's last --tide-days days, with its mean high and low waters).
"""
import argparse
import asyncio
import base64
import csv
import json
import os
import re
import sys
import urllib.request
import zlib
from datetime import datetime, timezone

PAGE = "https://vdem.greenstream.io/"
AGENT = "StormSense (VIMS)"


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
        found += re.findall(r'wss://[A-Za-z0-9.-]+/[A-Za-z0-9_-]+/?', get(urllib.request.urljoin(page, src)))
    prod = [u for u in found if "/prod" in u] or found
    if not prod:
        raise SystemExit("no WebSocket address in the map page's script")
    return prod[0]


def site_row(f):
    """One line per site: what it is, where, and each sensor's latest reading."""
    p = f.get("properties") or {}
    xy = ((f.get("geometry") or {}).get("coordinates") or [None, None])[:2]
    row = {"id": p.get("id"), "name": p.get("name") or p.get("label") or p.get("title") or "", "lat": xy[1], "lon": xy[0]}
    for k, v in p.items():
        if k not in ("id", "name", "devices") and isinstance(v, (str, int, float, bool)) and len(str(v)) <= 80:
            row[k] = v
    sensors = []
    for cat, types in (p.get("devices") or {}).items():
        for typ, d in (types or {}).items():
            if not isinstance(d, dict):
                continue
            latest = d.get("latest")
            if cat == "stage" and typ == "stage":
                row["stage_level"] = latest
                row["sensor_elev"] = d.get("sensorElev")
                row["stage_frame"], row["stage_mllw"] = d.get("referenceFrame"), d.get("mllw")
                row["stage_marks"] = " ".join(str(t.get("value")) for t in (d.get("graphSpecs") or {}).get("thresholds") or [])
            sensors.append(f"{cat}.{typ}={latest}")
    row["sensors"] = "; ".join(sensors)
    return row


def props(f):
    """A site's own fields as text (without its devices), for matching by name, owner or county."""
    return json.dumps({k: v for k, v in (f.get("properties") or {}).items() if k != "devices"})


def has_stage(f):
    return isinstance((((f.get("properties") or {}).get("devices") or {}).get("stage") or {}).get("stage"), dict)


def in_box(f, box):
    xy = ((f.get("geometry") or {}).get("coordinates") or [None, None])[:2]
    return not box or (None not in xy and box[0] <= xy[0] <= box[2] and box[1] <= xy[1] <= box[3])


async def read(url, pattern, days, tide="", tide_days=30, box=None, wait=90):
    """The site list, the record of the sites matching `pattern` (the longest of `days`, then shorter
    windows, that the feed answers) and `tide_days` days of every stage sensor matching `tide` in `box`."""
    import websockets
    out = {"sites": None, "history": {}, "tide": {}}
    link = {"ws": None, "opened": 0}

    async def ask(message, answer, wait):
        """Send `message` and return the first reply `answer` accepts; the line is opened again if it dropped."""
        for attempt in (1, 2):
            try:
                if link["ws"] is None:
                    if link["opened"] >= 8:
                        raise ValueError("the feed keeps closing the line")
                    link["ws"] = await websockets.connect(url, max_size=None, open_timeout=60, user_agent_header=AGENT)
                    link["opened"] += 1
                ws = link["ws"]
                await ws.send(json.dumps(message))
                end = asyncio.get_running_loop().time() + wait
                while True:  # the feed also sends every site's new readings as they come in
                    m = json.loads(await asyncio.wait_for(ws.recv(), max(end - asyncio.get_running_loop().time(), 0.1)))
                    if answer(m):
                        return m
                    if "action" not in m:  # the gateway's own reply when the request failed behind it
                        raise ValueError(str(m)[:200])
                    if m.get("action") != "siteReadings":
                        print("other message:", str(m)[:300])
            except websockets.ConnectionClosed as e:
                link["ws"] = None
                if attempt == 2:
                    raise ValueError(f"line closed: {e}")

    async def history(sid, d, wait):
        g = (await ask({"action": "history", "siteID": sid, "hours": 24 * d},
                       lambda m: m.get("action") == "history" and m.get("id") == sid, wait))["graphData"]
        return unpack(g) if isinstance(g, str) else g

    try:
        m = await ask({"action": "init"}, lambda m: m.get("action") == "init", 120)
        gj = m["geoJson"]
        feats = gj["features"] = unpack(gj["features"]) if isinstance(gj["features"], str) else gj["features"]
        out["sites"], out["categories"] = gj, m.get("readingCategories")
        for f in [f for f in feats if pattern and re.search(pattern, props(f), re.I)]:
            sid = f["properties"]["id"]
            for d in dict.fromkeys([days] + [t for t in (365, 180, 90, 60, 30, 7) if t < days]):
                try:
                    out["history"][sid] = (d, await history(sid, d, wait))
                    break
                except (asyncio.TimeoutError, KeyError, ValueError, zlib.error) as e:
                    print(f"no history for {sid} over {d} days: {type(e).__name__} {e}")
        for f in [f for f in feats if tide and has_stage(f) and in_box(f, box) and re.search(tide, props(f), re.I)]:
            sid = f["properties"]["id"]
            try:
                out["tide"][sid] = await history(sid, tide_days, 45)
            except (asyncio.TimeoutError, KeyError, ValueError, zlib.error) as e:
                print(f"no record for {sid} ({f['properties'].get('title')}): {type(e).__name__} {e}")
    finally:
        if link["ws"] is not None:
            await link["ws"].close()
    return out


def history_rows(feature, data):
    """[(UTC time, {series: value})]; the stage series as a level (sensor elevation minus the reading)."""
    stamps = data.get("timestamps") or []
    try:
        elev = feature["properties"]["devices"]["stage"]["stage"]["sensorElev"]
    except (KeyError, TypeError):
        elev = None
    series = {}
    for cat, types in data.items():
        if cat == "timestamps" or not isinstance(types, dict):
            continue
        for typ, vals in types.items():
            if isinstance(vals, list):
                series[f"{cat}.{typ}"] = vals
    rows = []
    for i, ts in enumerate(stamps):
        r = {}
        for k, vals in series.items():
            v = vals[i] if i < len(vals) else None
            if k == "stage.stage" and isinstance(v, (int, float)) and isinstance(elev, (int, float)):
                r["stage_level"] = round(elev - v, 3)
            r[k] = v
        rows.append((datetime.fromtimestamp(ts, timezone.utc), r))
    return rows


PERIODS = dict(M2=12.4206, S2=12.0, N2=12.6583, K1=23.9345, O1=25.8193)  # hours
OFF_TIDE = [10.3, 11.1, 13.9, 15.1, 9.3, 16.5]  # periods no tide has: what the record holds there is noise


def tide_test(times, levels):
    """Is there a lunar tide in a record ([UTC time], [ft])? The record on an hourly grid, less its 25-hour
    running mean, fitted by least squares at five tidal periods and six that no tide has. Tidal when the M2
    amplitude is 0.04 ft or more, five times the off-tide median, and the tidal fit explains a fifth of the
    variance (every NOAA and USGS tidal gauge in Virginia passes; the lakes, swamps and rivers do not)."""
    import numpy as np
    ok = [i for i, v in enumerate(levels) if isinstance(v, (int, float))]
    t = np.array([times[i].timestamp() / 3600.0 for i in ok])
    v = np.array([levels[i] for i in ok], float)
    if len(v) < 150 or t.max() - t.min() < 96:
        return None
    o = np.argsort(t)
    t, v = t[o], v[o]
    g = np.arange(np.ceil(t.min()), np.floor(t.max()) + 1)
    y = np.interp(g, t, v)
    keep = np.interp(g, (t[1:] + t[:-1]) / 2, np.diff(t)) <= 3  # not inside a gap of over 3 hours
    if keep.sum() < 96:
        return None
    hp = (y - np.convolve(np.pad(y, 12, mode="edge"), np.ones(25) / 25, "valid"))[keep]
    per = list(PERIODS.values()) + OFF_TIDE
    A = [np.ones(keep.sum())]
    for p in per:
        A += [np.cos(2 * np.pi * g[keep] / p), np.sin(2 * np.pi * g[keep] / p)]
    A = np.array(A).T
    c = np.linalg.lstsq(A, hp, rcond=None)[0]
    amp = [float(np.hypot(c[1 + 2 * i], c[2 + 2 * i])) for i in range(len(per))]
    nt = 1 + 2 * len(PERIODS)
    explained = 1 - np.var(hp - A[:, :nt] @ c[:nt]) / max(np.var(hp), 1e-12)
    noise = max(float(np.median(amp[len(PERIODS):])), 1e-4)
    day = g[keep] // 24
    ranges = [float(np.ptp(y[keep][day == d])) for d in np.unique(day) if (day == d).sum() >= 20]
    return {"m2_ft": round(amp[0], 3), "m2_over_noise": round(amp[0] / noise, 1), "explained": round(float(explained), 2),
            "daily_range_ft": round(float(np.median(ranges)), 2) if ranges else None,
            "tidal": bool(amp[0] >= 0.04 and amp[0] / noise >= 5 and explained >= 0.2)}


def tidal_means(times, levels):
    """Mean high, low, higher high and lower low water and the mean level of a record ([UTC time], [ft]), for
    carrying a datum sheet over from a NOAA gauge by the difference of the two gauges' means over the same days.
    Readings that jump away from both neighbours and back (false readings) are left out first; high and low
    waters are the extremes of the hourly-smoothed six-minute record with three clear hours either side."""
    import numpy as np
    ok = [i for i, v in enumerate(levels) if isinstance(v, (int, float))]
    t = np.array([times[i].timestamp() / 3600.0 for i in ok])
    v = np.array([levels[i] for i in ok], float)
    if len(v) < 150:
        return None
    o = np.argsort(t)
    t, v = t[o], v[o]
    med = np.array([np.median(v[max(0, i - 4):i + 5]) for i in range(len(v))])
    false = np.abs(v - med) > 0.4
    out = {"jumps": int(false.sum())}
    if false.any():
        vals, counts = np.unique(np.round(v[false] * 20) / 20, return_counts=True)
        out["jump_level"], out["jump_level_n"] = float(vals[counts.argmax()]), int(counts.max())
    t, v = t[~false], v[~false]
    g = np.arange(np.ceil(t.min() * 10) / 10, t.max(), 0.1)
    y = np.interp(g, t, v)
    y[np.interp(g, (t[1:] + t[:-1]) / 2, np.diff(t)) > 1.0] = np.nan
    s = np.convolve(np.nan_to_num(y, nan=float(np.nanmean(y))), np.ones(11) / 11, "same")
    highs, lows, w = [], [], 30
    for i in range(w, len(s) - w):
        if np.isnan(y[i - w:i + w + 1]).any():
            continue
        seg = s[i - w:i + w + 1]
        if s[i] == seg.max():
            highs.append((g[i], float(y[i - 2:i + 3].max())))
        if s[i] == seg.min():
            lows.append((g[i], float(y[i - 2:i + 3].min())))
    if len(highs) < 6 or len(lows) < 6:
        return out

    def daily(marks, pick):
        days = {}
        for h, x in marks:
            days.setdefault(int(h // 24.84), []).append(x)
        two = [pick(x) for x in days.values() if len(x) >= 2]
        return round(float(np.mean(two)), 3) if two else None
    out.update(mhw=round(float(np.mean([x for _, x in highs])), 3), mlw=round(float(np.mean([x for _, x in lows])), 3),
               mhhw=daily(highs, max), mllw=daily(lows, min), msl=round(float(np.nanmean(y)), 3),
               n_high=len(highs), n_low=len(lows), low_floor=round(float(np.percentile([x for _, x in lows], 10)), 2),
               low_spread=round(float(np.std([x for _, x in lows])), 2), high_spread=round(float(np.std([x for _, x in highs])), 2))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--history", default="", help="regular expression: sites whose record to read")
    ap.add_argument("--days", type=int, default=60, help="days of record to ask for (shorter windows are tried if the feed does not answer)")
    ap.add_argument("--tide", default="", help="regular expression: stage sensors to test for a tide")
    ap.add_argument("--tide-days", type=int, default=30)
    ap.add_argument("--box", default="", help="west,south,east,north: only test sensors inside it")
    ap.add_argument("--out", default="vdem")
    ap.add_argument("--url", default="", help="the feed's address, instead of reading it from the map page")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    url = a.url or feed_url()
    box = [float(x) for x in a.box.split(",")] if a.box else None
    res = asyncio.run(read(url, a.history, a.days, a.tide, a.tide_days, box))
    feats = res["sites"]["features"]
    json.dump(res["sites"], open(os.path.join(a.out, "sites.json"), "w"))
    rows = [site_row(f) for f in feats]
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(a.out, "sites.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(feats)} sites on the map; reading categories: {list((res.get('categories') or {}).keys())}")
    print("SITES " + json.dumps(cols))
    for r in sorted(rows, key=lambda r: str(r.get("name"))):
        print("SITE " + json.dumps([r.get(c) for c in cols]))
    byid = {f["properties"]["id"]: f for f in feats}
    for sid, (days, data) in res["history"].items():
        f = byid[sid]
        hist = history_rows(f, data)
        name = site_row(f)["name"]
        print(f"HISTORY {sid} {name!r}: asked {days} days, {len(hist)} readings"
              + (f", {hist[0][0]:%Y-%m-%d %H:%MZ} to {hist[-1][0]:%Y-%m-%d %H:%MZ}" if hist else ""))
        keys = list(dict.fromkeys(k for _, r in hist for k in r))
        with open(os.path.join(a.out, f"history_{re.sub(r'[^A-Za-z0-9_-]', '_', str(sid))}.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["date_time_z"] + keys)
            for t, r in hist:
                w.writerow([t.strftime("%Y-%m-%dT%H:%M:%SZ")] + [r.get(k) for k in keys])
        # the log keeps each day's lowest, mean and highest level, and every reading of the level
        lv = "stage_level" if "stage_level" in keys else (keys[0] if keys else None)
        days_seen = {}
        for t, r in hist:
            if isinstance(r.get(lv), (int, float)):
                days_seen.setdefault(t.strftime("%Y-%m-%d"), []).append((t, r[lv]))
        for d, v in sorted(days_seen.items()):
            x = [y for _, y in v]
            print(f"DAY {sid} {d} n={len(x)} min={min(x):.2f} mean={sum(x) / len(x):.2f} max={max(x):.2f} ({lv})")
        for d, v in sorted(days_seen.items()):
            print(f"LEVELS {sid} {d} " + " ".join(f"{t:%H%M}:{y:g}" for t, y in v))
    tides = []
    for sid, data in res["tide"].items():
        f = byid[sid]
        row = {k: v for k, v in site_row(f).items() if k in ("id", "name", "owner", "county", "lat", "lon", "stage_frame", "stage_mllw", "sensor_elev")}
        hist = [(t, r["stage_level"]) for t, r in history_rows(f, data) if isinstance(r.get("stage_level"), (int, float))]
        row["n"] = len(hist)
        if hist:
            x = [y for _, y in hist]
            row.update(first=f"{hist[0][0]:%Y-%m-%dT%H:%MZ}", last=f"{hist[-1][0]:%Y-%m-%dT%H:%MZ}",
                       min=round(min(x), 2), mean=round(sum(x) / len(x), 2), max=round(max(x), 2))
            row.update(tide_test([t for t, _ in hist], x) or {})
            row.update(tidal_means([t for t, _ in hist], x) or {})
        tides.append(row)
        print("TIDE " + json.dumps(row))
    if tides:
        cols = list(dict.fromkeys(k for r in tides for k in r))
        with open(os.path.join(a.out, "tide.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(tides)
        print(f"{sum(1 for r in tides if r.get('tidal'))} of {len(tides)} stage sensors tested show a tide")
    return 0


if __name__ == "__main__":
    sys.exit(main())
