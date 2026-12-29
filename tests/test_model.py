"""Offline tests (no network): QC, the 6-minute clock, source parsers, and the tide fit's
JSON round trip.    python -m pytest tests  (or python tests/test_offline.py)"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stormsense import corrector, obs, station, surge, tide  # noqa: E402
from stormsense import stations as S  # noqa: E402

T0 = datetime(2026, 9, 1, tzinfo=timezone.utc)


def series(hours, step_min=6, f=lambda h: 1.3 + np.cos(2 * np.pi * h / 12.42)):
    t = np.array([T0 + timedelta(minutes=step_min * i) for i in range(int(hours * 60 / step_min))])
    h = np.array([(x - T0).total_seconds() / 3600 for x in t])
    return t, f(h)


def test_qc_drops_spikes_range_and_stuck_runs():
    t, v = series(24)
    v = v.copy()
    v[50] += 3.0          # spike
    v[60] = 99.0          # out of range
    v[100:115] = v[100]   # stuck for 84 minutes
    tq, vq = obs.qc(t, v)
    assert 99.0 not in vq
    assert t[50] not in set(tq)
    assert not any(t[100] <= x <= t[114] for x in tq)
    assert len(tq) > len(t) - 25


def test_spike_check_keeps_small_steps_and_smooth_peaks():
    # Derek, 2026-12-29: a reading within 0.5 ft of the last reading kept still posts, and one within 0.25 ft of
    # the mean of its neighbors is never a spike; a run of bad readings cannot chain itself through
    t, v = series(24, step_min=15, f=lambda h: 1.3 + 0.3 * np.cos(2 * np.pi * h / 12.42))
    v = v.copy()
    v[40] += 0.45                     # a 0.45 ft wobble: kept
    v[60] += 0.8                      # off the median and 0.8 ft from the reading before: a spike
    v[70:80:2] += 3.0                 # a sensor flicking to a false level and back (Ragged Island Creek, Dec 2026)
    v[90:93] += np.array([0.4, 0.9, 1.4])   # bad readings stepping away from the water
    ok = obs._spike_ok(v, t=t)
    assert ok[40] and not ok[60]
    assert not ok[70:80:2].any() and ok[71:80:2].all()
    assert ok[90] and not ok[92]      # a step within 0.5 ft of good water posts; one 1.4 ft away does not
    # a sharp real high water at a 15-minute gauge (3 ft in two hours): on the curve its neighbors make, kept
    for w in (0.8, 1.2, 2.0):
        t2, v2 = series(24, step_min=15, f=lambda h: 1.3 + 3.0 * np.exp(-((h - 12) / w) ** 2))
        assert obs._spike_ok(v2, t=t2).all()


def test_fetch_reports_spikes():
    t, v = series(24)
    v = v.copy()
    v[50] += 3.0
    info = {"chain": [("x", "1")], "floor": None, "false_level": None}
    orig = obs.fetch_raw
    obs.fetch_raw = lambda st, a, b, info, used=None: (t, v)
    try:
        spikes = {}
        tq, _ = obs.fetch("ZZ", t[0], t[-1], info, {}, spikes)
    finally:
        obs.fetch_raw = orig
    assert list(spikes["ZZ"][0]) == [t[50]] and abs(spikes["ZZ"][1][0] - v[50]) < 1e-9
    assert t[50] in set(tq)           # the 6-minute clock fills the hole from its neighbors


def test_qc_keeps_the_tide_of_an_hourly_gauge():
    # Bladensburg (BLDM2) reports hourly: 15 readings span most of a tide, and the spike check took
    # the tide itself for spikes (6 readings of 707 kept on 29 Nov 2026)
    t, v = series(24 * 10, step_min=60, f=lambda h: 1.3 + 1.5 * np.cos(2 * np.pi * h / 12.42))
    v = v.copy()
    v[100] += 3.0
    tq, vq = obs.qc(t, v)
    assert t[100] not in set(tq) and len(tq) >= len(t) - 3
    # off the 6-minute clock (readings at :55): the hours between readings are filled in, not dropped
    t2 = np.array([x + timedelta(minutes=55) for x in tq])
    g, _ = obs.on_six_minutes(t2, vq)
    assert len(g) > 9 * len(t2)


def test_qc_flags_keep_every_reading_and_say_why():
    t, v = series(24)
    v = v.copy()
    v[50] += 3.0
    v[60] = 99.0
    v[100:115] = v[100]
    tf, vf, f = obs.qc_flags(t[::-1], v[::-1])  # sorted on the way
    assert len(tf) == len(t) and tf[0] == t[0]
    assert f[60] == 1 and f[50] == 2 and (f[100:115] == 3).all()
    tq, _ = obs.qc(t, v)
    assert list(tq) == list(tf[f == 0])


def test_flatline_keeps_short_holds():
    t, v = series(6)
    v = v.copy()
    v[10:13] = v[10]  # 18-minute hold, like USBB's steps: kept
    assert len(obs.flatline(t, v)[0]) == len(t)


def test_six_minute_clock_from_15_minutes_and_gaps():
    t, v = series(12, step_min=15)
    keep = np.ones(len(t), bool)
    keep[20:26] = False  # a 105-minute gap is not filled
    t6, v6 = obs.on_six_minutes(t[keep], v[keep])
    assert all(x.minute % 6 == 0 and x.second == 0 for x in t6)
    assert not any(t[20] < x < t[25] for x in t6)
    exact = 1.3 + np.cos(2 * np.pi * np.array([(x - T0).total_seconds() / 3600 for x in t6]) / 12.42)
    assert np.max(np.abs(v6 - exact)) < 0.05


def test_parse_nwis_and_ogc():
    nwis = {"value": {"timeSeries": [{"variable": {"variableCode": [{"value": "62620"}], "noDataValue": -999999.0},
                                      "values": [{"value": [{"value": "1.25", "dateTime": "2026-10-20T08:00:00.000-04:00"},
                                                            {"value": "-999999", "dateTime": "2026-10-20T08:15:00.000-04:00"}]}]}]}}
    t, v = obs.parse_nwis(json.dumps(nwis))
    assert list(v) == [1.25] and t[0] == datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
    ogc = {"features": [{"properties": {"time": "2026-10-20T12:00:00+00:00", "value": "0.5"}}],
           "links": [{"rel": "next", "href": "https://x/next"}]}
    t, v, nxt = obs.parse_ogc(json.dumps(ogc))
    assert list(v) == [0.5] and nxt == "https://x/next"


def test_tide_fit_json_round_trip():
    t, v = series(24 * 60, step_min=60, f=lambda h: 1.3 + np.cos(2 * np.pi * h / 12.4206) + 0.3 * np.cos(2 * np.pi * h / 23.9345))
    coef = tide.fit(t, v, 37.0)
    doc = json.loads(json.dumps(tide.to_json(coef, station="TEST")))
    back = tide.from_json(doc)
    ahead = [T0 + timedelta(days=70, hours=k) for k in range(48)]
    assert np.allclose(tide.predict(coef, ahead), tide.predict(back, ahead), atol=1e-9)
    h = np.array([(x - T0).total_seconds() / 3600 for x in ahead])
    truth = 1.3 + np.cos(2 * np.pi * h / 12.4206) + 0.3 * np.cos(2 * np.pi * h / 23.9345)
    assert np.sqrt(np.mean((tide.predict(back, ahead) - truth) ** 2)) < 0.05


def test_station_table():
    table = obs.stations()
    assert {"SWPT", "BRDH", "LTCV-X", "CNRC"} <= set(table)
    assert not any(st.startswith(("NN", "VB")) or st in ("USNW", "USPF", "USSV") for st in table)
    assert all(r["navd88"] is not None for r in table.values())
    assert table["USNR"]["alias_of"] == "NMDV"
    # a station that is another gauge's record stands on that gauge's datum
    for st, r in table.items():
        if r["alias_of"] and not r["note"].lower().startswith("stand-in"):
            assert r["alias_of"] in table and r["navd88"] == table[r["alias_of"]]["navd88"], st
    # USGS ended its own record at Chincoteague and Saxis (1 Apr 2026): the sites report as CHIV and SAXV
    assert table["USCB"]["alias_of"] == "CHIV" and table["USSC"]["alias_of"] == "SAXV"
    # the tidal gauges added 29 Nov 2026 each have a source, an NWS id and a datum sheet with a NAVD88 tie
    for st in ("RESV", "LABV", "WNMV"):
        r = table[st]
        assert r["chain"] and r["nws_lid"] and r["lat_f"] and abs(S.datums(st)["NAVD88"] - r["navd88"]) < 1e-9, st
    # a station that follows another gauge reads the same numbers above MLLW as that gauge, so its NAVD88 tie is
    # the gauge's less the height it stands above it, and it has readings of its own and a floor
    follows = json.load(open(os.path.join(S.DATA, "follows.json")))
    assert [st for st, r in table.items() if r["follows"]] == ["CHVM", "HPKV"] and table["SWPT"]["floor"] is None
    for st, r in table.items():
        if r["follows"]:
            g, f = table[r["follows"]], follows[st]
            assert not g["follows"] and not g["alias_of"] and r["chain"] and not r["alias_of"], st
            assert abs(r["navd88"] - (g["navd88"] - f["above_gauge_ft"])) < 1e-9, st
            assert abs(S.datums(st)["NAVD88"] - r["navd88"]) < 1e-9 and S.datums(st)["MHHW"] == S.datums(r["follows"])["MHHW"]
            assert abs(r["floor"] - (f["floor_ft"] + r["stage_to_mllw"])) < 1e-9, st


def test_a_channel_resting_on_its_floor_is_not_a_stuck_sensor():
    t = np.array([T0 + timedelta(hours=i) for i in range(12)])
    v = np.array([3.1, 2.7, 2.58, 2.58, 2.58, 2.58, 2.9, 3.4, 3.4, 3.4, 3.4, 3.0])
    _, _, f = obs.qc_flags(t, v)
    assert list(f[2:6]) == [3, 3, 3, 3] and list(f[7:11]) == [3, 3, 3, 3]
    _, _, f = obs.qc_flags(t, v, floor=2.58)
    assert list(f[2:6]) == [0, 0, 0, 0] and list(f[7:11]) == [3, 3, 3, 3]   # held above the floor: still stuck
    assert len(obs.qc(t, v, floor=2.58)[0]) == 8


def test_a_following_station_publishes_nothing_below_its_floor():
    from stormsense import build
    nan = np.nan
    tide_ = np.array([nan, 1.0, 2.0, 3.0, 4.0])
    prim = {"astro_tide": tide_.copy(), "SSforecast": tide_ + np.array([nan, 0.5, 0.5, -1.5, 0.5]),
            "residual": np.array([nan, 0.5, 0.5, -1.5, 0.5]), "surge": np.array([nan, 0.3, 0.3, -1.7, 0.3]),
            "bias": np.array([nan, 0.2, 0.2, 0.2, 0.2])}
    cols = {"observed": np.array([2.0, nan, nan, nan, nan]), "petss": tide_ - 1.0, "petss_surge": np.full(5, -1.0)}
    lo, hi = build.hold(cols, prim, tide_ - 2.0, tide_ + 2.0, 2.58)
    assert np.isnan(prim["SSforecast"][0]) and list(prim["SSforecast"][1:]) == [2.58, 2.58, 2.58, 4.5]
    assert list(prim["astro_tide"][1:]) == [2.58, 2.58, 3.0, 4.0]
    np.testing.assert_allclose(prim["residual"][1:], [0, 0, -0.42, 0.5], atol=1e-12)
    np.testing.assert_allclose((prim["surge"] + prim["bias"])[1:], prim["residual"][1:], atol=1e-12)
    assert list(prim["bias"][1:]) == [0, 0, 0, 0.2]                  # where the floor cuts, all of the residual is surge
    assert cols["observed"][0] == 2.0 and list(cols["petss"][1:]) == [2.58, 2.58, 2.58, 3.0] and cols["petss_surge"][1] == -1.0
    assert list(lo[1:]) == [2.58, 2.58, 2.58, 2.58] and list(hi[1:]) == [3.0, 4.0, 5.0, 6.0]
    assert build.held(tide_, None) is tide_


def test_surge_blend_starts_at_gauge_and_relaxes_to_members():
    t0 = T0 + timedelta(hours=24)
    grid = np.array([T0 + timedelta(minutes=6 * i) for i in range(961)])  # t0-24 h .. t0+72 h
    lead = surge.lead_hours(grid, t0)
    tide_ = 1.3 + np.cos(2 * np.pi * lead / 12.42)
    observed = np.where(lead <= 0, tide_ + 0.8, np.nan)          # 0.8 ft residual now
    future = np.where(lead > 0, 1.0, np.nan)                   # no past: nothing to line up
    cols = {"observed": observed, "petss": (tide_ + 0.2) * future, "stofs2d": (tide_ + 0.4) * future}
    out, notes = surge.forecast(grid, t0, cols, tide_)
    f = out["stormsense"] - tide_
    near, far = (lead > 0) & (lead < 0.3), lead > 70
    assert abs(np.nanmean(f[near]) - 0.8) < 0.02                 # starts from the gauge
    assert abs(np.nanmean(f[far]) - 0.3) < 0.02                  # equal weights: mean of 0.2 and 0.4
    assert np.all(out["stormsense_p10"][lead > 0] < out["stormsense"][lead > 0])
    skill = {"petss": {"0-12": 0.1, "12-36": 0.1, "36-72": 0.1}, "stofs2d": {"0-12": 0.3, "12-36": 0.3, "36-72": 0.3}}
    f2 = surge.forecast(grid, t0, cols, tide_, skill)[0]["stormsense"] - tide_
    assert abs(np.nanmean(f2[far]) - 0.22) < 0.01                # 1/RMSE^2 weights favour P-ETSS 9:1
    assert notes["members"] == ["petss", "stofs2d"]


def test_surge_member_lined_up_with_the_gauge_on_our_tide():
    t0 = T0 + timedelta(hours=24)
    grid = np.array([T0 + timedelta(minutes=6 * i) for i in range(961)])
    lead = surge.lead_hours(grid, t0)
    tide_ = 1.3 + np.cos(2 * np.pi * lead / 12.42)
    observed = np.where(lead <= 0, tide_ + 0.3, np.nan)
    # the member's surge is measured from a level 0.5 ft above our tide's, past and future alike
    cols = {"observed": observed, "petss": tide_ + 0.8}
    out, notes = surge.forecast(grid, t0, cols, tide_)
    f = out["stormsense"] - tide_
    assert abs(np.nanmean(f[lead > 70]) - 0.3) < 0.01          # stays with the gauge, not 0.8
    assert notes["member_offsets_ft"] == {"petss": -0.5}
    # station.primary hands the published guidance over the same way
    cols = {"observed": observed, "astro_tide": tide_}
    prim, used, _ = station.primary(grid, t0, cols, {"petss": np.full(len(grid), 0.8)}, {})
    assert used["36-72"] == "petss" and abs(np.nanmean(prim["residual"][lead > 70]) - 0.3) < 0.01


def test_surge_without_members_is_persistence():
    t0 = T0 + timedelta(hours=24)
    grid = np.array([T0 + timedelta(minutes=6 * i) for i in range(961)])
    lead = surge.lead_hours(grid, t0)
    tide_ = np.zeros(len(grid))
    out, _ = surge.forecast(grid, t0, {"observed": np.where(lead <= 0, 0.5, np.nan)}, tide_)
    k = np.argmin(np.abs(lead - 24))
    assert abs(out["stormsense"][k] - 0.5 / np.e) < 0.01


def _past_runs(scale, noise, n=12, seed=1):
    """Synthetic earlier runs at one gauge: the predicted surge is `scale` times what happened."""
    rng = np.random.default_rng(seed)
    runs, truth = {}, {}
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    for i in range(n):
        t0 = start + timedelta(hours=6 * i)
        grid = np.array([t0 - timedelta(hours=24) + timedelta(minutes=6 * k) for k in range(961)])
        lead = surge.lead_hours(grid, t0)
        hrs = np.array([(t - start).total_seconds() / 3600 for t in grid])
        tide_ = np.cos(2 * np.pi * hrs / 12.42)
        real = 0.8 * np.sin(2 * np.pi * hrs / 96.0)  # a slow surge, different in each run's window
        for t, v in zip(grid, tide_ + real + noise * rng.standard_normal(len(grid))):
            truth[t] = v
        pred = np.where(lead > 0, tide_ + scale * real, np.nan)
        runs[f"r{i:02d}"] = {"TEST": (grid, {"observed": np.where(lead <= 0, tide_ + real, np.nan), "pred": pred, "tide": tide_})}
    now = start + timedelta(hours=6 * n + 72)
    return runs, {"TEST": truth}, now


def _predict(grid, t0, cols):
    return cols["pred"], cols["tide"]


def test_corrector_learns_a_surge_scaling(monkeypatch):
    runs, truth, now = _past_runs(scale=1.5, noise=0.02)
    coefs, info = corrector.correction_for("TEST", runs, truth, now, _predict)
    for band in ("12-36", "36-72"):  # fitted and reported, not applied beyond 12 h
        assert coefs[band] == (0.0, 0.0) and not info["bands"][band]["applied"]
        assert abs(info["bands"][band]["fit_b"] + 1 / 3) < 0.02
    monkeypatch.setattr(corrector, "APPLY_BANDS", ("0-12", "12-36", "36-72"))
    coefs, info = corrector.correction_for("TEST", runs, truth, now, _predict)
    assert info["applied"]
    for band in ("12-36", "36-72"):
        a, b = coefs[band]
        assert abs(info["bands"][band]["fit_b"] + 1 / 3) < 0.02  # truth = pred / 1.5: b = -1/3 ...
        assert -0.3 < b < -0.15 and abs(a) < 0.05                # ... applied shrunk by n / (n + K)


def test_corrector_leaves_noise_alone():
    runs, truth, now = _past_runs(scale=1.0, noise=0.3)
    coefs, info = corrector.correction_for("TEST", runs, truth, now, _predict)
    assert all(abs(a) < 0.03 and abs(b) < 0.05 for a, b in coefs.values())


def test_corrector_needs_enough_runs_and_starts_at_the_gauge():
    runs, truth, now = _past_runs(scale=1.5, noise=0.02, n=3)
    coefs, info = corrector.correction_for("TEST", runs, truth, now, _predict)
    assert not info["applied"]
    t0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
    grid = np.array([t0 + timedelta(minutes=6 * k) for k in range(721)])
    c = corrector.correction(grid, t0, np.full(len(grid), 2.0), {"0-12": (0.25, 0.5), "12-36": (0.25, 0.5), "36-72": (0.25, 0.5)})
    assert c[0] == 0 and abs(c[-1] - corrector.CAP_FT) < 1e-9


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_plain_scores_fit_under_the_limit(tmp_path):
    """scores.csv keeps the newest whole cycles under the size limit (GitHub refuses files over 100 MiB)."""
    import pandas as pd
    from stormsense import skill
    cycles = [f"2026-11-{d:02d}T00Z" for d in range(1, 11)]
    pub = pd.DataFrame({"cycle": [c for c in cycles for _ in range(50)], "station": "SWPT", "rmse": 0.1234})
    full = len(pub.to_csv(index=False, float_format="%.4f").encode())
    path = tmp_path / "scores.csv"
    first = skill.write_plain_scores(str(path), pub, limit=full // 2)
    kept = pd.read_csv(path)
    assert path.stat().st_size <= full // 2
    assert first == kept["cycle"].min() and kept["cycle"].max() == cycles[-1]
    assert kept.groupby("cycle").size().eq(50).all()           # whole cycles only
    assert skill.write_plain_scores(str(path), pub, limit=full + 10) == cycles[0]
    assert len(pd.read_csv(path)) == len(pub)


def test_qc_drops_a_plateau_that_steps_away_and_back():
    # YRCG 26 Nov 2026: the real-time feed jumped ~10 ft for 12 minutes, then for 72 minutes, through
    # a half-way 6-minute average; the rolling median keeps a plateau longer than half its window
    t, v = series(24, f=lambda h: 4.0 + np.cos(2 * np.pi * h / 12.42))
    v = v.copy()
    v[100], v[101] = v[99] + 5.0, v[99] + 6.0   # 12-minute spike through a ramp, under the 14 ft range
    v[150] = v[149] + 3.0
    v[151:163] = v[149] + 6.0                   # 78-minute plateau
    tf, vf, f = obs.qc_flags(t, v)
    assert (f[100:102] > 0).all() and (f[150:163] == 4).all()  # the short one is a plain spike
    assert (f[:100] == 0).all() and (f[102:150] == 0).all() and (f[163:] == 0).all()


def test_qc_step_block_open_at_the_end_is_dropped_but_a_lasting_shift_is_kept():
    t, v = series(24)
    v = v.copy()
    v[-8:] += 5.0                                # still up when the run starts: not used
    _, _, f = obs.qc_flags(t, v)
    assert (f[-8:] == 4).all() and (f[:-8] == 0).all()
    t, v = series(24)
    v = v.copy()
    v[100:] += 2.0                               # a datum change lasting 14 h: kept
    _, _, f = obs.qc_flags(t, v)
    assert not (f == 4).any()


def test_qc_step_check_leaves_fast_real_water_alone():
    # 0.8 ft per 6 minutes (RDIV, HPPV in the Nov 2026 nor'easter) and readings across a 2-hour gap
    t, v = series(24, f=lambda h: 1.3 + 3.0 * np.sin(2 * np.pi * h / 3.0))
    keep = np.ones(len(t), bool)
    keep[60:80] = False
    _, _, f = obs.qc_flags(t[keep], v[keep])
    assert not (f == 4).any()


def _six_minutes(hours, t0=None):
    t0 = t0 or datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)
    return np.array([t0 + timedelta(minutes=6 * k) for k in range(int(hours * 10) + 1)])


def test_an_outage_is_a_gap_on_the_runs_grid_not_a_line():
    """CBBT was down from 08:36Z to 19:00Z on 26 Nov 2026, through the storm's peak: the run's observed
    column drew a straight line across it, and the charts, the scores and the corrector took it for the gauge."""
    from stormsense import station as STN
    t = _six_minutes(24)
    v = 2 + 2 * np.sin(np.arange(len(t)) / 20.0)
    keep = (t <= t[86]) | (t >= t[190])                    # silent for 10.4 hours
    obs = (t[keep], v[keep])
    gap = STN.obs_gap(obs, t[-1])
    assert gap == timedelta(minutes=30)
    on = STN.on_grid(obs, t, gap)
    assert np.isnan(on[87:190]).all() and not np.isnan(on[[86, 190]]).any()
    assert not np.isnan(STN.on_grid(obs, t)[87:190]).any()   # the members' lines are still drawn through
    short = (t <= t[100]) | (t >= t[104])                  # 24 minutes: within the gauge's own filling
    assert not np.isnan(STN.on_grid((t[short], v[short]), t, gap)).any()
    hourly = (t[::10], v[::10])                            # a gauge that reports every hour is not out in between
    assert STN.obs_gap(hourly, t[-1]) == timedelta(hours=2)
    assert not np.isnan(STN.on_grid(hourly, t, STN.obs_gap(hourly, t[-1]))).any()


def test_chart_points_break_the_line_at_an_outage():
    from stormsense import charts as C
    t = _six_minutes(3)
    v = np.linspace(1, 2, len(t))
    v[10:20] = np.nan
    plain = C.pts(t, v)
    assert len(plain) == len(t) - 10 and all(p[1] is not None for p in plain)
    broken = C.pts(t, v, timedelta(minutes=9))
    assert len(broken) == len(plain) + 1
    k = [i for i, p in enumerate(broken) if p[1] is None]
    assert k == [10] and broken[9][0] < broken[10][0] < broken[11][0]


def test_archived_runs_lose_the_line_they_drew_across_an_outage():
    from stormsense.obs import without_bridges
    rng = np.random.default_rng(3)
    v = np.round(2 + 2 * np.sin(np.arange(400) / 20.0) + rng.normal(0, 0.02, 400), 3)
    real = v.copy()
    v[100:204] = np.round(np.linspace(v[100], v[203], 104), 3)      # the line across the outage, ends real
    out = without_bridges(v)
    assert np.isnan(out[101:203]).all() and out[100] == v[100] and out[203] == v[203]
    assert np.array_equal(out[:100], real[:100]) and np.array_equal(out[204:], real[204:])
    assert np.array_equal(without_bridges(real), real)             # a gauge's own readings are left alone
    start = np.concatenate([np.round(np.linspace(1.0, 1.5, 40), 3), real[:100]])   # the window opens inside a line
    assert np.isnan(without_bridges(start)[:39]).all()
    with_gap = real.copy()
    with_gap[50:60] = np.nan
    assert np.array_equal(np.isnan(without_bridges(with_gap)), np.isnan(with_gap))


def test_petss_reaches_the_last_step_of_the_72_hour_grid():
    """P-ETSS's 6-minute forecast used to stop at 71.9 h while the run's grid ends at 72.0 h, so the
    last value lost P-ETSS (and the StormSense blend its P-ETSS share) and jumped toward the tide."""
    from stormsense import petss
    cycle = T0
    hrs = np.arange(-24, 103)
    tt = np.array([cycle + timedelta(hours=int(h)) for h in hrs])
    tide_ = 1.3 + np.cos(2 * np.pi * hrs / 12.42)
    s = np.full(len(hrs), 1.5)  # a steady 1.5 ft surge
    st = {"time": tt, "TIDE": tide_, "SURGE": s, "TWL": tide_ + s, "TWL90p": tide_ + s - 0.3,
          "TWL10p": tide_ + s + 0.3, "SURGE90p": s - 0.3, "SURGE10p": s + 0.3}
    t0 = cycle + timedelta(hours=3, minutes=12)
    f = petss.forecast(st, t0, cycle, hours=station.HOURS)
    grid = station.grid_for(t0)
    assert f["time"][-1] == grid[-1]
    surge_ = station.on_grid((f["time"], f["residual"]), grid)
    last = surge_[grid >= t0]
    assert not np.isnan(last[-1]) and abs(last[-1] - last[-2]) < 0.01


def test_no_step_where_a_member_or_the_picked_guidance_ends_early():
    t0 = T0 + timedelta(hours=24)
    grid = np.array([T0 + timedelta(minutes=6 * i) for i in range(961)])
    lead = surge.lead_hours(grid, t0)
    tide_ = 1.3 + np.cos(2 * np.pi * lead / 12.42)
    observed = np.where(lead <= 0, tide_ + 0.5, np.nan)
    short = np.where((lead > 0) & (lead <= 18), tide_ + 1.5, np.nan)  # a member that stops at 18 h, 1 ft above the other
    cols = {"observed": observed, "petss": tide_ + 0.5, "nwm_short": short}
    f = surge.forecast(grid, t0, cols, tide_)[0]["stormsense"] - tide_
    fut = lead > 0
    assert np.nanmax(np.abs(np.diff(f[fut]))) < 0.1    # was a 0.5 ft step at 18 h
    # the primary forecast: picked guidance ends at 50 h inside the 36-72 band, P-ETSS takes over
    cols = {"observed": observed, "astro_tide": tide_, "nws": np.where((lead >= 0) & (lead <= 50), tide_ + 1.5, np.nan),
            "petss": tide_ + 0.5}
    prim, used, _ = station.primary(grid, t0, cols, {}, {"36-72": "nws"})
    r = prim["residual"][lead >= 0]
    assert used["36-72"] == "nws" and np.nanmax(np.abs(np.diff(r))) < 0.1


def test_renamed_stations_keep_their_files_and_their_history(tmp_path):
    # Derek, 2026-11-29: the USGS gauges take their proposed ids, GS01/GS02 become CRAM/PRLL
    table = S.load()
    assert S.RENAMED["USJT"] == "JSFV" and S.RENAMED["GS01"] == "CRAM" and S.RENAMED["GS02"] == "PRLL"
    assert not set(S.RENAMED) & set(table) and set(S.RENAMED.values()) <= set(table)
    assert all(S.datums(n) for n in S.RENAMED.values())
    assert table["USNR"]["alias_of"] == "NMDV" and table["JSFV"]["tidewatch_id"] == "USJT"   # Tidewatch keeps its own ids
    assert S.current("USJT") == "JSFV" and S.current("SWPT") == "SWPT" and S.current("USLN-X") == "LTCV-X"
    # a published site keeps a file under the former name: a forwarding page, copies of the data
    d = tmp_path / "fore72"
    d.mkdir()
    (d / "JSFV_fore72_MLLW.html").write_text("<html>new</html>")
    (d / "JSFV_fore72_MLLW.csv").write_text("a,b\n1,2\n")
    (d / "SWPT_fore72_MLLW.csv").write_text("a\n")
    assert S.former_files(str(tmp_path)) == 2
    assert (d / "USJT_fore72_MLLW.csv").read_text() == "a,b\n1,2\n" and not (d / "USSWPT_fore72_MLLW.csv").exists()
    page = (d / "USJT_fore72_MLLW.html").read_text()
    assert 'url=JSFV_fore72_MLLW.html' in page and "location.search" in page
    # an archived run made under the former id is read under the new one
    from stormsense import archive
    run = tmp_path / "ensemble_2026-11-20T00Z"
    (run / "ens72").mkdir(parents=True)
    (run / "ens72" / "USJT_ens72_MLLW.csv").write_text("date_time_z,observed_ft,petss_ft\n2026-11-20T00:00:00Z,1.0,1.1\n")
    assert list(archive.read_run(str(run))) == ["JSFV"]
    import pandas as pd
    assert list(S.renamed_frame(pd.DataFrame({"station": ["USJT", "SWPT"]}))["station"]) == ["JSFV", "SWPT"]


def test_ncsv_is_published_as_nswv_under_both_former_names(tmp_path):
    # Derek, 2026-12-09: NCSV (formerly USSB) is USGS 01484812 = NWS NSWV2, so it is NSWV
    table = S.load()
    assert "NSWV" in table and "NCSV" not in table and table["NSWV"]["nws_lid"] == "NSWV2"
    assert S.current("USSB") == S.current("NCSV") == "NSWV" and sorted(S.FORMER["NSWV"]) == ["NCSV", "USSB"]
    d = tmp_path / "fore72"
    d.mkdir()
    (d / "NSWV_fore72_NAVD.html").write_text("<html>new</html>")
    (d / "NSWV_fore72_NAVD.csv").write_text("a\n1\n")
    assert S.former_files(str(tmp_path)) == 4
    assert (d / "NCSV_fore72_NAVD.csv").read_text() == (d / "USSB_fore72_NAVD.csv").read_text() == "a\n1\n"
    assert "url=NSWV_fore72_NAVD.html" in (d / "USSB_fore72_NAVD.html").read_text()
    order = [s["id"] for g in json.load(open(os.path.join(S.DATA, "index_order.json")))["groups"] for s in g["stations"]]
    assert "NCSV" not in order and order.count("NSWV") == 1
