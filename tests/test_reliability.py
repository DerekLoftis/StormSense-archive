"""The sensor reliability check (stormsense/reliability.py) on made-up gauges: a pinned sensor is flagged after two
runs and cleared after two good ones, a river rising above its neighbors after rain is not."""
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

import numpy as np

from stormsense import reliability as R

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
NEAR = {"A": {"B": 5.0, "C": 9.0}, "B": {"A": 5.0, "C": 6.0}, "C": {"B": 6.0, "A": 9.0}, "D": {"A": 3.0, "B": 7.0}}


def tide(t, amp=1.2, lag_h=0.0, mean=1.5):
    h = np.array([(x - T0).total_seconds() / 3600 for x in t]) - lag_h
    return mean + amp * np.cos(2 * np.pi * h / 12.42) + 0.2 * np.cos(2 * np.pi * h / 23.93)


def gauges(now, broken_from=None, rain_from=None):
    t = np.array([T0 + timedelta(minutes=6 * k) for k in range(int((now - T0).total_seconds() / 360) + 1)])
    rng = np.random.default_rng(1)
    surge = np.convolve(rng.normal(0, 0.05, len(t)), np.ones(60) / 6, "same")
    obs = {"A": tide(t) + surge, "B": tide(t, 1.1, 0.4) + surge, "C": tide(t, 1.3, -0.5) + surge,
           "D": tide(t, 1.0, 0.8) + surge}
    if broken_from:
        k = t >= broken_from
        obs["A"] = np.where(k, 11.78 + rng.normal(0, 0.01, len(t)), obs["A"])
        obs["A"][np.flatnonzero(k)[::40]] = 1.0                         # an odd sane reading now and then
    if rain_from:
        hrs = np.array([max((x - rain_from).total_seconds() / 3600, 0) for x in t])
        obs["D"] = obs["D"] * np.exp(-hrs / 48) ** 0.5 + 3.0 * (1 - np.exp(-hrs / 12)) * np.exp(-hrs / 200)
    return {s: (t, v) for s, v in obs.items()}


def run(now, path, **kw):
    obs = gauges(now, **kw)
    rows = R.check(obs, now, {}, NEAR, flagged=lambda st: np.zeros(int((R.REF_D + R.CHECK_H / 24) * 240), bool))
    return {r["station"]: r for r in rows}, R.update(list({r["station"]: r for r in rows}.values()), now, path)


def test_pinned_sensor_flagged_then_cleared():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "auto.json")
        broke = datetime(2026, 11, 28, tzinfo=timezone.utc)
        now = datetime(2026, 11, 30, 0, 20, tzinfo=timezone.utc)
        rows, doc = run(now, path, broken_from=broke)
        assert rows["A"]["verdict"] == "anomalous" and rows["B"]["verdict"] == "ok"
        assert not doc["flags"]                                          # one run is not enough
        rows, doc = run(now + timedelta(hours=6), path, broken_from=broke)
        assert [e["station"] for e in doc["flags"]] == ["A"] and doc["flags"][0]["since"] == "2026-11-30T00:20Z"
        assert doc["flags"][0]["until"] is None
        # repaired: the record after the fix agrees again (the check window no longer holds the broken readings)
        fixed = now + timedelta(days=5)
        for k in range(2):
            obs = gauges(fixed + timedelta(hours=6 * k))
            obs["A"] = (obs["A"][0], np.where(obs["A"][0] < broke, obs["A"][1], obs["B"][1] * 1.05))
            rows = R.check(obs, fixed + timedelta(hours=6 * k), {}, NEAR,
                           flagged=lambda st: np.zeros(int((R.REF_D + R.CHECK_H / 24) * 240), bool))
            doc = R.update(rows, fixed + timedelta(hours=6 * k), path)
        assert doc["flags"][0]["until"] == "2026-12-05T00:20Z"
        assert json.load(open(path))["state"] == {}


def test_river_rising_after_rain_is_not_flagged():
    with tempfile.TemporaryDirectory() as d:
        now = datetime(2026, 11, 30, 0, 20, tzinfo=timezone.utc)
        rows, doc = run(now, os.path.join(d, "auto.json"), rain_from=datetime(2026, 11, 28, tzinfo=timezone.utc))
        assert rows["D"]["verdict"] in ("departs", "ok") and not rows["D"].get("faults")
        assert not doc["flags"]
