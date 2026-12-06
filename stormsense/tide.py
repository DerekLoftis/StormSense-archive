"""StormSense's own astronomical tide for each gauge, John Boon's VIMS tide for Tidewatch: a
least-squares harmonic analysis (UTide, with nodal corrections) of about a year of hourly heights,
referenced to m30, the mean water level observed over the last 30 days.

- 27 constituents, no Sa or Ssa: the seasonal cycle is carried by m30 instead, as Boon proposed
  (Proposed Changes to VIMS TIDEWATCH, Stage III, 2015).
- Under about 6 months of record: only the 13 constituents a month separates (29 days at least).
- m30 lock: the tide is moved so that its mean over the last 30 days of observations equals m30,
  so the 30-day mean residual is zero and the forecast tide rides on today's mean water level
  (sea level rise and the season included) rather than on a fixed tidal epoch.

Fits are stored as JSON in harmonics/<ST>.json and refit about monthly; a station without a fit
(a new gauge) is fitted on the fly from the observations of the run.

- Under 29 days of record (a sensor just installed): no analysis of its own can separate the
  constituents yet, so the tide is carried over from a neighbouring gauge's stored fit (`carry_over`):
  each tidal band of the neighbour's tide (diurnal, semidiurnal, ...) is scaled and shifted in phase to
  fit the new gauge's record, and every constituent in the band takes that factor and shift. Four days of
  record are enough; the gauge's own analysis takes over at 29 days.

    python -m stormsense.tide fit [--stations SWPT,JSFV] [--days 369]   fit and check against NOAA
"""
import concurrent.futures
import csv
import json
import os
import sys
import warnings
from datetime import datetime, timedelta, timezone

import numpy as np

from . import obs

HERE = os.path.dirname(os.path.abspath(__file__))
HARMONICS = os.path.join(os.path.dirname(HERE), "harmonics")
CONSTITUENTS = ["M2", "S2", "N2", "K1", "O1", "K2", "P1", "Q1", "NU2", "MU2", "2N2", "L2", "T2", "LDA2", "J1",
                "OO1", "NO1", "RHO1", "2Q1", "MK3", "MO3", "M3", "M4", "MS4", "MN4", "S4", "M6"]
SHORT_RECORD = ["M2", "S2", "N2", "K1", "O1", "Q1", "2N2", "L2", "MK3", "M4", "MS4", "MN4", "M6"]
_cache = {}


def fit(times, heights, lat):
    """UTide coefficients for hourly (or finer) heights; times are UTC datetimes."""
    import utide
    t = np.array([np.datetime64(x.replace(tzinfo=None)) for x in times])
    constit = CONSTITUENTS if (times[-1] - times[0]) > timedelta(days=180) else SHORT_RECORD
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return utide.solve(t, np.asarray(heights, float), lat=lat, constit=constit, method="ols",
                           conf_int="none", trend=False, nodal=True, verbose=False)


def to_json(coef, **meta):
    """A UTide coefficient Bunch as plain JSON (the per-sample weights are left out)."""
    def enc(x):
        if hasattr(x, "items"):
            return {k: enc(v) for k, v in x.items() if k != "weights"}
        if isinstance(x, np.ndarray):
            return {"__array__": x.tolist(), "dtype": str(x.dtype)}
        if isinstance(x, np.generic):
            return x.item()
        return x
    return {"meta": meta, "coef": enc(coef)}


def from_json(doc):
    from utide.utilities import Bunch

    def dec(x):
        if isinstance(x, dict):
            if "__array__" in x:
                return np.array(x["__array__"], dtype=x["dtype"])
            return Bunch({k: dec(v) for k, v in x.items()})
        return x
    return dec(doc["coef"])


def load(st, folder=HARMONICS):
    if (st, folder) not in _cache:
        _cache[st, folder] = from_json(json.load(open(os.path.join(folder, f"{st}.json"))))
    return _cache[st, folder]


def predict(coef, times):
    """Tide in ft above MLLW at the given UTC datetimes (the fitted mean included)."""
    import utide
    t = np.array([np.datetime64(x.replace(tzinfo=None)) for x in times])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return utide.reconstruct(t, coef, verbose=False).h


M30_DAYS = 30


def m30(obs_t, obs_v, t0, days=M30_DAYS):
    """Mean observed water level over the `days` before t0 (ft MLLW) and the times it used."""
    sel = (obs_t > t0 - timedelta(days=days)) & (obs_t <= t0) & ~np.isnan(obs_v)
    return (float(np.mean(obs_v[sel])) if sel.sum() else np.nan), obs_t[sel]


def m30_tide(coef, obs_t, obs_v, t0, times, days=M30_DAYS):
    """(tide on `times` referenced to m30, m30, shift applied): the harmonic tide plus the
    constant that makes its mean over the observation times of the last `days` equal m30.
    Under half the window observed (a gauge back from an outage) the fit's own mean is kept
    (shift None): a mean over a few days would carry part of the tide's fortnightly cycle."""
    level, used = m30(obs_t, obs_v, t0, days)
    if np.isnan(level) or len(used) < 10 * 24 * days / 2:
        return predict(coef, list(times)), level, None
    ref = predict(coef, list(used))
    shift = level - float(np.mean(ref))
    return predict(coef, list(times)) + shift, level, shift


def fit_from_obs(st, obs_t, obs_v, lat):
    """A fit from this run's own observations (a station with no stored fit), or None under 29 days."""
    t, v = hourly(obs_t, obs_v)
    if len(t) < 24 * 29:
        return None
    return fit(t, v, lat)


# Tidal bands in cycles per hour: diurnal, semidiurnal, third-, quarter- and sixth-diurnal
BANDS = [(0.030, 0.050), (0.070, 0.095), (0.110, 0.135), (0.150, 0.175), (0.230, 0.255)]
CARRY_DAYS = 4          # days of record a carried-over tide needs
CARRY_MIN_AMP = 0.02    # ft: a band the neighbour hardly has is left out


def _band(coef, lo, hi, quarter=False):
    """A copy of a fit with only the constituents of one band (no mean); quarter: each a quarter cycle on."""
    c = from_json(to_json(coef))
    inside = (c.aux.frq >= lo) & (c.aux.frq <= hi)
    c.A = np.where(inside, c.A, 0.0)
    if quarter:
        c.g = (c.g + 90.0) % 360.0
    c.mean = 0.0
    return c, inside


def _highpass(x, n):
    """x less its running mean over n points (the same filter goes over the record and the bands, so surge
    and the fortnight's drift in mean level stay out of the fit); NaN where the window is not whole."""
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        k = n // 2
        out[k:len(x) - (n - 1 - k)] = x[k:len(x) - (n - 1 - k)] - np.convolve(x, np.ones(n) / n, "valid")
    return out


def carry_over(ref, obs_t, obs_v):
    """(fit, share of the record's tidal variance it explains) for a gauge with a short record: the
    neighbour's fit `ref` with each band's amplitudes scaled and its phases shifted to fit obs_t, obs_v
    (a gap-free hourly or finer series is not needed, but the times must be evenly stepped where present).
    None under CARRY_DAYS days of readings."""
    t, v = np.asarray(obs_t), np.asarray(obs_v, float)
    ok = ~np.isnan(v)
    t, v = t[ok], v[ok]
    if len(t) < 2:
        return None
    sec = np.array([x.timestamp() for x in t])
    step = float(np.median(np.diff(sec)))
    if len(t) * step < CARRY_DAYS * 86400:
        return None
    # onto an even clock, gaps left empty, so that the running mean is over time and not over readings
    grid = np.arange(sec[0], sec[-1] + 1, step)
    y = np.full(len(grid), np.nan)
    y[np.round((sec - sec[0]) / step).astype(int).clip(0, len(grid) - 1)] = v
    times = [datetime.fromtimestamp(x, timezone.utc) for x in grid]
    n = int(round(25 * 3600 / step)) | 1
    cols, used = [], []
    for lo, hi in BANDS:
        c, inside = _band(ref, lo, hi)
        if float(np.sum(ref.A[inside])) < CARRY_MIN_AMP:
            continue
        cols += [predict(c, times), predict(_band(ref, lo, hi, quarter=True)[0], times)]
        used.append(inside)
    if not used:
        return None
    filled = np.where(np.isnan(y), np.interp(grid, sec, v), y)
    hp = _highpass(filled, n)
    X = np.array([_highpass(c, n) for c in cols]).T
    gap = np.convolve(np.isnan(y).astype(float), np.ones(n) / n, "same") > 0.1   # windows mostly without readings
    sel = ~np.isnan(hp) & ~np.isnan(y) & ~gap
    if sel.sum() * step < (CARRY_DAYS - 1.1) * 86400:
        return None
    w = np.ones(sel.sum())
    for _ in range(2):  # the second pass gives less weight to the hours of a surge
        beta = np.linalg.lstsq(X[sel] * w[:, None], hp[sel] * w, rcond=None)[0]
        res = hp[sel] - X[sel] @ beta
        scale = max(1.4826 * float(np.median(np.abs(res))), 1e-3)
        w = np.minimum(1.0, 2.5 * scale / np.maximum(np.abs(res), 1e-9))
    out = from_json(to_json(ref))
    out.A = np.zeros_like(ref.A)
    for i, inside in enumerate(used):
        al, be = beta[2 * i], beta[2 * i + 1]
        out.A = np.where(inside, ref.A * float(np.hypot(al, be)), out.A)
        out.g = np.where(inside, (ref.g + np.degrees(np.arctan2(be, al))) % 360.0, out.g)
    out.mean = 0.0
    out.mean = float(np.nanmedian(y - predict(out, times)))   # the median: a surge in a short record must not lift the tide
    return out, float(1 - np.var(res) / max(np.var(hp[sel]), 1e-12))


def nearest_fits(st, table, n=4, folder=HARMONICS):
    """The n nearest stations with a stored harmonic fit, nearest first (not the station itself, a stand-in
    or a station that follows another gauge)."""
    here = table[st]
    if here.get("lat_f") is None or here.get("lon_f") is None:
        return []
    out = []
    for other, r in table.items():
        if other == st or r.get("alias_of") or r.get("follows") or r.get("lat_f") is None or r.get("lon_f") is None:
            continue
        if not os.path.exists(os.path.join(folder, f"{other}.json")):
            continue
        dx = (r["lon_f"] - here["lon_f"]) * np.cos(np.radians(here["lat_f"])) * 111.32
        out.append((float(np.hypot(dx, (r["lat_f"] - here["lat_f"]) * 110.57)), other))
    return [o for _, o in sorted(out)[:n]]


def carried_from_neighbour(st, table, obs_t, obs_v, folder=HARMONICS):
    """(fit, the neighbour it came from, share explained) for a new gauge: the best of its nearest
    neighbours' fits carried over to its record, or None."""
    best = None
    for other in nearest_fits(st, table, folder=folder):
        try:
            got = carry_over(load(other, folder), obs_t, obs_v)
        except Exception:
            got = None
        if got and (best is None or got[1] > best[2]):
            best = (got[0], other, got[1])
    return best


def hourly(t, v):
    """Top-of-the-hour values of a 6-minute series."""
    on = np.array([x.minute == 0 for x in t], bool)
    return t[on], v[on]


def record(st, info, a, b):
    """Hourly heights ft MLLW for the fit: the top of each hour of the gauge's own quality-
    controlled record (at NOAA gauges the 6-minute water levels, which, unlike CO-OPS's
    verified hourly heights, run up to the present)."""
    return hourly(*obs.fetch(st, a, b, info))


def check(st, info, coef, days=30):
    """RMS difference (ft) between our tide and NOAA's published predictions over the last
    `days`, and the difference of their means, at CO-OPS gauges; None elsewhere."""
    if not info["chain"] or info["chain"][0][0] != "coops":
        return None, None
    b = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    t, p = obs.coops_predictions(info["chain"][0][1], b - timedelta(days=days), b)
    if not len(t):
        return None, None
    d = predict(coef, t) - p
    return float(np.sqrt(np.mean((d - d.mean()) ** 2))), float(d.mean())


# The refit reads every gauge's year at once over this many lines: one at a time it outgrew its two hours once the
# VDEM map sensors and GreenStream's dashboard joined (Dec 2026).
WORKERS = 6
# VDEM's map feed answers 40 days (what the run asks) but times out on a year, four minutes a sensor (22 sensors in
# the refit of 4 Dec 2026): its sensors are asked for these windows, longest first, all at once.
MAP_DAYS = (120, 40)


def map_windows(names, table, b):
    """{station: start of the record to ask for} at the stations with a VDEM map sensor: the longest of MAP_DAYS its
    sensor answered (read now, and kept for `record`); the shortest where none did, so that the sensor's failure is
    told at once and the station's other sources are tried."""
    from . import vdem
    sensors = {st: sid for st in names for src, sid in table[st]["chain"] if src == "vdem"}
    start, todo = {}, dict(sensors)
    for d in MAP_DAYS:
        if not todo:
            break
        a = b - timedelta(days=d)
        vdem.prefetch(list(todo.values()), a, b)
        for st, sid in list(todo.items()):
            start[st] = a
            if vdem._state["records"].get(vdem.site_id(sid), (0, 0, None))[2] is not None:
                del todo[st]
    return start


def main(argv):
    if not argv or argv[0] != "fit":
        sys.exit(__doc__)
    table = obs.stations()
    names = (argv[argv.index("--stations") + 1].split(",") if "--stations" in argv
             else sorted(st for st, r in table.items() if r["chain"] and not r["alias_of"]))
    days = float(argv[argv.index("--days") + 1]) if "--days" in argv else 369.0
    out = argv[argv.index("--out") + 1] if "--out" in argv else HARMONICS
    os.makedirs(out, exist_ok=True)
    report = os.path.join(out, "fit_report.csv")
    if os.path.exists(report):  # written at the end: a refit stopped before then leaves none
        os.remove(report)
    b = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    a = b - timedelta(days=days)
    try:
        starts = map_windows(names, table, b)
    except Exception as e:  # no websockets: each station reports its own failure
        print(f"VDEM map: {type(e).__name__} {e}"[:200], flush=True)
        starts = {}
    boards = [sid for st in names for src, sid in table[st]["chain"] if src == "gsdash"]
    if boards:  # GreenStream's dashboard: one browser reads its sensors
        from . import gsdash
        gsdash.prefetch(boards, a, b)

    def read(st):
        try:
            return st, record(st, table[st], max(a, starts.get(st, a)), b), ""
        except Exception as e:
            return st, None, str(e)[:160]

    rows = []
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        for st, got, err in ex.map(read, names):  # in station order, each fitted as soon as it is read
            info = table[st]
            try:
                if got is None:
                    raise ValueError(err)
                t, v = got
                if len(t) < 24 * 29:  # under a month the constituents cannot be told apart (the run carries a neighbour's tide over)
                    raise ValueError(f"only {len(t)} hourly heights")
                coef = fit(t, v, info["lat_f"])
                resid = v - predict(coef, t)
                doc = to_json(coef, station=st, source=info["obs"],
                              start=t[0].strftime("%Y-%m-%dT%HZ"), end=t[-1].strftime("%Y-%m-%dT%HZ"), n_hours=len(t),
                              fitted=b.strftime("%Y-%m-%dT%HZ"), residual_sd_ft=round(float(np.std(resid)), 3))
                json.dump(doc, open(os.path.join(out, f"{st}.json"), "w"), separators=(",", ":"))
                rms, bias = check(st, info, coef)
                rows.append([st, len(t), doc["meta"]["start"], doc["meta"]["end"], len(coef.name),
                             round(float(coef.mean), 3), doc["meta"]["residual_sd_ft"],
                             "" if rms is None else round(rms, 3), "" if bias is None else round(bias, 3), ""])
            except Exception as e:
                rows.append([st, 0, "", "", "", "", "", "", "", str(e)[:160]])
            print(",".join(str(x) for x in rows[-1]), flush=True)
    with open(report, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station", "n_hours", "start", "end", "n_constituents", "mean_ft_mllw", "residual_sd_ft",
                    "rms_vs_noaa_ft", "mean_vs_noaa_ft", "error"])
        w.writerows(rows)
    return rows


if __name__ == "__main__":
    main(sys.argv[1:])
