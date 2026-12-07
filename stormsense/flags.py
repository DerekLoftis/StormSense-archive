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

from datetime import datetime, timezone

import numpy as np

from .stations import current

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = [os.path.join(HERE, "data", "flagged.json"), os.path.join(HERE, "data", "flagged_auto.json")]
MESSAGE = ("Flagged: Observation Anomalies at this Sensor May Cause Storm Tide Forecasts derived from them to be "
           "Temporarily Unreliable")
COLOR = "#000000"
_CACHE = {}


def _ts(x):
    """A UTC datetime from a datetime, pandas Timestamp, numpy datetime64 or ISO text (no pandas: the inundation
    publish job installs only numpy)."""
    if x is None or (isinstance(x, str) and not x):
        return None
    if isinstance(x, np.datetime64):
        x = x.astype("datetime64[us]").astype(datetime)
    if isinstance(x, str):
        x = datetime.fromisoformat(x.replace("Z", "+00:00"))
    if not isinstance(x, datetime):
        x = datetime.fromisoformat(str(x))
    return x.replace(tzinfo=timezone.utc) if x.tzinfo is None else x.astimezone(timezone.utc)


def _np(t):
    """Times as naive UTC numpy datetime64[ns]."""
    if hasattr(t, "tz_convert") and getattr(t, "tz", None) is not None:      # a tz-aware pandas index
        t = t.tz_convert("UTC").tz_localize(None)
    if isinstance(t, datetime):
        t = _ts(t).replace(tzinfo=None)
    a = np.asarray(t)
    if a.dtype == object:       # datetimes, perhaps tz-aware (the run's observation times)
        a = np.array([_ts(x).replace(tzinfo=None) for x in a.ravel()], dtype="datetime64[ns]").reshape(a.shape)
    return a.astype("datetime64[ns]")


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
    at = _ts(at) if at is not None else datetime.now(timezone.utc)
    for e in load().get(current(st), []):
        if (e["since"] is None or e["since"] <= at) and (e["until"] is None or at < e["until"]):
            return e
    return None


def flagged_at(st, t):
    """Boolean mask (or bool for one time) of the times that fall in the station's flags."""
    one = isinstance(t, (str, datetime, np.datetime64)) or not hasattr(t, "__len__")
    arr = np.atleast_1d(_np(_ts(t) if one else t))
    m = np.zeros(len(arr), bool)
    for a, b in windows(st):
        m |= (True if a is None else arr >= _np(a)) & (True if b is None else arr < _np(b))
    return bool(m[0]) if one else m


def overlaps(st, a, b):
    a, b = _ts(a), _ts(b)
    return any((s is None or b is None or s <= b) and (u is None or a is None or a < u) for s, u in windows(st))


def stations(at=None):
    """Stations flagged at a time (default: now)."""
    return sorted(st for st in load() if active(st, at))
