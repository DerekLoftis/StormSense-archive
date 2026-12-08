"""The hosted layers of the StormSense inundation map in ArcGIS Online: one list of their files, fields and labels,
used by feeds.py (which writes them), push.py (which loads them) and app.py (the web map and the Experience
Builder app). Levels are ft NAVD88 unless a field says MLLW or m; MLLW is each gauge's own offset, as on the pages.

Two feature services, each a file geodatabase that ArcGIS publishes as one service with a layer per table:

  StormSense Inundation Forecast   written after every StormSense run (feeds.forecast)
  StormSense Inundation Reference  written when the prepared localities or the past floods change (feeds.reference)
"""

DEFAULT_GAUGE = "SWPT"     # the gauge whose forecast the plot shows until a gauge is clicked, as on the pages
FORECAST = "StormSense Inundation Forecast"
REFERENCE = "StormSense Inundation Reference"

# event fields on the reference layers: ev_<id> (state 0 dry, 1 ponded, 2 flooded at that flood's highest water)
EV_PREFIX = "ev_"

STATE_NAMES = {0: "Dry", 1: "Ponded (0.25 to 0.5 ft)", 2: "Flooded (over 0.5 ft)"}
CAT_NAMES = {"none": "Below Action", "action": "Action", "minor": "Minor", "moderate": "Moderate", "major": "Major",
             "open": "No flood levels set", "na": "No reading",
             "flagged": "Flagged sensor"}
CAT_COLORS = {"none": "#1a9850", "action": "#ffe600", "minor": "#ff9900", "moderate": "#e60000", "major": "#c800e6",
              "open": "#0b3954", "na": "#8a8f98",
              "flagged": "#000000"}
# a flagged sensor (stormsense/data/flagged.json, levels.json `flagged`): drawn black, its roads and buildings follow
# the nearest unflagged gauge (inundation.status.read_levels), as on the pages
CAT_RANK = {"flagged": 0, "na": 0, "open": 0, "none": 0, "action": 1, "minor": 2, "moderate": 3, "major": 4}
COLORS = {"flooded": "#f57c00", "ponded": "#f2c500", "building": "#d32f2f", "boundary": "#7d8791", "drain": "#c24bd6",
          "outfall": "#2dd4bf", "navy": "#0b3954", "obs": "#00a9b5", "cyan": "#00E5EE"}
# Derek's eleven depth blues: up to 0.5 ft, then each foot to 10 ft (the pages' DEPTH)
DEPTH = ["#bfe6f5", "#a6d5ef", "#8cc3e9", "#73b0e2", "#5c9bd9", "#4885cf", "#386fc2", "#2b59b2", "#20449f", "#172f8a", "#0f1c73"]
DEPTH_LABEL = ["0.5", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10"]

S, I, D, T = "text", "int", "double", "date"

_ROAD = [("seg", I, "Segment"), ("locality", S, "Locality"), ("street", S, "Street"), ("station", S, "Gauge it follows"),
         ("length_m", D, "Length (m)"), ("ground_ft", D, "Ground (ft NAVD88)"),
         ("pond_at_ft", D, "Ponded from (ft NAVD88)"), ("flood_at_ft", D, "Flooded above (ft NAVD88)"),
         ("via_pipes", I, "Reached through the storm drains"), ("mllw_ft", D, "Gauge's NAVD88 above MLLW (ft)")]
_BLDG = [("bldg", I, "Building"), ("locality", S, "Locality"), ("station", S, "Gauge it follows"), ("area_m2", D, "Footprint (m²)"),
         ("ground_ft", D, "Ground (ft NAVD88)"), ("flood_at_ft", D, "Flooded above (ft NAVD88)"),
         ("via_pipes", I, "Reached through the storm drains"), ("outline", S, "Outline source"),
         ("use", S, "Use"), ("residential", I, "Home"), ("year_built", I, "Year built"),
         ("assessed_total_usd", D, "Assessed value, total ($)"), ("assessed_building_usd", D, "Assessed value, building ($)"),
         ("zillow_zip_usd", D, "Typical home value in the ZIP (Zillow, $)"), ("first_floor_ft", D, "First floor above ground (ft)"),
         ("first_floor_source", S, "First floor from"), ("mllw_ft", D, "Gauge's NAVD88 above MLLW (ft)")]
_STATES = [("state_now", I, "At the time of this run"), ("state_peak", I, "At the forecast peak"),
           ("state_obs", I, "At the last reading"), ("state_p90", I, "At the high (90%) forecast peak"),
           ("depth_now_ft", D, "Depth at the time of this run (ft)"), ("depth_peak_ft", D, "Depth at the forecast peak (ft)"),
           ("depth_obs_ft", D, "Depth at the last reading (ft)"), ("depth_p90_ft", D, "Depth at the high forecast peak (ft)"),
           ("level_peak_ft", D, "Gauge's forecast peak (ft NAVD88)"), ("peak_time", T, "Time of the forecast peak"),
           ("chance", D, "Chance of flooding within 72 h"), ("hours_flooded", D, "Hours flooded in the forecast"),
           ("first_flooded", T, "First flooded"), ("last_flooded", T, "Last flooded"),
           ("part", I, "Flood number (1 = first)"), ("t_start", T, "Under water from"), ("t_end", T, "Under water until"),
           ("state", I, "State in this flood"), ("depth_max_ft", D, "Greatest depth in this flood (ft)")]
_LEVELS = [("pond_at_mllw_ft", D, "Ponded from (ft MLLW)"), ("flood_at_mllw_ft", D, "Flooded above (ft MLLW)"),
           ("pond_at_m", D, "Ponded from (m NAVD88)"), ("flood_at_m", D, "Flooded above (m NAVD88)"),
           ("pond_at_mllw_m", D, "Ponded from (m MLLW)"), ("flood_at_mllw_m", D, "Flooded above (m MLLW)")]

LAYERS = {
    # --- forecast service, every run ---
    "gauges": dict(service=FORECAST, table="gauges", title="StormSense Gauges", geometry="Point", fields=[
        ("station", S, "Gauge"), ("name", S, "Name"), ("noaa", I, "NOAA gauge"), ("used", I, "Roads and buildings follow it"),
        ("mllw_ft", D, "NAVD88 above MLLW (ft)"),
        ("obs_ft", D, "Last reading (ft NAVD88)"), ("obs_time", T, "Last reading at"),
        ("now_ft", D, "Forecast at the time of this run (ft NAVD88)"),
        ("peak_ft", D, "Forecast peak (ft NAVD88)"), ("peak_time", T, "Forecast peak at"), ("peak_p90_ft", D, "High (90%) forecast peak (ft NAVD88)"),
        ("cat_obs", S, "Flood category at the last reading"), ("cat_now", S, "Flood category at the time of this run"),
        ("cat_peak", S, "Highest flood category in 72 h"), ("cat_peak_rank", I, "Highest category rank (0-4)"),
        ("action_ft", D, "Action (ft NAVD88)"), ("minor_ft", D, "Minor (ft NAVD88)"), ("moderate_ft", D, "Moderate (ft NAVD88)"),
        ("major_ft", D, "Major (ft NAVD88)"), ("estimated", S, "Estimated flood levels (no NWS levels)"),
        ("follows", S, "No forecast this run: follows"), ("flag", S, "Flagged sensor"), ("updated", S, "Forecast updated"), ("guidance", S, "Forecast guidance"),
        ("plot_url", S, "Prediction plot"), ("chart_url", S, "Latest forecast chart")]),
    "levels": dict(service=FORECAST, table="gauge_levels", title="StormSense Gauge Levels", geometry="Point",
                   time=("time", None), fields=[
        ("station", S, "Gauge"), ("time", T, "Time"), ("observed", I, "A reading (1) or the forecast (0)"),
        ("level_ft", D, "Water level (ft NAVD88)"), ("level_mllw_ft", D, "Water level (ft MLLW)"),
        ("level_m", D, "Water level (m NAVD88)"), ("level_mllw_m", D, "Water level (m MLLW)"),
        ("p10_ft", D, "Low (10%) forecast (ft NAVD88)"), ("p90_ft", D, "High (90%) forecast (ft NAVD88)"), ("cat", S, "Flood category")]),
    "roads": dict(service=FORECAST, table="roads", title="Flooded and Ponded Roads (forecast)", geometry="LineString",
                  time=("t_start", "t_end"), fields=_ROAD + _STATES),
    "buildings": dict(service=FORECAST, table="buildings", title="Flood Affected Structures (forecast)", geometry="Polygon",
                      time=("t_start", "t_end"), fields=_BLDG + _STATES + [
        ("damage_peak_usd", D, "Est. damage at max forecast depth ($)"), ("damage_p90_usd", D, "Est. damage at the high forecast ($)")]),
    "counts": dict(service=FORECAST, table="counts", title="Inundation Counts", geometry=None, time=("time", None), fields=[
        ("time", T, "Time"), ("scope", S, "Gauge (ALL = whole coastal zone)"), ("level_ft", D, "Gauge level (ft NAVD88)"),
        ("observed", I, "Readings (1) or forecast (0)"), ("road_mi_flooded", D, "Road miles flooded"),
        ("road_mi_ponded", D, "Road miles ponded"), ("buildings_flooded", D, "Buildings flooded"),
        ("damage_usd", D, "Est. damage to homes ($)")]),
    # --- reference service, when the prepared localities or the past floods change ---
    "localities": dict(service=REFERENCE, table="localities", title="Localities", geometry="Polygon", fields=[
        ("name", S, "Short name"), ("title", S, "Locality"), ("region", S, "Region"), ("fips", S, "FIPS"),
        ("roads_total_mi", D, "Road miles mapped"), ("buildings_total", I, "Buildings mapped"), ("drains", I, "Storm drains mapped"),
        ("page_url", S, "Locality map")]),
    "boundaries": dict(service=REFERENCE, table="gauge_boundaries", title="Gauge Boundaries", geometry="LineString",
                       fields=[("locality", S, "Locality")]),
    "roads_ref": dict(service=REFERENCE, table="roads_by_level", title="Roads by Water Level", geometry="LineString",
                      fields=_ROAD + _LEVELS, events=True),
    "buildings_ref": dict(service=REFERENCE, table="buildings_by_level", title="Buildings by Water Level", geometry="Polygon",
                          fields=_BLDG + _LEVELS, events=True),
    "drain_lines": dict(service=REFERENCE, table="drain_lines", title="Storm Drain Pipes and Ditches", geometry="LineString",
                        fields=[("locality", S, "Locality"), ("kind", S, "Kind")]),
    "drain_points": dict(service=REFERENCE, table="drain_points", title="Storm Drain Inlets and Outfalls", geometry="Point",
                         fields=[("locality", S, "Locality"), ("kind", S, "Kind")]),
}


def fields(key, events=()):
    """[(name, type, label)] of a layer; events: [(field, name)] of the past floods for the reference layers."""
    f = list(LAYERS[key]["fields"])
    if LAYERS[key].get("events"):
        f += [(fld, I, name) for fld, name in events]
    return f


def service_layers(service):
    return [k for k, v in LAYERS.items() if v["service"] == service]
