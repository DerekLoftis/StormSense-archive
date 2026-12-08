"""Collect the StormSense forecasts of each mapped flooding event into its own folder, from the archived builds where
StormSense has them and from the hindcast replay (tools/hindcast_replay.py) where it does not.

    python tools/event_archive.py --events "catch the king flooding events/2026/events.json" \
        --archived DIR --index data/index/stormsense-latest --hindcast OUT_DIR [OUT_DIR ...] \
        --obs OBS_DIR [OBS_DIR ...] --obs-archive DIR [--six-minute "3. Catch the King"]

  --archived     the stormsense_<build time>.tar.xz assets of the stormsense-YYYY-MM releases (any file name ending so)
  --hindcast     replay output folders, <cycle>/latest/fore72/<ST>_fore72_NAVD.csv; a later folder wins over an earlier one
  --obs          <ST>.csv records read back for the hindcast (ft above the station's MLLW)
  --obs-archive  obs_YYYY-MM-DD.tar.xz assets of the obs-YYYY-MM releases, for the days --obs does not reach

Each event's window is its dates in events.json plus one day either side. Per event folder (beside events.json):

  cycles.csv                 every 6-hour cycle of the window: how many stations have an archived forecast, how many a
                             hindcast, and the release asset an archived build is in
  stations.csv               the stations with a forecast in the window, their place, NAVD88 above MLLW, flood categories
  forecasts_hourly.csv.gz    every forecast at whole lead hours 0 to 72: cycle, station, source (archived or hindcast),
                             forecast start, valid time, forecast with its 10% and 90% levels, tide, residual; ft NAVD88
  forecast_high_waters.csv   each forecast's high waters (time, height, 10% and 90% levels), ft NAVD88
  observations_6min.csv.gz   the gauges' own readings over the window, ft NAVD88
  observed_high_waters.csv   the observed high waters and the NWS (or estimated) flood category each reached
  fore72_6min/<cycle>.tar.xz for the events named by --six-minute: every station's whole 6-minute fore72 CSV (NAVD88)
  README.md

An archived forecast is taken as published, from the first build of its cycle; a station without one in a cycle (it
joined StormSense later, or nothing was archived yet) gets the hindcast. All heights are feet above NAVD88.
"""
import argparse
import csv
import glob
import gzip
import io
import json
import lzma
import os
import re
import sys
import tarfile
from datetime import datetime, timedelta, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stormsense import stations as S, thresholds as THR  # noqa: E402

UTC = timezone.utc
RETIRED = re.compile(r"^(NN\d\d|VB\d\d|USNW|USPF|USSV)$")
ISO = "%Y-%m-%dT%H:%M:%SZ"
CATEGORIES = ("action", "minor", "moderate", "major")


def cycles(a, b):
    c = a
    while c <= b:
        yield c
        c += timedelta(hours=6)


def tag(c):
    return c.strftime("%Y-%m-%dT%HZ")


def read_fore72(text):
    """(times, {column: values}) of one fore72 CSV."""
    rows = list(csv.reader(io.StringIO(text)))
    head, rows = rows[0], [r for r in rows[1:] if r]
    t = np.array([datetime.strptime(r[0], ISO).replace(tzinfo=UTC) for r in rows])
    cols = {h: np.array([float(r[j]) if j < len(r) and r[j] else np.nan for r in rows]) for j, h in enumerate(head) if j}
    return t, cols


def high_waters(t, v, prominence=0.25, apart_h=6.0):
    """Indices of the high waters of a 6-minute series: local maxima at least apart_h hours apart that stand
    `prominence` ft above the lower of the lows on either side (or the series' ends)."""
    v = np.asarray(v, float)
    ok = np.flatnonzero(~np.isnan(v))
    if len(ok) < 30:
        return []
    sm = np.convolve(np.nan_to_num(v, nan=np.nanmean(v)), np.ones(5) / 5, mode="same")
    cand = [i for i in ok[2:-2] if sm[i] >= sm[i - 1] and sm[i] > sm[i + 1] and 10 <= i < len(v) - 10]   # not at an end
    sec = np.array([x.timestamp() for x in t])
    out = []
    for i in sorted(cand, key=lambda i: -sm[i]):
        if any(abs(sec[i] - sec[j]) < apart_h * 3600 for j in out):
            continue
        lo, hi = max(0, i - 75), min(len(v), i + 76)       # 7.5 hours either side holds the neighboring lows
        left, right = np.nanmin(v[lo:i + 1]), np.nanmin(v[i:hi])
        if v[i] - max(left, right) >= prominence or (i - lo < 75 or hi - i < 76) and v[i] - min(left, right) >= prominence:
            out.append(i)
    return sorted(out)


def archived_builds(folder, index):
    """{cycle tag: (asset name, path)}: the first build archived in each cycle slot."""
    by_asset = {}
    for p in glob.glob(os.path.join(index, "runs_*.csv")):
        for r in csv.DictReader(open(p)):
            by_asset[r["asset"]] = (r["cycle"], r["updated_utc"], r["tag"])
    out = {}
    for p in glob.glob(os.path.join(folder, "*stormsense_*.tar.xz")):
        name = "stormsense_" + os.path.basename(p).split("stormsense_")[-1]
        if name not in by_asset:
            continue
        c, updated, rel = by_asset[name]
        if c not in out or updated < out[c][3]:
            out[c] = (name, p, rel, updated)
    return out


def archived_fore72(path):
    """{station (today's id): CSV text} of one archived build's NAVD88 fore72 files."""
    out = {}
    with tarfile.open(path) as t:
        for m in t.getmembers():
            n = os.path.basename(m.name)
            if m.name.startswith("fore72/") and n.endswith("_fore72_NAVD.csv"):
                was = n[:-len("_fore72_NAVD.csv")]
                st = S.current(was)
                if RETIRED.match(was) or (st in out and was != st):   # a file written under a former id too
                    continue
                out[st] = t.extractfile(m).read().decode()
    return out


def hindcast_fore72(folders, c):
    out = {}
    for f in folders:
        for p in glob.glob(os.path.join(f, tag(c), "latest", "fore72", "*_fore72_NAVD.csv")):
            out[os.path.basename(p)[:-len("_fore72_NAVD.csv")]] = p
    return out


def observations(dirs, archive, table, a, b):
    """{station: (times, ft NAVD88)} between a and b."""
    out = {}
    for d in dirs:
        for p in glob.glob(os.path.join(d, "*.csv")):
            st = os.path.basename(p)[:-4]
            if st not in table or table[st]["navd88"] is None:
                continue
            rows = list(csv.reader(open(p)))[1:]
            t = np.array([datetime.strptime(r[0], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC) for r in rows])
            v = np.array([float(r[1]) for r in rows]) - table[st]["navd88"]
            sel = (t >= a) & (t <= b)
            if sel.sum() and (st not in out or sel.sum() > len(out[st][0])):
                out[st] = (t[sel], v[sel])
    day = a.replace(hour=0)
    late = {}
    while day <= b and archive:
        p = os.path.join(archive, f"obs_{day:%Y-%m-%d}.tar.xz")
        if os.path.exists(p):
            with tarfile.open(p) as tf:
                for m in tf.getmembers():
                    if "/6min/" in m.name and m.name.endswith(".csv"):
                        st = S.current(os.path.basename(m.name)[:-4])
                        if st not in table or table[st]["navd88"] is None:
                            continue
                        for r in list(csv.reader(io.StringIO(tf.extractfile(m).read().decode())))[1:]:
                            late.setdefault(st, {})[datetime.strptime(r[0], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)] = float(r[1])
        day += timedelta(days=1)
    for st, d in late.items():
        have = set(out[st][0]) if st in out else set()
        t = np.array(sorted(x for x in d if a <= x <= b and x not in have))
        if not len(t):
            continue
        v = np.array([d[x] for x in t]) - table[st]["navd88"]
        if st in out:
            t, v = np.concatenate([out[st][0], t]), np.concatenate([out[st][1], v])
            o = np.argsort(t)
            t, v = t[o], v[o]
        out[st] = (t, v)
    for st, r in table.items():          # a station that is another gauge's record
        if r["alias_of"] in out and st not in out and r["navd88"] is not None:
            t, v = out[r["alias_of"]]
            out[st] = (t, v + table[r["alias_of"]]["navd88"] - r["navd88"])
    return out


def f3(x):
    return "" if x is None or np.isnan(x) else "%.2f" % x


def one_event(ev, root, a_, table, thr, builds):
    name = ev["folder"]
    a = datetime.strptime(ev["start"], "%Y-%m-%d").replace(tzinfo=UTC) - timedelta(days=1)
    b = datetime.strptime(ev["end"], "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1, hours=18)
    out = os.path.join(root, name)
    os.makedirs(out, exist_ok=True)
    six = name in (a_.six_minute or [])
    if six:
        os.makedirs(os.path.join(out, "fore72_6min"), exist_ok=True)
    cyc_rows, used = [], {}
    fh = gzip.open(os.path.join(out, "forecasts_hourly.csv.gz"), "wt", newline="")
    wf = csv.writer(fh)
    wf.writerow(["cycle", "station", "source", "forecast_start_z", "lead_h", "valid_time_z", "forecast_ft", "p10_ft",
                 "p90_ft", "astro_tide_ft", "residual_ft"])
    hw = open(os.path.join(out, "forecast_high_waters.csv"), "w", newline="")
    wh = csv.writer(hw)
    wh.writerow(["cycle", "station", "source", "forecast_start_z", "high_water_z", "lead_h", "forecast_ft", "p10_ft", "p90_ft"])
    for c in cycles(a, b):
        texts, src = {}, {}
        asset = builds.get(tag(c))
        if asset:
            try:
                for st, text in archived_fore72(asset[1]).items():
                    texts[st], src[st] = text, "archived"
            except (OSError, EOFError, lzma.LZMAError, tarfile.TarError) as e:
                print(f"{name} {tag(c)}: archived build unreadable ({e})")
        for st, p in hindcast_fore72(a_.hindcast, c).items():
            if st not in texts:
                texts[st], src[st] = open(p).read(), "hindcast"
        n = {"archived": 0, "hindcast": 0}
        pack = {}
        for st in sorted(texts):
            if st not in table:
                continue
            t, cols = read_fore72(texts[st])
            fc = cols.get("SSforecast_ft")
            if fc is None or np.isnan(fc).all():
                continue
            i0 = int(np.flatnonzero(~np.isnan(fc))[0])
            t0 = t[i0]
            n[src[st]] += 1
            used.setdefault(st, set()).add(src[st])
            lo, hi = cols.get("SSforecast_p10_ft", fc * np.nan), cols.get("SSforecast_p90_ft", fc * np.nan)
            for i in range(i0, len(t), 10):
                wf.writerow([tag(c), st, src[st], t0.strftime(ISO), (i - i0) // 10, t[i].strftime(ISO), f3(fc[i]), f3(lo[i]),
                             f3(hi[i]), f3(cols["astro_tide_ft"][i]), f3(cols["residual_ft"][i])])
            for i in high_waters(t[i0:], fc[i0:]):
                j = i0 + i
                wh.writerow([tag(c), st, src[st], t0.strftime(ISO), t[j].strftime(ISO), "%.1f" % (i / 10), f3(fc[j]),
                             f3(lo[j]), f3(hi[j])])
            pack[st] = texts[st]
        if six and pack:
            with tarfile.open(os.path.join(out, "fore72_6min", f"{tag(c)}.tar.xz"), "w:xz") as tf:
                for st, text in sorted(pack.items()):
                    data = text.encode()
                    info = tarfile.TarInfo(f"{tag(c)}/{st}_fore72_NAVD_{src[st]}.csv")
                    info.size, info.mtime = len(data), int(c.timestamp())
                    tf.addfile(info, io.BytesIO(data))
        cyc_rows.append([tag(c), n["archived"], n["hindcast"], asset[2] if asset and n["archived"] else "",
                         asset[0] if asset and n["archived"] else ""])
        print(f"{name} {tag(c)}: archived {n['archived']}, hindcast {n['hindcast']}", flush=True)
    fh.close()
    hw.close()
    with open(os.path.join(out, "cycles.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cycle", "stations_archived", "stations_hindcast", "release", "asset"])
        w.writerows(cyc_rows)
    obs = observations(a_.obs, a_.obs_archive, table, a, b + timedelta(hours=6))
    with gzip.open(os.path.join(out, "observations_6min.csv.gz"), "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station", "date_time_z", "water_level_ft"])
        for st in sorted(obs):
            if st in used:
                w.writerows([st, x.strftime(ISO), "%.2f" % y] for x, y in zip(*obs[st]))
    with open(os.path.join(out, "observed_high_waters.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station", "high_water_z", "water_level_ft", "flood_category", "category_levels"])
        for st in sorted(obs):
            if st not in used:
                continue
            lv = levels_navd(st, table, thr)
            t, v = obs[st]
            grid = np.array([t[0] + timedelta(minutes=6 * k) for k in range(int((t[-1] - t[0]).total_seconds() // 360) + 1)])
            at = {x: y for x, y in zip(t, v)}
            g = np.array([at.get(x, np.nan) for x in grid])
            for i in high_waters(grid, g):
                cat = ""
                for k in CATEGORIES:
                    if k in lv[0] and g[i] >= lv[0][k]:
                        cat = k
                w.writerow([st, grid[i].strftime(ISO), "%.2f" % g[i], cat, lv[1] if cat else ""])
    with open(os.path.join(out, "stations.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station", "name", "lat", "lon", "navd88_above_mllw_ft", "forecasts", "observations",
                    "action_ft", "minor_ft", "moderate_ft", "major_ft", "category_levels"])
        for st in sorted(used):
            r, lv = table[st], levels_navd(st, table, thr)
            w.writerow([st, r["name"], r["lat"], r["lon"], "%.3f" % r["navd88"], " and ".join(sorted(used[st])),
                        "yes" if st in obs else "no"] + [f3(lv[0].get(k, np.nan)) for k in CATEGORIES] + [lv[1]])
    return {"name": name, "start": a, "end": b, "cycles": cyc_rows, "stations": used, "obs": len([s for s in obs if s in used])}


HINDCAST_NOTE = """## How the hindcasts were made

StormSense archived no forecasts before 16 October 2026, so the forecasts marked `hindcast` were reconstructed in
December 2026 with `tools/hindcast_replay.py`: the StormSense run's own code, started as of each 6-hour cycle with
every input cut off at what existed at that time.

- Observations: each gauge's own record up to the run's time (NOAA CO-OPS, USGS, NWPS stages from the Iowa
  Environmental Mesonet's archive of NWS hydrograph products, VDEM's map feed, the VIMS THREDDS gauge, GreenStream).
- Tide: StormSense's harmonic tide for the gauge, locked to the 30-day mean water level (m30) at the run's time.
- Guidance: the newest STOFS-2D-Global, STOFS-3D-Atlantic, NWM coastal and CBOFS runs NOAA had posted by the run's
  time, the newest NWS official forecast issued by then, and Tidewatch's archived 36-hour forecast.
- P-ETSS and ETSS, which the live forecast leans on first, were not archived by anyone for these dates. The hindcast
  forecast is therefore the StormSense model member (the other guidance's surges blended by recent skill on the m30
  tide, handed over from the gauge's residual, then the site corrector).
- Skill, the corrector, the uncertainty cone and the flood chances come from the replay's own earlier cycles, started
  at least a week before the first cycle kept.

A hindcast shows what StormSense would have published; it is not a record of what was published.
"""


def readme(d, ev, six):
    n_arch = sum(1 for c in d["cycles"] if c[1])
    n_hind = sum(1 for c in d["cycles"] if c[2])
    both = sum(1 for c in d["cycles"] if c[1] and c[2])
    first = next((c[0] for c in d["cycles"] if c[1]), None)
    lines = [f"# {d['name']}", "",
             f"{ev['dates']} (2026). Catch the King 2026 flooding event {d['name'].split('.')[0]} of 6, as mapped by volunteers "
             "(Wetlands Watch Sea Level Rise app, Virginia Institute of Marine Science).", "",
             f"StormSense 72-hour forecasts for every 6-hour cycle from {d['start']:%Y-%m-%d %H}Z to {d['end']:%Y-%m-%d %H}Z "
             "(the event's dates plus one day either side), with the gauges' observations. All heights are feet above NAVD88; "
             "times are UTC.", "",
             f"- Cycles: {len(d['cycles'])}; {n_arch} with archived forecasts"
             + (f" (from {first})" if first and n_hind else "") + f", {n_hind} with hindcasts"
             + (f" ({both} with both: stations StormSense did not publish yet at the time get a hindcast)" if both else "") + ".",
             f"- Stations with a forecast: {len(d['stations'])}; with observations: {d['obs']}.", "",
             "## Files", "",
             "| File | What |", "|---|---|",
             "| `cycles.csv` | each cycle: stations with an archived forecast, stations with a hindcast, the release asset of the archived build |",
             "| `stations.csv` | the stations, their place, NAVD88 above MLLW, flood categories (NWS, or StormSense's estimate where NWS sets none) |",
             "| `forecasts_hourly.csv.gz` | every forecast at lead hours 0 to 72: forecast, its 10% and 90% levels, tide, residual; `source` is `archived` or `hindcast` |",
             "| `forecast_high_waters.csv` | each forecast's high waters |",
             "| `observations_6min.csv.gz` | the gauges' own readings |",
             "| `observed_high_waters.csv` | the observed high waters and the flood category each reached |"]
    if six:
        lines.append("| `fore72_6min/<cycle>.tar.xz` | every station's whole 6-minute fore72 CSV for that cycle (the published file format) |")
    lines.append("")
    if n_arch:
        lines += ["## Archived forecasts", "",
                  "Taken as published from the first StormSense Latest build of each cycle, on this repository's "
                  "`stormsense-YYYY-MM` releases (`cycles.csv` names each asset; the whole build with its charts, the "
                  "ensemble run on `ensemble-YYYY-MM` and the day's observations on `obs-YYYY-MM` are there too). Builds "
                  "from 21 to 27 October 2026 06Z are from before the move to one pipeline: 38 stations, P-ETSS or "
                  "Tidewatch guidance, no m30 column.", ""]
    if n_hind:
        lines += [HINDCAST_NOTE]
    return "\n".join(lines)


def season_readme(doc, done):
    rows = []
    for ev, d in zip(doc["events"], done):
        n_arch = sum(1 for c in d["cycles"] if c[1] and not c[2])
        n_both = sum(1 for c in d["cycles"] if c[1] and c[2])
        n_hind = sum(1 for c in d["cycles"] if c[2] and not c[1])
        rows.append(f"| [{d['name']}]({d['name'].replace(' ', '%20')}/) | {ev['dates']} | {d['start']:%b %-d} to {d['end']:%b %-d} | "
                    f"{len(d['cycles'])} | {n_arch} | {n_both} | {n_hind} | {len(d['stations'])} |")
    return "\n".join([f"# {doc['season']}: StormSense forecasts for the mapped flooding events", "",
                      "The six flooding events volunteers mapped in 2026, each with every StormSense 72-hour forecast of its "
                      "dates plus one day either side: archived forecasts where StormSense has them (from 21 October 2026), "
                      "hindcasts reconstructed from archived inputs before that. Folders are named as in the season's event list.", "",
                      "| Event | Dates | Window here | Cycles | Archived only | Archived, with hindcasts for stations added later | Hindcast only | Stations |",
                      "|---|---|---|---|---|---|---|---|"] + rows + ["",
                      "Each folder's README lists its files. All heights are feet above NAVD88, times UTC. "
                      "Made by `tools/event_archive.py` from `events.json`; hindcasts by `tools/hindcast_replay.py`.", "",
                      "StormSense(TM) Predictive Plots are computer-generated operational storm tide forecasts; the user assumes any and all risk.", ""])


def levels_navd(st, table, thr):
    """({category: ft NAVD88}, "NWS" / "estimated" / "") for one station."""
    e = thr.get(st) or {}
    lv = {k: v - table[st]["navd88"] for k, v in (e.get("mllw") or {}).items() if k in CATEGORIES}
    est = set(e.get("estimated") or ())
    return lv, ("" if not lv else "estimated" if est >= set(lv) else "NWS" if not est else "NWS, " + ", ".join(sorted(est)) + " estimated")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", required=True)
    ap.add_argument("--archived", default="")
    ap.add_argument("--index", default="data/index/stormsense-latest")
    ap.add_argument("--hindcast", nargs="*", default=[])
    ap.add_argument("--obs", nargs="*", default=[])
    ap.add_argument("--obs-archive", default="")
    ap.add_argument("--six-minute", nargs="*", default=[])
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--summary", default="")
    ap.add_argument("--thresholds", default="", help="a thresholds.json to use instead of asking NWPS")
    a_ = ap.parse_args(argv)
    root = os.path.dirname(a_.events)
    doc = json.load(open(a_.events))
    table = S.load()
    thr = json.load(open(a_.thresholds)) if a_.thresholds else THR.build(table)
    builds = archived_builds(a_.archived, a_.index) if a_.archived else {}
    done = []
    for ev in doc["events"]:
        if a_.only and ev["folder"] not in a_.only:
            continue
        d = one_event(ev, root, a_, table, thr, builds)
        open(os.path.join(root, d["name"], "README.md"), "w").write(readme(d, ev, d["name"] in a_.six_minute))
        done.append(d)
    if not a_.only:
        open(os.path.join(root, "README.md"), "w").write(season_readme(doc, done))
    json.dump([{"name": d["name"], "start": tag(d["start"]), "end": tag(d["end"]), "cycles": d["cycles"],
                "stations": {k: sorted(v) for k, v in d["stations"].items()}, "obs": d["obs"]} for d in done],
              open(a_.summary, "w")) if a_.summary else None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
