"""The hosted layers of the ArcGIS Online inundation map, written from the built inundation site (inundation.site):

    python -m inundation.agol.feeds --site site/inundation --out agol [--base https://.../inundation/] [--no-reference]

Writes <out>/forecast.gdb (gauges, gauge levels, flagged roads and buildings, counts: every run) and, unless
--no-reference, <out>/reference.gdb (localities, gauge boundaries, every road and building the water can reach by
10 ft with the levels that flood them, storm drains: only when it changed, which <out>/reference.json's `hash`
tells push.py). Fields and labels: schema.py.

Everything follows the pages' own rules (status.py, templates/*.html): a road piece is ponded once the gauge's level
reaches it (`connect`) and stands 0.25 ft over its ground, flooded once more than 0.5 ft; a building is flooded once
more than 0.5 ft stands over the ground at it. Road pieces (5 m) are joined into segments along each road where
they follow the same gauge and flood within the same 0.1 ft (so a segment's levels are its pieces' to 0.05 ft).

Times: the site's levels.json grid (6 minutes, from 24 hours before the forecast; before each gauge's forecast its
readings, outages filled by its tide). "Now" is the time of the run (levels.json made_utc), "last reading" each
gauge's own newest reading, "forecast peak" each gauge's highest forecast water (not one time for all, as on the
pages). A flagged road or building has one row per time it goes under (part 1, 2, ...), with t_start and t_end, so
a map's time slider shows it while it is under water; part 1 carries the states for the views.
"""
import argparse
import base64
import csv
import hashlib
import json
import os
import re
import shutil

import numpy as np

from . import schema

PONDED, FLOODED = 25, 50          # hundredths of a ft
BIN = 10                          # segments: levels joined within 0.1 ft
M_FT = 0.3048
M_PER_MILE = 1609.344
NO_LEVEL = 32767
COUNT_EVERY = 5                   # counts every 5 grid steps (30 minutes)
LEVELS_EVERY = 10                 # gauge levels every hour


def b(s, dtype):
    return np.frombuffer(base64.b64decode(s), dtype)


def load(path):
    with open(path) as fh:
        return json.load(fh)


def ev_field(eid):
    return (schema.EV_PREFIX + re.sub(r"[^a-z0-9]+", "_", eid.lower()))[:31].rstrip("_")


def to_time(t0, step_min, i):
    return np.datetime64(t0.replace("Z", ""), "ms") + (np.asarray(i, np.int64) * int(round(step_min * 60000))).astype("timedelta64[ms]")


def iso(s):
    if not s:
        return np.datetime64("NaT", "ms")
    return np.datetime64(str(s).replace("Z", "").replace(" UTC", "").replace(" ", "T")[:19], "ms")


def category(fl, v):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "na"
    fl = fl or {}
    c = "open" if fl.get("action") is None and fl.get("minor") is None else "none"
    for k in ("action", "minor", "moderate", "major"):
        if fl.get(k) is not None and v >= fl[k]:
            c = k
    return c


# ---------------------------------------------------------------- the site's pieces, decoded

class Area:
    """One locality's static.json, decoded: segments (joined road pieces) and buildings in lon/lat."""

    def __init__(self, site, row):
        from pyproj import Transformer
        self.name, self.title, self.row = row["name"], row["title"], row
        d = os.path.join(site, self.name)
        self.dir = d
        st = load(os.path.join(d, "static.json"))
        self.st = st
        self.stations = [s["id"] for s in st["stations"]]
        inv = Transformer.from_crs(st["epsg"], 4326, always_xy=True).transform
        u, x0, yt = st["unit_m"], st["x0"], st["ytop"]
        self.lonlat = lambda ux, uy: inv(x0 + np.asarray(ux, float) * u, yt - np.asarray(uy, float) * u)
        self._segments()
        self._buildings()

    def _segments(self):
        """The road pieces, in order along each road (static.json keeps only those the water reaches by 10 ft)."""
        P, R = self.st["pieces"], self.st["roads"]
        n = P["n"]
        xy = b(P["xy"], "<u2").reshape(-1, 4).astype(np.int64)
        g, c = b(P["ground"], "<i2").astype(np.int64), b(P["connect"], "<i2").astype(np.int64)
        sta = b(P["station"], "u1")
        road = b(P["road"], "<u4" if P.get("road_bytes") == 4 else "<u2").astype(np.int64)
        ln = b(P["len"], "<u2") / 100.0
        pid = b(P["id"], "<u4").astype(np.int64)
        via = b(P["via"], "u1") if "via" in P else np.zeros(n, np.uint8)
        o = np.lexsort((pid, road))
        xy, g, c, sta, road, ln, pid, via = (a[o] for a in (xy, g, c, sta, road, ln, pid, via))
        brk = np.ones(n, bool)              # where one piece does not continue the last
        if n > 1:
            brk[1:] = ((road[1:] != road[:-1]) | (sta[1:] != sta[:-1]) | (pid[1:] != pid[:-1] + 1)
                       | (xy[1:, 0] != xy[:-1, 2]) | (xy[1:, 1] != xy[:-1, 3]))
        names, name_of = R["names"], b(R["name_of"], "<u2")
        lon0, lat0 = self.lonlat(xy[:, 0], xy[:, 1])
        lon1, lat1 = self.lonlat(xy[:, 2], xy[:, 3])
        self.pc = {"brk": brk, "sta": sta, "station": np.array(self.stations, object)[sta] if n else np.zeros(0, object),
                   "street": np.array([names[name_of[r]] if r < len(name_of) else "" for r in road], object),
                   "len": ln, "ground": g, "connect": c, "pond": np.maximum(c, g + PONDED), "flood": np.maximum(c, g + FLOODED), "via": via,
                   "lon0": lon0, "lat0": lat0, "lon1": lon1, "lat1": lat1, "n": n}

    def segments(self, key):
        """Pieces joined into segments wherever `key` (one int per piece; -1 leaves the piece out) does not change
        and the pieces continue one another. Returns (first piece of each segment, segment lists)."""
        P = self.pc
        key = np.asarray(key, np.int64)
        keep = key >= 0
        brk = P["brk"].copy()
        brk[1:] |= key[1:] != key[:-1]
        brk |= ~keep                                   # a left-out piece ends the segment before it
        cut = np.flatnonzero(brk)
        stop = np.append(cut[1:], P["n"])
        k = keep[cut]
        start, ends = cut[k], stop[k]
        geom = [np.column_stack([np.append(P["lon0"][s:e], P["lon1"][e - 1]), np.append(P["lat0"][s:e], P["lat1"][e - 1])])
                for s, e in zip(start, ends)]
        return start, {"length_m": np.array([P["len"][s:e].sum() for s, e in zip(start, ends)]),
                       "ground": np.array([P["ground"][s:e].min() for s, e in zip(start, ends)], np.int64),
                       "via": np.array([P["via"][s:e].max() for s, e in zip(start, ends)]),
                       "geom": geom, "pieces": [(s, e) for s, e in zip(start, ends)]}

    def _buildings(self):
        B = self.st["buildings"]
        n = B["n"]
        cnt = b(B["count"], "u1").astype(np.int64)
        xy = b(B["xy"], "<u2").reshape(-1, 2)
        lon, lat = self.lonlat(xy[:, 0], xy[:, 1])
        starts = np.concatenate([[0], np.cumsum(cnt)])
        g, c = b(B["ground"], "<i2").astype(np.int64), b(B["connect"], "<i2").astype(np.int64)
        sta = b(B["station"], "u1")
        self.bld = {"id": b(B["id"], "<u4").astype(np.int64), "station": np.array([self.stations[s] for s in sta], object),
                    "ground": g, "connect": c, "flood": np.maximum(c, g + FLOODED), "via": b(B["via"], "u1") if "via" in B else np.zeros(n, np.uint8),
                    "geom": [np.column_stack([lon[s:e], lat[s:e]]) for s, e in zip(starts[:-1], starts[1:])]}
        area = np.zeros(n)
        for i, r in enumerate(self.bld["geom"]):
            if len(r) >= 3:   # m² from the page units (half a meter or a meter each)
                q = xy[starts[i]:starts[i + 1]].astype(float) * self.st["unit_m"]
                area[i] = 0.5 * abs(np.dot(q[:, 0], np.roll(q[:, 1], 1)) - np.dot(q[:, 1], np.roll(q[:, 0], 1)))
        self.bld["area_m2"] = area
        V = self.st.get("values")
        if V and "year" in B:
            zhvi, uses = V.get("zhvi", []), V.get("uses", [])
            zi, ui = b(B["zip"], "u1"), b(B["use"], "u1")
            yr = b(B["year"], "<u2").astype(float)
            self.bld.update(
                year=np.where(yr > 0, yr, np.nan), vtotal=np.where(b(B["vtotal"], "<u4") > 0, b(B["vtotal"], "<u4"), np.nan).astype(float),
                vbldg=np.where(b(B["vbldg"], "<u4") > 0, b(B["vbldg"], "<u4"), np.nan).astype(float), res=b(B["res"], "u1"),
                ffh=b(B["ffh"], "u1") / 10.0, ec=b(B["ec"], "u1"),
                zhvi=np.array([zhvi[z] if z < len(zhvi) and zhvi[z] is not None else np.nan for z in zi], float),
                use=np.array([uses[u] if u < len(uses) else "" for u in ui], object))

    def events(self):
        path = os.path.join(self.dir, "events.json")
        return load(path).get("events", []) if os.path.exists(path) else []


# ---------------------------------------------------------------- per-gauge series

class Levels:
    """The site's levels.json: every gauge's level on the 6-minute grid (ft NAVD88), in hundredths for the tests."""

    def __init__(self, site):
        lv = load(os.path.join(site, "levels.json"))
        self.lv, self.t0, self.step, self.n = lv, lv["t0"], float(lv["step_min"]), int(lv["n"])
        made = np.datetime64(lv["made_utc"].replace("Z", ""), "ms")
        self.now_i = int(np.clip(np.round((made - iso(self.t0)) / np.timedelta64(int(self.step * 60000), "ms")), 0, self.n - 1))
        self.st = lv["stations"]

    def arr(self, sid, key="f"):
        s = self.st.get(sid)
        if not s or s.get(key) is None:
            return None
        return np.array([np.nan if v is None else v for v in s[key]], float)

    def peak(self, sid, key="f"):
        a = self.arr(sid, key)
        if a is None:
            return None, None
        fi = int(self.st[sid].get("fi") or 0)
        seg = a[fi:]
        if not np.isfinite(seg).any():
            return None, None
        k = int(np.nanargmax(seg)) + fi
        return float(a[k]), k

    def time(self, i):
        return to_time(self.t0, self.step, i)


def state_at(level_h, ground, pond, flood):
    """0 dry, 1 ponded, 2 flooded at a level in hundredths (nan: no level)."""
    if level_h is None or not np.isfinite(level_h):
        return np.zeros(len(ground), np.int8), np.zeros(len(ground))
    reach = level_h >= np.minimum(pond, flood)
    d = np.where(reach, np.maximum(level_h - ground, 0), 0).astype(float)
    s = np.where((level_h > flood) & reach, 2, np.where((level_h >= pond) & reach, 1, 0)).astype(np.int8)
    return s, d / 100.0


def step25(ground, connect):
    """The lowest Scenario levels (0.25 ft steps, hundredths) at which a feature is ponded and flooded, as status.py
    has it: reached (level >= connect) with at least 0.25 ft, or more than 0.5 ft, of water over the ground."""
    c = np.ceil(np.asarray(connect) / 25.0) * 25
    return (np.maximum(c, np.ceil((np.asarray(ground) + PONDED) / 25.0) * 25).astype(np.int64),
            np.maximum(c, np.floor((np.asarray(ground) + FLOODED) / 25.0) * 25 + 25).astype(np.int64))


def runs(series_h, pond, flood):
    """[(i0, i1, max state, max depth over flood level)] where the series stands at or over `pond` (hundredths)."""
    ok = np.isfinite(series_h) & (series_h >= pond)
    if not ok.any():
        return []
    e = np.diff(np.concatenate([[0], ok.astype(np.int8), [0]]))
    out = []
    for i0, i1 in zip(np.flatnonzero(e == 1), np.flatnonzero(e == -1) - 1):
        mx = np.nanmax(series_h[i0:i1 + 1])
        out.append((int(i0), int(i1), 2 if mx > flood else 1, float(mx)))
    return out


# ---------------------------------------------------------------- the forecast service

def forecast(site, out, base="", areas=None, log=print):
    L = Levels(site)
    A = load(os.path.join(site, "areas.json"))
    areas = areas or [Area(site, a) for a in A["areas"]]
    gst = A["stations"]
    rows = {"gauges": [], "levels": [], "roads": [], "buildings": [], "counts": []}
    geoms = {"gauges": [], "levels": [], "roads": [], "buildings": []}

    # gauges and their levels; Sewells Point first, so that it is object id 1, the gauge the app opens on
    for sid, g in sorted(gst.items(), key=lambda kv: (kv[0] != schema.DEFAULT_GAUGE, kv[0])):
        s = L.st.get(sid, {})
        fl = s.get("flood_levels_ft") or {}
        mllw = g.get("mllw")
        f = L.arr(sid)
        now = None if f is None or not np.isfinite(f[L.now_i]) else float(f[L.now_i])
        pk, pi = L.peak(sid)
        p90, _ = L.peak(sid, "p90")
        obs = s.get("obs_ft")
        c_peak = category(fl, pk)
        flag = s.get("flagged") or g.get("flagged")
        flag_text = (flag.get("message") or "Flagged sensor") if isinstance(flag, dict) else ("Flagged sensor" if flag else "")
        cats = {"cat_obs": category(fl, obs), "cat_now": category(fl, now), "cat_peak": c_peak}
        if flag_text:
            cats = dict.fromkeys(cats, "flagged")
            c_peak = "flagged"
        rows["gauges"].append(dict(
            station=sid, name=g.get("name"), noaa=int(bool(g.get("noaa"))), used=int(bool(g.get("used"))), mllw_ft=mllw,
            obs_ft=obs, obs_time=iso(s.get("obs_time")), now_ft=now, peak_ft=pk, peak_time=L.time(pi) if pi is not None else iso(None),
            peak_p90_ft=p90, **cats, cat_peak_rank=schema.CAT_RANK[c_peak], flag=flag_text,
            action_ft=fl.get("action"), minor_ft=fl.get("minor"), moderate_ft=fl.get("moderate"), major_ft=fl.get("major"),
            estimated=", ".join(s.get("flood_levels_estimated") or []), follows=s.get("follows") or "", updated=s.get("updated") or "",
            guidance=s.get("guidance") or "", plot_url=f"{base}index.html?plot=1&gauge={sid}" if base else "",
            chart_url=f"https://derekloftis.github.io/StormSense-latest/{sid}_fore72_NAVD.html"))
        geoms["gauges"].append(("Point", g["lon"], g["lat"]))
        if f is None:
            continue
        o = L.arr(sid, "o")
        p10, p90a = L.arr(sid, "p10"), L.arr(sid, "p90")
        fi = int(s.get("fi") or 0)
        for i in range(0, L.n, LEVELS_EVERY):
            v = f[i]
            if not np.isfinite(v):
                continue
            off = mllw if mllw is not None else np.nan
            rows["levels"].append(dict(
                station=sid, time=L.time(i), observed=int(i < fi), level_ft=round(v, 2), level_mllw_ft=round(v + off, 2),
                level_m=round(v * M_FT, 3), level_mllw_m=round((v + off) * M_FT, 3),
                p10_ft=None if p10 is None or i < fi or not np.isfinite(p10[i]) else round(p10[i], 2),
                p90_ft=None if p90a is None or i < fi or not np.isfinite(p90a[i]) else round(p90a[i], 2),
                cat="flagged" if flag_text else category(fl, v)))
            geoms["levels"].append(("Point", g["lon"], g["lat"]))

    # flagged roads and buildings
    def series(sid):
        a = L.arr(sid)
        return None if a is None else np.round(a * 100)

    def evaluate(sid, ground, pond, flood):
        """states and depths at now / peak / last reading / high peak, and the runs per distinct (pond, flood)."""
        s = L.st.get(sid)
        if not s:
            return None
        ser = series(sid)
        pk, pi = L.peak(sid)
        p9, _ = L.peak(sid, "p90")
        obs = s.get("obs_ft")
        res = {}
        for k, v in (("now", None if ser is None else ser[L.now_i]), ("peak", None if pk is None else round(pk * 100)),
                     ("obs", None if obs is None else round(obs * 100)), ("p90", None if p9 is None else round(p9 * 100))):
            res["state_" + k], res["depth_" + k] = state_at(v, ground, pond, flood)
        res["level_peak_ft"], res["peak_time"] = pk, (L.time(pi) if pi is not None else iso(None))
        res["ser"] = ser
        # chance of reaching the flooded level: the pages' normal spread between the low and high forecasts
        p1, _ = L.peak(sid, "p10")
        if pk is not None and p9 is not None and p1 is not None:
            sd = max((p9 - p1) / 2.5631, 0.02)
            from math import erf, sqrt
            z = ((flood / 100.0) - pk) / sd
            res["chance"] = np.array([1 - 0.5 * (1 + erf(q / sqrt(2))) for q in z])
        else:
            res["chance"] = np.zeros(len(ground))
        return res

    step_h = L.step / 60.0
    order = [r["name"] for r in A["areas"]]
    for a in areas:
        ai = order.index(a.name)
        for kind in ("roads", "buildings"):
            if kind == "roads":
                P = a.pc
                sta, ground, pond, flood, via = P["station"], P["ground"], P["pond"], P["flood"], P["via"]
            else:
                P = a.bld
                sta, ground, pond, flood, via = P["station"], P["ground"], P["flood"], P["flood"], P["via"]
            n = len(sta)
            res = {}                 # per feature: its row without the per-flood fields, and its floods
            for sid in sorted(set(sta)):
                m = np.flatnonzero(sta == sid)
                ev = evaluate(sid, ground[m], pond[m], flood[m])
                if ev is None:
                    continue
                ser, cache = ev["ser"], {}
                for j, k in enumerate(m):
                    key = (int(pond[k]), int(flood[k]))
                    if key not in cache:
                        rr = runs(ser, *key) if ser is not None else []
                        cache[key] = [r for r in rr if r[2] == 2] if kind == "buildings" else rr
                    rr = cache[key]
                    st4 = tuple(int(ev["state_" + w][j]) for w in ("now", "peak", "obs", "p90"))
                    if not rr and not any(st4):
                        continue
                    fl_runs = [r for r in rr if r[2] == 2]
                    row = dict(locality=a.title, station=sid, mllw_ft=L.st.get(sid, {}).get("mllw"), flood_at_ft=flood[k] / 100.0, level_peak_ft=ev["level_peak_ft"],
                               peak_time=ev["peak_time"], chance=round(float(ev["chance"][j]), 3),
                               hours_flooded=round(sum(r[1] - r[0] + 1 for r in fl_runs) * step_h, 1),
                               first_flooded=L.time(fl_runs[0][0]) if fl_runs else iso(None),
                               last_flooded=L.time(fl_runs[-1][1]) if fl_runs else iso(None))
                    for w, v in zip(("now", "peak", "obs", "p90"), st4):
                        row["state_" + w] = v
                        row["depth_" + w + "_ft"] = round(float(ev["depth_" + w][j]), 2)
                    res[int(k)] = (row, [(r[0], r[1], r[2]) for r in rr], [r[3] for r in rr], (sid, key[0] if kind == "roads" else 0, key[1], st4, tuple((r[0], r[1], r[2]) for r in rr)))
            if kind == "roads":
                # pieces that go under together, at the same times and in the same states, are one segment
                sig, key = {}, np.full(n, -1, np.int64)
                for k, (_, _, _, sg) in res.items():
                    key[k] = sig.setdefault(sg[0:1] + sg[3:], len(sig))
                starts, seg = a.segments(key)
                feats = []
                for q, (s0, e0) in enumerate(seg["pieces"]):
                    row, rr, mx, _ = res[int(s0)]
                    row = dict(row)
                    members = [res[int(t)] for t in range(s0, e0)]
                    for w in ("now", "peak", "obs", "p90"):
                        row["depth_" + w + "_ft"] = max(mm[0]["depth_" + w + "_ft"] for mm in members)
                    row["chance"] = max(mm[0]["chance"] for mm in members)
                    row.update(seg=ai * 1000000 + int(s0), street=P["street"][s0], length_m=round(float(seg["length_m"][q]), 1),
                               ground_ft=seg["ground"][q] / 100.0, pond_at_ft=min(P["pond"][s0:e0]) / 100.0,
                               flood_at_ft=min(P["flood"][s0:e0]) / 100.0, via_pipes=int(seg["via"][q]))
                    mx = [max(mm[2][z] for mm in members) for z in range(len(rr))]
                    feats.append((row, rr, mx, seg["ground"][q], ("LineString", seg["geom"][q])))
            else:
                feats = []
                for k, (row, rr, mx, _) in sorted(res.items()):
                    row = dict(row, bldg=int(P["id"][k]), area_m2=round(float(P["area_m2"][k]), 1), ground_ft=ground[k] / 100.0,
                               via_pipes=int(via[k]), outline="")
                    if "year" in P:
                        row.update(use=P["use"][k], residential=int(P["res"][k]), year_built=None if not np.isfinite(P["year"][k]) else int(P["year"][k]),
                                   assessed_total_usd=_num(P["vtotal"][k]), assessed_building_usd=_num(P["vbldg"][k]),
                                   zillow_zip_usd=_num(P["zhvi"][k]), first_floor_ft=float(P["ffh"][k]),
                                   first_floor_source="elevation certificate" if P["ec"][k] else "assumed")
                    feats.append((row, rr, mx, ground[k], ("Polygon", P["geom"][k])))
            for row, rr, mx, g0, geom in feats:
                for p_, r in enumerate(rr or [None], 1):
                    out_row = dict(row, part=p_)
                    if r is None:
                        out_row.update(t_start=iso(None), t_end=iso(None), state=0, depth_max_ft=0.0)
                    else:
                        out_row.update(t_start=L.time(r[0]), t_end=L.time(r[1]), state=r[2], depth_max_ft=round(max(mx[p_ - 1] - g0, 0) / 100.0, 2))
                    rows[kind].append(out_row)
                    geoms[kind].append(geom)
        log(f"{a.name}: {len(a.pc['station'])} road pieces, {len(a.bld['station'])} buildings")
    _damage(site, areas, rows["buildings"])

    # counts, as the map of all localities counts them (areas.json curves read off at each gauge's level)
    lv0, lstep = A["levels"]["start"], A["levels"]["step"]
    curves = {}
    for a in A["areas"]:
        for sid, c in (a.get("curves") or {}).items():
            curves.setdefault(sid, []).append(c)
    allfi = [int(L.st[s].get("fi") or 0) for s in L.st]
    for i in range(0, L.n, COUNT_EVERY):
        tot = np.zeros(4)
        ok = False
        for sid, cs in sorted(curves.items()):
            f = L.arr(sid)
            if f is None or not np.isfinite(f[i]):
                continue
            v = f[i]
            k = (v - lv0) / lstep
            o = np.zeros(4)
            for c in cs:
                for q, key in enumerate(("f", "p", "b", "d")):
                    if key in c:
                        o[q] += _at(c[key], k)
            tot += o
            ok = True
            fi = int(L.st[sid].get("fi") or 0)
            rows["counts"].append(dict(time=L.time(i), scope=sid, level_ft=round(v, 2), observed=int(i < fi),
                                       road_mi_flooded=round(o[0], 3), road_mi_ponded=round(o[1], 3),
                                       buildings_flooded=round(o[2], 1), damage_usd=round(o[3], -2)))
        if ok:
            rows["counts"].append(dict(time=L.time(i), scope="ALL", level_ft=None, observed=int(i < min(allfi)),
                                       road_mi_flooded=round(tot[0], 3), road_mi_ponded=round(tot[1], 3),
                                       buildings_flooded=round(tot[2], 1), damage_usd=round(tot[3], -2)))

    path = os.path.join(out, "forecast.gdb")
    shutil.rmtree(path, ignore_errors=True)
    for key in schema.service_layers(schema.FORECAST):
        write_layer(path, key, rows[key], geoms.get(key))
        log(f"forecast {key}: {len(rows[key])} rows")
    meta = {"made_utc": L.lv["made_utc"], "t0": L.t0, "now": str(L.time(L.now_i)) + "Z",
            "rows": {k: len(v) for k, v in rows.items()}}
    with open(os.path.join(out, "forecast.json"), "w") as fh:
        json.dump(meta, fh, indent=1)
    return meta


def _num(v):
    return None if v is None or not np.isfinite(v) else float(v)


def _at(c, k):
    n = len(c)
    if k <= 0:
        return 0.0 if k < 0 else c[0]
    if k >= n - 1:
        return c[n - 1]
    i = int(np.floor(k))
    return c[i] + (c[i + 1] - c[i]) * (k - i)


def _damage(site, areas, rows):
    """Est. damage at the peak and the high forecast from each locality's buildings_status.csv (status.py)."""
    by = {}
    for a in areas:
        path = os.path.join(site, a.name, "data", f"{a.name}_buildings_status.csv")
        if not os.path.exists(path):
            continue
        with open(path, newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    by[(a.title, int(r["building"]))] = (_f(r.get("damage_peak_usd")), _f(r.get("damage_p90_usd")))
                except (KeyError, ValueError):
                    pass
    for r in rows:
        d = by.get((r["locality"], r["bldg"]))
        r["damage_peak_usd"], r["damage_p90_usd"] = d if d else (None, None)


def _f(v):
    try:
        v = float(v)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- the reference service

def reference(site, out, base="", areas=None, log=print):
    A = load(os.path.join(site, "areas.json"))
    areas = areas or [Area(site, a) for a in A["areas"]]
    gst = A["stations"]
    events = {}
    for a in areas:
        for e in a.events():
            events.setdefault(e["id"], e["name"])
    evf = [(ev_field(i), n) for i, n in sorted(events.items(), reverse=True)]
    rows = {k: [] for k in schema.service_layers(schema.REFERENCE)}
    geoms = {k: [] for k in rows}
    rowof = {r["name"]: r for r in A["areas"]}
    order = [r["name"] for r in A["areas"]]
    for a in areas:
        ai, arow = order.index(a.name), rowof[a.name]
        rows["localities"].append(dict(name=a.name, title=a.title, region=arow.get("region"), fips=arow.get("fips"),
                                       roads_total_mi=arow.get("roads_total_mi"), buildings_total=arow.get("buildings_total"),
                                       drains=int(bool(arow.get("drains"))), page_url=f"{base}{a.name}/" if base else ""))
        geoms["localities"].append(("Polygon", [np.asarray(r, float) for r in arow["outline"]]))
        for line in arow.get("zones") or []:
            rows["boundaries"].append(dict(locality=a.title))
            geoms["boundaries"].append(("LineString", np.asarray(line, float)))
        # event peaks per gauge of this locality
        peaks = {}
        for e in a.events():
            pk = {}
            for sid, s in (e.get("stations") or {}).items():
                f = [v for v in (s.get("f") or []) if v is not None]
                if f:
                    pk[sid] = round(max(f) * 100)
            peaks[ev_field(e["id"])] = pk

        def levels_row(sid, pond, flood):
            o0 = gst.get(sid, {}).get("mllw")
            o = 0.0 if o0 is None else o0
            p, f = pond / 100.0, flood / 100.0
            return dict(mllw_ft=o0, pond_at_mllw_ft=round(p + o, 2), flood_at_mllw_ft=round(f + o, 2), pond_at_m=round(p * M_FT, 3),
                        flood_at_m=round(f * M_FT, 3), pond_at_mllw_m=round((p + o) * M_FT, 3), flood_at_mllw_m=round((f + o) * M_FT, 3))

        def ev_states(sid, ground, pond, flood):
            out = {}
            for fld, pk in peaks.items():
                v = pk.get(sid)
                out[fld] = None if v is None else int(state_at(v, np.array([ground]), np.array([pond]), np.array([flood]))[0][0])
            return out

        P = a.pc
        np_ = P["n"]
        # pieces join where they flood at the same 0.25 ft step (the Scenario's steps, so a level in those steps
        # flags exactly the pieces the pages flag) and fared the same in every past flood
        pond25, flood25 = step25(P["ground"], P["connect"])
        evs = {fld: np.array([-1 if pk.get(sid) is None else int(state_at(pk[sid], np.array([g]), np.array([p]), np.array([f]))[0][0])
                              for sid, g, p, f in zip(P["station"], P["ground"], P["pond"], P["flood"])], np.int64) if np_ else np.zeros(0, np.int64)
               for fld, pk in peaks.items()}
        sig, key = {}, np.zeros(np_, np.int64)
        for k in range(np_):
            key[k] = sig.setdefault((int(P["sta"][k]), int(pond25[k]), int(flood25[k])) + tuple(int(v[k]) for v in evs.values()), len(sig))
        starts, seg = a.segments(key)
        for q, s0 in enumerate(starts):
            sid, p, f = P["station"][s0], int(pond25[s0]), int(flood25[s0])
            r = dict(seg=ai * 1000000 + int(s0), locality=a.title, street=P["street"][s0], station=sid,
                     length_m=round(float(seg["length_m"][q]), 1), ground_ft=seg["ground"][q] / 100.0, pond_at_ft=p / 100.0,
                     flood_at_ft=f / 100.0, via_pipes=int(seg["via"][q]), **levels_row(sid, p, f))
            for fld, v in evs.items():
                r[fld] = None if v[s0] < 0 else int(v[s0])
            rows["roads_ref"].append(r)
            geoms["roads_ref"].append(("LineString", seg["geom"][q]))
        Bd = a.bld
        for k in range(len(Bd["station"])):
            sid, g, f = Bd["station"][k], int(Bd["ground"][k]), int(Bd["flood"][k])
            f25 = int(step25(Bd["ground"][k:k + 1], Bd["connect"][k:k + 1])[1][0])
            r = dict(bldg=int(Bd["id"][k]), locality=a.title, station=sid, area_m2=round(float(Bd["area_m2"][k]), 1),
                     ground_ft=g / 100.0, flood_at_ft=f25 / 100.0, via_pipes=int(Bd["via"][k]), **levels_row(sid, f25, f25), **ev_states(sid, g, f, f))
            if "year" in Bd:
                r.update(use=Bd["use"][k], residential=int(Bd["res"][k]), year_built=None if not np.isfinite(Bd["year"][k]) else int(Bd["year"][k]),
                         assessed_total_usd=_num(Bd["vtotal"][k]), assessed_building_usd=_num(Bd["vbldg"][k]), zillow_zip_usd=_num(Bd["zhvi"][k]),
                         first_floor_ft=float(Bd["ffh"][k]), first_floor_source="elevation certificate" if Bd["ec"][k] else "assumed")
            rows["buildings_ref"].append(r)
            geoms["buildings_ref"].append(("Polygon", Bd["geom"][k]))
        _drains(a, rows, geoms)
        log(f"{a.name}: reference written")
    path = os.path.join(out, "reference.gdb")
    shutil.rmtree(path, ignore_errors=True)
    for key in schema.service_layers(schema.REFERENCE):
        write_layer(path, key, rows[key], geoms[key], events=evf)
        log(f"reference {key}: {len(rows[key])} rows")
    h = hashlib.sha256()
    for a in areas:
        for fn in ("static.json", "events.json", "drains.json"):
            p = os.path.join(a.dir, fn)
            if os.path.exists(p):
                with open(p, "rb") as fh:
                    h.update(fn.encode() + hashlib.sha256(fh.read()).digest())
    h.update(json.dumps([schema.fields(k, evf) for k in rows]).encode())
    meta = {"hash": h.hexdigest()[:16], "events": evf, "rows": {k: len(v) for k, v in rows.items()}}
    with open(os.path.join(out, "reference.json"), "w") as fh:
        json.dump(meta, fh, indent=1)
    return meta


def _drains(a, rows, geoms):
    path = os.path.join(a.dir, "drains.json")
    if not os.path.exists(path):
        return
    d = load(path)
    st = a.st
    from pyproj import Transformer
    inv = Transformer.from_crs(st["epsg"], 4326, always_xy=True).transform
    u = d.get("unit_m", st["unit_m"])
    Ln = d["lines"]
    cnt = b(Ln["count"], "<u2").astype(np.int64)
    xy = b(Ln["xy"], "<u2").reshape(-1, 2).astype(float)
    kind = b(Ln["kind"], "u1")
    lon, lat = inv(st["x0"] + xy[:, 0] * u, st["ytop"] - xy[:, 1] * u)
    s = 0
    for i, c in enumerate(cnt):
        rows["drain_lines"].append(dict(locality=a.title, kind="Ditch" if kind[i] else "Pipe"))
        geoms["drain_lines"].append(("LineString", np.column_stack([lon[s:s + c], lat[s:s + c]])))
        s += c
    P = d["points"]
    pxy = b(P["xy"], "<u2").reshape(-1, 2).astype(float)
    pk = b(P["kind"], "u1")
    plon, plat = inv(st["x0"] + pxy[:, 0] * u, st["ytop"] - pxy[:, 1] * u)
    for i in range(len(pk)):
        rows["drain_points"].append(dict(locality=a.title, kind="Outfall or open pipe end" if pk[i] else "Inlet or other opening"))
        geoms["drain_points"].append(("Point", plon[i], plat[i]))


# ---------------------------------------------------------------- writing

def write_layer(path, key, rows, geoms, events=()):
    """One table of the file geodatabase, typed from schema.py (an empty layer still gets its fields)."""
    import shapely
    from pyogrio.raw import write
    flds = schema.fields(key, events)
    names, data = [], []
    for name, typ, _ in flds:
        vals = [r.get(name) for r in rows]
        if typ == schema.T:
            a = np.array([v if isinstance(v, np.datetime64) else np.datetime64("NaT", "ms") for v in vals], "datetime64[ms]")
        elif typ == schema.I:
            if any(v is None for v in vals):
                a = np.array([np.nan if v is None else float(v) for v in vals], float)   # an int field with gaps goes as double
            else:
                a = np.array(vals, np.int32) if vals else np.zeros(0, np.int32)
        elif typ == schema.D:
            a = np.array([np.nan if v is None else float(v) for v in vals], float)
        else:
            a = np.array(["" if v is None else str(v) for v in vals], object)
        names.append(name)
        data.append(a)
    gt = schema.LAYERS[key]["geometry"]
    g = None
    if gt:
        shapes = []
        for gg in geoms:
            if gg[0] == "Point":
                shapes.append(shapely.Point(gg[1], gg[2]))
            elif gg[0] == "LineString":
                shapes.append(shapely.LineString(np.round(gg[1], 7)))
            else:
                rings = gg[1] if isinstance(gg[1], list) else [gg[1]]
                polys = [shapely.Polygon(np.round(r, 7)) for r in rings if len(r) >= 3]
                shapes.append(polys[0] if len(polys) == 1 else shapely.MultiPolygon(polys))
        g = shapely.to_wkb(np.array(shapes, object)) if shapes else np.zeros(0, object)
    write(path, g, data, names, layer=schema.LAYERS[key]["table"], driver="OpenFileGDB",
          geometry_type={"Point": "Point", "LineString": "MultiLineString", "Polygon": "MultiPolygon"}.get(gt),
          crs="EPSG:4326" if gt else None, append=os.path.exists(path))


def zip_gdb(path):
    z = path + ".zip"
    if os.path.exists(z):
        os.remove(z)
    shutil.make_archive(path, "zip", os.path.dirname(path), os.path.basename(path))
    return z


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--site", required=True, help="the built inundation site (python -m inundation.site --out ...)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", default="https://derekloftis.github.io/StormSense-archive/inundation/",
                    help="where the site is published (links in the layers)")
    ap.add_argument("--no-reference", action="store_true", help="the forecast service only")
    ap.add_argument("--only", default="", help="localities by short name, separated by commas (testing)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    A = load(os.path.join(a.site, "areas.json"))
    want = {s for s in a.only.split(",") if s}
    areas = [Area(a.site, r) for r in A["areas"] if not want or r["name"] in want]
    print(json.dumps(forecast(a.site, a.out, a.base, areas)))
    zip_gdb(os.path.join(a.out, "forecast.gdb"))
    if not a.no_reference:
        print(json.dumps(reference(a.site, a.out, a.base, areas)["rows"]))
        zip_gdb(os.path.join(a.out, "reference.gdb"))


if __name__ == "__main__":
    main()
