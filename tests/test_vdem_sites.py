"""The reader of VDEM's sensor map (tools/vdem_sites.py): the feed's packed fields and the level a
stage sensor's reading stands for."""
import base64
import json
import os
import sys
import zlib
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import vdem_sites  # noqa: E402

SITE = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-76.52, 36.96]},
        "properties": {"id": "abc", "name": "Ragged Island Creek at US 17", "county": "Isle of Wight",
                       "devices": {"stage": {"stage": {"latest": -0.4, "sensorElev": 6.0, "referenceFrame": "NAVD88", "mllw": 0.0,
                                                       "graphSpecs": {"thresholds": [{"value": 2.0}, {"value": 2.5}]}}},
                                   "rain": {"rain1h": {"latest": 0}}}}}


def test_a_packed_field_is_base64_of_zlib_json():
    packed = base64.b64encode(zlib.compress(json.dumps([SITE]).encode())).decode()
    assert vdem_sites.unpack(packed) == [SITE]


def test_a_stage_sensor_reads_down_to_the_water():
    """The latest value is the level itself; the record is the distance down from the sensor."""
    row = vdem_sites.site_row(SITE)
    assert row["name"] == "Ragged Island Creek at US 17" and (row["lat"], row["lon"]) == (36.96, -76.52)
    assert row["stage_level"] == -0.4 and row["county"] == "Isle of Wight" and "rain.rain1h=0" in row["sensors"]
    assert row["stage_frame"] == "NAVD88" and row["stage_marks"] == "2.0 2.5"
    assert vdem_sites.has_stage(SITE) and vdem_sites.in_box(SITE, [-77.6, 36.5, -75.2, 39.1])
    assert not vdem_sites.in_box(SITE, [-80, 36.5, -77.6, 39.1]) and "Isle of Wight" in vdem_sites.props(SITE)
    hist = vdem_sites.history_rows(SITE, {"timestamps": [1795000000, 1795000360],
                                          "stage": {"stage": [6.0, None]}, "rain": {"rain1h": [0, 0.1]}})
    assert hist[0][0] == datetime.fromtimestamp(1795000000, timezone.utc)
    assert hist[0][1]["stage_level"] == 0.0 and "stage_level" not in hist[1][1] and hist[1][1]["rain.rain1h"] == 0.1


def test_a_tide_is_told_from_a_pond():
    import math
    import random
    random.seed(1)
    times = [datetime.fromtimestamp(1795000000 + 900 * i, timezone.utc) for i in range(96 * 30)]
    hours = [900 * i / 3600 for i in range(len(times))]
    creek = [1.1 * math.cos(2 * math.pi * h / 12.4206) + 0.3 * math.cos(2 * math.pi * h / 23.9345) + 0.5 * math.sin(h / 90) for h in hours]
    pond, level = [], 4.0
    for h in hours:  # a pond: slow drift, small noise, no tide
        level += random.gauss(0, 0.004)
        pond.append(level + random.gauss(0, 0.01))
    a, b = vdem_sites.tide_test(times, creek), vdem_sites.tide_test(times, pond)
    assert a["tidal"] and abs(a["m2_ft"] - 1.1) < 0.05 and 1.5 < a["daily_range_ft"] < 3
    assert not b["tidal"] and b["m2_ft"] < 0.02
    assert vdem_sites.tide_test(times[:100], creek[:100]) is None


def test_mean_high_and_low_waters_without_the_false_readings():
    import math
    times = [datetime.fromtimestamp(1795000000 + 900 * i, timezone.utc) for i in range(96 * 20)]
    hours = [900 * i / 3600 for i in range(len(times))]
    creek = [0.5 + 1.2 * math.cos(2 * math.pi * h / 12.4206) + 0.2 * math.cos(2 * math.pi * h / 23.9345) for h in hours]
    for i in range(50, len(creek), 97):
        creek[i] = 2.77  # the sensor's false level
    m = vdem_sites.tidal_means(times, creek)
    assert m["jumps"] >= 15 and m["jump_level"] in (2.75, 2.8)
    assert abs(m["mhw"] - 1.7) < 0.12 and abs(m["mlw"] + 0.7) < 0.12 and m["mhhw"] > m["mhw"] and m["mllw"] < m["mlw"]
    assert abs(m["msl"] - 0.5) < 0.05 and m["n_high"] > 30
    assert vdem_sites.tidal_means(times[:50], creek[:50]) is None
