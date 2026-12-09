"""StormSense's station table (stations.csv): one row per gauge with where its observations come
from, its datums and the forecast guidance points that cover it.

    station                  StormSense id (Tidewatch's where Tidewatch had one)
    obs                      observation sources tried in order, ';'-separated, each source:id:
                             coops:<NOS id>, nwis:<USGS site> (62620, ft NAVD88), thredds:<OPeNDAP url>,
                             archive:<folder>/<id> (FloodVISION, GreenStream archives), nwps:<NWS id>,
                             vdem:<site id on VDEM's map, without its "SITE#"> (ft NAVD88; vdem.py),
                             gsdash:<site id on GreenStream's dashboard, without its "SITE#"> (ft NAVD88; gsdash.py)
    navd88_above_mllw_ft     NAVD88 zero above the station's MLLW (NOAA datums or VDatum)
    stage_datum, stage_to_mllw_ft, datum_change_utc, stage_to_mllw_before_ft
                             for nwps: MLLW = NWPS stage + stage_to_mllw_ft (before datum_change_utc,
                             + stage_to_mllw_before_ft: the gauge switched datums)
    nws_lid                  NWS location id (NWPS forecasts and flood categories, STOFS/NWM SHEF)
    petss_point              the P-ETSS station CSV whose surge applies (NOS id or "est" point)
    tidewatch_id             web4 Tidewatch id whose 36-hour forecast is an ensemble member
    alias_of                 the same gauge as this station (observations copied; it stands on that
                             gauge's NAVD88 offset and takes its stored harmonic fit)
    suspect_obs              yes: Tidewatch published another gauge's record under this id; scored,
                             never used to pick guidance
    added                    date the station joined StormSense

data/follows.json names the stations that stand on another gauge's tide and forecast (their own sensor
cannot see the whole tide): load() gives them `follows` (that gauge) and `floor` (ft above MLLW, the
lowest level published for them). data/false_levels.json names the band (ft NAVD88) a station's sensor
falls back to when it loses the water: `false_level` (low, high in ft above MLLW; obs.qc_flags).
data/sensor_offsets.json corrects a sensor whose surveyed elevation is off: `offsets` ({source: ft} added
to every reading of that source of the station, obs.read_source). Its navd88_above_mllw_ft is set on the
corrected readings, so its readings in ft above MLLW (and the obs archive's) are the same as before.
data/renamed.json lists ids changed on 2026-11-29 (former -> current; NCSV and its own former id USSB became
NSWV on 2026-12-09); current() maps a former id read back from the archives to today's, and former_files()
writes the published files under every former name too.
"""
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
TABLE = os.path.join(HERE, "stations.csv")
# Retired 2026-10-15 (Derek): never reintroduce
RETIRED = {f"NN{i:02d}" for i in range(1, 11)} | {f"VB{i:02d}" for i in range(1, 11)} | {"USNW", "USPF", "USSV"}


with open(os.path.join(DATA, "renamed.json")) as _fh:
    RENAMED = json.load(_fh)["ids"]          # former id -> current id (2026-11-29)
FORMER = {}                                  # current id -> its former ids (NSWV: USSB, NCSV)
for _old, _new in RENAMED.items():
    FORMER.setdefault(_new, []).append(_old)


def current(st):
    """Today's id for a station id read from anything written before the renaming of 2026-11-29."""
    return RENAMED.get(st, st)


def renamed_frame(df, col="station"):
    """A DataFrame with its station column under today's ids (scores, histories written before 2026-11-29)."""
    if df is not None and len(df) and col in df:
        df[col] = df[col].map(current)
    return df


FORWARD = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{new}</title>'
           '<meta http-equiv="refresh" content="0; url={target}"><link rel="canonical" href="{target}">'
           '<script>location.replace("{target}" + location.search + location.hash)</script></head>'
           '<body><p>This station is now <a href="{target}">{new}</a> (formerly {old}).</p></body></html>\n')


def former_files(folder):
    """Under folder (a built site), a file under each renamed station's former name next to each of its
    files named <new>_...: a page that forwards to the new one for .html, a copy for everything else.
    Returns how many were written."""
    import shutil
    n = 0
    for root, _, files in os.walk(folder):
        for f in files:
            new, sep, rest = f.partition("_")
            if not sep or new not in FORMER:
                continue
            for was in FORMER[new]:
                dst = os.path.join(root, f"{was}_{rest}")
                if f.endswith(".html"):
                    with open(dst, "w") as fh:
                        fh.write(FORWARD.format(new=new, old=was, target=f))
                else:
                    shutil.copyfile(os.path.join(root, f), dst)
                n += 1
    return n


def _f(x):
    return float(x) if x not in ("", None) else None


def load(path=TABLE):
    """{station: row dict} with floats parsed and the obs chain split into [(source, id)]."""
    out = {}
    follow = json.load(open(os.path.join(DATA, "follows.json")))
    false = json.load(open(os.path.join(DATA, "false_levels.json")))
    shift = json.load(open(os.path.join(DATA, "sensor_offsets.json")))
    for r in csv.DictReader(open(path)):
        st = r["station"]
        if st in RETIRED:
            continue
        r["navd88"] = _f(r["navd88_above_mllw_ft"])
        r["lat_f"] = _f(r["lat"])
        r["lon_f"] = _f(r["lon"])
        r["chain"] = [tuple(s.split(":", 1)) for s in r["obs"].split(";") if s]
        r["stage_to_mllw"] = _f(r["stage_to_mllw_ft"]) or 0.0
        r["stage_to_mllw_before"] = _f(r["stage_to_mllw_before_ft"])
        f = follow.get(st) or {}
        r["follows"] = f.get("gauge", "")
        r["floor"] = f["floor_ft"] + r["stage_to_mllw"] if f else None
        band = (false.get(st) or {}).get("navd88_ft")
        r["false_level"] = (band[0] + r["navd88"], band[1] + r["navd88"]) if band and r["navd88"] is not None else None
        r["offsets"] = {k: float(v) for k, v in ((shift.get(st) or {}).get("ft") or {}).items()}
        out[st] = r
    return out


def datums(st):
    """Tidal datums ft above the station's MLLW (HAT, MHHW, MSL, MLLW, LAT, NAVD88; '_estimated'
    lists values estimated rather than published), or {}."""
    p = os.path.join(DATA, "datums", f"{st}.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def thresholds_mllw(info, t):
    """NWS flood categories {action, minor, moderate, major} in ft above the station's MLLW, from an
    NWPS threshold entry {"datum": "MLLW"|"NAVD88"|"gauge", ...} in the gauge's own datum."""
    if not t:
        return {}
    d = t.get("datum", "MLLW")
    if d == "MLLW":
        off = 0.0
    elif d == "NAVD88":
        if info.get("navd88") is None:
            return {}
        off = info["navd88"]
    else:  # a local gauge datum: the same conversion as its NWPS stage
        off = info["stage_to_mllw"]
    return {k: round(t[k] + off, 3) for k in ("action", "minor", "moderate", "major") if t.get(k) is not None}
