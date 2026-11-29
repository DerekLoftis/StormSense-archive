"""List the sensors on VDEM's Virginia Flood Monitoring System map (https://vdem.greenstream.io) and
print the record of the ones asked for.

The map page gets its sensors over a WebSocket, its own public feed with no key: {"action": "init"} is
answered with every site as GeoJSON (base64 of zlib), {"action": "history", "siteID": id, "hours": n}
with one site's readings. A stage sensor reports the distance down to the water, so the level is the
sensor's elevation minus the reading, as the page itself draws it. Run on GitHub Actions
(.github/workflows/vdem-sites.yml): a Claude session's network carries no WebSockets.

    python tools/vdem_sites.py [--history "ragged island|chincoteague"] [--days 60] [--out vdem]

Writes sites.csv, sites.json and history_<id>.csv to --out and prints them, compactly, to the log.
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
                row["sensor_elev"] = d.get("sensorElev")
                if isinstance(latest, (int, float)) and isinstance(d.get("sensorElev"), (int, float)):
                    row["stage_level"] = round(d["sensorElev"] - latest, 3)
                for k in ("latestTime", "latestTimestamp", "timestamp", "lastUpdated", "datum", "units"):
                    if k in d:
                        row[f"stage_{k}"] = d[k]
            sensors.append(f"{cat}.{typ}={latest}")
    row["sensors"] = "; ".join(sensors)
    return row


async def read(url, pattern, days, tries=(None, 30, 7)):
    import websockets
    out = {"sites": None, "history": {}}
    async with websockets.connect(url, max_size=None, open_timeout=60, user_agent_header=AGENT) as ws:
        await ws.send(json.dumps({"action": "init"}))
        while out["sites"] is None:
            m = json.loads(await asyncio.wait_for(ws.recv(), 120))
            if m.get("action") != "init":
                print("message before the list:", str(m)[:300])
                continue
            gj = m["geoJson"]
            feats = gj["features"]
            gj["features"] = unpack(feats) if isinstance(feats, str) else feats
            out["sites"], out["categories"] = gj, m.get("readingCategories")
        want = [f for f in out["sites"]["features"]
                if pattern and re.search(pattern, json.dumps({k: v for k, v in (f.get("properties") or {}).items() if k != "devices"}), re.I)]
        for f in want:
            sid = f["properties"]["id"]
            for d in [days if t is None else t for t in tries]:
                await ws.send(json.dumps({"action": "history", "siteID": sid, "hours": 24 * d}))
                try:
                    while True:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 90))
                        if m.get("action") == "history" and m.get("id") == sid:
                            g = m["graphData"]
                            out["history"][sid] = (d, unpack(g) if isinstance(g, str) else g)
                            break
                        print("other message:", str(m)[:300])
                except asyncio.TimeoutError:
                    print(f"no history for {sid} over {d} days within 90 s")
                    continue
                break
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--history", default="", help="regular expression: sites whose record to read")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--out", default="vdem")
    ap.add_argument("--url", default="", help="the feed's address, instead of reading it from the map page")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    url = a.url or feed_url()
    res = asyncio.run(read(url, a.history, a.days))
    feats = res["sites"]["features"]
    json.dump(res["sites"], open(os.path.join(a.out, "sites.json"), "w"))
    rows = [site_row(f) for f in feats]
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(a.out, "sites.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(feats)} sites on the map; reading categories: {list((res.get('categories') or {}).keys())}")
    if feats:
        print("first site, as sent:", json.dumps(feats[0])[:3000])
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
        print("site, as sent:", json.dumps(f)[:4000])
        keys = list(dict.fromkeys(k for _, r in hist for k in r))
        with open(os.path.join(a.out, f"history_{re.sub(r'[^A-Za-z0-9_-]', '_', str(sid))}.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["date_time_z"] + keys)
            for t, r in hist:
                w.writerow([t.strftime("%Y-%m-%dT%H:%M:%SZ")] + [r.get(k) for k in keys])
        # the log keeps each day's lowest, mean and highest level, and the last day in full
        lv = "stage_level" if "stage_level" in keys else (keys[0] if keys else None)
        days_seen = {}
        for t, r in hist:
            if isinstance(r.get(lv), (int, float)):
                days_seen.setdefault(t.strftime("%Y-%m-%d"), []).append(r[lv])
        for d, v in sorted(days_seen.items()):
            print(f"DAY {sid} {d} n={len(v)} min={min(v):.2f} mean={sum(v) / len(v):.2f} max={max(v):.2f} ({lv})")
        for t, r in hist[-240:]:
            print(f"READING {sid} {t:%Y-%m-%dT%H:%MZ} {json.dumps(r)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
