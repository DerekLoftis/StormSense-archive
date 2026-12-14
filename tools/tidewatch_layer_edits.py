"""Move points in the hosted Tidewatch station layer (TidewatchSensors2026v5) that sit in the wrong place.

The layer feeds every Tidewatch Charts map (the station pages' location maps, the Main Page map and the four
operator overview maps). Edits are listed in tools/data/tidewatch_layer_edits.json: a feature is changed only
when both its FID and its Proposed id match the row, and only when it is not already there; its point and
its Latitude/Longitude fields both move. The old values are printed first, so the job log is the backup.

    ARCGIS_URL + ARCGIS_API_KEY (or ARCGIS_USERNAME / ARCGIS_PASSWORD) python tools/tidewatch_layer_edits.py
"""
import json, math, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from crest.arcgis_push import connect  # noqa: E402

LAYER = ("https://services1.arcgis.com/QHK2l9cSYhemgg5s/arcgis/rest/services/"
         "TidewatchSensors2026v5/FeatureServer/0")
EDITS = os.path.join(os.path.dirname(__file__), "data", "tidewatch_layer_edits.json")


def merc(lon, lat):
    return lon * math.pi / 180 * 6378137, math.log(math.tan(math.pi / 4 + lat * math.pi / 360)) * 6378137


def main():
    p = connect()
    if p is None:
        print("ArcGIS secrets not set; nothing changed")
        return
    edits = json.load(open(EDITS))["edits"]
    updates = []
    for e in edits:
        q = p.call("GET", LAYER + "/query", where=f"FID = {int(e['FID'])}", outFields="*", outSR=4326)
        feats = q.get("features", [])
        if not feats or feats[0]["attributes"].get("Proposed") != e["Proposed"]:
            raise SystemExit(f"FID {e['FID']} is not {e['Proposed']}: nothing changed")
        a, g = feats[0]["attributes"], feats[0]["geometry"]
        print(f"before {e['Proposed']} FID {e['FID']}: point {g['y']:.6f}, {g['x']:.6f}; "
              f"fields {a.get('Latitude')}, {a.get('Longitude')}")
        if abs(g["y"] - e["lat"]) < 1e-6 and abs(g["x"] - e["lon"]) < 1e-6:
            print("  already there")
            continue
        x, y = merc(e["lon"], e["lat"])
        updates.append({"geometry": {"x": x, "y": y, "spatialReference": {"wkid": 102100}},
                        "attributes": {"FID": e["FID"], "Latitude": e["lat"], "Longitude": e["lon"]}})
    if not updates:
        print("nothing to change")
        return
    r = p.call("POST", LAYER + "/applyEdits", updates=updates, rollbackOnFailure="true")
    for res in r.get("updateResults", []):
        print("update", res)
        if not res.get("success"):
            raise SystemExit("an edit failed")
    for e in edits:
        g = p.call("GET", LAYER + "/query", where=f"FID = {int(e['FID'])}", outFields="Proposed,Latitude,Longitude",
                   outSR=4326)["features"][0]
        print(f"after {e['Proposed']}: point {g['geometry']['y']:.6f}, {g['geometry']['x']:.6f}; "
              f"fields {g['attributes']['Latitude']}, {g['attributes']['Longitude']}")


if __name__ == "__main__":
    main()
