"""StormSense overview maps for the four VIMS StormSense list pages on ArcGIS Online (Derek, 2026-12-15).

The StormSense variation of tools/tidewatch_overview_maps.py. There is one web map per list page under
vims.edu/people/loftis_jd/StormSense/forecasts/: NOAA, USGS, VDEM, and StormSense and Other. Each map
copies the basemap and the pin size of "Tidewatch Charts Map For Main Page" (dd34e6da...). It carries its
stations in the map itself as feature collections, read from tools/data/stormsense_vims_pages.json, so the
35 stations missing from the Tidewatch layer are on it too.
- The group's stations are drawn on top, with that operator's pin (tools/data/tidewatch_pins/) at 1.4 times
  the VIMS pin's size, labeled with their ids in white with a 1 px black halo.
- Every other StormSense station sits behind them with the StormSense circle pin at the normal size, unlabeled
  (Derek, 2026-12-15: the VIMS pin is Tidewatch's).
- A popup gives the station's name and a link to its StormSense page.

The maps are created once in the folder "StormSense Sensor Network" and updated in place after that (same
item ids, so the list pages' embeds keep working). Sharing is Derek's: new items start private, and this
never changes it. The list pages embed them with the ArcGIS Embed app, which needs them shared publicly.

    ARCGIS_URL + ARCGIS_API_KEY (or ARCGIS_USERNAME / ARCGIS_PASSWORD) python tools/stormsense_overview_maps.py
    python tools/stormsense_overview_maps.py --dry-run out/   (writes the four web map JSONs, publishes nothing)
"""
import base64, copy, json, math, os, sys

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

MAIN = "dd34e6da62bd48a4b65e32896b4531d3"
FOLDER = "StormSense Sensor Network"
HERE = os.path.dirname(__file__)
PINS = os.path.join(HERE, "data", "tidewatch_pins")
STATIONS = os.path.join(HERE, "data", "stormsense_vims_pages.json")
PAGES = "https://www.vims.edu/people/loftis_jd/StormSense/forecasts"
GROUPS = [("noaa", "NOAA"), ("usgs", "USGS"), ("vdem", "VDEM"), ("stormsense", "StormSense and Other")]
FRONT = 1.4  # featured pins, times the VIMS pin's size
FIELDS = [{"name": "OBJECTID", "type": "esriFieldTypeOID", "alias": "OBJECTID"},
          {"name": "ID", "type": "esriFieldTypeString", "alias": "Station", "length": 10},
          {"name": "Name", "type": "esriFieldTypeString", "alias": "Name", "length": 200},
          {"name": "Location", "type": "esriFieldTypeString", "alias": "Location", "length": 200},
          {"name": "Page", "type": "esriFieldTypeString", "alias": "StormSense page", "length": 300}]


def merc(lon, lat):
    return lon * math.pi / 180 * 6378137, math.log(math.tan(math.pi / 4 + lat * math.pi / 360)) * 6378137


def features(rows):
    out = []
    for i, s in enumerate(rows, 1):
        x, y = merc(s["lon"], s["lat"])
        out.append({"geometry": {"x": round(x, 1), "y": round(y, 1), "spatialReference": {"wkid": 102100}},
                    "attributes": {"OBJECTID": i, "ID": s["id"], "Name": s["name"], "Location": s["loc"],
                                   "Page": f"{PAGES}/{s['group']}/{s['folder']}/"}})
    return out


def collection(lid, title, rows, symbol, labels):
    ld = {"name": title, "geometryType": "esriGeometryPoint", "objectIdField": "OBJECTID", "fields": FIELDS,
          "spatialReference": {"wkid": 102100}, "drawingInfo": {"renderer": {"type": "simple", "symbol": symbol}}}
    if labels:
        ld["drawingInfo"]["labelingInfo"] = labels
    popup = {"title": "{ID}: {Name}", "description": "{Location}<br><a href=\"{Page}\" target=\"_blank\">"
             "StormSense forecast and observations for {ID}</a>", "showAttachments": False,
             "fieldInfos": [{"fieldName": f["name"], "label": f["alias"], "visible": f["name"] != "OBJECTID"} for f in FIELDS]}
    return {"id": lid, "title": title, "visibility": True, "opacity": 1, "showLabels": bool(labels),
            "featureCollection": {"showLegend": True, "layers": [{
                "layerDefinition": ld, "popupInfo": popup,
                "featureSet": {"geometryType": "esriGeometryPoint", "features": features(rows)}}]}}


def pin_of(pin, key, scale=1.0):
    """The Main Page pin's symbol with tools/data/tidewatch_pins/<key>.png in it, scaled."""
    sym = copy.deepcopy(pin)
    with open(os.path.join(PINS, f"{key}.png"), "rb") as fh:
        sym["imageData"] = base64.b64encode(fh.read()).decode()
    sym["contentType"] = "image/png"
    sym["width"] = round(pin.get("width", 18.75) * scale, 2)
    sym["height"] = round(pin.get("height", 23.68) * scale, 2)
    return sym


def webmap(main, pin, labels, key, label, rows, others):
    w = {k: copy.deepcopy(v) for k, v in main.items() if k not in ("operationalLayers", "bookmarks", "tables")}
    front = pin_of(pin, key, FRONT)
    labs = copy.deepcopy(labels)
    for lab in labs:
        lab["labelExpression"] = "[ID]"
        lab["labelExpressionInfo"] = {"expression": "$feature.ID"}
        t = lab["symbol"]
        t["color"], t["haloColor"], t["haloSize"] = [255, 255, 255, 255], [0, 0, 0, 255], 1
        t["yoffset"] = round(t.get("yoffset", 10) * FRONT, 1)
    w["operationalLayers"] = [  # first drawn first: featured on top
        collection(f"stormsense-{key}-others", "Other StormSense Stations", others, pin_of(pin, "stormsense"), None),
        collection(f"stormsense-{key}", f"StormSense {label} Stations", rows, front, labs)]
    xs, ys = zip(*(merc(s["lon"], s["lat"]) for s in rows))
    px, py = max(3000, (max(xs) - min(xs)) * 0.08), max(3000, (max(ys) - min(ys)) * 0.08)
    w["initialState"] = {"viewpoint": {"targetGeometry": {
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
        "xmin": min(xs) - px, "ymin": min(ys) - py, "xmax": max(xs) + px, "ymax": max(ys) + py}}}
    lons, lats = [s["lon"] for s in rows], [s["lat"] for s in rows]
    return w, f"{min(lons) - 0.05:.4f},{min(lats) - 0.05:.4f},{max(lons) + 0.05:.4f},{max(lats) + 0.05:.4f}"


def maps():
    main = requests.get(f"https://www.arcgis.com/sharing/rest/content/items/{MAIN}/data",
                        params={"f": "json"}, timeout=120).json()
    layer = next(l for l in main["operationalLayers"] if "TidewatchSensors2026v5" in l.get("url", ""))
    di = layer["layerDefinition"]["drawingInfo"]
    pin, labels = di["renderer"]["symbol"], di.get("labelingInfo", [])
    sts = json.load(open(STATIONS))["stations"]
    for key, label in GROUPS:
        rows = [s for s in sts if s["group"] == key]
        others = [s for s in sts if s["group"] != key]
        w, ext = webmap(main, pin, labels, key, label, rows, others)
        yield key, label, rows, w, ext


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--dry-run":
        os.makedirs(sys.argv[2], exist_ok=True)
        for key, label, rows, w, ext in maps():
            json.dump(w, open(os.path.join(sys.argv[2], f"{key}.json"), "w"))
            print(f"{label}: {len(rows)} stations, extent {ext}")
        return
    from crest.arcgis_push import connect
    p = connect()
    if p is None:
        print("ArcGIS secrets not set; nothing published")
        return
    folder = p.folder(FOLDER)
    have = {i["title"]: i for i in p.items(folder)}
    out = {}
    for key, label, rows, w, ext in maps():
        title = f"StormSense Map: {label} Stations"
        props = dict(title=title, type="Web Map", text=json.dumps(w), extent=ext,
                     typeKeywords="ArcGIS Online,Explorer Web Map,Map,Online Map,Web Map",
                     tags="StormSense,VIMS,tide gauges,storm tide forecasts," + label,
                     snippet=f"The {len(rows)} {label} stations with StormSense 72-hour forecasts",
                     description=("Stations listed on the VIMS StormSense " + label + " Stations page "
                                  f"({PAGES}/{key}/). Pins: the operator's logo; a popup links each station's page."))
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
        out[key] = {"id": iid, "title": title, "stations": len(rows), "access": access}
        print(f"{how} {title}: {iid} ({len(rows)} stations, sharing: {access})")
        print(f"  https://www.arcgis.com/home/item.html?id={iid}")
    print("SUMMARY " + json.dumps(out))


if __name__ == "__main__":
    main()
