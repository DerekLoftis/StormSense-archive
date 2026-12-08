"""Replay StormSense runs for past cycles (a hindcast): the run's own code (stormsense.build) is started as of each
6-hour cycle, oldest first, with every input cut off at what was there at that time.

    python tools/hindcast_replay.py --start 2026-10-01T00 --end 2026-10-15T18 --obs OBS_DIR --models MODELS_DIR \
        --tw TIDEWATCH_DIR --hml HML_DIR --store STORE_DIR --out OUT_DIR --work WORK_DIR [--stations SWPT,JSFV]

What each run sees:
  observations   OBS_DIR/<ST>.csv (date_time_z, water_level_ft_mllw), each gauge's own record as its operator serves it
                 today; the run reads the 40 days up to its own time, as the live run does
  tide           the gauge's stored harmonic fit locked to m30 at the run's time (the live code)
  STOFS-2D/3D, NWM, CBOFS   MODELS_DIR/<member>/<YYYYMMDDTHH> with <...>.lm, the time NOAA posted the file to its
                 AWS bucket (tools/hindcast_prefetch.py): a run takes the newest model run posted before its own time
  NWS official   the newest forecast issued before the run's time, from the Tidewatch archive's NWPS captures
                 (TIDEWATCH_DIR/nwps/...) and the Iowa Environmental Mesonet HML backfill (HML_DIR/<LID>_forecasts.csv)
  Tidewatch      the newest archived 36-hour forecast made in the 9 hours before the run (TIDEWATCH_DIR/tidewatch/f36)
  P-ETSS, ETSS, P-Surge   not archived anywhere for these dates: left out. The published forecast then falls back from
                 P-ETSS to the StormSense model member (station.FALLBACK), the blend of the other members' surges
  skill, pick, corrector, cone   from the replay's own earlier runs in STORE_DIR, which stands in for the releases
                 (ensemble_<cycle>.tar.gz, skill_scores.csv.gz, fore72_history.csv.gz ...). Start a week or more before
                 the first cycle that is wanted, so that these have a record to work from

Each cycle's sites are kept under OUT_DIR/<cycle>/latest and /ensemble (fore72 and ens72; the 7-day and 30-day
observation pages are not written). Nothing is published and data/flagged_auto.json is not touched.
"""
import argparse
import copy
import csv
import glob
import gzip
import json
import os
import pickle
import shutil
import sys
from datetime import datetime, timedelta, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stormsense import (archive as ARC, build as B, members as M, members_run as MR, observe, products as P, psurge,  # noqa: E402
                        releases, reliability as REL, skill as SK, thresholds as THR, tide as TIDE)

UTC = timezone.utc
NOW = None            # the time of the run being replayed
A = None              # arguments
MEMBER_DIRS = {"stofs_2d_glo": "stofs2d", "stofs_3d_atl": "stofs3d", "short_range_coastal": "nwm_short",
               "medium_range_coastal": "nwm_medium"}
NOTE = "Hindcast: reconstructed after the event from archived inputs; P-ETSS and ETSS were not archived for this date"


def parse(s, fmt="%Y-%m-%dT%H:%M:%SZ"):
    return datetime.strptime(s, fmt).replace(tzinfo=UTC)


# --- the releases, from a folder ------------------------------------------------------------------------
def local_assets(prefix, repos=None, max_pages=3):
    names = sorted(os.listdir(A.store)) if os.path.isdir(A.store) else []
    if prefix == "ensemble-":
        keep = [n for n in names if n.startswith("ensemble_") or n in ("skill_scores.csv.gz", "flood_scores.csv.gz",
                                                                       "skill_runs.csv")]
    else:
        keep = [n for n in names if n == B.HISTORY]
    return {prefix + "hindcast": {n: "file://" + os.path.join(A.store, n) for n in keep}} if keep else {}


def local_get(url, accept=None, tries=3, timeout=180):
    if not url.startswith("file://"):
        raise RuntimeError(f"the replay reads nothing from the network: {url}")
    return open(url[7:], "rb").read()


# --- model members as posted ------------------------------------------------------------------------------
def posted(member, c):
    """The bytes of one model run if NOAA had posted it by NOW, else None."""
    p = os.path.join(A.models, member, c.strftime("%Y%m%dT%H"))
    try:
        lm = open(p + ".lm").read().strip()
    except OSError:
        return None
    if lm == "missing" or parse(lm) > NOW:
        return None
    return open(p, "rb").read()


def newest(bucket, key, now, hours=(0, 6, 12, 18), runs=2):
    member = next(v for k, v in MEMBER_DIRS.items() if k in key)
    out = []
    for c in M.cycles(now, hours, back=60):
        data = posted(member, c)
        if data is not None:
            out.append((c, data))
        if len(out) == runs:
            break
    if not out:
        raise RuntimeError(f"no run of {member} posted in the 60 hours before {now:%Y-%m-%d %H:%MZ}")
    return out


def cbofs(now, latlon, max_km=3.0):
    """members.cbofs on the station files reduced by tools/hindcast_prefetch.py to the nodes near the gauges."""
    found = []
    for c in M.cycles(now, back=60):
        data = posted("cbofs", c)
        if data is not None:
            found.append((c, pickle.loads(data)))
        if len(found) == 2:
            break
    if not found:
        raise RuntimeError("no CBOFS run posted in the 60 hours before the run")
    res = []
    for _, d in found:
        out = {}
        for st, (la, lo) in latlon.items():
            dist = np.hypot((d["lat"] - la) * 111.0, (d["lon"] - lo) * 111.0 * np.cos(np.radians(la)))
            j = int(np.nanargmin(dist))
            if dist[j] <= max_km:
                v = d["zeta"][:, j] / 0.3048
                ok = ~np.isnan(v)
                out[st] = (d["t"][ok], v[ok])
        res.append(out)
    return found[0][0], res[0], "MSL", (res[1] if len(res) > 1 else {})


# --- NWS official forecasts as issued -----------------------------------------------------------------------
_NWS = None


def nws_issues():
    """{LID: {issued: (times, stage ft)}} from the archived NWPS captures and the HML backfill."""
    global _NWS
    if _NWS is not None:
        return _NWS
    out = {}
    for p in glob.glob(os.path.join(A.tw, "nwps", "*", "*", "*", "*_stageflow.json*")):
        lid = os.path.basename(p).split("_")[0]
        try:
            fc = json.load(gzip.open(p) if p.endswith(".gz") else open(p)).get("forecast") or {}
            pts = [x for x in fc.get("data", []) if x.get("primary") not in (None, -999)]
            if len(pts) < 2 or not fc.get("issuedTime"):
                continue
            made = max(x.get("generatedTime") or fc["issuedTime"] for x in pts)
            out.setdefault(lid, {})[parse(max(made, fc["issuedTime"])[:19] + "Z")] = (
                np.array([parse(x["validTime"]) for x in pts]), np.array([float(x["primary"]) for x in pts]))
        except Exception as e:
            print(f"nws archive {p}: {e}")
    for p in glob.glob(os.path.join(A.hml, "*_forecasts.csv")) if A.hml else []:
        by = {}
        for r in csv.DictReader(open(p)):
            if r["primary_value"] not in ("", "None"):
                by.setdefault(r["issued[UTC]"], []).append((r["forecast_valid[UTC]"], float(r["primary_value"])))
        lid = os.path.basename(p).split("_")[0]
        for issued, pts in by.items():
            if len(pts) >= 2:
                pts.sort()
                out.setdefault(lid, {}).setdefault(parse(issued, "%Y-%m-%d %H:%M"), (
                    np.array([parse(t, "%Y-%m-%d %H:%M") for t, _ in pts]), np.array([v for _, v in pts])))
    _NWS = out
    return out


def nws(lids):
    out, issued = {}, []
    for lid in sorted(lids):
        have = [t for t in nws_issues().get(lid, {}) if NOW - timedelta(hours=36) < t <= NOW]
        if have:
            out[lid] = nws_issues()[lid][max(have)]
            issued.append(max(have))
    return (max(issued) if issued else None), out, "per-gauge", {}


# --- Tidewatch's 36-hour forecast as archived ------------------------------------------------------------------
_TW = None


def tidewatch(table):
    global _TW
    if _TW is None:
        _TW = {}
        for p in glob.glob(os.path.join(A.tw, "tidewatch", "f36", "*", "*", "*", "*_2018_f36_NAVD.csv")):
            try:
                rows = list(csv.reader(open(p)))
                i = rows[0].index("px30")
                pairs = [(parse(x[0]), float(x[i])) for x in rows[1:] if len(x) > i and x[i] not in ("", "nan")]
            except Exception:
                continue
            if len(pairs) > 2 and pairs[0][0].year >= 2026:
                _TW.setdefault(os.path.basename(p).split("_")[0], {})[pairs[0][0]] = pairs
    out = {}
    for st, r in table.items():
        runs = _TW.get(r["tidewatch_id"] or "-", {})
        have = [t for t in runs if NOW - timedelta(hours=9) < t <= NOW]
        if have and r["navd88"] is not None:
            t, v = zip(*runs[max(have)])
            out[st] = (np.array(t), np.array(v) + r["navd88"])
    print(f"tidewatch: archived 36-hour forecasts for {len(out)} stations")
    return out


# --- one replay --------------------------------------------------------------------------------------------
def patch():
    releases.assets, releases._get = local_assets, local_get
    M.newest, M.cbofs, M.nws = newest, cbofs, nws
    MR.tidewatch = tidewatch
    MR.petss_points = lambda now, table: (print("petss: not archived for this date") or (None, {}))
    MR.etss_surge = lambda now, table: (print("etss: not archived for this date") or (None, {}))

    def no_psurge(now, stations):
        raise RuntimeError("not archived for this date")
    psurge.fetch = no_psurge
    # the same answers, sooner: a run's scores are final 72 hours after it (the live run rescores 5 days because
    # readings can arrive late; a replay's record is whole), each gauge's file is parsed once, and a station's
    # skill tables are worked out once per run
    SK.RESCORE_DAYS = 3.25
    read_dir, files, tables, memo = observe._read_dir, {}, SK.tables, {}
    observe._read_dir = lambda path: files[path] if path in files else files.setdefault(path, read_dir(path))

    def tables_once(rec, frec, station=None):
        key = (id(rec), id(frec), station)
        if key not in memo:
            if len(memo) > 400:
                memo.clear()
            memo[key] = (rec, frec, tables(rec, frec, station))     # rec and frec are held so their ids stay theirs
        return memo[key][2]
    SK.tables = tables_once
    predict, tides = TIDE.predict, {}

    def predict_once(coef, times):      # the corrector asks for the tide on each of the last week's grids again every run
        if len(times) > 1000:
            return predict(coef, times)
        key = (id(coef), times[0], times[-1], len(times))
        if key not in tides:
            if len(tides) > 20000:
                tides.clear()
            tides[key] = (coef, predict(coef, times))
        return tides[key][1].copy()
    TIDE.predict = predict_once
    for mod in (ARC, SK):               # an archived run's tarball is parsed once, not again by every later run
        def once(path, navd88=None, _read=mod.read_run, _kept={}):
            if path not in _kept:
                while len(_kept) >= 40:
                    _kept.pop(next(iter(_kept)))
                _kept[path] = _read(path, navd88)
            return copy.deepcopy(_kept[path])
        mod.read_run = once
    gather = observe.gather

    def gathered(table, now, **k):                          # a gauge whose record starts after this run has none yet
        obs, used, err = gather(table, now, **k)
        for st in [st for st, (t, _) in obs.items() if len(t) < 240]:
            del obs[st]
            err[st] = "no record yet at this date"
        for st, u in used.items():                          # name the gauge's source, not the file it was read back into
            if u.startswith("file:"):
                used[st] = f"{table[st]['obs'].split(';')[0] or 'the gauge'}, record read back for the hindcast"
        return obs, used, err
    observe.gather = gathered
    REL.update = lambda rows, now, path=None: None        # the live list of flagged sensors is not the replay's to change
    B.S.former_files = lambda folder: 0                    # no copies under the ids renamed on 2026-11-29
    P.hindcast = lambda *a, **k: None                      # no 7-day and 30-day observation pages
    real_thr, cache = THR.build, {}

    def thresholds(table=None):                            # today's flood categories, read once
        if "all" not in cache:
            p = os.path.join(A.work, "thresholds_all.json")
            if os.path.exists(p):
                cache["all"] = json.load(open(p))
            else:
                cache["all"] = real_thr()
                json.dump(cache["all"], open(p, "w"))
        return {st: json.loads(json.dumps(e)) for st, e in cache["all"].items() if table is None or st in table}
    THR.build = thresholds
    line = B.guidance_line
    B.guidance_line = lambda used, pick_doc, setting: line(used, pick_doc, setting).replace(
        "adaptive pick: P-ETSS until a week of skill history exists", "P-ETSS not archived for this date") + ". " + NOTE


def main(argv=None):
    global NOW, A
    ap = argparse.ArgumentParser()
    for k in ("start", "end", "obs", "models", "tw", "store", "out", "work"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--hml", default="")
    ap.add_argument("--stations", default="")
    ap.add_argument("--keep-from", default="", help="cycles before this are spin-up: their sites are not kept")
    A = ap.parse_args(argv)
    os.makedirs(A.store, exist_ok=True)
    os.makedirs(A.work, exist_ok=True)
    os.environ["STORMSENSE_OBS_DIR"] = A.obs
    have = sorted(os.path.basename(p)[:-4] for p in glob.glob(os.path.join(A.obs, "*.csv")))
    from stormsense import stations as S
    table = S.load()
    want = set(A.stations.split(",")) if A.stations else set(table)
    # a station takes part where its own record is there (or its gauge's, for a station that is another gauge's record)
    names = [st for st, r in table.items() if st in want and (st in have or r["alias_of"] in have)]
    patch()
    c, end = parse(A.start, "%Y-%m-%dT%H"), parse(A.end, "%Y-%m-%dT%H")
    keep_from = parse(A.keep_from, "%Y-%m-%dT%H") if A.keep_from else c
    while c <= end:
        NOW = c + timedelta(minutes=20)
        tag = c.strftime("%Y-%m-%dT%HZ")
        done = os.path.join(A.store, f"ensemble_{tag}.tar.gz")
        if os.path.exists(done):
            c += timedelta(hours=6)
            continue
        print(f"=== {tag} ===", flush=True)
        site = os.path.join(A.work, "site")
        for stale in (B.HISTORY,):                          # the live run starts in an empty folder: what it downloads
            if os.path.exists(os.path.join(A.work, stale)):  # by a fixed name must not be last cycle's copy
                os.remove(os.path.join(A.work, stale))
        rc = B.main(["--latest", os.path.join(site, "latest"), "--ensemble", os.path.join(site, "ensemble"),
                     "--work", A.work, "--stations", ",".join(names), "--now", NOW.strftime("%Y-%m-%dT%H:%M")])
        if rc:
            print(f"{tag}: nothing built")
        arc = os.path.join(A.work, "archive")
        for line in open(os.path.join(arc, "assets.txt")):
            p = line.split(" ", 1)[1].strip()
            if os.path.basename(p) != os.path.basename(done):
                shutil.copy(p, os.path.join(A.store, os.path.basename(p)))
        if c >= keep_from:
            dst = os.path.join(A.out, tag)
            shutil.rmtree(dst, ignore_errors=True)
            for s in ("latest", "ensemble"):
                shutil.copytree(os.path.join(site, s), os.path.join(dst, s), ignore=shutil.ignore_patterns("jslib", "metadata"))
        shutil.copy(os.path.join(arc, os.path.basename(done)), done + ".part")
        os.replace(done + ".part", done)                    # last: a cycle with this file is finished
        c += timedelta(hours=6)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
