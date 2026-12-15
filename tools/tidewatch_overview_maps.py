"""Tidewatch Charts operator overview maps on ArcGIS Online (Derek, 2026-12-14).

Four web maps, one per section of the VIMS Tidewatch Stations pages (NOAA, USGS, VDEM, StormSense and
Other), for the top of each section's list page. Each is a copy of "Tidewatch Charts Map For Main Page"
(dd34e6da62bd48a4b65e32896b4531d3: its basemap, popup and labels) showing only that section's stations of
the shared hosted layer TidewatchSensors2026v5 in front, drawn with that operator's pin (tools/data/tidewatch_pins/,
the VIMS pin's shape around the NOAA, USGS or VDEM logo or the StormSense circle logo (Derek, 2026-12-14); no gold ring, which belongs to the VIMS logo)
at 1.4 times the VIMS pin's size, labeled in white with a 1 px black halo. Every other Tidewatch station is drawn
behind them for reference with the Main Page's own VIMS pin at its own size, unlabeled (Derek, 2026-12-14). A station's section
is the folder of its VIMS page (Tidew_URL); HPKV is in StormSense and Other (Derek, 2026-12-13: Fairfax
County's gauge, its page moves there).

The maps are created once in the folder "Tidewatch Charts" and updated in place after that (same item
ids, so embeds keep working). Sharing is Derek's: new items start private, and this never changes it.

    ARCGIS_URL + ARCGIS_API_KEY (or ARCGIS_USERNAME / ARCGIS_PASSWORD) python tools/tidewatch_overview_maps.py
"""
import base64, copy, json, math, os, sys

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from crest.arcgis_push import connect  # noqa: E402

MAIN = "dd34e6da62bd48a4b65e32896b4531d3"
LAYER = ("https://services1.arcgis.com/QHK2l9cSYhemgg5s/arcgis/rest/services/"
         "TidewatchSensors2026v5/FeatureServer/0")
FOLDER = "Tidewatch Charts"
PINS = os.path.join(os.path.dirname(__file__), "data", "tidewatch_pins")
GROUPS = [
    ("noaa", "NOAA", "Tidew_URL LIKE '%/locations/noaa/%'"),
    ("usgs", "USGS", "Tidew_URL LIKE '%/locations/usgs/%' AND Proposed <> 'HPKV'"),
    ("vdem", "VDEM", "Tidew_URL LIKE '%/locations/vdem/%'"),
    ("stormsense", "StormSense and Other",
     "(Tidew_URL LIKE '%/locations/stormsense/%' OR Proposed = 'HPKV')"),
]


def merc(lon, lat):
    return lon * math.pi / 180 * 6378137, math.log(math.tan(math.pi / 4 + lat * math.pi / 360)) * 6378137


def stations(where):
    r = requests.get(LAYER + "/query", timeout=120, params={
        "where": where, "outFields": "Proposed,StnName,WaterBody", "outSR": 4326, "f": "json"})
    r.raise_for_status()
    return [(f["attributes"], f["geometry"]) for f in r.json()["features"]]


FRONT = 1.4  # featured pins, times the VIMS pin's size


def reference(layer, key, where):
    lyr = copy.deepcopy(layer)
    lyr["id"] = f"tidewatch-{key}-others"
    lyr["title"] = "Other Tidewatch Charts Stations"
    lyr["visibility"] = True
    lyr["showLabels"] = False
    ld = lyr.setdefault("layerDefinition", {})
    ld["definitionExpression"] = f"NOT ({where})"
    ld["drawingInfo"].pop("labelingInfo", None)
    return lyr


def webmap(main, layer, key, label, where, pts):
    w = copy.deepcopy(main)
    lyr = copy.deepcopy(layer)
    lyr["id"] = f"tidewatch-{key}"
    lyr["title"] = f"Tidewatch Charts {label} Stations"
    lyr["visibility"] = True
    ld = lyr.setdefault("layerDefinition", {})
    ld["definitionExpression"] = where
    sym = ld["drawingInfo"]["renderer"]["symbol"]
    with open(os.path.join(PINS, f"{key}.png"), "rb") as fh:
        sym["imageData"] = base64.b64encode(fh.read()).decode()
    sym["contentType"] = "image/png"
    sym["width"] = round(sym.get("width", 18.75) * FRONT, 2)
    sym["height"] = round(sym.get("height", 23.68) * FRONT, 2)
    lyr["showLabels"] = True
    for lab in ld["drawingInfo"].get("labelingInfo", []):
        t = lab["symbol"]
        t["color"] = [255, 255, 255, 255]
        t["haloColor"] = [0, 0, 0, 255]
        t["haloSize"] = 1
        t["yoffset"] = round(t.get("yoffset", 10) * FRONT, 1)
    w["operationalLayers"] = [reference(layer, key, where), lyr]  # first drawn first: featured on top
    xs, ys = zip(*(merc(g["x"], g["y"]) for _, g in pts))
    pad_x, pad_y = max(3000, (max(xs) - min(xs)) * 0.08), max(3000, (max(ys) - min(ys)) * 0.08)
    w["initialState"] = {"viewpoint": {"targetGeometry": {
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
        "xmin": min(xs) - pad_x, "ymin": min(ys) - pad_y, "xmax": max(xs) + pad_x, "ymax": max(ys) + pad_y}}}
    lons, lats = [g["x"] for _, g in pts], [g["y"] for _, g in pts]
    ext = f"{min(lons) - 0.05},{min(lats) - 0.05},{max(lons) + 0.05},{max(lats) + 0.05}"
    return w, ext


def main():
    p = connect()
    if p is None:
        print("ArcGIS secrets not set; nothing published")
        return
    main_map = requests.get(f"https://www.arcgis.com/sharing/rest/content/items/{MAIN}/data",
                            params={"f": "json"}, timeout=120).json()
    layer = next(l for l in main_map["operationalLayers"] if "TidewatchSensors2026v5" in l.get("url", ""))
    folder = p.folder(FOLDER)
    have = {i["title"]: i for i in p.items(folder)}
    out = {}
    for key, label, where in GROUPS:
        pts = stations(where)
        w, ext = webmap(main_map, layer, key, label, where, pts)
        title = f"Tidewatch Charts Map: {label} Stations"
        props = dict(title=title, type="Web Map", text=json.dumps(w), extent=ext,
                     typeKeywords="ArcGIS Online,Explorer Web Map,Map,Online Map,Web Map",
                     tags="Tidewatch,VIMS,tide gauges,storm tide forecasts," + label,
                     snippet=f"The {len(pts)} {label} tide gauges with 36-hour Tidewatch Charts forecasts",
                     description=("Stations listed on the VIMS Tidewatch " + label + " Stations page "
                                  "(https://www.vims.edu/bayinfo/tidewatch/locations/). Pins: the operator's logo."))
        if title in have:
            iid = have[title]["id"]
            p.call("POST", f"{p.content}/items/{iid}/update", **props)
            how = "updated"
        else:
            iid = p.call("POST", f"{p.content}/{folder}/addItem", **props)["id"]
            how = "created"
        with open(os.path.join(PINS, f"{key}.png"), "rb") as fh:
            p.call("POST", f"{p.content}/items/{iid}/updateThumbnail",
                   files={"file": (f"{key}.png", fh, "image/png")})
        access = p.call("GET", f"{p.rest}/content/items/{iid}").get("access")
        out[key] = {"id": iid, "title": title, "stations": len(pts), "access": access,
                    "ids": sorted(a["Proposed"] for a, _ in pts)}
        print(f"{how} {title}: {iid} ({len(pts)} stations, sharing: {access})")
        print(f"  https://www.arcgis.com/home/item.html?id={iid}")
        print(f"  embed: https://derekloftis.github.io/tidewatch_latest/map/?webmap={iid}")
    print("SUMMARY " + json.dumps(out))


if __name__ == "__main__":
    main()
