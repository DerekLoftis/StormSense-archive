"""The run's reader of VDEM's sensor map (stormsense/vdem.py) against a stand-in for the map's feed, and the
false-level check a sensor on it needed."""
import asyncio
import base64
import json
import math
import os
import threading
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from stormsense import stations as S
from stormsense import obs, vdem

T0 = 1795000000


def pack(o):
    return base64.b64encode(zlib.compress(json.dumps(o).encode())).decode()


def site(sid, name, elev):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-76.5, 37.0]},
            "properties": {"id": sid, "title": name, "devices": {"stage": {"stage": {"latest": 0.1, "sensorElev": elev}}}}}


FEATS = [site("SITE#creek", "A creek", 6.0), site("SITE#pond", "A pond", 500.0), site("SITE#new", "No survey yet", None)]


@pytest.fixture
def feed():
    """A WebSocket server that answers as the map's feed does (and drops the line once)."""
    websockets = pytest.importorskip("websockets")
    state = {"asked": [], "dropped": False}

    async def answer(ws):
        async for m in ws:
            m = json.loads(m)
            state["asked"].append(m)
            if m["action"] == "init":
                await ws.send(json.dumps({"action": "siteReadings", "id": "SITE#creek"}))
                await ws.send(json.dumps({"action": "init", "geoJson": {"features": pack(FEATS)}, "readingCategories": {}}))
            elif m["siteID"] == "SITE#pond" and not state["dropped"]:
                state["dropped"] = True
                await ws.close()
            else:
                n = 24 * 10 * m["hours"] // 24
                reading = [0.0, None] + [6.0 - math.cos(2 * math.pi * i * 0.1 / 12.42) for i in range(n)]
                await ws.send(json.dumps({"action": "history", "id": m["siteID"], "graphData": pack(
                    {"timestamps": [T0 + 360 * i for i in range(n + 2)], "stage": {"stage": reading}})}))

    loop = asyncio.new_event_loop()
    ready, box = threading.Event(), {}

    async def serve():
        async with websockets.serve(answer, "127.0.0.1", 0) as server:
            box["port"], box["stop"] = server.sockets[0].getsockname()[1], asyncio.Event()
            ready.set()
            await box["stop"].wait()

    th = threading.Thread(target=lambda: loop.run_until_complete(serve()), daemon=True)
    th.start()
    assert ready.wait(10)
    saved = dict(vdem._state)
    vdem._state.update(url=f"ws://127.0.0.1:{box['port']}", sites=None, records={})
    yield state
    vdem._state.update(saved)
    loop.call_soon_threadsafe(box["stop"].set)
    th.join(5)


def test_a_run_reads_all_its_sensors_once(feed):
    a = datetime.fromtimestamp(T0, timezone.utc)
    b = a + timedelta(days=3)
    vdem.prefetch(["creek", "pond", "new", "gone"], a, b)
    asked = len(feed["asked"])
    t, v = vdem.record("creek", a, b)
    assert len(feed["asked"]) == asked                      # answered from the run's own read
    assert t[0] == a + timedelta(minutes=12)                # the reading of no distance and the empty one are left out
    assert abs(v[0] - 1.0) < 1e-6 and -1.01 < v.min() < -0.99 and all(x <= b for x in t)
    assert len(vdem.record("pond", a, b)[0]) > 100          # the line the feed dropped was opened again
    for sid, why in (("new", "sensor elevation"), ("gone", "not on VDEM's map")):
        with pytest.raises(RuntimeError, match=why):
            vdem.record(sid, a, b)
    t2, _ = vdem.record("creek", a - timedelta(days=1), b)  # a longer window than the run read: asked for now
    assert len(feed["asked"]) > asked and len(t2) >= len(t)


def test_a_station_reads_its_sensor_as_navd88(feed):
    a = datetime.fromtimestamp(T0, timezone.utc)
    info = {"chain": [("vdem", "creek")], "navd88": 1.5, "note": ""}
    t, v = obs.fetch_raw("TEST", a, a + timedelta(days=2), info)
    assert abs(v[0] - 2.5) < 1e-6 and len(t) > 400


def test_a_sensor_surveyed_too_high_is_corrected_and_its_mllw_record_kept(feed):
    a = datetime.fromtimestamp(T0, timezone.utc)
    info = {"chain": [("vdem", "creek")], "navd88": 1.5 + 0.67, "offsets": {"vdem": -0.67}, "note": ""}
    t, v = obs.fetch_raw("TEST", a, a + timedelta(days=2), info)
    assert abs(v[0] - 2.5) < 1e-6                          # ft above MLLW as before the correction
    assert abs(v[0] - info["navd88"] - 0.33) < 1e-6         # ft NAVD88: 0.67 ft below the map's 1.0
    npsc = S.load()["NPSC"]                                 # Salters Creek at 16th St (Derek, 2026-11-29)
    assert npsc["offsets"] == {"vdem": -0.67} and abs(S.datums("NPSC")["NAVD88"] - npsc["navd88"]) < 1e-9


def test_readings_at_a_sensors_false_level_are_dropped_unless_the_water_is_there():
    t = np.array([datetime.fromtimestamp(T0 + 900 * i, timezone.utc) for i in range(96 * 6)])
    h = np.arange(len(t)) * 0.25
    tide = 1.4 + 1.5 * np.cos(2 * np.pi * h / 12.42)       # passes through 2.7 to 2.84 near every high water
    v = tide.copy()
    false = list(range(7, len(v), 23)) + [200, 201, 202, 203, len(v) - 1]
    v[false] = 2.77
    band = (2.70, 2.84)
    _, _, flags = obs.qc_flags(t, v, false=band)
    off = np.abs(tide - 2.77) > 0.2
    assert (flags[np.array(false)][off[np.array(false)]] == 5).all()     # false wherever the water was elsewhere
    real = (tide >= band[0]) & (tide <= band[1]) & ~np.isin(np.arange(len(v)), false)
    assert real.sum() > 20 and (flags[real] == 0).all()                  # the tide's own passage through the band stays
    kept = flags == 0
    assert np.abs(v[kept] - tide[kept]).max() < 0.2
    assert (obs.qc_flags(t, v)[2] == 5).sum() == 0                       # a station without a band is checked as before


def test_a_new_sensors_tide_is_carried_over_from_a_neighbour():
    """Eleven days of record with a surge in them: the neighbour's tide, scaled and shifted band by band,
    gives the new gauge's tide of the days after to a few hundredths."""
    from stormsense import stations, tide
    table = stations.load()
    truth = tide.from_json(tide.to_json(tide.load("WCKV")))
    truth.A = truth.A * 0.7                                  # a creek with 0.7 of the range ...
    truth.g = (truth.g + 25.0 * truth.aux.frq / 0.0805) % 360.0  # ... whose tide comes about 50 minutes later
    a = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
    t = np.array([a + timedelta(minutes=6 * i) for i in range(240 * 11)])
    h = np.arange(len(t)) * 0.1
    v = tide.predict(truth, list(t)) + 2.5 * np.exp(-((h - 210) / 14) ** 2) + 0.2 * np.sin(h / 60)
    v[500:620] = np.nan
    assert tide.fit_from_obs("NEW", t[~np.isnan(v)], v[~np.isnan(v)], 37.4) is None      # too short for its own analysis
    ahead = [t[-1] + timedelta(minutes=6 * i) for i in range(1, 721)]
    want = tide.predict(truth, ahead)
    for ref in ("WRVV", "WMPT"):
        fit, share = tide.carry_over(tide.load(ref), t, v)
        err = tide.predict(fit, ahead) - want
        assert share > 0.8 and np.sqrt(np.mean((err - err.mean()) ** 2)) < 0.08, ref
    assert tide.carry_over(tide.load("WRVV"), t[:600], v[:600]) is None                 # under four days: nothing yet
    # beside WCKV (the Mathews sensors near 37.41 N, 76.34 W have stored fits of their own since the refit of 29 Dec 2026)
    table["NEW"] = dict(table["WCKV"], lat_f=table["WCKV"]["lat_f"] + 0.01, lon_f=table["WCKV"]["lon_f"], alias_of="", follows="")
    near = tide.nearest_fits("NEW", table)
    # the four nearest stored fits (WCKV until the Mathews sensors got their own at 29 days, 29 Dec 2026)
    assert "NEW" not in near and len(near) == 4 and all(os.path.exists(os.path.join(tide.HARMONICS, f"{s}.json")) for s in near)
    got = tide.carried_from_neighbour("NEW", table, t, v)
    assert got[1] in near and got[2] > 0.8


def test_the_quarterly_search_tells_new_gauges_from_known_ones():
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
    import sensor_search
    from stormsense import stations
    table = stations.load()
    rdb = "\n".join(["# a comment", "agency_cd\tsite_no\tstation_nm\tsite_tp_cd\tdec_lat_va\tdec_long_va\tparm_cd\tbegin_date",
                     "5s\t15s\t50s\t7s\t16s\t16s\t5s\t10s",
                     "USGS\t01679024\tSW BRANCH BACK RIVER\tES\t37.078\t-76.342\t62620\t2026-05-27",
                     "USGS\t01679024\tSW BRANCH BACK RIVER\tES\t37.078\t-76.342\t00065\t2026-06-01",
                     "USGS\t0199\tA NEW CREEK\tST-TS\t37.3\t-76.4\t62620\t2027-01-05",
                     "USGS\t0200\tA WELL\tGW\t37.3\t-76.4\t62614\t2020-01-01",
                     "USGS\t0201\tA RIVER FLOW ONLY\tST\t37.3\t-78.4\t00060\t2020-01-01"])
    u = sensor_search.usgs(rdb)
    assert set(u) == {"01679024", "0199"} and u["01679024"]["parameters"] == ["62620", "00065"] and u["01679024"]["since"] == "2026-05-27"
    n = sensor_search.nwps(json.dumps({"gauges": [
        {"lid": "resv2", "name": "Jones Creek", "state": {"abbreviation": "VA"}, "latitude": 36.99, "longitude": -76.56},
        {"lid": "XXXM2", "name": "In Maryland", "state": {"abbreviation": "MD"}, "latitude": 38.5, "longitude": -76.5}]}))
    assert set(n) == {"RESV2"}
    m = sensor_search.vfms({"features": FEATS + [{"properties": {"id": "SITE#rain", "devices": {"precip": {}}}}]})
    assert set(m) == {"SITE#creek", "SITE#pond", "SITE#new"}
    before = {"taken": "2026-11-29", "nwps": {"RESV2": "Jones Creek", "OLDV2": "Gone"}, "usgs": {"01679024": "x"}, "vfms": {"SITE#creek": "A creek"}}
    new, gone = sensor_search.compare({"nwps": n, "usgs": u}, before, table)
    assert [(r["list"], r["id"]) for r in new] == [("usgs", "0199")] and new[0]["nearest"] and new[0]["stormsense"] == ""
    assert gone == [{"list": "nwps", "id": "OLDV2", "name": "Gone"}]          # the map was not read: nothing of it is gone
    new, _ = sensor_search.compare({"nwps": n, "usgs": u}, {}, table)
    assert {r["id"]: r["stormsense"] for r in new}["RESV2"] == "RESV" and {r["id"]: r["stormsense"] for r in new}["01679024"] == "LABV"
