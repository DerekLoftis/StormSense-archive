"""Sensor reliability index: is a gauge reading what the water around it says it should?

Derek, 2026-12-06 (after Laskin Rd's sensor, VALR, was damaged on 29 Nov 2026 and read 10 ft NAVD88 for a
week): flag a sensor whose present readings disagree with its neighbors along connected waterways, so that the
charts carry flags.MESSAGE and the CREST and inundation maps draw it black (stormsense/flags.py reads the flags
this module writes to data/flagged_auto.json, beside Derek's manual data/flagged.json).

Each run, for every station with readings in the last CHECK_H hours:

  1. Neighbors: the K nearest gauges by water-path distance (data/water_neighbors.json: least-cost paths
     through the CoNED topobathy at or below WATER_M NAVD88; tools/water_neighbors.py), within MAX_KM,
     leaving out the same gauge under another id.
  2. Transfer: over the rest of the record (the REF_D days before the check window, flagged stretches left
     out) the station's level is fitted as a + b x the neighbor's level, lagged by up to 3 h (the lag with the
     highest correlation). This carries the tide's range and timing from one gauge to the other.
  3. Neighbor agreement N: Derek's skill S of that transfer against the station's readings in the check
     window; N is the best of the neighbors' (one bad neighbor cannot condemn a good sensor).
  4. Sensor signatures, against the best neighbor's transfer: `pinned` (share of 3-h stretches whose readings
     stay within 0.02 ft while the neighbor-carried level moves 0.5 ft or more), `jumps` (changes of more than
     4 ft within 3 h that the neighbor does not make), `below` (share of readings more than 1 ft below the
     neighbor-carried level: rain and rivers can raise a gauge above its neighbors, nothing real lowers it).

A station is anomalous when N < FLAG_S and it shows a signature. A low N without a signature is a gauge whose
water really did part from its neighbors (a river in flood after rain, Back Bay's wind tide): reported as
`departs`, not flagged. A flag begins after two runs in a row are anomalous (its `since` is the first of them)
and ends after two runs in a row with N >= CLEAR_S (its `until` is the first of those). A station without
readings is left as it is: an outage is already a gap.
"""
import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np

from . import flags
from .skill import skill_score, statistics
from .stations import current

HERE = os.path.dirname(os.path.abspath(__file__))
NEIGHBORS = os.path.join(HERE, "data", "water_neighbors.json")
AUTO = os.path.join(HERE, "data", "flagged_auto.json")

STEP_MIN = 6
CHECK_H = 72
REF_D = 21
MIN_REF = 240 * 3            # readings (6-min) the transfer needs: 3 days
MIN_CHECK = 0.25             # share of the check window that must have readings (station and neighbor)
MAX_LAG = 30                 # steps: 3 h
K = 4
MAX_KM = 120.0
FLAG_S = 0.45                # Derek's "no skill"
CLEAR_S = 0.60
RUNS_TO_FLAG = 2
RUNS_TO_CLEAR = 2
PINNED_SHARE, JUMPS, BELOW_SHARE = 0.10, 2, 0.25


def grid(obs, now, days):
    """{station: ft MLLW on a 6-minute grid of the last `days` days ending at now} (NaN where no reading)."""
    end = np.datetime64(now.astimezone(timezone.utc).replace(tzinfo=None), "m")
    end = end - (end.astype(int) % STEP_MIN)
    n = int(days * 24 * 60 / STEP_MIN)
    times = end - np.arange(n)[::-1] * np.timedelta64(STEP_MIN, "m")
    out = {}
    for st, (t, v) in obs.items():
        if not len(t):
            continue
        tt = np.array([np.datetime64(x.astimezone(timezone.utc).replace(tzinfo=None) if hasattr(x, "astimezone")
                                     else x, "m") for x in t])
        k = ((tt - times[0]) / np.timedelta64(STEP_MIN, "m")).astype(float)
        ok = (np.abs(k - np.round(k)) < 0.34) & (k >= -0.5) & (k <= n - 0.5)
        g = np.full(n, np.nan)
        g[np.round(k[ok]).astype(int)] = np.asarray(v, float)[ok]
        out[st] = g
    return times, out


def _lagged(y, lag):
    """y shifted so that out[i] = y[i - lag] (NaN past the ends)."""
    out = np.full_like(y, np.nan)
    if lag > 0:
        out[lag:] = y[:-lag]
    elif lag < 0:
        out[:lag] = y[-lag:]
    else:
        out[:] = y
    return out


def transfer(x, y, ref):
    """(a, b, lag, r): x ~ a + b * y[t - lag] over the reference mask, lag in steps maximizing correlation."""
    best = None
    for lag in range(-MAX_LAG, MAX_LAG + 1):
        yl = _lagged(y, lag)
        m = ref & ~np.isnan(x) & ~np.isnan(yl)
        if m.sum() < MIN_REF or x[m].std() == 0 or yl[m].std() == 0:
            continue
        r = np.corrcoef(x[m], yl[m])[0, 1]
        if best is None or r > best[3]:
            best = (None, None, lag, r)
    if best is None:
        return None
    yl = _lagged(y, best[2])
    m = ref & ~np.isnan(x) & ~np.isnan(yl)
    b, a = np.polyfit(yl[m], x[m], 1)
    return float(a), float(b), best[2], float(best[3])


def signatures(x, p):
    """Sensor signatures of readings x against the neighbor-carried level p (both on the check window)."""
    pinned = tot = 0
    for k in range(0, len(x) - 30, 10):
        xs, ps = x[k:k + 30], p[k:k + 30]
        if np.isnan(xs).mean() > 0.2 or np.isnan(ps).any():
            continue
        tot += 1
        pinned += (np.nanmax(xs) - np.nanmin(xs) <= 0.02) and (np.ptp(ps) >= 0.5)
    v = np.flatnonzero(~np.isnan(x))
    jumps = 0
    for k0, k1 in zip(v[:-1], v[1:]):
        dp = p[k1] - p[k0]
        if k1 - k0 <= 30 and abs(x[k1] - x[k0]) > 4.0 and not (np.isfinite(dp) and abs(dp) > 1.0):
            jumps += 1
    d = x - p
    m = ~np.isnan(d)
    return {"pinned": round(pinned / tot, 3) if tot else 0.0, "jumps": int(jumps),
            "below": round(float(np.mean(d[m] < -1.0)), 3) if m.any() else 0.0,
            "above_ft": round(float(np.nanmedian(d)), 2) if m.any() else None}


def neighbors(path=NEIGHBORS):
    if not os.path.exists(path):
        return {}
    with open(path) as fh:
        return json.load(fh)["km"]


def check(obs, now, table=None, near=None, flagged=None):
    """One row per station: N, the neighbor it came from, signatures, verdict (ok / departs / anomalous /
    not assessed). obs: {station: (times, ft MLLW)} as observe.gather gives it."""
    near = near if near is not None else neighbors()
    times, g = grid(obs, now, REF_D + CHECK_H / 24)
    n_chk = int(CHECK_H * 60 / STEP_MIN)
    chk = np.zeros(len(times), bool)
    chk[-n_chk:] = True
    same = {}
    for st, info in (table or {}).items():
        if info.get("alias_of"):
            same.setdefault(info["alias_of"], set()).add(st)
            same.setdefault(st, set()).add(info["alias_of"])
    flagged = flagged if flagged is not None else (lambda st: flags.flagged_at(st, times.astype("datetime64[ns]")))
    rows = []
    for st in sorted(g):
        if (table or {}).get(st, {}).get("alias_of"):
            continue
        x = g[st]
        cov = float(np.mean(~np.isnan(x[chk])))
        row = {"station": st, "coverage": round(cov, 2), "N": None, "neighbor": None, "neighbor_km": None,
               "neighbors": [], "verdict": "not assessed"}
        if cov < MIN_CHECK:
            row["why"] = "too few readings in the last 72 h"
            rows.append(row)
            continue
        ref = ~chk & ~np.asarray(flagged(st), bool)
        best = None
        for nb, km in sorted(near.get(st, {}).items(), key=lambda kv: kv[1]):
            if len(row["neighbors"]) >= K or km > MAX_KM:
                break
            if nb not in g or nb in same.get(st, ()) or (table or {}).get(nb, {}).get("alias_of") == st:
                continue
            y = np.where(np.asarray(flagged(nb), bool), np.nan, g[nb])
            f = transfer(x, y, ref)
            if f is None:
                continue
            a, b, lag, r = f
            p = a + b * _lagged(y, lag)
            m = chk & ~np.isnan(x) & ~np.isnan(p)
            if m.sum() < MIN_CHECK * n_chk:
                continue
            s = skill_score(statistics(x[m], p[m]))
            s = 0.0 if not np.isfinite(s) else float(s)
            e = {"station": nb, "km": km, "S": round(s, 3), "r_ref": round(r, 3), "gain": round(b, 2),
                 "lag_min": lag * STEP_MIN}
            row["neighbors"].append(e)
            if best is None or s > best[0]["S"]:
                best = (e, p)
        if best is None:
            row["why"] = "no neighbor by water with enough readings"
            rows.append(row)
            continue
        e, p = best
        sig = signatures(x[chk], p[chk])
        row.update(N=e["S"], neighbor=e["station"], neighbor_km=e["km"], **sig)
        faults = [k for k, hit in (("pinned", sig["pinned"] >= PINNED_SHARE), ("jumps", sig["jumps"] >= JUMPS),
                                   ("below", sig["below"] >= BELOW_SHARE)) if hit]
        row["faults"] = faults
        row["verdict"] = ("ok" if e["S"] >= FLAG_S else "anomalous" if faults else "departs")
        rows.append(row)
    return rows


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def update(rows, now, path=AUTO):
    """Carry the automatic flags forward one run: start, keep or end each station's flag (see the module's
    docstring) and write data/flagged_auto.json. Returns the document."""
    doc = {"flags": [], "state": {}}
    if os.path.exists(path):
        with open(path) as fh:
            doc = json.load(fh)
    doc["_about"] = ("Automatic flags from stormsense/reliability.py, written by every StormSense run: a sensor whose "
                     f"readings over the last {CHECK_H} h agree with no neighbor by water (Derek's skill S < {FLAG_S} for "
                     "the best of them) and show a sensor fault (pinned, jumps, reading below its neighbors) for "
                     f"{RUNS_TO_FLAG} runs running; it ends after {RUNS_TO_CLEAR} runs with S >= {CLEAR_S}. Derek's own "
                     "flags are in flagged.json. Times UTC.")
    state = doc.setdefault("state", {})        # only stations on their way to a flag or out of one
    open_flag = {current(e["station"]): e for e in doc.get("flags", []) if not e.get("until")}
    for r in rows:
        st = r["station"]
        if r["verdict"] == "not assessed":
            continue
        s = state.get(st, {"bad": 0, "good": 0, "first_bad": None, "first_good": None})
        if r["verdict"] == "anomalous":
            s.update(bad=min(s["bad"] + 1, RUNS_TO_FLAG), first_bad=s["first_bad"] or _iso(now), good=0, first_good=None)
        elif r["N"] is not None and r["N"] >= CLEAR_S:
            s.update(good=min(s["good"] + 1, RUNS_TO_CLEAR), first_good=s["first_good"] or _iso(now), bad=0,
                     first_bad=None)
        else:
            s.update(bad=0, first_bad=None, good=0, first_good=None)
        reason = (f"neighbor agreement S {r['N']:.2f} (best: {r['neighbor']}, {r['neighbor_km']:.0f} km by water); "
                  + ", ".join(r.get("faults") or ["no fault signature"]))
        if st not in open_flag and s["bad"] >= RUNS_TO_FLAG:
            e = {"station": st, "since": s["first_bad"], "until": None, "source": "auto", "reason": reason,
                 "by": "stormsense.reliability"}
            doc.setdefault("flags", []).append(e)
            open_flag[st] = e
        elif st in open_flag and s["good"] >= RUNS_TO_CLEAR:
            open_flag[st]["until"] = s["first_good"]
            del open_flag[st]
        if st in open_flag or s["bad"]:
            state[st] = s
        else:
            state.pop(st, None)
    with open(path, "w") as fh:
        json.dump(doc, fh, indent=1)
        fh.write("\n")
    flags._CACHE.clear()
    return doc


def report(rows, now, path):
    """The run's index for every station (JSON), for the sites and the archive."""
    with open(path, "w") as fh:
        json.dump({"updated": _iso(now), "check_h": CHECK_H, "flag_below_S": FLAG_S, "clear_at_S": CLEAR_S,
                   "stations": rows}, fh, indent=1)
