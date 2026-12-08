import json

import pandas as pd

from stormsense import flags as FL


def test_laskin_rd_is_flagged_from_29_november(tmp_path, monkeypatch):
    assert FL.active("VALR", "2026-11-28T23:00Z") is None
    assert FL.active("VALR", "2026-12-06T12:00Z")["source"] == "manual"
    t = pd.date_range("2026-11-28T22:00Z", periods=3, freq="h")
    assert list(FL.flagged_at("VALR", t)) == [False, False, True]
    assert FL.overlaps("VALR", "2026-11-27", "2026-11-29T06:00Z") and not FL.overlaps("SWPT", "2026-11-27", "2026-12-06")


def test_automatic_flags_are_read_from_their_own_file_and_end(tmp_path, monkeypatch):
    man, auto = tmp_path / "flagged.json", tmp_path / "flagged_auto.json"
    man.write_text(json.dumps({"flags": []}))
    auto.write_text(json.dumps({"flags": [{"station": "USLB", "since": "2026-12-01T00:00Z", "until": "2026-12-03T00:00Z",
                                           "source": "auto"}]}))
    monkeypatch.setattr(FL, "FILES", [str(man), str(auto)])
    assert FL.active("LONV", "2026-12-02") is not None          # a former id reads as today's (USLB -> LONV)
    assert FL.active("LONV", "2026-12-04") is None


def test_crest_leaves_out_scores_inside_a_flag_and_keeps_those_before():
    from crest import build
    sc = pd.DataFrame({"station": ["VALR", "VALR", "SWPT"], "t0": ["2026-11-25T00:00Z", "2026-11-28T00:00Z", "2026-11-28T00:00Z"],
                       "lead_end": ["2026-11-25T12:00Z", "2026-11-29T12:00Z", "2026-11-29T12:00Z"], "span_h": [12, 12, 12]})
    out = build.without_flagged(sc)
    assert list(out.index) == [0, 2]


def test_skill_bar_chart_bands_and_ticks():
    from crest import arcgis_dashboard as D
    g = D.skill_bar_axes()[1]["guides"]
    fills = [x for x in g if x.get("end") is not None]
    assert [(x["start"], x["end"]) for x in fills] == [(0.0, 0.45), (0.45, 0.75), (0.75, 1.0)]
    assert all(x["style"]["color"][3] == 128 for x in fills)
    assert sorted(x["start"] for x in g if x.get("end") is None) == [0.0, 0.25, 0.5, 0.75, 1.0]


def test_run_observation_times_are_read_as_utc():
    from datetime import datetime, timezone
    import numpy as np
    t = np.array([datetime(2026, 11, 28, 23, tzinfo=timezone.utc), datetime(2026, 11, 29, 1, tzinfo=timezone.utc)])
    assert list(FL.flagged_at("VALR", t)) == [False, True]
