"""Straight-line distances between StormSense's sensors, and between Virginia's non-tidal gauges (Derek, 2026-12-06):

    python tools/sensor_distances.py --out <dir>

writes, for the ArcGIS Online map (tools/sensor_distances_agol.py) and for reading on their own:

  stations.geojson   every current StormSense sensor (kind "tidal", stormsense/stations.csv) and every non-tidal
                     gauge reporting in Virginia (kind "non-tidal", tools/data/nontidal_va.csv, the workbook's
                     "Non-tidal VA" tab of 28 Nov 2026); `label` is the map's label
  links.geojson      one line per neighbor pair, `km` and `mi` geodesic (WGS84), `label` "4.2 km"
  pairs_tidal.csv    the distance between every two StormSense sensors (all pairs, km and mi)
  summary.json       counts and each sensor's nearest neighbor

Which pairs get a line: drawing all of them (about 6,000 for the tidal sensors, 90,000 for the non-tidal gauges) hides
the map, so each set is linked by its Gabriel graph: two sensors are linked when no other sensor of the set lies inside
the circle that has their link as its diameter. Every sensor is linked to its nearest neighbor, the set stays in one
piece (the graph holds the minimum spanning tree), lines never cross, and the long links across open water at the
edge of the set drop out. The all-pairs table still has every distance.

Sensors at one place under two ids (an alias, or a USGS site that is also another station: CHIV/USCB, CRSM/USAR,
LTCV/USLN-X, NMDV/USNR, SAXV/USSC) are one point labeled "CRSM / USAR". A sensor without a station id gets a
4-character one made from its name (first letters of the water body and the place, then V), marked `id_estimated`;
gauges on NWPS take their NWPS id without the state digit (LACV2 -> LACV), as the tidal stations do, or the whole id
where that would be a StormSense sensor's (BMCV2, Big Moccasin Creek, beside StormSense's BMCV).
"""
import argparse
import csv
import itertools
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATIONS = os.path.join(ROOT, "stormsense", "stations.csv")
NONTIDAL = os.path.join(HERE, "data", "nontidal_va.csv")
SAME_PLACE_M = 150          # sensors closer than this are one point on the map
RETIRED = re.compile(r"^(NN\d\d|VB\d\d|USNW|USPF|USSV)$")   # Derek, 2026-10-15: never on any StormSense product
# the three USGS stations stations.csv has no coordinates for (workbook v13, StormSense Ensemble tab)
FILL = {"BCMV": (36.8158, -76.0609), "BMCV": (36.7117, -76.2682), "NSWV": (37.4763, -75.9352)}

A, F = 6378137.0, 1 / 298.257223563     # WGS84


def geodesic_m(lat1, lon1, lat2, lon2):
    """Vincenty's inverse formula on WGS84 (millimeter accuracy at these distances)."""
    if (lat1, lon1) == (lat2, lon2):
        return 0.0
    b = A * (1 - F)
    L = math.radians(lon2 - lon1)
    U1, U2 = math.atan((1 - F) * math.tan(math.radians(lat1))), math.atan((1 - F) * math.tan(math.radians(lat2)))
    sU1, cU1, sU2, cU2 = math.sin(U1), math.cos(U1), math.sin(U2), math.cos(U2)
    lam = L
    for _ in range(200):
        sl, cl = math.sin(lam), math.cos(lam)
        ss = math.hypot(cU2 * sl, cU1 * sU2 - sU1 * cU2 * cl)
        cs = sU1 * sU2 + cU1 * cU2 * cl
        sig = math.atan2(ss, cs)
        sa = cU1 * cU2 * sl / ss
        c2a = 1 - sa * sa
        c2m = cs - 2 * sU1 * sU2 / c2a if c2a else 0.0
        C = F / 16 * c2a * (4 + F * (4 - 3 * c2a))
        prev, lam = lam, L + (1 - C) * F * sa * (sig + C * ss * (c2m + C * cs * (-1 + 2 * c2m * c2m)))
        if abs(lam - prev) < 1e-12:
            break
    u2 = c2a * (A * A - b * b) / (b * b)
    k1 = (math.sqrt(1 + u2) - 1) / (math.sqrt(1 + u2) + 1)
    Ac, Bc = (1 + k1 * k1 / 4) / (1 - k1), k1 * (1 - 3 * k1 * k1 / 8)
    ds = Bc * ss * (c2m + Bc / 4 * (cs * (-1 + 2 * c2m * c2m) - Bc / 6 * c2m * (-3 + 4 * ss * ss) * (-3 + 4 * c2m * c2m)))
    return b * Ac * (sig - ds)


def tidal():
    """Current StormSense sensors, one per place."""
    rows = [r for r in csv.DictReader(open(STATIONS, newline="")) if not RETIRED.match(r["station"])]
    pts = []
    for r in rows:
        lat, lon = (float(r["lat"]), float(r["lon"])) if r["lat"] and r["lon"] else FILL.get(r["station"], (None, None))
        if lat is None:
            print(f"warning: {r['station']} has no coordinates, left out", file=sys.stderr)
            continue
        pts.append({"id": r["station"], "name": r["name"], "lat": lat, "lon": lon, "alias_of": r["alias_of"],
                    "source": r["obs"].split(";")[0].split(":")[0], "nwps_lid": r["nws_lid"]})
    # a second id at the same place joins the station there (VIMS, YRCG's alias 3 km away, keeps its own point)
    out = []
    for p in sorted(pts, key=lambda p: (bool(p["alias_of"]), p["id"])):
        home = next((q for q in out if geodesic_m(q["lat"], q["lon"], p["lat"], p["lon"]) < SAME_PLACE_M), None)
        if home:
            home["ids"].append(p["id"])
        else:
            out.append({**p, "ids": [p["id"]]})
    for p in out:
        p["label"] = " / ".join(p["ids"])
        p["id_estimated"] = 0
    return out


STOP = {"at", "near", "nr", "above", "ab", "below", "bl", "blw", "abv", "in", "on", "of", "the", "va", "&", "and"}
SPLIT = re.compile(r"\b(at|near|nr|above|ab|abv|below|bl|blw)\b", re.I)


def make_id(name, taken):
    """A 4-character id from a gauge's name: water body letters, place letters, then V (Virginia)."""
    name = re.sub(r",\s*VA\b.*$", "", name)
    parts = SPLIT.split(name, maxsplit=1)
    water = [w for w in re.findall(r"[A-Za-z]+", parts[0]) if w.lower() not in STOP]
    place = [w for w in re.findall(r"[A-Za-z]+", parts[2] if len(parts) > 2 else "") if w.lower() not in STOP]
    place = place or water[1:] or water
    wl = "".join(w[0] for w in water[:2]) if len(water) > 1 else water[0][:2]
    pool = "".join(place)
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            for c in (wl, water[0][0] + wl[-1:], water[0][:2]):
                cand = (c[:2] + pool[i] + "V").upper() if j == i + 1 else (c[0] + pool[i] + pool[j] + "V").upper()
                if cand not in taken:
                    return cand
    raise ValueError(f"no free id for {name}")


def nontidal(tidal_pts):
    rows = list(csv.DictReader(open(NONTIDAL, newline="")))
    lids = {p["nwps_lid"] for p in tidal_pts if p["nwps_lid"]}
    ours = {i for p in tidal_pts for i in p["ids"]}
    taken = ours | {r["nwps_lid"][:4] for r in rows if r["nwps_lid"]}
    out = []
    for r in rows:
        if r["reporting"] != "Yes" or r["nwps_lid"] in lids:   # BGCV2 is StormSense's USBB
            continue
        if r["nwps_lid"]:   # the whole NWPS id where its first four letters are a StormSense id (BMCV2)
            sid, est = (r["nwps_lid"] if r["nwps_lid"][:4] in ours else r["nwps_lid"][:4]), 0
        else:
            sid, est = make_id(r["name"], taken), 1
            taken.add(sid)
        out.append({"id": sid, "ids": [sid], "label": sid, "name": r["name"], "lat": float(r["lat"]), "lon": float(r["lon"]),
                    "source": "nwps" if r["nwps_lid"] else "usgs", "nwps_lid": r["nwps_lid"], "usgs_site": r["usgs_site"],
                    "type": r["type"], "county": r["county"], "id_estimated": est})
    seen = {}
    for p in out:      # one NWPS id can be read off two gauges' names: keep the labels apart
        if p["id"] in seen:
            raise ValueError(f"two non-tidal gauges labeled {p['id']}: {seen[p['id']]} and {p['name']}")
        seen[p["id"]] = p["name"]
    return out


def gabriel(pts):
    """Pairs (i, j) with no other point inside the circle on their link (planar coordinates around the set's middle)."""
    lat0 = sum(p["lat"] for p in pts) / len(pts)
    xy = [(p["lon"] * 111.32 * math.cos(math.radians(lat0)), p["lat"] * 110.57) for p in pts]
    try:
        from scipy.spatial import Delaunay
        cand = set()
        for t in Delaunay(xy).simplices:
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[0], t[2])):
                cand.add((min(a, b), max(a, b)))
    except ImportError:          # the Gabriel graph lies inside the Delaunay triangulation; without scipy try all pairs
        cand = set(itertools.combinations(range(len(pts)), 2))
    out = []
    for i, j in sorted(cand):
        mx, my = (xy[i][0] + xy[j][0]) / 2, (xy[i][1] + xy[j][1]) / 2
        r2 = ((xy[i][0] - xy[j][0]) ** 2 + (xy[i][1] - xy[j][1]) ** 2) / 4
        if not any((x - mx) ** 2 + (y - my) ** 2 < r2 * (1 - 1e-9) for k, (x, y) in enumerate(xy) if k not in (i, j)):
            out.append((int(i), int(j)))
    return out


def fmt_km(km):
    return f"{km:.2f} km" if km < 1 else f"{km:.1f} km"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    t = tidal()
    n = nontidal(t)
    feats, links, summary = [], [], {"tidal_sensors": len(t), "nontidal_gauges": len(n), "nearest": {}}
    for kind, pts in (("tidal", t), ("non-tidal", n)):
        pairs = gabriel(pts)
        near = {}
        for i, j in pairs:
            p, q = pts[i], pts[j]
            km = geodesic_m(p["lat"], p["lon"], q["lat"], q["lon"]) / 1000
            for u, v in ((p, q), (q, p)):
                if u["label"] not in near or km < near[u["label"]][1]:
                    near[u["label"]] = (v["label"], round(km, 2))
            links.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[p["lon"], p["lat"]], [q["lon"], q["lat"]]]},
                          "properties": {"kind": kind, "from_id": p["label"], "to_id": q["label"], "from_name": p["name"],
                                         "to_name": q["name"], "km": round(km, 2), "mi": round(km / 1.609344, 2), "label": fmt_km(km)}})
        for p in pts:
            nb = near.get(p["label"], ("", None))
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(p["lon"], 6), round(p["lat"], 6)]},
                          "properties": {"kind": kind, "label": p["label"], "station": p["id"], "ids": " ".join(p["ids"]),
                                         "name": p["name"], "source": p["source"], "nwps_lid": p.get("nwps_lid") or "",
                                         "usgs_site": p.get("usgs_site") or "", "type": p.get("type") or "tidal water level",
                                         "id_estimated": p["id_estimated"], "nearest": nb[0], "nearest_km": nb[1],
                                         "links": sum(1 for f in links if f["properties"]["kind"] == kind and p["label"] in (f["properties"]["from_id"], f["properties"]["to_id"]))}})
        summary[f"{kind}_links"] = len(pairs)
        summary["nearest"].update({k: v for k, v in sorted(near.items())} if kind == "tidal" else {})
    summary["nontidal_ids_estimated"] = [f["properties"]["label"] + " = " + f["properties"]["name"] for f in feats if f["properties"]["id_estimated"]]
    for name, fs in (("stations.geojson", feats), ("links.geojson", links)):
        json.dump({"type": "FeatureCollection", "features": fs}, open(os.path.join(a.out, name), "w"), separators=(",", ":"))
    with open(os.path.join(a.out, "pairs_tidal.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["from_id", "to_id", "km", "mi", "linked_on_map"])
        linked = {(f["properties"]["from_id"], f["properties"]["to_id"]) for f in links if f["properties"]["kind"] == "tidal"}
        for p, q in itertools.combinations(sorted(t, key=lambda p: p["label"]), 2):
            km = geodesic_m(p["lat"], p["lon"], q["lat"], q["lon"]) / 1000
            w.writerow([p["label"], q["label"], f"{km:.2f}", f"{km / 1.609344:.2f}",
                        int((p["label"], q["label"]) in linked or (q["label"], p["label"]) in linked)])
    json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    print(f"{len(t)} StormSense sensors, {summary['tidal_links']} links; {len(n)} non-tidal gauges, "
          f"{summary['non-tidal_links']} links; {len(summary['nontidal_ids_estimated'])} ids made from names")


if __name__ == "__main__":
    main()
