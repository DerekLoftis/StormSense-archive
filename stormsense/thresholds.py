"""NWS flood categories (Action, Minor, Moderate, Major) for every StormSense station with an NWS
gauge, from the National Water Prediction Service gauge API, in the gauge's own datum and in ft
above the station's MLLW.

    python -m stormsense.thresholds [out.json]

The gauge's datum: the station table's stage_datum where it gives one (gauges whose NWPS datum
entry is wrong or that read on a local gauge datum); otherwise MLLW when NWPS names the gauge
"(IN MLLW)" or lists MLLW* as its zero, NAVD88 when it lists a NAVD88 datum. Categories NWPS
leaves unset (-9999) are omitted. When NWPS can't be reached the last good table
(data/thresholds_fallback.json) is used.

Where NWS has set no category, data/thresholds_estimated.json gives an estimate in ft NAVD88 (its
"_about" says how they were made); an entry then lists those categories under "estimated", and the
charts, JSON and maps label them "Est.". Stations reading the same place as a gauge NWS covers
("same_site") take that gauge's categories, carried over in NAVD88.
"""
import concurrent.futures
import json
import os
import sys
import urllib.request

from . import stations as S

API = "https://api.water.noaa.gov/nwps/v1/gauges/"
FALLBACK = os.path.join(S.DATA, "thresholds_fallback.json")
ESTIMATED = os.path.join(S.DATA, "thresholds_estimated.json")
CATS = ("action", "minor", "moderate", "major")


def gauge(lid):
    req = urllib.request.Request(API + lid, headers={"User-Agent": "StormSense (VIMS)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def from_gauge(g, stage_datum=""):
    cats = g["flood"]["categories"]
    vert = {v["abbrev"]: v["value"] for v in ((g.get("datums") or {}).get("vertical") or {}).get("value") or []}
    if stage_datum in ("MLLW", "NAVD88", "gauge"):
        datum = stage_datum
    elif "(IN MLLW)" in g["name"].upper() or vert.get("MLLW*") == 0:
        datum = "MLLW"
    elif "NAVD88" in vert:
        datum = "NAVD88"
    else:
        return None
    out = {"lid": g["lid"], "name": g["name"], "datum": datum, "units": g["flood"]["stageUnits"]}
    for k in ("action", "minor", "moderate", "major"):
        v = (cats.get(k) or {}).get("stage")
        if v is not None and v > -999:
            out[k] = v
    return out if len(out) > 4 else None


def build(table=None):
    """{station: entry} with each entry's categories also as 'mllw': {category: ft above MLLW}."""
    table = table or S.load()
    want = {st: r for st, r in table.items() if r["nws_lid"] and not r["alias_of"]}
    out, failed = {}, []

    def one(item):
        st, r = item
        return st, from_gauge(gauge(r["nws_lid"]), r["stage_datum"])

    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        futs = {ex.submit(one, it): it[0] for it in want.items()}
        for f in concurrent.futures.as_completed(futs):
            try:
                st, t = f.result()
                if t:
                    out[st] = t
            except Exception as e:
                failed.append(f"{futs[f]}: {e}")
    if len(out) < len(want) // 3:
        old = json.load(open(FALLBACK))
        print(f"thresholds: NWPS gave {len(out)} of {len(want)} gauges ({'; '.join(failed[:3])}); using the saved table")
        out = {k: v for k, v in old.items() if k in table}
    for st, t in out.items():
        t["mllw"] = S.thresholds_mllw(table[st], t)
    for st, r in table.items():  # an alias shares its gauge's categories
        if r["alias_of"] in out:
            out[st] = out[r["alias_of"]]
    n_nws = len(out)
    add_estimates(out, table)
    n_est = sum(1 for t in out.values() if t.get("estimated"))
    print(f"thresholds: {n_nws} stations with NWS flood categories, {n_est} with estimated ones; {len(failed)} gauges failed")
    return out


def add_estimates(out, table, path=ESTIMATED):
    """Fill in the categories NWS leaves unset from the estimates table (ft NAVD88), in place. A
    station's entry keeps the NWS values; categories taken from the table are listed under
    "estimated" (ft above MLLW under "mllw", like the others). An entry with "replaces_nws" true
    replaces NWS's own categories too (where they are known to be wrong); NWS's are kept under "nws_own"."""
    if not os.path.exists(path):
        return out
    doc = json.load(open(path))
    for st, src in (doc.get("same_site") or {}).items():
        if st in table and st not in out and src in out and table[st].get("navd88") is not None \
                and table[src].get("navd88") is not None:
            navd = {k: v - table[src]["navd88"] for k, v in out[src]["mllw"].items()}
            out[st] = {"lid": out[src].get("lid"), "name": out[src].get("name"), "datum": "NAVD88", "units": "ft",
                       "same_site_as": src, **{k: round(v, 3) for k, v in navd.items()},
                       "mllw": {k: round(v + table[st]["navd88"], 3) for k, v in navd.items()}}
    for st, e in (doc.get("stations") or {}).items():
        if st not in table or table[st].get("navd88") is None:
            continue
        have = out.get(st)
        replace = bool(e.get("replaces_nws")) and have is not None
        cats = {k: v for k, v in e["categories"].items()
                if k in CATS and (replace or not have or k not in have.get("mllw", {}))}
        if not cats:
            continue
        t = dict(have) if have else {"lid": None, "name": table[st]["name"], "datum": "NAVD88", "units": "ft"}
        t["mllw"] = dict(t.get("mllw", {}))
        if replace:  # NWS's own levels kept for reference only
            t["nws_own"] = {k: have[k] for k in CATS if k in have}
        for k, v in cats.items():
            t["mllw"][k] = round(v + table[st]["navd88"], 3)
            if not have:
                t[k] = v
            elif replace and k in have:
                t[k] = round(v + table[st]["navd88"], 3) if have.get("datum") == "MLLW" else v
        t["mllw"] = {k: t["mllw"][k] for k in CATS if k in t["mllw"]}
        t["estimated"] = [k for k in CATS if k in cats]
        t["estimate_basis"] = e.get("basis", "")
        out[st] = t
    return out


def main(path="thresholds.json"):
    t = build()
    json.dump(t, open(path, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
