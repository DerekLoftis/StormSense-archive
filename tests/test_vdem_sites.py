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
                       "devices": {"stage": {"stage": {"latest": 6.4, "sensorElev": 6.0}}, "rain": {"rain1h": {"latest": 0}}}}}


def test_a_packed_field_is_base64_of_zlib_json():
    packed = base64.b64encode(zlib.compress(json.dumps([SITE]).encode())).decode()
    assert vdem_sites.unpack(packed) == [SITE]


def test_a_stage_sensor_reads_down_to_the_water():
    row = vdem_sites.site_row(SITE)
    assert row["name"] == "Ragged Island Creek at US 17" and (row["lat"], row["lon"]) == (36.96, -76.52)
    assert row["stage_level"] == -0.4 and row["county"] == "Isle of Wight" and "rain.rain1h=0" in row["sensors"]
    hist = vdem_sites.history_rows(SITE, {"timestamps": [1795000000, 1795000360],
                                          "stage": {"stage": [6.0, None]}, "rain": {"rain1h": [0, 0.1]}})
    assert hist[0][0] == datetime.fromtimestamp(1795000000, timezone.utc)
    assert hist[0][1]["stage_level"] == 0.0 and "stage_level" not in hist[1][1] and hist[1][1]["rain.rain1h"] == 0.1
