"""The quarterly search for water level sensors in Virginia that StormSense does not have (Derek, 2026-11-29:
at the start of November, February, May and August, search NWPS, USGS water data and VDEM's map for new ones).

Three lists are read: every NWS NWPS gauge in Virginia and DC, every active USGS site in Virginia with a water
level, and every site with a water level sensor on VDEM's map (sites.json as tools/vdem_sites.py wrote it).
Each is compared with tools/sensor_snapshot.json, the lists as they stood at the last search, and with
stations.csv. A gauge that was not there before is printed as a NEW line with its nearest StormSense station
and, east of 77.9 W, a tide test of its last 30 days (the same test as tools/vdem_sites.py); one that has left
a list is a GONE line. SNAPSHOT is the lists as they stand now: commit it as tools/sensor_snapshot.json once
the new gauges have been looked at.

    python tools/sensor_search.py [--vdem vdem/sites.json] [--out search] [--snapshot tools/sensor_snapshot.json]

Runs on GitHub Actions (.github/workflows/vdem-sites.yml, on the 1st of those months) after the map's list.
"""
import argparse
import csv
import io
import json
import math
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
AGENT = {"User-Agent": "StormSense (VIMS)"}
NWPS = "https://api.water.noaa.gov/nwps/v1/gauges?bbox.xmin=-83.7&bbox.ymin=36.5&bbox.xmax=-75.2&bbox.ymax=39.5&srid=EPSG_4326"
NWPS_OBS = "https://api.water.noaa.gov/nwps/v1/gauges/{id}/stageflow/observed"
LEVELS = ["62620", "00065", "63160", "62614", "62615"]  # USGS water level parameters (tidal elevation, gage height, ...)
USGS = ("https://waterservices.usgs.gov/nwis/site/?format=rdb&stateCd=va&seriesCatalogOutput=true&siteStatus=active"
        "&hasDataTypeCd=iv&outputDataTypeCd=iv&parameterCd=" + ",".join(LEVELS))
USGS_OBS = "https://waterservices.usgs.gov/nwis/iv/?format=json&sites={id}&parameterCd={pc}&period=P30D"
TIDAL_EAST = -77.9   # no tide west of here: a new gauge there is listed, not tested


def get(url, tries=3, timeout=120):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=timeout).read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))


def nwps(raw):
    """{lid: {name, lat, lon}} of the NWPS gauges in Virginia and DC."""
    out = {}
    for g in json.loads(raw).get("gauges") or []:
        if ((g.get("state") or {}).get("abbreviation") or "") in ("VA", "DC"):
            out[g["lid"].upper()] = {"name": g.get("name") or "", "lat": g.get("latitude"), "lon": g.get("longitude")}
    return out


def usgs(text):
    """{site: {name, lat, lon, type, parameters, since}} of the USGS sites with a water level (no wells)."""
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    out = {}
    if len(lines) < 3:
        return out
    for r in csv.DictReader(io.StringIO("\n".join([lines[0]] + lines[2:])), delimiter="\t"):
        if r.get("parm_cd") not in LEVELS or (r.get("site_tp_cd") or "").startswith("GW"):
            continue
        try:
            lat, lon = float(r["dec_lat_va"]), float(r["dec_long_va"])
        except (TypeError, ValueError):
            continue
        s = out.setdefault(r["site_no"], {"name": r["station_nm"], "lat": lat, "lon": lon, "type": r["site_tp_cd"],
                                          "parameters": [], "since": r["begin_date"]})
        s["parameters"].append(r["parm_cd"])
        s["since"] = min(s["since"], r["begin_date"])
    return out


def vfms(doc):
    """{site id: {name, lat, lon, owner}} of the sites with a water level sensor on VDEM's map."""
    out = {}
    for f in doc.get("features") or []:
        p = f.get("properties") or {}
        if not isinstance((((p.get("devices") or {}).get("stage") or {}).get("stage")), dict):
            continue
        xy = ((f.get("geometry") or {}).get("coordinates") or [None, None])[:2]
        out[p["id"]] = {"name": p.get("title") or p.get("name") or "", "lat": xy[1], "lon": xy[0], "owner": p.get("owner") or ""}
    return out


def in_stormsense(table):
    """{(list, id): station} for every gauge stations.csv already reads or names."""
    have = {}
    for st, r in table.items():
        if r.get("nws_lid"):
            have["nwps", r["nws_lid"].upper()] = st
        for src, sid in r["chain"]:
            if src == "nwps":
                have["nwps", sid.upper()] = st
            elif src == "nwis":
                have["usgs", sid.partition("/")[0]] = st
            elif src == "vdem":
                have["vfms", sid if sid.startswith("SITE#") else "SITE#" + sid] = st
    return have


def nearest(table, lat, lon):
    best = (None, None)
    for st, r in table.items():
        if r.get("lat_f") is None or r.get("lon_f") is None or lat is None or lon is None:
            continue
        d = 6371 * math.hypot(math.radians(lon - r["lon_f"]) * math.cos(math.radians(lat)), math.radians(lat - r["lat_f"]))
        if best[1] is None or d < best[1]:
            best = (st, round(d, 2))
    return best


def compare(now, before, table):
    """(new rows, gone rows): what each list holds now against the snapshot `before`."""
    have = in_stormsense(table)
    new, gone = [], []
    for kind in ("nwps", "usgs", "vfms"):
        old = before.get(kind) or {}
        for gid, g in sorted((now.get(kind) or {}).items()):
            if gid in old:
                continue
            st, km = nearest(table, g.get("lat"), g.get("lon"))
            new.append({"list": kind, "id": gid, **g, "stormsense": have.get((kind, gid), ""), "nearest": st, "km": km})
        if kind in now:  # a list that could not be read loses nothing
            gone += [{"list": kind, "id": gid, "name": name} for gid, name in sorted(old.items()) if gid not in now[kind]]
    return new, gone


def series(kind, row):
    """([UTC time], [ft]) of a new NWPS or USGS gauge's last 30 days."""
    from stormsense import obs
    if kind == "nwps":
        pts = [(obs.utc(d["validTime"]), float(d["primary"])) for d in json.loads(get(NWPS_OBS.format(id=row["id"]))).get("data") or []
               if d.get("primary") is not None and float(d["primary"]) > -900]
        pts.sort()
        return [p[0] for p in pts], [p[1] for p in pts]
    pc = next(c for c in LEVELS if c in row["parameters"])
    t, v = obs.parse_nwis(get(USGS_OBS.format(id=row["id"], pc=pc)), pc)
    return list(t), [float(x) for x in v]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--vdem", default="", help="sites.json from tools/vdem_sites.py (left out: the map is not compared)")
    ap.add_argument("--snapshot", default=os.path.join(HERE, "sensor_snapshot.json"))
    ap.add_argument("--out", default="search")
    a = ap.parse_args(argv)
    from stormsense import stations
    import vdem_sites
    table = stations.load()
    before = json.load(open(a.snapshot)) if os.path.exists(a.snapshot) else {}
    now = {}
    for kind, read in (("nwps", lambda: nwps(get(NWPS))), ("usgs", lambda: usgs(get(USGS).decode("utf-8", "replace"))),
                       ("vfms", lambda: vfms(json.load(open(a.vdem))) if a.vdem else None)):
        try:
            got = read()
            if got is not None:
                now[kind] = got
                print(f"{kind}: {len(got)} gauges now, {len(before.get(kind) or {})} at the last search ({before.get('taken', 'none')})")
        except Exception as e:
            print(f"{kind}: could not be read ({type(e).__name__} {e})")
    new, gone = compare(now, before, table)
    for r in new:
        if not before:  # the first search of all: everything is new, nothing is tested
            continue
        if r["list"] != "vfms" and r.get("lon") is not None and r["lon"] > TIDAL_EAST:  # the map's sensors are tested by vdem_sites.py
            try:
                t, v = series(r["list"], r)
                r["readings"] = len(v)
                r.update(vdem_sites.tide_test(t, v) or {})
            except Exception as e:
                r["error"] = f"{type(e).__name__} {e}"[:120]
        print("NEW " + json.dumps(r))
    for r in gone:
        print("GONE " + json.dumps(r))
    print(f"{len(new)} new, {len(gone)} gone; {sum(1 for r in new if r.get('tidal'))} new NWPS or USGS gauges show a tide; "
          f"{sum(1 for r in new if not r['stormsense'])} of the new ones are not in StormSense")
    snap = {"taken": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            **{k: {gid: g["name"] for gid, g in sorted(now[k].items())} if k in now else (before.get(k) or {}) for k in ("nwps", "usgs", "vfms")}}
    os.makedirs(a.out, exist_ok=True)
    json.dump(snap, open(os.path.join(a.out, "sensor_snapshot.json"), "w"), indent=0, sort_keys=True)
    json.dump({"new": new, "gone": gone}, open(os.path.join(a.out, "changes.json"), "w"), indent=1)
    print("SNAPSHOT " + json.dumps(snap, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
