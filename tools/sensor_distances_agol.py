"""Put the sensor distance map (tools/sensor_distances.py) in VIMS's ArcGIS Online org:

    python tools/sensor_distances_agol.py <dir with stations.geojson and links.geojson>
    python tools/sensor_distances_agol.py --webmap-json <dir>     # print the web map only (no sign-in)

Two hosted feature layers, "StormSense Sensor Distances - Sensors" and "... - Links", each published from its GeoJSON
item (later runs replace the file and publish again with overwrite, which keeps the item and URL), and the web map
"StormSense Sensor Distances" on Imagery with Labels: StormSense's sensors in black labels with a 1 px white halo and
their links in StormSense cyan, the non-tidal gauges and their links in purple, each link's distance at its middle with
a 1 px black halo. The web map is made once and then left alone (edits made in ArcGIS are kept); SENSOR_MAP=rebuild
writes it again. Folder: ARCGIS_DISTANCE_FOLDER, default "StormSense Sensor Network". Credentials are CREST's
(crest/arcgis_push.py); without them nothing is pushed. Sharing stays the owner's: nothing here changes it.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TITLE = "StormSense Sensor Distances"
LAYERS = {"stations": (f"{TITLE} - Sensors", "stations.geojson", "StormSense_Sensor_Distances_Sensors"),
          "links": (f"{TITLE} - Links", "links.geojson", "StormSense_Sensor_Distances_Links")}
TAGS = "StormSense, VIMS, water level, sensors, gauges, distance, Virginia"
SNIPPET = {"stations": "StormSense's tidal water level sensors and Virginia's non-tidal gauges (VIMS).",
           "links": "Straight-line (geodesic) distances between neighboring StormSense sensors, and between neighboring non-tidal gauges in Virginia (VIMS)."}
CYAN, PURPLE, LILAC = [0, 229, 238, 255], [128, 0, 200, 255], [214, 160, 255, 255]
WHITE, BLACK = [255, 255, 255, 255], [0, 0, 0, 255]
EXTENT = (-83.75, 36.5, -75.2, 39.5)     # Virginia, with DC and the Maryland gauges on the bay


def mercator(lon, lat):
    import math
    return lon * 20037508.34 / 180.0, math.log(math.tan((90.0 + lat) * math.pi / 360.0)) * 20037508.34 / math.pi


def text(color, halo, size=9, weight="bold"):
    return {"type": "esriTS", "color": color, "haloColor": halo, "haloSize": 1, "verticalAlignment": "baseline",
            "horizontalAlignment": "center", "font": {"family": "Arial", "size": size, "weight": weight, "style": "normal",
                                                      "decoration": "none"}}


def point_layer(url, item, kind):
    tidal = kind == "tidal"
    sym = {"type": "esriSMS", "style": "esriSMSCircle", "color": CYAN if tidal else PURPLE, "size": 8 if tidal else 6,
           "angle": 0, "xoffset": 0, "yoffset": 0, "outline": {"type": "esriSLS", "style": "esriSLSSolid",
                                                               "color": BLACK if tidal else WHITE, "width": 1}}
    label = {"labelExpressionInfo": {"expression": "$feature.label"}, "labelPlacement": "esriServerPointLabelPlacementAboveRight",
             "deconflictionStrategy": "static", "minScale": 0, "maxScale": 0, "allowOverrun": False,
             "symbol": text(BLACK if tidal else PURPLE, WHITE, 9 if tidal else 8)}
    pop = ("<b>{name}</b><br>Station id: {ids}" + ("" if tidal else "{expression/est}") +
           "<br>Nearest neighbor: {nearest}, {nearest_km} km<br>Links on this map: {links}<br>Source: {source} {nwps_lid} {usgs_site}<br>Type: {type}")
    return {
        "id": f"sensors-{kind}", "title": "StormSense sensors (tidal)" if tidal else "Non-tidal gauges in Virginia",
        "url": url.rstrip("/") + "/0", "itemId": item, "layerType": "ArcGISFeatureLayer", "opacity": 1, "visibility": True,
        "showLabels": True, "disablePopup": False,
        "layerDefinition": {"definitionExpression": f"kind = '{kind}'", "minScale": 0, "maxScale": 0,
                            "drawingInfo": {"renderer": {"type": "simple", "symbol": sym, "label": "Sensor" if tidal else "Gauge"},
                                            "labelingInfo": [label]}},
        "popupInfo": {"title": "{label}", "popupElements": [{"type": "text", "text": pop}], "description": pop,
                      "expressionInfos": [{"name": "est", "title": "id note", "returnType": "string",
                                           "expression": 'IIf($feature.id_estimated == 1, " (made from the gauge name; no NWPS id)", "")'}],
                      "fieldInfos": [{"fieldName": f, "visible": True, "isEditable": False} for f in
                                     ("label", "name", "ids", "nearest", "nearest_km", "links", "source", "nwps_lid", "usgs_site", "type")]},
    }


def line_layer(url, item, kind):
    tidal = kind == "tidal"
    sym = {"type": "esriSLS", "style": "esriSLSSolid", "color": CYAN if tidal else PURPLE, "width": 1.5 if tidal else 1.25}
    label = {"labelExpressionInfo": {"expression": "$feature.label"}, "labelPlacement": "esriServerLinePlacementCenterAlong",
             "deconflictionStrategy": "static", "minScale": 0, "maxScale": 0, "repeatLabel": False,
             "symbol": text(WHITE if tidal else LILAC, BLACK, 8, "normal")}
    pop = "<b>{from_id} to {to_id}</b><br>{km} km ({mi} mi), straight line<br>{from_name}<br>{to_name}"
    return {
        "id": f"links-{kind}", "title": "Distances between StormSense sensors" if tidal else "Distances between non-tidal gauges",
        "url": url.rstrip("/") + "/0", "itemId": item, "layerType": "ArcGISFeatureLayer", "opacity": 1, "visibility": True,
        "showLabels": True, "disablePopup": False,
        "layerDefinition": {"definitionExpression": f"kind = '{kind}'", "minScale": 0, "maxScale": 0,
                            "drawingInfo": {"renderer": {"type": "simple", "symbol": sym, "label": "Neighbor link"},
                                            "labelingInfo": [label]}},
        "popupInfo": {"title": "{label}", "popupElements": [{"type": "text", "text": pop}], "description": pop,
                      "fieldInfos": [{"fieldName": f, "visible": True, "isEditable": False} for f in
                                     ("from_id", "to_id", "km", "mi", "from_name", "to_name")]},
    }


def webmap(layers):
    st, ln = layers["stations"], layers["links"]
    x0, y0 = mercator(EXTENT[0], EXTENT[1])
    x1, y1 = mercator(EXTENT[2], EXTENT[3])
    tiled = "https://services.arcgisonline.com/ArcGIS/rest/services/"
    return {
        # bottom to top: purple network under StormSense's
        "operationalLayers": [line_layer(ln["url"], ln["item"], "non-tidal"), point_layer(st["url"], st["item"], "non-tidal"),
                              line_layer(ln["url"], ln["item"], "tidal"), point_layer(st["url"], st["item"], "tidal")],
        "baseMap": {"title": "Imagery with Labels", "baseMapLayers": [
            {"id": "world-imagery", "title": "World Imagery", "layerType": "ArcGISTiledMapServiceLayer", "opacity": 1,
             "visibility": True, "url": tiled + "World_Imagery/MapServer"},
            {"id": "world-boundaries-places", "title": "World Boundaries and Places", "layerType": "ArcGISTiledMapServiceLayer",
             "opacity": 1, "visibility": True, "isReference": True, "url": tiled + "Reference/World_Boundaries_and_Places/MapServer"}]},
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
        "initialState": {"viewpoint": {"targetGeometry": {"spatialReference": {"wkid": 102100, "latestWkid": 3857},
                                                          "xmin": x0, "ymin": y0, "xmax": x1, "ymax": y1}}},
        "authoringApp": "StormSense", "authoringAppVersion": "1", "version": "2.31",
    }


def publish(p, folder, have, key, path):
    """Add or replace the GeoJSON item and publish it (overwriting the layer when it exists)."""
    from crest.arcgis_push import wait, read_only
    title, name, svcname = LAYERS[key]
    src = next((i for i in have if i["title"] == title and i["type"] == "GeoJson"), None)
    svc = next((i for i in have if i["title"] == title and i["type"] == "Feature Service"), None)
    base = f"{p.content}/{folder}"
    with open(path, "rb") as fh:
        files = {"file": (name, fh, "application/geo+json")}
        if src:
            p.call("POST", f"{base}/items/{src['id']}/update", files=files)
            cid = src["id"]
        else:
            cid = p.call("POST", f"{base}/addItem", files=files, type="GeoJson", title=title, tags=TAGS,
                         snippet=SNIPPET[key])["id"]
    name = svc["url"].rstrip("/").split("/")[-2] if svc and svc.get("url") else svcname
    res = p.call("POST", f"{p.content}/publish", itemid=cid, filetype="geojson", overwrite="true" if svc else "false",
                 publishParameters={"name": name, "maxRecordCount": 2000, "hasStaticData": True,
                                    "layerInfo": {"capabilities": "Query"}})["services"][0]
    if res.get("error") or not res.get("serviceItemId"):
        raise RuntimeError(f"publish refused: {res.get('error') or res}")
    if res.get("jobId"):
        wait(p, res["serviceItemId"], res["jobId"])
    url = res.get("serviceurl") or (svc or {}).get("url")
    read_only(p, url)
    return res["serviceItemId"], url, "overwritten" if svc else "published"


def ensure_map(p, folder, have, layers, rebuild):
    m = next((i for i in have if i["title"] == TITLE and i["type"] == "Web Map"), None)
    data = json.dumps(webmap(layers))
    x0, y0, x1, y1 = EXTENT
    props = dict(title=TITLE, type="Web Map", tags=TAGS, typeKeywords="ArcGIS Online, Explorer Web Map, Map, Online Map, Web Map",
                 extent=f"{x0},{y0},{x1},{y1}", text=data,
                 snippet="Straight-line distances between neighboring StormSense sensors (cyan) and between neighboring "
                         "non-tidal gauges in Virginia (purple). VIMS.")
    if m is None:
        return p.call("POST", f"{p.content}/{folder}/addItem", **props)["id"], "created"
    if rebuild:
        p.call("POST", f"{p.content}/{folder}/items/{m['id']}/update", **props)
        return m["id"], "rewritten"
    return m["id"], "kept"


def main(argv):
    if argv and argv[0] == "--webmap-json":
        print(json.dumps(webmap({"stations": {"url": "STATIONS_URL", "item": "STATIONS_ITEM"},
                                 "links": {"url": "LINKS_URL", "item": "LINKS_ITEM"}}), indent=1))
        return 0
    from crest.arcgis_push import connect
    d = argv[0] if argv else "site/sensor_distances"
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    try:
        p = connect()
    except Exception as e:
        print(f"::warning title=ArcGIS sign-in::{e}")
        return 1
    if p is None:
        print("ArcGIS credentials not set (ARCGIS_URL and ARCGIS_API_KEY or ARCGIS_USERNAME/PASSWORD); nothing pushed")
        return 0
    print("signed in to", p.rest, "as", p.user)
    folder = p.folder(os.environ.get("ARCGIS_DISTANCE_FOLDER", "StormSense Sensor Network"))
    have = p.items(folder)
    layers = {}
    for key, (title, name, _) in LAYERS.items():
        item, url, what = publish(p, folder, have, key, os.path.join(d, name))
        layers[key] = {"item": item, "url": url}
        print(f"{title}: {what}, item {item} {url}")
    mid, what = ensure_map(p, folder, have, layers, os.environ.get("SENSOR_MAP", "").strip().lower() == "rebuild")
    print(f"::notice title=Sensor distance map::web map {what}: {p.rest.replace('/sharing/rest', '')}/home/item.html?id={mid}"
          f" | map viewer https://www.arcgis.com/apps/mapviewer/index.html?webmap={mid}")
    ids = {mid} | {v["item"] for v in layers.values()}
    access = {i["id"]: (i.get("title"), i.get("access") or "private") for i in p.items(folder) if i["id"] in ids}
    print("sharing (left as it is):", "; ".join(f"{t}: {a}" for t, a in access.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
