"""A stale first source is filled in after its last reading by the next source in the chain."""
from datetime import datetime, timedelta, timezone

import numpy as np

from stormsense import obs


def test_stale_source_filled_by_next(monkeypatch):
    b = datetime(2026, 11, 27, 6, 0, tzinfo=timezone.utc)
    info = {"chain": [("nwis", "x"), ("nwps", "Y")], "navd88": 0.0, "stage_to_mllw": -0.112}

    def fake(st, info, src, sid, a, b_):
        if src == "nwis":
            t = np.array([b - timedelta(hours=10) + timedelta(minutes=6 * i) for i in range(20)])
            return t, np.ones(20)
        t = np.array([b - timedelta(hours=12) + timedelta(minutes=6 * i) for i in range(121)])
        keep = (t >= a) & (t <= b_)
        return t[keep], np.full(keep.sum(), 2.0)

    monkeypatch.setattr(obs, "read_source", fake)
    used = {}
    t, v = obs.fetch_raw("ST", b - timedelta(days=1), b, info, used)
    assert v[0] == 1.0 and v[-1] == 2.0 and t[-1] == b
    assert np.all(np.diff([x.timestamp() for x in t]) > 0)
    assert used["ST"].startswith("nwis:x to ") and used["ST"].endswith("then nwps:Y")


def test_fresh_source_not_filled(monkeypatch):
    b = datetime(2026, 11, 27, 6, 0, tzinfo=timezone.utc)
    info = {"chain": [("nwis", "x"), ("nwps", "Y")]}
    calls = []

    def fake(st, info, src, sid, a, b_):
        calls.append(src)
        t = np.array([b - timedelta(minutes=6 * i) for i in range(10)][::-1])
        return t, np.ones(10)

    monkeypatch.setattr(obs, "read_source", fake)
    obs.fetch_raw("ST", b - timedelta(days=1), b, info, {})
    assert calls == ["nwis"]


def test_stuck_source_filled_by_next(monkeypatch):
    """A first source still reporting but held on one value gives way to the next source after its
    last live reading (NWPS WRDV2 at 0 ft, 24-28 Dec 2026)."""
    b = datetime(2026, 12, 28, 6, 0, tzinfo=timezone.utc)
    info = {"chain": [("nwps", "X"), ("vdem", "y")]}
    t = np.array([b - timedelta(hours=24) + timedelta(minutes=6 * i) for i in range(241)])
    live = t < b - timedelta(hours=10)

    def fake(st, info, src, sid, a, b_):
        keep = (t >= a) & (t <= b_)
        if src == "nwps":
            return t[keep], np.where(live, 1.0 + np.sin(np.arange(241) / 20.0), 0.0)[keep]
        return t[keep], np.full(keep.sum(), 2.0)

    monkeypatch.setattr(obs, "read_source", fake)
    used = {}
    tt, v = obs.fetch_raw("ST", b - timedelta(days=1), b, info, used)
    assert tt[-1] == b and v[-1] == 2.0 and not np.any(v == 0.0)
    assert np.all(np.diff([x.timestamp() for x in tt]) > 0)
    assert used["ST"].endswith("then vdem:y")


def test_flickering_stuck_source_filled_by_next(monkeypatch):
    """NWPS WRSV2 from 24 Dec 2026: stuck, but flickering between 0.00 and 0.01 ft, which the exact-repeat check
    took for live readings."""
    b = datetime(2026, 12, 29, 6, 0, tzinfo=timezone.utc)
    info = {"chain": [("nwps", "X"), ("vdem", "y")]}
    t = np.array([b - timedelta(hours=24) + timedelta(minutes=6 * i) for i in range(241)])
    live = t < b - timedelta(hours=10)
    stuck = np.where(np.arange(241) % 7 < 3, 0.01, 0.0)

    def fake(st, info, src, sid, a, b_):
        keep = (t >= a) & (t <= b_)
        if src == "nwps":
            return t[keep], np.where(live, 2.0 + np.sin(np.arange(241) / 20.0), stuck)[keep]
        return t[keep], np.full(keep.sum(), 5.0)

    monkeypatch.setattr(obs, "read_source", fake)
    used = {}
    tt, v = obs.fetch_raw("ST", b - timedelta(days=1), b, info, used)
    assert v[-1] == 5.0 and not np.any(v <= 0.01) and used["ST"].endswith("then vdem:y")
    # a gauge resting on its floor at low tide is not stuck
    info_floor = dict(info, floor=0.0)
    used = {}
    obs.fetch_raw("ST", b - timedelta(days=1), b, info_floor, used)
    assert "then" not in used["ST"]


def test_stuck_source_without_next_kept(monkeypatch):
    b = datetime(2026, 12, 28, 6, 0, tzinfo=timezone.utc)
    info = {"chain": [("nwps", "X")]}
    t = np.array([b - timedelta(hours=5) + timedelta(minutes=6 * i) for i in range(51)])
    monkeypatch.setattr(obs, "read_source", lambda *a: (t, np.zeros(51)))
    tt, v = obs.fetch_raw("ST", b - timedelta(days=1), b, info, {})
    assert len(tt) == 51


def test_nwis_other_parameter(monkeypatch):
    """nwis:<site>/<parameter> reads that parameter (CHVM's gage height, gage datum 0.0 ft NAVD88)."""
    seen = {}

    def fake(site, a, b, pc=obs.NAVD_PARAM):
        seen["args"] = (site, pc)
        return np.array([a]), np.array([0.5])

    monkeypatch.setattr(obs, "nwis", fake)
    t = datetime(2026, 12, 28, tzinfo=timezone.utc)
    _, v = obs.read_source("CHVM", {"navd88": 1.4, "offsets": {}}, "nwis", "01651730/00065", t, t)
    assert seen["args"] == ("01651730", "00065") and abs(v[0] - 1.9) < 1e-9
    obs.read_source("X", {"navd88": 1.0, "offsets": {}}, "nwis", "02042770", t, t)
    assert seen["args"] == ("02042770", obs.NAVD_PARAM)
