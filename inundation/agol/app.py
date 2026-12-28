"""The web map and the Experience Builder app of the inundation map in ArcGIS Online (Derek, 2026-12-06: "a version
that maintains all of the existing functionality of the current map that works on ArcGIS Online").

How the pages' controls are carried over (README.md here has the full table):

  View menu         the map's layer list: the group "View" shows one of its groups at a time (exclusive), each
                    with its own roads, buildings and depth picture: Forecast peak (opens here), At the time of
                    this run, Last reading, Selected time (the time slider), Historical floods (one of the seven
                    storms), Scenario (the Scenario level filter)
  time slider       Experience Builder's Timeline on the time-enabled layers (roads and buildings under water,
                    gauges colored by their level), only in "Selected time"
  Scenario          the "Scenario level" filter: one level for every gauge, in ft or m, NAVD88 or MLLW, applied to
                    the ponded roads, flooded roads and buildings of the Scenario group; the water depth picture of
                    each half foot from 2 to 10 ft NAVD88 is a layer of its own in the group (one shown at a time)
  datum and units   inside the plot (the embedded plot keeps its own buttons); popups give ft and m, NAVD88 and MLLW
  plot and counts   the map of all localities' own plot (index.html?plot=1&gauge=<id>) embedded beside the map: the
                    gauge selected on the map puts its forecast in the plot and counts its roads and buildings,
                    as a click on a gauge does on the pages
  layers            water depth (Derek's eleven blues; the forecast peak, the run's time, the last reading, each
                    Scenario half foot and each past flood's highest water), the rivers and bay at an ordinary high
                    tide (the pages' bay layer), flagged roads and buildings, storm drains, gauge boundaries,
                    localities, gauges (dot: NWS category at the time of the run, ring: highest category in 72 h)
  how to read       a link under the plot to the pages' own "How to read this chart and map"
  copy link         the Share button under the map's tools (its link keeps the selected gauge)

The web map and the app are created once and then left alone, so edits made in ArcGIS are kept; ensure(rebuild=True)
writes both again. Sharing is the owner's: nothing here changes it.
"""
import json
import math
import os
import time
import urllib.parse

from . import schema

# where the pages, the plot and the depth pictures are served (INUNDATION_PAGES_BASE if they ever move; then rebuild the app)
BASE = os.environ.get("INUNDATION_PAGES_BASE", "").strip() or "https://derekloftis.github.io/StormSense-archive/inundation/"
# the web map the ArcGIS map on Pages opens (site/inundation/arcgis/, templates/arcgis.html); ?webmap=<id> opens another
WEBMAP_ID = os.environ.get("INUNDATION_WEBMAP_ID", "").strip() or "1065c8392de14130a7750226022a5e66"
JSAPI = "5.0"                                     # the ArcGIS Maps SDK for JavaScript the page loads from js.arcgis.com
MAP_TITLE = "StormSense Inundation Map"
APP_TITLE = "StormSense Inundation Map | Virginia Coastal Zone"
SUBTITLE = "Projected Storm Tide Impacts to Roadways and Buildings in the Next 72 Hours"
TAGS = "StormSense, VIMS, storm tide, inundation, flooding, forecast, Virginia"
DISCLAIMER = "StormSense(TM) Predictive Plots are computer-generated operational storm tide forecasts; the user assumes any and all risk."
SR = {"wkid": 102100, "latestWkid": 3857}
EXTENT = (-77.65, 36.55, -75.2, 38.95)          # the coastal zone, lon/lat
SCEN_DEFAULT_FT = 5.5                             # the pages open the Scenario at 5.5 ft NAVD88 (about 7 ft MLLW at Sewells Point)
ESRI = "https://services.arcgisonline.com/ArcGIS/rest/services/"
VIEWS = [("peak", "Forecast peak"), ("now", "At the time of this run"), ("obs", "Last reading")]


def mercator(lon, lat):
    x = lon * 20037508.342789244 / 180
    y = math.log(math.tan((90 + lat) * math.pi / 360)) * 20037508.342789244 / math.pi
    return x, y


def extent():
    x0, y0 = mercator(EXTENT[0], EXTENT[1])
    x1, y1 = mercator(EXTENT[2], EXTENT[3])
    return {"xmin": x0, "ymin": y0, "xmax": x1, "ymax": y1, "spatialReference": SR}


def rgba(h, a=255):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [a]


# ---------------------------------------------------------------- symbols and renderers

def line(color, width, style="esriSLSSolid"):
    return {"type": "esriSLS", "style": style, "color": rgba(color) if isinstance(color, str) else color, "width": width}


def fill(color, a=230, outline="#ffffff", ow=0.6):
    return {"type": "esriSFS", "style": "esriSFSSolid", "color": rgba(color, a), "outline": line(outline, ow)}


def dot(color, size=9, outline="#ffffff", ow=1.2, style="esriSMSCircle"):
    return {"type": "esriSMS", "style": style, "color": rgba(color) if color else [0, 0, 0, 0], "size": size,
            "angle": 0, "xoffset": 0, "yoffset": 0, "outline": {"color": rgba(outline), "width": ow}}


def roads_renderer(field):
    return {"type": "uniqueValue", "field1": field, "defaultSymbol": None, "uniqueValueInfos": [
        {"value": "1", "label": "Road ponded, 0.25 to 0.5 ft of water", "symbol": line(schema.COLORS["ponded"], 3.2)},
        {"value": "2", "label": "Road flooded, over 0.5 ft of water", "symbol": line(schema.COLORS["flooded"], 3.6)}]}


def buildings_renderer(label="Flood Affected Structure, over 0.5 ft"):
    return {"type": "simple", "label": label, "symbol": fill(schema.COLORS["building"])}


def cat_renderer(field, size=10, ring=False):
    infos = []
    for k in ("none", "action", "minor", "moderate", "major", "open", "na", "flagged"):
        if ring and schema.CAT_RANK[k] == 0:
            continue
        sym = dot(None, size + 9, schema.CAT_COLORS[k], 3.2) if ring else dot(schema.CAT_COLORS[k], size)
        infos.append({"value": k, "label": schema.CAT_NAMES[k], "symbol": sym})
    return {"type": "uniqueValue", "field1": field, "defaultSymbol": None, "uniqueValueInfos": infos}


def labels(field="station"):
    return [{"labelExpressionInfo": {"expression": f"$feature.{field}"}, "labelPlacement": "esriServerPointLabelPlacementAboveRight",
             "minScale": 3000000, "maxScale": 0, "symbol": {
                 "type": "esriTS", "color": [15, 34, 48, 255], "haloColor": [255, 255, 255, 235], "haloSize": 1.5,
                 "font": {"family": "Arial", "size": 9, "weight": "bold"}, "horizontalAlignment": "left", "verticalAlignment": "baseline"}}]


# ---------------------------------------------------------------- popups

M = 0.3048


def arcade(name, expr, title=None, kind="string"):
    return {"name": name, "title": title or name, "expression": expr, "returnType": kind}


def _state_expr(field):
    return arcade("st_" + field, f"Decode($feature.{field}, 2, 'Flooded (over 0.5 ft)', 1, 'Ponded (0.25 to 0.5 ft)', 'Dry')")


def _both(name, field, mllw=True):
    """a level in ft NAVD88 also as ft MLLW and in meters"""
    m = f"IIf(IsEmpty($feature.{field}), '', Text($feature.{field} * {M}, '#,##0.00') + ' m NAVD88"
    if mllw:
        m += f"' + IIf(IsEmpty($feature.mllw_ft), '', ' | ' + Text($feature.{field} + $feature.mllw_ft, '#,##0.00') + ' ft MLLW')"
        return arcade(name, m + ")")
    return arcade(name, m + "')")


def _depth(name, field):
    return arcade(name, f"IIf(IsEmpty($feature.{field}), '', Text($feature.{field}, '#,##0.00') + ' ft (' + Text($feature.{field} * {M}, '#,##0.00') + ' m)')")


DATE_FIELDS = ("peak_time", "first_flooded", "last_flooded", "t_start", "t_end", "obs_time", "time")


def field_infos(names):
    out = []
    for n in names:
        fi = {"fieldName": n, "visible": True, "isEditable": False}
        if n in DATE_FIELDS:
            fi["format"] = {"dateFormat": "shortDateShortTime12"}
        elif n.endswith(("_ft", "_m")) or n in ("chance", "hours_flooded", "length_m", "area_m2"):
            fi["format"] = {"places": 2, "digitSeparator": True}
        elif n.endswith("_usd"):
            fi["format"] = {"places": 0, "digitSeparator": True}
        out.append(fi)
    return out


def popup_forecast_road(state_field, depth_field, when):
    ex = [_state_expr(state_field), _depth("depth", depth_field), _both("peak2", "level_peak_ft"),
          arcade("chance", "IIf(IsEmpty($feature.chance), '', Text($feature.chance * 100, '0') + '%')"),
          arcade("via", "IIf($feature.via_pipes == 1, 'Yes: the water reaches it through the storm drains', 'No')")]
    d = (f"<b>{{street}}</b> | {{locality}}<br>{when}: <b>{{expression/st_{state_field}}}</b>, {{expression/depth}} deep<br>"
         "Follows gauge <b>{station}</b>: forecast peak {level_peak_ft} ft NAVD88 ({expression/peak2}) at {peak_time}<br>"
         "Flooded {hours_flooded} h in the forecast, first {first_flooded}, last {last_flooded}<br>"
         "Chance of flooding within 72 hours: {expression/chance}<br>"
         "Ground {ground_ft} ft NAVD88 | ponded from {pond_at_ft} ft | flooded above {flood_at_ft} ft NAVD88<br>"
         "Reached through the storm drains: {expression/via}<br>Segment {length_m} m long")
    return {"title": "{street}", "description": d, "expressionInfos": ex, "showAttachments": False,
            "fieldInfos": field_infos([n for n, _, _ in schema.fields("roads")])}


def popup_forecast_bldg(state_field, depth_field, when):
    ex = [_state_expr(state_field), _depth("depth", depth_field), _both("peak2", "level_peak_ft"),
          arcade("chance", "IIf(IsEmpty($feature.chance), '', Text($feature.chance * 100, '0') + '%')"),
          arcade("money", "var v = $feature.damage_peak_usd; IIf(IsEmpty(v), 'not estimated (not a home, or no assessed value)', '$' + Text(v, '#,##0'))"),
          arcade("value", "var v = $feature.assessed_total_usd; IIf(IsEmpty(v), 'not public here', '$' + Text(v, '#,##0'))"),
          arcade("floor", "IIf(IsEmpty($feature.first_floor_ft), '', Text($feature.first_floor_ft, '0.0') + ' ft above the ground (' + $feature.first_floor_source + ')')")]
    d = (f"<b>Flood Affected Structure</b> | {{locality}}<br>{when}: <b>{{expression/st_{state_field}}}</b>, {{expression/depth}} over the ground<br>"
         "Follows gauge <b>{station}</b>: forecast peak {level_peak_ft} ft NAVD88 ({expression/peak2}) at {peak_time}<br>"
         "Flooded {hours_flooded} h in the forecast | chance of flooding within 72 hours {expression/chance}<br>"
         "Year built {year_built} | {use} | assessed value {expression/value} | first floor {expression/floor}<br>"
         "Est. damage at max forecast depth: <b>{expression/money}</b> (USACE depth-damage curves, structure only)<br>"
         "Ground {ground_ft} ft NAVD88 | flooded above {flood_at_ft} ft NAVD88")
    return {"title": "Flood Affected Structure", "description": d, "expressionInfos": ex, "showAttachments": False,
            "fieldInfos": field_infos([n for n, _, _ in schema.fields("buildings")])}


def popup_time(kind):
    ex = [arcade("st", "Decode($feature.state, 2, 'Flooded (over 0.5 ft)', 1, 'Ponded (0.25 to 0.5 ft)', 'Dry')"),
          _depth("depth", "depth_max_ft")]
    head = "<b>{street}</b> | {locality}" if kind == "roads" else "<b>Flood Affected Structure</b> | {locality}"
    d = (head + "<br>Under water from {t_start} until {t_end} (flood {part}): <b>{expression/st}</b>, up to {expression/depth}<br>"
         "Follows gauge <b>{station}</b> | ground {ground_ft} ft NAVD88 | flooded above {flood_at_ft} ft NAVD88")
    return {"title": "{street}" if kind == "roads" else "Flood Affected Structure", "description": d, "expressionInfos": ex,
            "fieldInfos": field_infos([n for n, _, _ in schema.fields(kind)])}


def popup_ref(kind, what, events):
    lv = ("{flood_at_ft} ft NAVD88 | {flood_at_mllw_ft} ft MLLW | {flood_at_m} m NAVD88 | {flood_at_mllw_m} m MLLW")
    head = "<b>{street}</b> | {locality}" if kind == "roads_ref" else "<b>Building</b> | {locality}"
    d = head + f"<br>{what}<br>Follows gauge <b>{{station}}</b> | ground {{ground_ft}} ft NAVD88<br>Flooded from: " + lv
    if kind == "roads_ref":
        d += "<br>Ponded from: {pond_at_ft} ft NAVD88 | {pond_at_mllw_ft} ft MLLW"
    else:
        d += "<br>Year built {year_built} | {use} | assessed value ${assessed_total_usd}"
    return {"title": "{street}" if kind == "roads_ref" else "Building", "description": d,
            "fieldInfos": field_infos([n for n, _, _ in schema.fields(kind, events)])}


def popup_gauge():
    ex = [_both("obs2", "obs_ft"), _both("peak2", "peak_ft"), _both("now2", "now_ft"),
          arcade("cobs", "Decode($feature.cat_obs, " + ", ".join(f"'{k}', '{v}'" for k, v in schema.CAT_NAMES.items()) + ", '')"),
          arcade("cpeak", "Decode($feature.cat_peak, " + ", ".join(f"'{k}', '{v}'" for k, v in schema.CAT_NAMES.items()) + ", '')"),
          arcade("est", "IIf($feature.estimated == '', '', ' (Est.: no NWS levels for this gauge)')"),
          arcade("fol", "IIf($feature.follows == '', '', '<br>No forecast of its own in this run: it follows ' + $feature.follows + '.')"),
          arcade("flag", "IIf(IsEmpty($feature.flag) || $feature.flag == '', '', '<br><b>Flagged sensor:</b> ' + $feature.flag)")]
    d = ("<b>{station}</b> | {name}<br>Last reading: {obs_ft} ft NAVD88 ({expression/obs2}), {obs_time} | {expression/cobs}<br>"
         "At the time of this run: {now_ft} ft NAVD88 ({expression/now2})<br>"
         "Highest forecast in 72 hours: <b>{peak_ft} ft NAVD88</b> ({expression/peak2}), {peak_time} | <b>{expression/cpeak}</b><br>"
         "Flood levels{expression/est}: Action {action_ft} | Minor {minor_ft} | Moderate {moderate_ft} | Major {major_ft} ft NAVD88"
         "{expression/fol}{expression/flag}<br>{guidance}<br>Updated {updated}<br>"
         "<a href=\"{plot_url}\" target=\"_blank\">Prediction plot</a> | <a href=\"{chart_url}\" target=\"_blank\">72-hour forecast chart</a>")
    return {"title": "{station} | {name}", "description": d, "expressionInfos": ex,
            "fieldInfos": field_infos([n for n, _, _ in schema.fields("gauges")])}


def popup_level():
    d = ("<b>{station}</b> at {time}: {level_ft} ft NAVD88 | {level_mllw_ft} ft MLLW | {level_m} m NAVD88 | {level_mllw_m} m MLLW<br>"
         "{expression/kind} | NWS category: {expression/cat}")
    return {"title": "{station}", "description": d, "fieldInfos": field_infos([n for n, _, _ in schema.fields("levels")]),
            "expressionInfos": [arcade("kind", "IIf($feature.observed == 1, 'A reading', 'The forecast')"),
                                arcade("cat", "Decode($feature.cat, " + ", ".join(f"'{k}', '{v}'" for k, v in schema.CAT_NAMES.items()) + ", '')")]}


# ---------------------------------------------------------------- the web map

def fl(lid, title, url, renderer, where=None, popup=None, visible=True, time_on=False, min_scale=0, opacity=1, label=None):
    d = {"id": lid, "title": title, "url": url, "layerType": "ArcGISFeatureLayer", "visibility": visible, "opacity": opacity,
         "layerDefinition": {"drawingInfo": {"renderer": renderer}, "minScale": min_scale, "maxScale": 0}}
    if where:
        d["layerDefinition"]["definitionExpression"] = where
    if label:
        d["layerDefinition"]["drawingInfo"]["labelingInfo"] = label
        d["showLabels"] = True
    if popup:
        d["popupInfo"] = popup
    else:
        d["disablePopup"] = True
    if not time_on:
        d["timeAnimation"] = False
    return d


def group(gid, title, layers, visible=True, mode="independent"):
    return {"id": gid, "title": title, "layerType": "GroupLayer", "visibility": visible, "visibilityMode": mode, "layers": layers}


def tiles(lid, title, view, base, visible=True, path=None, max_zoom=15, min_zoom=8, opacity=0.92):
    """A tile layer of depth pictures (tiles.py). Past its deepest zoom ArcGIS enlarges that zoom's tiles."""
    return {"id": lid, "title": title, "layerType": "WebTiledLayer", "visibility": visible, "opacity": opacity,
            "minScale": 591657527.591555 / 2 ** min_zoom * 1.01, "maxScale": 0,
            "templateUrl": f"{base}{path or 'xyz/' + view}/{{level}}/{{col}}/{{row}}.png", "copyright": "StormSense (VIMS) depth on NOAA/USGS CoNED",
            "fullExtent": extent(), "tileInfo": {
                "rows": 256, "cols": 256, "dpi": 96, "format": "png", "compressionQuality": 0, "spatialReference": SR,
                "origin": {"x": -20037508.342787, "y": 20037508.342787},
                "lods": [{"level": z, "resolution": 156543.03392800014 / 2 ** z, "scale": 591657527.591555 / 2 ** z} for z in range(0, max_zoom + 1)]}}


def scen_tiles(base):
    """The Scenario's water pictures, one per half foot from 2 to 10 ft NAVD88 (tiles.SCEN_LEVELS), one shown at a time."""
    from .tiles import SCEN_LEVELS, STATIC_ZOOM, scen_key
    ls = [tiles(f"ss-scen-depth-{scen_key(v)}", f"{v:.1f} ft NAVD88 ({v * M:.2f} m)", None, base, visible=(v == SCEN_DEFAULT_FT),
                path=f"xyz/s/{scen_key(v)}", max_zoom=STATIC_ZOOM) for v in SCEN_LEVELS]
    return group("ss-scen-depth", "Water depth at a Scenario level (pick one; set the same level in the filter)", ls[::-1], mode="exclusive")


def ids(F, R):
    """The layer URLs of the two services by table name."""
    u = {}
    for svc in (F, R):
        for t, i in svc["ids"].items():
            u[t] = f"{svc['url'].rstrip('/')}/{i}"
    return u


def webmap(F, R, events, base=BASE):
    """F, R: {"url", "ids": {table: layer id}} of the forecast and reference services; events: [(field, name)]."""
    U = ids(F, R)
    roads, bldgs, ref_r, ref_b = U["roads"], U["buildings"], U["roads_by_level"], U["buildings_by_level"]
    views = []
    for v, title in VIEWS:
        when = {"peak": "At the forecast peak", "now": "At the time of this run", "obs": "At the last reading"}[v]
        views.append(group(f"ss-{v}", title, [
            tiles(f"ss-{v}-depth", "Water depth over the land", v, base),
            fl(f"ss-{v}-roads", "Flooded and ponded roads", roads, roads_renderer(f"state_{v}"), f"part = 1 AND state_{v} > 0",
               popup_forecast_road(f"state_{v}", f"depth_{v}_ft", when)),
            fl(f"ss-{v}-bldgs", "Flood Affected Structures", bldgs, buildings_renderer(), f"part = 1 AND state_{v} = 2",
               popup_forecast_bldg(f"state_{v}", f"depth_{v}_ft", when))], visible=(v == "peak")))
    views.append(group("ss-time", "Selected time (use the time slider)", [
        fl("ss-time-roads", "Roads under water at the selected time", roads, roads_renderer("state"), "state > 0", popup_time("roads"), time_on=True),
        fl("ss-time-bldgs", "Flood Affected Structures at the selected time", bldgs, buildings_renderer(), "state = 2", popup_time("buildings"), time_on=True),
        fl("ss-time-gauges", "Gauges at the selected time", U["gauge_levels"], cat_renderer("cat"), None, popup_level(), time_on=True,
           label=labels())], visible=False))
    hist = []
    for k, (fld, name) in enumerate(events):
        hist.append(group(f"ss-ev{k}", name, [
            tiles(f"ss-ev{k}-depth", "Water depth at the flood's highest water", None, base, path=f"xyz/s/{fld}", max_zoom=13),
            fl(f"ss-ev{k}-roads", "Roads under water", ref_r, roads_renderer(fld), f"{fld} > 0",
               popup_ref("roads_ref", f"{name}: <b>{{expression/st}}</b>", events) | {"expressionInfos": [_state_expr(fld) | {"name": "st"}]}),
            fl(f"ss-ev{k}-bldgs", "Flood Affected Structures", ref_b, buildings_renderer(), f"{fld} = 2",
               popup_ref("buildings_ref", f"{name}: flooded", events))], visible=(k == 0)))
    if hist:
        views.append(group("ss-hist", "Historical floods", hist[::-1], visible=False, mode="exclusive"))
    views.append(group("ss-scen", "Scenario (set the level in the Scenario filter)", [
        scen_tiles(base),
        fl("ss-scen-pond", "Roads ponded at the Scenario level", ref_r, {"type": "simple", "label": "Road ponded, 0.25 ft or more",
           "symbol": line(schema.COLORS["ponded"], 3.2)}, f"pond_at_ft <= {SCEN_DEFAULT_FT}", popup_ref("roads_ref", "Scenario", events), min_scale=600000),
        fl("ss-scen-flood", "Roads flooded at the Scenario level", ref_r, {"type": "simple", "label": "Road flooded, over 0.5 ft",
           "symbol": line(schema.COLORS["flooded"], 3.6)}, f"flood_at_ft <= {SCEN_DEFAULT_FT}", popup_ref("roads_ref", "Scenario", events), min_scale=600000),
        fl("ss-scen-bldgs", "Buildings flooded at the Scenario level", ref_b, buildings_renderer("Building flooded, over 0.5 ft"),
           f"flood_at_ft <= {SCEN_DEFAULT_FT}", popup_ref("buildings_ref", "Scenario", events), min_scale=600000)], visible=False))
    ops = [
        fl("ss-localities", "Localities", U["localities"], {"type": "simple", "label": "Locality mapped", "symbol": {
            "type": "esriSFS", "style": "esriSFSNull", "color": [0, 0, 0, 0], "outline": line("#ffffff", 1.2, "esriSLSDash")}},
           None, {"title": "{title}", "description": "<b>{title}</b> | {region}<br>{roads_total_mi} road miles and {buildings_total} buildings mapped<br><a href=\"{page_url}\" target=\"_blank\">Open the {title} map</a> (past floods, values, every building)",
                  "fieldInfos": field_infos(["roads_total_mi", "buildings_total"])}),
        tiles("ss-bay", "Rivers and bay: water depth at an ordinary high tide", None, base, path="bay", max_zoom=12, min_zoom=8, opacity=0.85),
        group("ss-view", "View", views[::-1], mode="exclusive"),   # a layer list shows the last layer first
        group("ss-drains", "Show Stormwater Drainage", [
            fl("ss-drain-lines", "Storm drain pipes and ditches", U["drain_lines"], {"type": "uniqueValue", "field1": "kind", "uniqueValueInfos": [
                {"value": "Pipe", "label": "Storm drain pipe", "symbol": line(schema.COLORS["drain"], 1.6)},
                {"value": "Ditch", "label": "Ditch", "symbol": line(schema.COLORS["drain"], 1.6, "esriSLSDash")}]}, None, None, min_scale=72000),
            fl("ss-drain-points", "Inlets and outfalls", U["drain_points"], {"type": "uniqueValue", "field1": "kind", "uniqueValueInfos": [
                {"value": "Inlet or other opening", "label": "Inlet or other opening", "symbol": dot(schema.COLORS["drain"], 6, "#ffffff", 1, "esriSMSSquare")},
                {"value": "Outfall or open pipe end", "label": "Outfall or open pipe end", "symbol": dot(schema.COLORS["outfall"], 9, "#000000", 0.8, "esriSMSTriangle")}]},
               None, None, min_scale=18000)], visible=False),
        fl("ss-boundaries", "Gauge boundaries: which gauge each place follows", U["gauge_boundaries"],
           {"type": "simple", "label": "Gauge boundary", "symbol": line("#e4e8ec", 2, "esriSLSDash")}, visible=False),
        fl("ss-ring", "Gauges: highest NWS flood category forecast in 72 hours (ring)", U["gauges"], cat_renderer("cat_peak", ring=True), "cat_peak_rank >= 1"),
        fl("ss-gauges", "Gauges: NWS flood category at the time of this run", U["gauges"], cat_renderer("cat_now"), None, popup_gauge(), label=labels()),
    ]
    return {
        "operationalLayers": ops,
        "baseMap": {"title": "Imagery Hybrid", "baseMapLayers": [
            {"id": "ss-imagery", "title": "World Imagery", "layerType": "ArcGISTiledMapServiceLayer", "url": ESRI + "World_Imagery/MapServer", "visibility": True, "opacity": 1},
            {"id": "ss-transport", "title": "Roads", "layerType": "ArcGISTiledMapServiceLayer", "url": ESRI + "Reference/World_Transportation/MapServer", "visibility": True, "opacity": 1, "isReference": True},
            {"id": "ss-places", "title": "Boundaries and places", "layerType": "ArcGISTiledMapServiceLayer", "url": ESRI + "Reference/World_Boundaries_and_Places/MapServer", "visibility": True, "opacity": 1, "isReference": True}]},
        "spatialReference": SR, "authoringApp": "StormSense", "authoringAppVersion": "1", "version": "2.31",
        "initialState": {"viewpoint": {"targetGeometry": extent()}},
        "widgets": {"timeSlider": {"properties": {"startTime": None, "endTime": None, "thumbCount": 1, "thumbMovingRate": 1500,
                                                  "timeStopInterval": {"interval": 1, "units": "esriTimeUnitsHours"}}}},
        "applicationProperties": {"viewing": {"search": {"enabled": True, "disablePlaceFinder": False, "hintText": "Address or place", "layers": [
            {"id": "ss-localities", "field": {"name": "title", "exactMatch": False, "type": "esriFieldTypeString"}, "subLayer": None}]}}},
    }


# ---------------------------------------------------------------- the Experience Builder app

def _ds(child):
    return {"dataSourceId": f"dataSource_1-{child}", "mainDataSourceId": f"dataSource_1-{child}", "rootDataSourceId": "dataSource_1"}


def _bbox(left, top, width, height):
    return {"left": f"{left}%", "top": f"{top}%", "width": f"{width}%", "height": f"{height}%",
            "right": f"{round(100 - left - width, 3)}%", "bottom": f"{round(100 - top - height, 3)}%"}


def _item(widget, box, auto_height=False):
    return {"type": "WIDGET", "widgetId": widget, "bbox": _bbox(*box), "setting": {
        "autoProps": {"left": False, "right": False, "top": False, "bottom": False, "width": "CUSTOM",
                      "height": "AUTO" if auto_height else "CUSTOM"}, "vCenter": False, "hCenter": False, "lockLayout": True}}


def _exp(dsid, field, label):
    e = json.dumps({"name": "{" + label + "}", "parts": [{"type": "FIELD", "exp": "{" + label + "}", "dataSourceId": dsid + "-selection",
                                                         "jimuFieldName": field, "isFromRepeatedDataSourceContext": False}]})
    return (f'<exp data-uniqueid="ss_{field}" data-dsid="{dsid}-selection" data-expression="{urllib.parse.quote(e, safe="")}">'
            f'﻿<span contenteditable="false">{{{label}}}</span>﻿</exp>')


def _scen_items():
    """The Scenario filter: one level for the ponded roads, the flooded roads and the buildings of the Scenario group,
    asked once (a group filter: the same clause on a field of each layer), on each datum and in each unit."""
    pond, flood, bldg = "ss-view-ss-scen-ss-scen-pond", "ss-view-ss-scen-ss-scen-flood", "ss-view-ss-scen-ss-scen-bldgs"
    out = []
    for suffix, label, default in (("_ft", "Scenario level, ft NAVD88 (0 to 10)", SCEN_DEFAULT_FT),
                                   ("_mllw_ft", "Scenario level, ft MLLW at each gauge (0 to 12)", round(SCEN_DEFAULT_FT + 1.61, 2)),
                                   ("_m", "Scenario level, m NAVD88 (0 to 3)", round(SCEN_DEFAULT_FT * M, 2)),
                                   ("_mllw_m", "Scenario level, m MLLW at each gauge (0 to 3.6)", round((SCEN_DEFAULT_FT + 1.61) * M, 2))):
        fields = {pond: "pond_at" + suffix, flood: "flood_at" + suffix, bldg: "flood_at" + suffix}
        uses = [dict(_ds(k), fields=[f]) for k, f in fields.items()]
        clause = {"type": "SINGLE", "jimuFieldName": fields[pond], "operator": "NUMBER_OPERATOR_IS_AT_MOST",
                  "displayType": "USE_ASK_FOR_VALUE", "askForValueOptions": {"label": label, "display": "BLOCK", "hint": "Water level at every gauge", "cascade": None},
                  "displayLabel": None, "caseSensitive": False,
                  "valueOptions": {"isValid": True, "sourceType": "USER_INPUT", "inputEditor": "TEXT_BOX", "value": [{"value": default, "label": str(default)}]}}
        group_expr = [{"dataSourceId": f"dataSource_1-{pond}", "fieldList": [fields[pond]], "logicalOperator": "AND", "clause": clause}] + \
                     [{"dataSourceId": f"dataSource_1-{k}", "fieldList": [fields[k]], "logicalOperator": "AND"} for k in (flood, bldg)]
        out.append({"type": "GROUP", "name": label, "useDataSources": uses, "sqlExprObjForGroup": group_expr,
                    "autoApplyWhenWidgetOpen": suffix == "_ft", "collapseFilterExprs": False})
    return out


def experience(map_id, portal, base=BASE, label="StormSense Inundation Map"):
    gauges = "dataSource_1-ss-gauges"
    plot_url = f"{base}index.html?plot=1&amp;gauge="
    W = {}

    def widget(wid, uri, lbl, config, uses=None, **extra):
        W[wid] = dict({"uri": f"widgets/{uri}/", "version": "1.21.0", "label": lbl, "config": config, "id": wid}, **extra)
        if uses is not None:
            W[wid]["useDataSources"] = uses
            W[wid]["useDataSourcesEnabled"] = True

    widget("widget_logo", "common/image", "StormSense logo", {"functionConfig": {"imageParam": {"url": f"{base}stormsense_logo.png"},
           "linkParam": {"linkType": "WEB_ADDRESS", "value": "https://www.vims.edu/people/loftis_jd/StormSense/", "openType": "_blank"},
           "toolTip": "StormSense", "altText": "StormSense: forecasting flooding from storm surge, rain, and tides", "imageFillMode": "FIT"}})
    widget("widget_ccrm", "common/image", "CCRM logo", {"functionConfig": {"imageParam": {"url": f"{base}ccrm_logo.png"},
           "linkParam": {"linkType": "WEB_ADDRESS", "value": "https://www.vims.edu/ccrm/research/modeling/", "openType": "_blank"},
           "altText": "William & Mary VIMS, Center for Coastal Resources Management", "imageFillMode": "FIT"}})
    widget("widget_title", "common/text", "Title", {"text": (
        f'<p style="text-align:center"><span style="font-size:22px;color:#0b3954"><strong>{APP_TITLE}</strong></span></p>'
        f'<p style="text-align:center"><span style="font-size:13px;color:#566a78">{SUBTITLE}</span></p>')})
    widget("widget_map", "arcgis/arcgis-map", "Map", {
        "toolConfig": {"canZoom": True, "canHome": True, "canSearch": True, "canNavigation": True, "canLayers": True, "canBaseMap": True,
                       "canFullScreen": True, "canScaleBar": True, "canLocate": True, "canCompass": False, "canMeasure": False,
                       "canSelect": False, "canSelectState": False, "canOverviewMap": False},
        "isUseCustomMapState": False, "initialMapDataSourceID": "dataSource_1", "initialMapState": None},
        uses=[{"dataSourceId": "dataSource_1", "mainDataSourceId": "dataSource_1"}],
        layouts={"MapFixedLayout": {"LARGE": "layout_map"}})
    widget("widget_time", "common/timeline", "Time slider", {
        "dataSourceType": "WEB_MAP", "honorTimeSettings": False, "timeStyle": "CLASSIC", "enablePlayControl": True, "autoPlay": False,
        "LoopContinuously": False, "enableDisplayAccuracy": True, "displayAccuracy": "minute",
        "timeSettings": {"speed": "MEDIUM", "layerList": None,
                         "startTime": {"value": "NOW", "offset": {"val": -24, "unit": "hour"}},
                         "endTime": {"value": "NOW", "offset": {"val": 72, "unit": "hour"}}, "playPosition": "START",
                         "currentTimeExtent": None, "timeDisplayStrategy": "CURRENT", "accuracy": "hour",
                         "stepLength": {"val": 30, "unit": "minute"}, "dividedCount": None}, "addSourceByData": True},
        uses=[{"dataSourceId": "dataSource_1", "mainDataSourceId": "dataSource_1"}], useMapWidgetIds=["widget_map"])
    embed = (f"<p>{plot_url}{_exp(gauges, 'station', 'Gauge')}</p>")
    widget("widget_plot", "common/embed", "Prediction plot", {"embedType": "url", "expression": embed, "enableLabel": False, "autoRefresh": False},
           uses=[{"dataSourceId": "dataSource_1-ss-gauges-selection", "mainDataSourceId": "dataSource_1-ss-gauges",
                  "rootDataSourceId": "dataSource_1", "dataViewId": "selection", "fields": ["station"]}])
    widget("widget_filter", "common/filter", "Scenario level", {
        "logicalOperator": "OR", "filterItems": _scen_items(), "arrangeType": "BLOCK", "triggerType": "TOGGLE",
        "omitInternalStyle": False, "resetAll": False, "turnOffAll": False, "groupByLayer": False, "custom": False},
        uses=[_ds("ss-view-ss-scen-ss-scen-pond"), _ds("ss-view-ss-scen-ss-scen-flood"), _ds("ss-view-ss-scen-ss-scen-bldgs")])
    widget("widget_share", "common/share", "Share", {
        "uiMode": "POPUP", "popup": {"icon": "", "items": ["embed", "qrcode", "email", "facebook", "twitter", "linkedin"], "tooltip": "Copy a link to this view"},
        "inline": {"items": ["facebook", "twitter", "pinterest", "linkedin", "embed", "qrcode", "email", "sharelink"], "design": {
            "direction": "HORIZONTAL", "hideLabel": False, "btnRad": 0, "btnColor": "", "iconColor": "", "size": "default"}},
        "slide": {"items": [], "design": {"direction": "HORIZONTAL", "hideLabel": False, "btnRad": 0, "btnColor": "", "iconColor": "", "size": "default"}}})
    widget("widget_notes", "common/text", "Notes", {"text": (
        '<p><span style="font-size:12px">Click a gauge on the map to put its forecast in the plot and count the roads and buildings nearest it. '
        'Choose what the map shows under <strong>View</strong> in the map\'s layer list (its Legend tab is the key): Forecast peak, the time of this run, the last reading, '
        'the selected time (time slider), a historical flood, or a Scenario level (filter above, and its water depth picture under Scenario). '
        f'<a href="{base}index.html#how-to-read" target="_blank"><strong>HOW TO READ THIS CHART AND MAP</strong></a> | '
        f'<a href="{base}" target="_blank">the full map</a></span></p>'
        f'<p><span style="font-size:11px;color:#566a78">{DISCLAIMER}</span></p>')})

    layouts = {
        "layout_0": {"type": "FIXED", "content": {}, "order": []},
        "layout_map": {"type": "FIXED", "label": "Map FixedLayout", "content": {}, "order": []},
    }

    def place(layout, widget_id, box, auto=False):
        L = layouts[layout]
        k = str(len(L["order"]))
        L["content"][k] = _item(widget_id, box, auto)
        L["order"].append(k)
        W[widget_id]["parent"] = {"LARGE": [{"layoutId": layout, "layoutItemId": k}]}

    place("layout_0", "widget_logo", (0.5, 0.4, 11, 8))
    place("layout_0", "widget_title", (12, 0.4, 70, 8))
    place("layout_0", "widget_ccrm", (83, 0.4, 16.5, 8))
    place("layout_0", "widget_map", (0.5, 9, 62.5, 90.5))
    place("layout_0", "widget_plot", (63.5, 9, 36, 82.5))
    place("layout_0", "widget_notes", (63.5, 92, 36, 7.5))
    place("layout_map", "widget_filter", (6, 1.5, 30, 13))
    place("layout_map", "widget_share", (95.3, 15.4, 3.6, 4.4))
    place("layout_map", "widget_time", (12, 84, 76, 14), auto=True)

    return {
        "pages": {"page_0": {"id": "page_0", "mode": "FIT_WINDOW", "type": "NORMAL", "layout": {"LARGE": "layout_0"},
                             "isDefault": True, "isVisible": True, "label": "Map"}},
        "layouts": layouts, "exbVersion": "1.21.0", "mainSizeMode": "LARGE", "theme": "themes/default/",
        "forBuilderAttributes": {"lockLayout": False}, "template": "blankfullscreen", "widgets": W,
        "views": {}, "sections": {}, "dialogs": {}, "messageConfigs": {},
        "attributes": {"portalUrl": portal, "title": label},
        "timestamp": int(time.time() * 1000), "mainLocale": "en-us",
        "dataSources": {"dataSource_1": {"id": "dataSource_1", "type": "WEB_MAP", "sourceLabel": MAP_TITLE, "itemId": map_id, "portalUrl": portal}},
        "pageStructure": [{"page_0": []}],
        "sharedThemeVariables": {"header": {"bg": "#0b3954", "color": "#ffffff"}, "body": {"bg": "#f3f6f8", "color": "#0f2230", "link": "#00a9b5"},
                                 "button": {"bg": "#0b3954", "color": "#ffffff"}},
    }


# ---------------------------------------------------------------- creating them in ArcGIS Online

def app_url(ex_id):
    """The app's address. It opens with Sewells Point selected (object id 1 of the gauges, feeds.forecast puts it
    first), so the plot shows its forecast before a gauge is clicked, as on the pages: without a selected gauge
    Experience Builder's Embed has no address to show."""
    return f"https://experience.arcgis.com/experience/{ex_id}/#data_s=id%3AdataSource_1-ss-gauges%3A1"


def service_ids(p, url):
    from .push import svc_layers
    return svc_layers(p, url)


def _post(p, endpoint, **params):
    """p.call for parameters it cannot take: an item's `url` (p.call's own second argument is the endpoint)."""
    data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items()}
    data.update(f="json", token=p.token)
    r = p.s.post(endpoint, data=data, timeout=600)
    r.raise_for_status()
    d = r.json()
    if isinstance(d, dict) and d.get("error"):
        e = d["error"]
        raise RuntimeError(f"{e.get('code')} {e.get('message')} {'; '.join(e.get('details') or [])}".strip())
    return d


def find_app(have):
    """The folder's app. Matched by type, not by title: the runs of 7 Dec 2026 03:36Z and 06:41Z each made a new app
    beside the one before, so ArcGIS does not keep APP_TITLE as written. The oldest finished one (with its address)
    is the one Derek was given; a duplicate is left for him to delete."""
    apps = [i for i in have if i.get("type") == "Web Experience" and str(i.get("title", "")).startswith("StormSense Inundation")]
    if len(apps) > 1:
        print("::notice::Experience Builder apps in the folder: " + "; ".join(
            f"{i['id']} {i.get('title')!r} created {i.get('created')} url {'set' if i.get('url') else 'none'}" for i in apps))
    apps.sort(key=lambda i: (not i.get("url"), i.get("created", 0)))
    return apps[0] if apps else None


def ensure(p, folder, have, services, events, rebuild=False, base=BASE):
    """Create the web map and the Experience Builder app once (or write them again with rebuild). Returns
    {"map", "app", "created": [...], "updated": [...]}."""
    F = dict(services[schema.FORECAST], ids=service_ids(p, services[schema.FORECAST]["url"]))
    R = dict(services[schema.REFERENCE], ids=service_ids(p, services[schema.REFERENCE]["url"]))
    portal = p.rest[:-len("/sharing/rest")]
    out = {"created": [], "updated": []}
    wm = next((i for i in have if i["title"] == MAP_TITLE and i["type"] == "Web Map"), None)
    ex = find_app(have)
    base_props = dict(tags=TAGS, snippet=SUBTITLE + " (StormSense, VIMS)")
    ext = f"{EXTENT[0]},{EXTENT[1]},{EXTENT[2]},{EXTENT[3]}"
    if wm is None or rebuild:
        text = json.dumps(webmap(F, R, events, base))
        if wm is None:
            wm_id = p.call("POST", f"{p.content}/{folder}/addItem", type="Web Map", title=MAP_TITLE, text=text, extent=ext,
                           typeKeywords="ArcGIS Online,Explorer Web Map,Map,Online Map,Web Map", **base_props)["id"]
            out["created"].append("web map")
        else:
            wm_id = wm["id"]
            p.call("POST", f"{p.content}/{folder}/items/{wm_id}/update", text=text)
            out["updated"].append("web map")
    else:
        wm_id = wm["id"]
    # an app whose first writing stopped before its address was set (the first run, 7 Dec 2026) is finished now
    if ex is None or rebuild or not ex.get("url"):
        cfg = experience(wm_id, portal, base)
        kw = "EXB Experience,JavaScript,Ready To Use,Web Application,Web Experience,Web Page,Web Site,status: Published"
        if ex is None:
            ex_id = p.call("POST", f"{p.content}/{folder}/addItem", type="Web Experience", title=APP_TITLE, text=json.dumps(cfg),
                           extent=ext, typeKeywords=kw, **base_props)["id"]
            out["created"].append("Experience Builder app")
        else:
            ex_id = ex["id"]
            out["updated"].append("Experience Builder app")
        # the draft is the item's data; the published app is the resource config/config.json, with the item's own id
        cfg["attributes"]["title"] = APP_TITLE
        _post(p, f"{p.content}/{folder}/items/{ex_id}/update", text=json.dumps(cfg), url=app_url(ex_id), typeKeywords=kw)
        body = json.dumps(cfg).encode()
        try:
            p.call("POST", f"{p.content}/items/{ex_id}/removeResources", resource="config/config.json")
        except Exception:
            pass
        p.call("POST", f"{p.content}/items/{ex_id}/addResources", files={"file": ("config.json", body, "application/json")},
               resourcesPrefix="config", fileName="config.json")
    else:
        ex_id = ex["id"]
    out.update(map=wm_id, app=ex_id, url=app_url(ex_id))
    return out
