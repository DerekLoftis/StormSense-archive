"""Flagged sensors: observations not trusted for a time (Derek, 2026-12-06, after Laskin Rd's sensor was
damaged on 29 Nov 2026).

    data/flagged.json        the manual list: {"flags": [{"station", "since", "until", "source", "reason", "by"}]}
    data/flagged_auto.json   the same entries from an automatic reliability check, if present (read the same way)

    active(st, at)       the flag on a station at a time (default: now), or None
    windows(st)          [(since, until or None)] for a station
    flagged_at(st, t)    True where t (a time or an array/Index of times) falls in one of the station's flags
    overlaps(st, a, b)   True if [a, b] meets one of the station's flags

A flag never removes a sensor: its archive before `since` stays scored and drawn. Each user of the list says what
it does with a flag (charts: MESSAGE; CREST: black, left out of scores and counts; inundation: black, its features
follow the nearest unflagged gauge; skill: kept on P-ETSS).
"""
import json
import os

import numpy as np
import pandas as pd

from .stations import current

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = [os.path.join(HERE, "data", "flagged.json"), os.path.join(HERE, "data", "flagged_auto.json")]
MESSAGE = ("Flagged: Observation Anomalies at this Sensor May Cause Storm Tide Forecasts derived from them to be "
           "Temporarily Unreliable")
COLOR = "#000000"
_CACHE = {}


def _ts(x):
    if x in (None, ""):
        return None
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def load(files=None):
    """{station: [flag, ...]} with since/until as UTC Timestamps (until None while it lasts)."""
    files = tuple(files or FILES)
    key = tuple((f, os.path.getmtime(f)) for f in files if os.path.exists(f))
    if key in _CACHE:
        return _CACHE[key]
    out = {}
    for f in files:
        if not os.path.exists(f):
            continue
        with open(f) as fh:
            doc = json.load(fh)
        for e in doc.get("flags", []):
            st = current(e["station"])
            out.setdefault(st, []).append({**e, "station": st, "since": _ts(e.get("since")), "until": _ts(e.get("until"))})
    _CACHE.clear()
    _CACHE[key] = out
    return out


def windows(st):
    return [(e["since"], e["until"]) for e in load().get(current(st), [])]


def active(st, at=None):
    at = _ts(at) if at is not None else pd.Timestamp.now(tz="UTC")
    for e in load().get(current(st), []):
        if (e["since"] is None or e["since"] <= at) and (e["until"] is None or at < e["until"]):
            return e
    return None


def flagged_at(st, t):
    """Boolean mask (or bool for one time) of the times that fall in the station's flags."""
    one = not hasattr(t, "__len__") or isinstance(t, str)
    idx = pd.DatetimeIndex([t] if one else t)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    m = np.zeros(len(idx), bool)
    for a, b in windows(st):
        m |= (np.ones(len(idx), bool) if a is None else np.asarray(idx >= a)) & (np.ones(len(idx), bool) if b is None else np.asarray(idx < b))
    return bool(m[0]) if one else m


def overlaps(st, a, b):
    a, b = _ts(a), _ts(b)
    return any((s is None or b is None or s <= b) and (u is None or a is None or a < u) for s, u in windows(st))


def stations(at=None):
    """Stations flagged at a time (default: now)."""
    return sorted(st for st in load() if active(st, at))
