"""Offline checks of the high-water scoring and the calibrated cone."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from stormsense import flood, uncertainty as U


def tide(hours, amp=1.0, mean=1.5):
    return mean + amp * np.cos(2 * np.pi * hours / 12.42)


def test_peaks_one_per_high_tide():
    h = np.arange(0, 72, 0.1)
    idx = flood.peaks(h, tide(h))
    assert len(idx) == 5  # the crest at hour 0 is an end point, not a peak
    assert all(abs((h[i] % 12.42)) < 0.2 or abs(h[i] % 12.42 - 12.42) < 0.2 for i in idx)


def test_verify_counts_hits_misses_false_alarms():
    h = np.arange(0, 72, 0.1)
    obs = tide(h)
    fc = tide(h - 0.5) + 0.3  # 30 minutes late, 0.3 ft high
    ev = flood.verify(h, obs, fc, {"action": 2.4, "minor": 2.6})
    s = flood.summarize(ev)
    assert s["high_waters"] >= 5
    assert abs(s["peak_error_ft"] - 0.3) < 0.02
    assert abs(s["timing_error_min"] - 30) < 7
    assert s["action_hit"] == s["high_waters"]  # obs peak 2.5, forecast 2.8
    assert s["minor_fa"] == s["high_waters"] and s["minor_miss"] == 0


def test_cone_and_chance_from_past_errors():
    now = datetime(2026, 10, 27, tzinfo=timezone.utc)
    rng = np.random.default_rng(1)
    trajs = [("SWPT", now - timedelta(days=4, hours=6 * k), np.full(72, e)) for k, e in enumerate(rng.normal(0, 0.2, 40))]
    m = U.Model(trajs, "SWPT", now)
    assert m.ok
    lead = np.arange(-24, 72.01, 0.1)
    fc = tide(lead)
    lo, hi = m.cone(lead, fc)
    width = np.nanmean(hi - lo)
    assert 0.3 < width < 0.7  # about 2 x 1.28 x 0.2 ft
    assert np.isnan(lo[lead <= 0]).all()
    assert m.chance(lead, fc, 2.5) > 0.4  # peaks reach 2.5: about half the error trajectories are positive
    assert m.chance(lead, fc, 4.0) == 0.0


def test_history_rows_and_trajectories():
    t0 = pd.Timestamp("2026-10-20T00:00Z")
    grid = np.array([t0 + pd.Timedelta(minutes=6 * k) for k in range(-240, 721)])
    lead = np.array([(t - t0).total_seconds() / 3600 for t in grid])
    rows = U.rows_for("2026-10-20T00Z", "SWPT", grid, t0, tide(lead))
    assert len(rows) == 72
    h = U.append(U.read(None), rows)
    truth = {"SWPT": (grid, tide(lead) + 0.1)}
    tr = U.trajectories(h, truth, t0 + pd.Timedelta(days=4))
    assert len(tr) == 1 and np.allclose(tr[0][2], 0.1, atol=1e-3)


def test_estimated_flood_categories_fill_only_what_nws_leaves_unset(tmp_path):
    import json
    from stormsense import charts as C, thresholds as T
    table = {"AAAA": {"name": "A", "navd88": 1.5, "nws_lid": "AAAV2", "alias_of": ""},
             "BBBB": {"name": "B", "navd88": 1.0, "nws_lid": "", "alias_of": ""},
             "CCCC": {"name": "C", "navd88": 2.0, "nws_lid": "", "alias_of": ""}}
    out = {"AAAA": {"lid": "AAAV2", "datum": "MLLW", "minor": 4.0, "moderate": 5.0, "major": 6.0,
                    "mllw": {"minor": 4.0, "moderate": 5.0, "major": 6.0}}}
    p = tmp_path / "est.json"
    p.write_text(json.dumps({"same_site": {"CCCC": "AAAA"}, "stations": {
        "AAAA": {"categories": {"action": 2.0, "minor": 9.0}},
        "BBBB": {"categories": {"action": 2.0, "minor": 2.5, "moderate": 3.0, "major": 4.0}, "basis": "x"}}}))
    T.add_estimates(out, table, str(p))
    a, b, c = out["AAAA"], out["BBBB"], out["CCCC"]
    assert a["estimated"] == ["action"] and a["mllw"] == {"action": 3.5, "minor": 4.0, "moderate": 5.0, "major": 6.0}
    assert b["estimated"] == ["action", "minor", "moderate", "major"] and b["lid"] is None and b["mllw"]["major"] == 5.0
    assert "estimated" not in c and c["mllw"]["minor"] == 4.5          # same site: NWS's own, carried over in NAVD88
    # an estimate that replaces NWS's own levels (JLMV, 8 Dec 2026), NWS's kept for reference
    out["DDDD"] = {"lid": "DDDV2", "datum": "NAVD88", "action": 7.0, "minor": 9.0, "mllw": {"action": 8.7, "minor": 10.7}}
    table["DDDD"] = {"name": "D", "navd88": 1.7, "nws_lid": "DDDV2", "alias_of": ""}
    p.write_text(json.dumps({"stations": {"DDDD": {"categories": {"action": 3.0, "minor": 3.5}, "replaces_nws": True}}}))
    T.add_estimates(out, table, str(p))
    d = out["DDDD"]
    assert d["estimated"] == ["action", "minor"] and d["mllw"] == {"action": 4.7, "minor": 5.2}
    assert d["action"] == 3.0 and d["nws_own"] == {"action": 7.0, "minor": 9.0}
    lines, _, _ = C.datum_lines({}, "NAVD", 1.5, a["mllw"], estimated=set(a["estimated"]))
    names = [l["name"] for l in lines]
    assert "Est. Action" in names and "Minor" in names and all(l["key"] != "Est. Action" for l in lines)


def test_charts_run_from_lat_to_hat_in_both_datums():
    from stormsense import charts as C
    d = {"HAT": 3.70, "MHHW": 2.76, "MSL": 1.36, "MLLW": 0.0, "LAT": -0.87, "NAVD88": 1.61}
    lines, hat, hk = C.datum_lines(d, "MLLW", 1.61, {"action": 4.5})
    keys = {l["key"]: l["value"] for l in lines}
    assert (hat, hk) == (3.70, "HAT") and keys["LAT"] == -0.87 and "Action" not in keys
    # NAVD88: no tidal datums; the MLLW line to the Action line, always in view
    lines, top, hk = C.datum_lines(d, "NAVD", 1.61, {"action": 4.5, "minor": 5.0})
    keys = {l["key"]: l["value"] for l in lines}
    assert (top, hk) == (2.89, None) and "HAT" not in keys and "LAT" not in keys and keys["MLLW"] == -1.61
    assert C.datum_lines(d, "NAVD", 1.61)[1:] == (2.09, None)                            # no Action: up to HAT
    assert C.datum_lines({"MSL": 1.0, "MLLW": 0.0}, "MLLW", None)[1:] == (1.0, "MSL")    # no HAT: the top is MSL
    assert C.datum_lines(d, "NAVD", None)[1] is None                                     # no NAVD88: fit the data
    assert "hatSteps" in open(C.__file__).read() and C.HAT_STEPS == 10 and C.LAT_STEPS == 5
