"""Load the inundation layers (feeds.py) into VIMS's ArcGIS Online org and keep the web map and the Experience
Builder app on them (app.py):

    python -m inundation.agol.push <dir with forecast.gdb.zip, forecast.json[, reference.gdb.zip, reference.json]>

Credentials and the REST calls are CREST's (crest/arcgis_push.py: ARCGIS_URL with ARCGIS_API_KEY or
ARCGIS_USERNAME / ARCGIS_PASSWORD; nothing is pushed without them). Folder: ARCGIS_INUNDATION_FOLDER, default
"StormSense Inundation".

Each geodatabase is a "File Geodatabase" item published as one hosted feature service with a layer per table. The
first run adds and publishes it; later runs replace the file and publish again with overwrite, which keeps the
service's item and URL, so the web map and the app keep working. The reference service is published again only
when its content changed (reference.json `hash`, kept in the item's properties). After a publish: editing off
(public sharing needs read-only layers), time on the layers schema.py gives a time field, and the labels of
schema.py on the fields. The web map and the app are created once and then left alone (edits made in ArcGIS are
kept); INUNDATION_APP=rebuild writes them again. Sharing stays the owner's: a notice lists the items when they are
not all shared alike.
"""
import json
import os
import sys
import time

from crest.arcgis_push import Slow, connect, put_file, read_only, wait

from . import app, schema

TAGS = "StormSense, VIMS, storm tide, inundation, flooding, forecast, Virginia"
SNIPPET = {schema.FORECAST: "StormSense inundation forecast: gauges, flooded and ponded roads and flood affected structures in the next 72 hours (VIMS).",
           schema.REFERENCE: "StormSense inundation reference: localities, gauge boundaries, roads and buildings with the water levels that flood them, past floods, storm drains (VIMS)."}


def svc_layers(p, url):
    """{table name: layer id} of a feature service."""
    d = p.call("GET", url)
    return {x["name"].lower(): x["id"] for x in (d.get("layers") or []) + (d.get("tables") or [])}


def tune(p, url, events=()):
    """Field labels and time on each layer of a service just published (failures are reported, not fatal)."""
    admin = url.replace("/rest/services/", "/rest/admin/services/")
    ids = svc_layers(p, url)
    for key, lay in schema.LAYERS.items():
        lid = ids.get(lay["table"].lower())
        if lid is None or lay["service"] not in url.replace("_", " "):
            continue
        try:
            info = p.call("GET", f"{url}/{lid}")
            have = {f["name"].lower(): f for f in info.get("fields", [])}
            upd = [{"name": have[n.lower()]["name"], "alias": label} for n, _, label in schema.fields(key, events)
                   if n.lower() in have and have[n.lower()].get("alias") != label]
            if upd:
                p.call("POST", f"{admin}/{lid}/updateDefinition", updateDefinition={"fields": upd})
            t = lay.get("time")
            if t and not (info.get("timeInfo") or {}).get("startTimeField"):
                p.call("POST", f"{admin}/{lid}/updateDefinition", updateDefinition={"timeInfo": {
                    "startTimeField": have[t[0]]["name"], "endTimeField": have[t[1]]["name"] if t[1] else None,
                    "trackIdField": None, "timeReference": {"timeZone": "UTC"}, "timeInterval": 1,
                    "timeIntervalUnits": "esriTimeUnitsHours"}})
                print(f"  {lay['table']}: time-enabled on {t[0]}{' - ' + t[1] if t[1] else ''}")
        except Exception as e:
            print(f"  {lay['table']}: labels or time not set ({e})")


def publish(p, folder, have, title, path, props=None):
    """Add or replace the geodatabase item and publish it (overwriting the service when it exists)."""
    gdb = next((i for i in have if i["title"] == title and i["type"] == "File Geodatabase"), None)
    svc = next((i for i in have if i["title"] == title and i["type"] == "Feature Service"), None)
    cid = put_file(p, folder, gdb["id"] if gdb else None, path, os.path.basename(path), type="File Geodatabase",
                   title=title, tags=TAGS, snippet=SNIPPET[title])
    if props is not None:
        p.call("POST", f"{p.content}/{folder}/items/{cid}/update", properties=props)
    name = svc["url"].rstrip("/").split("/")[-2] if svc and svc.get("url") else title.replace(" ", "_")
    res = p.call("POST", f"{p.content}/publish", itemid=cid, filetype="fileGeodatabase", overwrite="true" if svc else "false",
                 publishParameters={"name": name, "maxRecordCount": 2000, "layerInfo": {"capabilities": "Query"}})["services"][0]
    if res.get("error") or not res.get("serviceItemId"):
        raise RuntimeError(f"publish refused: {res.get('error') or res}")
    if res.get("jobId"):
        wait(p, res["serviceItemId"], res["jobId"])
    url = res.get("serviceurl") or (svc or {}).get("url")
    read_only(p, url)
    return res["serviceItemId"], url, "overwritten" if svc else "published"


def main(d):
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
    try:
        folder = p.folder(os.environ.get("ARCGIS_INUNDATION_FOLDER", "StormSense Inundation"))
        have = p.items(folder)
    except Exception as e:
        print(f"::warning title=ArcGIS folder::{e}")
        return 1
    failed, services = 0, {}
    ref = os.path.join(d, "reference.json")
    ref_meta = json.load(open(ref)) if os.path.exists(ref) else None
    events = [tuple(e) for e in (ref_meta or {}).get("events", [])]
    for title, gz, meta in ((schema.FORECAST, "forecast.gdb.zip", None), (schema.REFERENCE, "reference.gdb.zip", ref_meta)):
        path = os.path.join(d, gz)
        svc = next((i for i in have if i["title"] == title and i["type"] == "Feature Service"), None)
        if title == schema.REFERENCE:
            gdb = next((i for i in have if i["title"] == title and i["type"] == "File Geodatabase"), None)
            old = None
            if gdb:
                try:
                    old = (p.call("GET", f"{p.rest}/content/items/{gdb['id']}").get("properties") or {}).get("stormsense_hash")
                except Exception:
                    pass
            if svc and (meta is None or not os.path.exists(path) or old == meta.get("hash")):
                services[title] = {"item": svc["id"], "url": svc["url"]}
                print(f"{title}: unchanged ({old}), left as it is")
                continue
            if not os.path.exists(path):
                print(f"::warning title=ArcGIS {title}::no {gz} and no service yet")
                failed += 1
                continue
        began = time.monotonic()
        try:
            item, url, what = publish(p, folder, have, title, path,
                                      props={"stormsense_hash": meta["hash"]} if meta else None)
            services[title] = {"item": item, "url": url}
            print(f"{title}: {what} in {time.monotonic() - began:.0f} s, item {item} {url}")
            tune(p, url, events)
        except Slow as e:
            failed += 1
            print(f"::warning title=ArcGIS {title}::{e}")
        except Exception as e:
            failed += 1
            print(f"::warning title=ArcGIS {title}::{e} (after {time.monotonic() - began:.0f} s)")
    if len(services) == 2:
        try:
            ids = {v["item"] for v in services.values()}
            res = app.ensure(p, folder, have, services, events, rebuild=os.environ.get("INUNDATION_APP", "").strip().lower() == "rebuild")
            ids |= {res["map"], res["app"]}
            for what in ("created", "updated"):
                if res[what]:
                    print(f"::notice title=Inundation app::{what} {', '.join(res[what])}: {res['url']} | web map {res['map']}")
            if not res["created"] and not res["updated"]:
                print(f"app: already there, left as it is (input arcgis_app = rebuild writes it again): {res['url']}, web map {res['map']}")
            access = {i["id"]: (i.get("title"), i.get("access") or "private") for i in p.items(folder) if i["id"] in ids}
            levels = sorted({a for _, a in access.values()})
            if len(levels) > 1:
                print("::notice title=ArcGIS sharing::The app works only for people who can see the app, its map and both services. Now shared as " +
                      "; ".join(f"{lv}: " + ", ".join(sorted(t for t, a in access.values() if a == lv)) for lv in levels))
        except Exception as e:
            failed += 1
            print(f"::warning title=Inundation app::{e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "agol"))
