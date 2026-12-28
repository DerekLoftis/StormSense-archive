"""The ArcGIS Online version of the inundation map: web map layers and the static depth pictures."""
import json
import os

import numpy as np

from inundation.agol import app, tiles


class _Ids(dict):
    def items(self):
        return [(k, i) for i, k in enumerate(("roads", "buildings", "roads_by_level", "buildings_by_level", "gauge_levels", "gauges",
                                               "localities", "gauge_boundaries", "drain_lines", "drain_points"))]


def _walk(layers):
    for l in layers:
        yield l
        yield from _walk(l.get("layers", []))


def test_webmap_has_scenario_and_flood_pictures():
    svc = {"url": "https://example/FeatureServer", "ids": _Ids()}
    wm = app.webmap(svc, svc, [("ev_2003_isabel", "2003 Hurricane Isabel")], base="https://x/")
    by = {l["id"]: l for l in _walk(wm["operationalLayers"])}
    scen = by["ss-scen-depth"]
    assert scen["visibilityMode"] == "exclusive" and len(scen["layers"]) == len(tiles.SCEN_LEVELS)
    shown = [l for l in scen["layers"] if l["visibility"]]
    assert len(shown) == 1 and shown[0]["templateUrl"] == "https://x/xyz/s/scen_055/{level}/{col}/{row}.png"
    assert by["ss-ev0-depth"]["templateUrl"].startswith("https://x/xyz/s/ev_2003_isabel/")
    assert len(by["ss-ev0-depth"]["tileInfo"]["lods"]) == tiles.STATIC_ZOOM + 1
    assert by["ss-bay"]["templateUrl"].startswith("https://x/bay/")
    json.dumps(wm)


def test_find_app_keeps_the_oldest_finished_one():
    have = [{"type": "Web Experience", "title": "StormSense Inundation Map  Virginia Coastal Zone", "id": "new", "created": 3, "url": "u"},
            {"type": "Web Experience", "title": "StormSense Inundation Map  Virginia Coastal Zone", "id": "old", "created": 2, "url": "u"},
            {"type": "Web Experience", "title": "StormSense Inundation Map  Virginia Coastal Zone", "id": "unfinished", "created": 1},
            {"type": "Web Map", "title": "StormSense Inundation Map", "id": "map", "created": 0}]
    assert app.find_app(have)["id"] == "old"
    assert app.find_app([]) is None


def test_static_sets_and_depth_classes(tmp_path):
    site = tmp_path
    os.makedirs(site / "a")
    ev = {"events": [{"id": "2003-isabel", "name": "2003 Hurricane Isabel", "stations": {"SWPT": {"f": [1.0, 7.9, None, 6.0]}}}]}
    (site / "a" / "events.json").write_text(json.dumps(ev))
    A = {"areas": [{"name": "a", "stations": ["SWPT", "KPTV"]}]}
    sets = tiles.static_sets(str(site), A)
    keys = [k for k, _, _ in sets]
    assert keys[:2] == ["scen_020", "scen_025"] and keys[-1] == "ev_2003_isabel"
    assert dict((k, m) for k, _, m in sets)["ev_2003_isabel"]["a"] == [790, None]
    assert tiles.depth_class(np.array([10, 50, 51, 100, 101, 250, 999, 1000])).tolist() == [0, 0, 1, 1, 2, 3, 10, 10]


def test_arcgis_page(tmp_path):
    """site.write_arcgis fills in the web map, the SDK version and no portal, and the plot it embeds sends its state."""
    from inundation import site
    site.write_arcgis(str(tmp_path))
    html = (tmp_path / "arcgis" / "index.html").read_text()
    assert "__WEBMAP__" not in html and "__JSAPI__" not in html and "__PORTAL__" not in html
    assert app.WEBMAP_ID in html and f"https://js.arcgis.com/{app.JSAPI}/" in html
    assert "plot=1" in html and "sync=1" in html
    sw = open(os.path.join(os.path.dirname(__file__), "..", "inundation", "templates", "statewide.html")).read()
    assert "function syncOut()" in sw and "ss-state" in sw and "ss-gauge" in sw
