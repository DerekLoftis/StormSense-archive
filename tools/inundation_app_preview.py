"""Preview the inundation map's ArcGIS Online app without publishing anything: a local stand-in for ArcGIS Online
that the real Experience Builder app (loaded from www.arcgis.com) can be pointed at. tools/dashboard_preview.js opens
it in a headless browser and takes screenshots:

    python -m inundation.agol.feeds --site <built inundation site> --out <dir> [--only norfolk,poquoson]
    python -m inundation.agol.tiles --site <built inundation site> --out <dir>/xyz [--only ...]
    python tools/inundation_app_preview.py --agol <dir> --site <built inundation site> [--port 8766] &
    node tools/dashboard_preview.js --port 8766 --wait 30000 --out app.png

It serves, on 127.0.0.1:
    /sharing/rest/content/items/<id>[/data|/resources/config/config.json]
        the web map and the Web Experience that inundation/agol/app.py writes (built again on every request),
        and the two feature service items
    /<org>/arcgis/rest/services/<service>/FeatureServer[/<layer>[/query]]
        each table of forecast.gdb and reference.gdb as a hosted layer: its description (fields from
        inundation/agol/schema.py, time info, extent) and queries (where, object ids, an envelope, time, out
        fields, order, paging, counts, ids, extent, distinct, statistics), answered from SQLite
    /site/...   the built site (the plot the app embeds) and <dir>/xyz (the depth tiles)
    /ids        the item ids and URLs, for the browser script

Only what the app asks for is emulated; answers are JSON (no PBF, no quantization).
"""
import argparse
import hashlib
import importlib
import json
import math
import mimetypes
import os
import re
import sqlite3
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dashboard_preview as dp  # noqa: E402
from inundation.agol import app, schema  # noqa: E402

ORG = dp.ORG
SERVICES = dp.SERVICES
SR = dp.SR
OID = "OBJECTID"
MAX = 2000
SQL = {schema.S: "TEXT", schema.I: "INTEGER", schema.D: "REAL", schema.T: "INTEGER"}
ESRI = {schema.S: ("esriFieldTypeString", "sqlTypeOther"), schema.I: ("esriFieldTypeInteger", "sqlTypeInteger"),
        schema.D: ("esriFieldTypeDouble", "sqlTypeFloat"), schema.T: ("esriFieldTypeDate", "sqlTypeOther")}
GEOM = {"Point": "esriGeometryPoint", "LineString": "esriGeometryPolyline", "Polygon": "esriGeometryPolygon"}


def fake_id(name):
    return hashlib.md5(("inundation preview " + name).encode()).hexdigest()


def merc(x, y):
    x = np.asarray(x, float) * 20037508.342789244 / 180
    y = np.log(np.tan((90 + np.clip(np.asarray(y, float), -85, 85)) * np.pi / 360)) * 20037508.342789244 / np.pi
    return x, y


def esri_geom(g):
    """shapely geometry in lon/lat -> (Esri JSON in Web Mercator, bbox)"""
    from shapely.geometry import mapping
    m = mapping(g)
    t, c = m["type"], m["coordinates"]

    def ring(seq):
        a = np.asarray(seq, float)[:, :2]
        x, y = merc(a[:, 0], a[:, 1])
        return np.round(np.column_stack([x, y]), 2).tolist()
    if t == "Point":
        x, y = merc(c[0], c[1])
        return {"x": float(x), "y": float(y)}, (float(x), float(y), float(x), float(y))
    if t == "MultiPoint":
        x, y = merc(c[0][0], c[0][1])
        return {"x": float(x), "y": float(y)}, (float(x), float(y), float(x), float(y))
    if t in ("LineString", "MultiLineString"):
        parts = [ring(c)] if t == "LineString" else [ring(p) for p in c]
        key = "paths"
    else:
        polys = [c] if t == "Polygon" else c
        parts = [ring(r) for p in polys for r in p]
        key = "rings"
    a = np.concatenate([np.asarray(p) for p in parts])
    return {key: parts}, (float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 0].max()), float(a[:, 1].max()))


class Layer:
    def __init__(self, db, service, lid, key, gdb, events):
        import pyogrio
        from shapely import wkb
        self.key, self.lid, self.service = key, lid, service
        L = schema.LAYERS[key]
        self.title, self.table_name, self.geometry = L["title"], L["table"], L.get("geometry")
        self.timefields = L.get("time")
        self.cols = [(n, t) for n, t, _ in schema.fields(key, events)]
        self.labels = {n: lab for n, _, lab in schema.fields(key, events)}
        self.table = f"t_{service.split()[-1].lower()}_{lid}"
        defs = ", ".join(f'"{n}" {SQL[t]}' + (" COLLATE NOCASE" if t == schema.S else "") for n, t in self.cols)
        db.execute(f'CREATE TABLE {self.table} ("{OID}" INTEGER PRIMARY KEY, {defs}, _g TEXT, _x0 REAL, _y0 REAL, _x1 REAL, _y1 REAL)')
        res = pyogrio.raw.read(gdb, layer=self.table_name, read_geometry=bool(self.geometry), datetime_as_string=False)
        meta, geoms, fields = res[0], res[2], res[3]
        names = list(meta["fields"])
        cols = {n: fields[i] for i, n in enumerate(names)}
        n = len(fields[0]) if fields else 0
        rows = []
        for i in range(n):
            vals = []
            for c, t in self.cols:
                v = cols[c][i] if c in cols else None
                vals.append(self.cast(v, t))
            if self.geometry and geoms is not None and geoms[i] is not None:
                g, bb = esri_geom(wkb.loads(bytes(geoms[i])))
                vals += [json.dumps(g, separators=(",", ":")), *bb]
            else:
                vals += [None] * 5
            rows.append(vals)
        marks = ", ".join("?" * (len(self.cols) + 5))
        cn = ", ".join(f'"{c}"' for c, _ in self.cols)
        db.executemany(f'INSERT INTO {self.table} ({cn}, _g, _x0, _y0, _x1, _y1) VALUES ({marks})', rows)
        self.count = n
        e = db.execute(f"SELECT MIN(_x0), MIN(_y0), MAX(_x1), MAX(_y1) FROM {self.table}").fetchone()
        self.extent = dict(zip(("xmin", "ymin", "xmax", "ymax"), e if e[0] is not None else (0, 0, 0, 0)), spatialReference=SR)
        self.time_extent = None
        if self.timefields:
            a, b = self.timefields
            e = db.execute(f'SELECT MIN("{a}"), MAX("{b or a}") FROM {self.table}').fetchone()
            self.time_extent = list(e) if e[0] is not None else None

    @staticmethod
    def cast(v, t):
        if v is None:
            return None
        if t == schema.T:
            if isinstance(v, np.datetime64):
                if np.isnat(v):
                    return None
                return int(v.astype("datetime64[ms]").astype(np.int64))
            return None
        if isinstance(v, bytes):
            v = v.decode()
        if t == schema.S:
            return str(v)
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(f):
            return None
        return int(f) if t == schema.I else f

    def field(self, name):
        if name.lower() == OID.lower():
            return {"name": OID, "type": "esriFieldTypeOID", "alias": OID, "sqlType": "sqlTypeInteger", "domain": None, "defaultValue": None}
        for c, t in self.cols:
            if c.lower() == name.lower():
                ty, sq = ESRI[t]
                d = {"name": c, "type": ty, "alias": self.labels.get(c, c), "sqlType": sq, "domain": None, "defaultValue": None}
                if t == schema.S:
                    d["length"] = 256
                return d
        return None

    def info(self):
        fields = [dict(self.field(c), nullable=True, editable=False) for c, _ in self.cols]
        fields.insert(0, dict(self.field(OID), nullable=False, editable=False))
        d = {
            "currentVersion": 12, "id": self.lid, "name": self.table_name, "type": "Feature Layer" if self.geometry else "Table",
            "serviceItemId": fake_id(self.service), "displayField": "", "description": "", "copyrightText": "", "defaultVisibility": True,
            "relationships": [], "isDataVersioned": False, "supportsStatistics": True, "supportsAdvancedQueries": True,
            "supportsExceedsLimitStatistics": True, "supportsValidateSql": False, "supportsCoordinatesQuantization": False,
            "supportsReturningQueryGeometry": False, "useStandardizedQueries": True, "supportsAppend": False,
            "advancedQueryCapabilities": {
                "supportsPagination": True, "supportsPaginationOnAggregatedQueries": True, "supportsQueryWithDistance": False,
                "supportsReturningQueryExtent": True, "supportsStatistics": True, "supportsOrderBy": True, "supportsDistinct": True,
                "supportsQueryWithResultType": False, "supportsSqlExpression": True, "supportsAdvancedQueryRelated": False,
                "supportsCountDistinct": True, "supportsPercentileStatistics": False, "supportsHavingClause": True,
                "supportsOutFieldSQLExpression": False, "supportsMaxRecordCountFactor": False, "supportsTopFeaturesQuery": False,
                "supportsDisjointSpatialRel": False, "supportsQueryWithCacheHint": False, "supportsQueryAnalytic": False,
                "supportsQueryBins": False, "supportsDefaultSR": True, "supportsLod": False, "supportsFullTextSearch": False},
            "hasAttachments": False, "htmlPopupType": "esriServerHTMLPopupTypeNone", "hasM": False, "hasZ": False,
            "objectIdField": OID, "uniqueIdField": {"name": OID, "isSystemMaintained": True}, "globalIdField": "", "typeIdField": "",
            "collation": {"locale": "neutral", "caseSensitive": False, "accentSensitive": True},
            "dateFieldsTimeReference": {"timeZone": "UTC", "timeZoneIANA": "Etc/UTC", "respectsDaylightSaving": False},
            "preferredTimeReference": None, "fields": fields, "indexes": [], "types": [], "templates": [],
            "supportedQueryFormats": "JSON", "hasStaticData": True, "maxRecordCount": MAX, "standardMaxRecordCount": 32000,
            "maxIdsCount": 1000000, "tileMaxRecordCount": 8000, "maxRecordCountFactor": 1, "capabilities": "Query",
        }
        if self.geometry:
            d.update(geometryType=GEOM[self.geometry], minScale=0, maxScale=0, extent=self.extent, spatialReference=SR,
                     drawingInfo={"renderer": {"type": "simple", "symbol": {"type": "esriSLS", "style": "esriSLSSolid", "color": [80, 80, 80, 255], "width": 1}}
                                  if self.geometry == "LineString" else {"type": "simple", "symbol": {
                                      "type": "esriSFS" if self.geometry == "Polygon" else "esriSMS",
                                      **({"style": "esriSFSSolid"} if self.geometry == "Polygon" else {"style": "esriSMSCircle", "size": 6}),
                                      "color": [80, 80, 80, 200], "outline": {"color": [255, 255, 255, 255], "width": 0.5}}}},
                     transparency=0)
        if self.timefields:
            a, b = self.timefields
            d["timeInfo"] = {"startTimeField": a, "endTimeField": b, "trackIdField": None, "timeExtent": self.time_extent,
                             "timeReference": None, "timeInterval": 1, "timeIntervalUnits": "esriTimeUnitsHours",
                             "exportOptions": {"useTime": True, "timeDataCumulative": False, "TimeOffset": None, "timeOffsetUnits": None}}
        return d

    # --- queries -------------------------------------------------------------------------------------------
    def where(self, q):
        parts = [f"({dp.to_sqlite((q.get('where') or '').strip() or '1=1')})"]
        ids = (q.get("objectIds") or "").strip()
        if ids:
            parts.append(f'"{OID}" IN ({",".join(str(int(i)) for i in ids.split(",") if i.strip())})')
        g = (q.get("geometry") or "").strip()
        if g and self.geometry:
            try:
                if g.startswith("{"):
                    e = json.loads(g)
                    if "xmin" in e:
                        box = [e["xmin"], e["ymin"], e["xmax"], e["ymax"]]
                    elif "x" in e:
                        box = [e["x"], e["y"], e["x"], e["y"]]
                    else:
                        pts = np.asarray([p for r in (e.get("rings") or e.get("paths") or []) for p in r], float)
                        box = [pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max()]
                    wkid = (e.get("spatialReference") or {}).get("wkid")
                else:
                    box, wkid = [float(v) for v in g.split(",")], None
                wkid = wkid or dp._wkid(q.get("inSR")) or 102100
                if wkid in (4326, 4269):
                    x, y = merc([box[0], box[2]], [box[1], box[3]])
                    box = [x[0], y[0], x[1], y[1]]
                d = float(q.get("distance") or 0)
                parts.append(f"(_x1 >= {box[0] - d} AND _x0 <= {box[2] + d} AND _y1 >= {box[1] - d} AND _y0 <= {box[3] + d})")
            except (ValueError, KeyError, TypeError, IndexError):
                pass
        t = (q.get("time") or "").strip()
        if t and self.timefields:
            a, b = self.timefields
            lo, hi = (t.split(",") + [None])[:2]
            lo = None if lo in (None, "", "null") else int(float(lo))
            hi = None if hi in (None, "", "null") else int(float(hi))
            if b:
                if hi is not None:
                    parts.append(f'"{a}" <= {hi}')
                if lo is not None:
                    parts.append(f'"{b}" >= {lo}')
            else:
                if lo is not None:
                    parts.append(f'"{a}" >= {lo}')
                if hi is not None:
                    parts.append(f'"{a}" <= {hi}')
        return " AND ".join(parts)

    def order(self, q):
        o = (q.get("orderByFields") or "").strip()
        out = []
        for part in o.split(","):
            bits = part.strip().split()
            if bits and self.field(bits[0]):
                out.append(f'"{self.field(bits[0])["name"]}" {"DESC" if len(bits) > 1 and bits[1].upper() == "DESC" else "ASC"}')
        return " ORDER BY " + ", ".join(out) if out else ""

    def query(self, db, q):
        where = self.where(q)
        true = lambda k: str(q.get(k, "")).lower() == "true"  # noqa: E731
        offset = int(q.get("resultOffset") or 0)
        limit = min(int(q.get("resultRecordCount") or MAX), 32000)
        stats = json.loads(q["outStatistics"]) if q.get("outStatistics") else None
        head = {"objectIdFieldName": OID, "uniqueIdField": {"name": OID, "isSystemMaintained": True}, "globalIdFieldName": ""}
        if stats:
            if stats[0]["statisticType"].lower() == "exceedslimit":
                name = stats[0].get("outStatisticFieldName") or "exceedslimit"
                n = db.execute(f"SELECT COUNT(*) FROM {self.table} WHERE {where}").fetchone()[0]
                big = int(n > int(stats[0].get("maxPointCount") or stats[0].get("maxRecordCount") or 4000))
                return dict(head, fields=[{"name": name, "type": "esriFieldTypeInteger", "alias": name, "sqlType": "sqlTypeInteger",
                                           "domain": None, "defaultValue": None}], features=[{"attributes": {name: big}}])
            groups = [self.field(g)["name"] for g in dp.split_top(q.get("groupByFieldsForStatistics") or "") if self.field(g)]
            sel, fields = [], []
            for s in stats:
                kind, on, name = s["statisticType"].lower(), s["onStatisticField"], s.get("outStatisticFieldName") or s["onStatisticField"]
                fn = {"count": "COUNT", "sum": "SUM", "min": "MIN", "max": "MAX", "avg": "AVG"}[kind]
                arg = "*" if on in ("*", "1") else f'"{on}"'
                sel.append(f'{fn}({arg}) AS "{name}"')
                src = self.field(on) or {}
                same = kind in ("min", "max") and src
                fields.append({"name": name, "alias": name, "domain": None, "defaultValue": None,
                               "type": src["type"] if same else "esriFieldTypeInteger" if kind == "count" else "esriFieldTypeDouble",
                               "sqlType": src.get("sqlType", "sqlTypeOther") if same else "sqlTypeInteger" if kind == "count" else "sqlTypeFloat"})
            sql = f'SELECT {", ".join([chr(34) + g + chr(34) for g in groups] + sel)} FROM {self.table} WHERE {where}'
            if groups:
                sql += " GROUP BY " + ", ".join(f'"{g}"' for g in groups)
            rows = db.execute(sql + self.order(q) + f" LIMIT {limit + 1} OFFSET {offset}").fetchall()
            names = groups + [f["name"] for f in fields]
            return dict(head, fields=fields + [self.field(g) for g in groups], exceededTransferLimit=len(rows) > limit,
                        features=[{"attributes": dict(zip(names, r))} for r in rows[:limit]])
        if true("returnCountOnly") and not true("returnDistinctValues"):
            return {"count": db.execute(f"SELECT COUNT(*) FROM {self.table} WHERE {where}").fetchone()[0]}
        if true("returnIdsOnly"):
            rows = db.execute(f'SELECT "{OID}" FROM {self.table} WHERE {where}{self.order(q)}').fetchall()
            return {"objectIdFieldName": OID, "objectIds": [r[0] for r in rows]}
        if true("returnExtentOnly"):
            e = db.execute(f"SELECT MIN(_x0), MIN(_y0), MAX(_x1), MAX(_y1), COUNT(*) FROM {self.table} WHERE {where}").fetchone()
            out = {"count": e[4]}
            if e[0] is not None:
                out["extent"] = dict(zip(("xmin", "ymin", "xmax", "ymax"), e[:4]), spatialReference=SR)
            return out
        want = [f.strip() for f in (q.get("outFields") or "").split(",") if f.strip()]
        if not want or "*" in want:
            names = [OID] + [c for c, _ in self.cols]
        else:
            names = [self.field(f)["name"] for f in want if self.field(f)]
            if OID not in names and not true("returnDistinctValues"):
                names.insert(0, OID)
        cols = ", ".join(f'"{n}"' for n in names)
        if true("returnDistinctValues"):
            sql = f"SELECT DISTINCT {cols} FROM {self.table} WHERE {where}"
            if true("returnCountOnly"):
                return {"count": db.execute(f"SELECT COUNT(*) FROM ({sql})").fetchone()[0]}
            rows = db.execute(sql + self.order(q) + f" LIMIT {limit + 1} OFFSET {offset}").fetchall()
            return dict(head, fields=[self.field(n) for n in names], exceededTransferLimit=len(rows) > limit,
                        features=[{"attributes": dict(zip(names, r))} for r in rows[:limit]])
        geometry = bool(self.geometry) and str(q.get("returnGeometry", "true")).lower() != "false"
        order = self.order(q) or f' ORDER BY "{OID}" ASC'
        rows = db.execute(f"SELECT {cols}, _g FROM {self.table} WHERE {where}{order} LIMIT {limit + 1} OFFSET {offset}").fetchall()
        out_wkid = dp._wkid(q.get("outSR")) or 102100
        feats = []
        for r in rows[:limit]:
            f = {"attributes": dict(zip(names, r[:-1]))}
            if geometry and r[-1] is not None:
                g = json.loads(r[-1])
                if out_wkid in (4326, 4269):
                    g = _to_lonlat(g)
                f["geometry"] = g
            feats.append(f)
        out = dict(head)
        if self.geometry:
            out.update(geometryType=GEOM[self.geometry], spatialReference=SR if out_wkid not in (4326, 4269) else {"wkid": 4326, "latestWkid": 4326})
        out.update(fields=[self.field(n) for n in names], exceededTransferLimit=len(rows) > limit, features=feats)
        return out


def _to_lonlat(g):
    if "x" in g:
        x, y = dp._lonlat(g["x"], g["y"])
        return {"x": x, "y": y}
    k = "paths" if "paths" in g else "rings"
    return {k: [[list(dp._lonlat(x, y)) for x, y in p] for p in g[k]]}


class Service:
    def __init__(self, db, title, gdb, events):
        self.title = title
        self.name = title.replace(" ", "_")
        self.url = f"{SERVICES}/{self.name}/FeatureServer"
        self.item = fake_id(title)
        self.layers = [Layer(db, title, i, key, gdb, events) for i, key in enumerate(schema.service_layers(title))]

    def ids(self):
        return {la.table_name.lower(): la.lid for la in self.layers}

    def info(self):
        ext = self.layers[0].extent
        entry = lambda la: dict({"id": la.lid, "name": la.table_name, "parentLayerId": -1, "defaultVisibility": True, "subLayerIds": None,  # noqa: E731
                                 "minScale": 0, "maxScale": 0}, **({"type": "Feature Layer", "geometryType": GEOM[la.geometry]} if la.geometry else {}))
        return {"currentVersion": 12, "serviceItemId": self.item, "serviceDescription": "", "hasVersionedData": False,
                "supportsDisconnectedEditing": False, "hasStaticData": True, "maxRecordCount": MAX, "supportedQueryFormats": "JSON",
                "capabilities": "Query", "description": "", "copyrightText": "", "spatialReference": SR,
                "initialExtent": ext, "fullExtent": ext, "units": "esriMeters", "syncEnabled": False,
                "layers": [entry(la) for la in self.layers if la.geometry], "tables": [entry(la) for la in self.layers if not la.geometry]}

    def item_info(self):
        return {"id": self.item, "owner": "inundation_preview", "orgId": ORG, "created": 1795654329000, "modified": 1795655396000,
                "title": self.title, "type": "Feature Service", "name": self.name,
                "typeKeywords": ["ArcGIS Server", "Data", "Feature Access", "Feature Service", "Service", "Hosted Service"],
                "description": None, "tags": [], "snippet": None, "thumbnail": None, "extent": [], "spatialReference": "102100",
                "url": self.url, "access": "public", "size": 1, "culture": "english", "properties": None, "categories": []}


class Preview:
    def __init__(self, agol, site, extent=None):
        self.extent = extent
        self.agol, self.site = os.path.abspath(agol), os.path.abspath(site)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        ref = json.load(open(os.path.join(self.agol, "reference.json")))
        self.events = [tuple(e) for e in ref.get("events", [])]
        self.services = {t: Service(self.db, t, os.path.join(self.agol, f), self.events)
                         for t, f in ((schema.FORECAST, "forecast.gdb"), (schema.REFERENCE, "reference.gdb"))}
        self.by_name = {s.name.lower(): s for s in self.services.values()}
        self.by_item = {s.item: s for s in self.services.values()}
        self.map_id, self.app_id = fake_id("web map"), fake_id("experience")
        self.log = []

    def ids(self):
        return {"app": self.app_id, "map": self.map_id, "items": sorted(list(self.by_item) + [self.map_id, self.app_id]),
                "services": SERVICES, "names": sorted(self.by_name), "base": app.BASE,
                "open": f"https://experience.arcgis.com/experience/{self.app_id}/"}

    def built(self):
        importlib.reload(schema)
        a = importlib.reload(app)
        F, R = (dict(url=self.services[t].url, ids=self.services[t].ids()) for t in (schema.FORECAST, schema.REFERENCE))
        wm = a.webmap(F, R, self.events)
        if self.extent:     # open somewhere else than the coastal zone (a check of one locality's layers)
            x0, y0 = a.mercator(*self.extent[:2])
            x1, y1 = a.mercator(*self.extent[2:])
            wm["initialState"]["viewpoint"]["targetGeometry"] = {"xmin": x0, "ymin": y0, "xmax": x1, "ymax": y1, "spatialReference": SR}
        return a, wm, a.experience(self.map_id, "https://www.arcgis.com")

    def item(self, iid, rest):
        if iid in self.by_item:
            s = self.by_item[iid]
            return (200, s.item_info()) if not rest else (200, {}) if rest == "/data" else (404, None)
        if iid not in (self.map_id, self.app_id):
            return 404, None
        a, wm, cfg = self.built()
        is_map = iid == self.map_id
        box = [[a.EXTENT[0], a.EXTENT[1]], [a.EXTENT[2], a.EXTENT[3]]]
        if not rest:
            return 200, {
                "id": iid, "owner": "inundation_preview", "orgId": ORG, "created": 1795654329000, "modified": int(time.time() * 1000),
                "title": a.MAP_TITLE if is_map else a.APP_TITLE, "type": "Web Map" if is_map else "Web Experience", "name": None,
                "typeKeywords": (["ArcGIS Online", "Explorer Web Map", "Map", "Online Map", "Web Map"] if is_map else
                                 ["EXB Experience", "JavaScript", "Ready To Use", "Web Application", "Web Experience", "Web Page",
                                  "Web Site", "status: Published"]),
                "description": None, "tags": [], "snippet": a.SUBTITLE, "thumbnail": None, "extent": box,
                "spatialReference": None, "url": None if is_map else f"https://www.arcgis.com/apps/experiencebuilder/experience/?id={iid}",
                "access": "public", "size": 1, "culture": "en-us", "properties": None, "categories": []}
        if rest == "/data":
            return 200, wm if is_map else cfg
        if not is_map and rest.endswith("config/config.json"):
            return 200, cfg
        if rest == "/resources":
            mine = [] if is_map else [{"resource": "config/config.json", "created": 1795654329000, "size": 1, "access": "inherit"}]
            return 200, {"total": len(mine), "start": 1, "num": len(mine), "nextStart": -1, "resources": mine}
        return 404, None

    def feature(self, name, rest, q):
        s = self.by_name.get(name.lower())
        if s is None:
            return 404, None
        if rest in ("", "/"):
            return 200, s.info()
        if rest == "/layers":
            return 200, {"layers": [la.info() for la in s.layers if la.geometry], "tables": [la.info() for la in s.layers if not la.geometry]}
        m = re.match(r"^/(\d+)(/query)?$", rest)
        if not m or int(m.group(1)) >= len(s.layers):
            return 200, {"error": {"code": 400, "message": "Invalid URL", "details": [rest]}}
        la = s.layers[int(m.group(1))]
        if not m.group(2):
            return 200, la.info()
        with self.lock:
            try:
                return 200, la.query(self.db, q)
            except Exception as e:
                return 200, {"error": {"code": 400, "message": "Unable to complete operation.", "details": [f"{type(e).__name__}: {e}"]}}

    def site_file(self, rel):
        if rel.startswith("xyz/"):
            root, rel = os.path.join(self.agol, "xyz"), rel[4:]
        else:
            root = self.site
        f = os.path.normpath(os.path.join(root, rel or "index.html"))
        if os.path.isdir(f):
            f = os.path.join(f, "index.html")
        return f if f.startswith(root) and os.path.isfile(f) else None


def handler(pv):
    base = dp.handler(pv)

    class H(base):
        def do_GET(self):
            path, q = self.params()
            if path.startswith("/site/"):
                f = pv.site_file(path[len("/site/"):])
                if f:
                    return self.send(200, open(f, "rb").read(), mimetypes.guess_type(f)[0] or "application/octet-stream")
                return self.send(404, b"", "image/png" if path.endswith(".png") else "text/plain")
            return base.do_GET(self)
    return H


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agol", required=True, help="the folder feeds.py wrote (forecast.gdb, reference.gdb, reference.json, xyz/)")
    ap.add_argument("--site", required=True, help="the built inundation site (for the embedded plot)")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--extent", help="lon0,lat0,lon1,lat1 to open the map on (default: the coastal zone)")
    a = ap.parse_args(argv)
    pv = Preview(a.agol, a.site, [float(v) for v in a.extent.split(",")] if a.extent else None)
    for s in pv.services.values():
        for la in s.layers:
            print(f"{s.name}/{la.lid} {la.table_name}: {la.count} rows")
    print("app:", pv.ids()["open"])
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), handler(pv))
    print(f"serving on http://127.0.0.1:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
