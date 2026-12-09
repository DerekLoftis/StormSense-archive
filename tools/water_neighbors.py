"""Water-path distances between StormSense gauges, for the sensor reliability check (stormsense/reliability.py).

Two gauges are neighbors by how far water travels between them, not by a straight line: a creek on the far side
of a neck of land is no neighbor of the gauge across it. The CoNED Chesapeake Bay topobathy (NOAA's bucket, the DEM
the inundation maps use) is read at its 32 m overview, cells at or below --water-m (m NAVD88) are water, and a
64 m grid keeps the lowest of each 2 x 2 so that narrow channels stay open. Each gauge is snapped to the nearest
water cell (the snap is added to its distances: small creeks are narrower than a cell), and the least-cost path
through water from each gauge gives the distances to every other gauge within --max-km.

    python tools/water_neighbors.py --out stormsense/data/water_neighbors.json [--dem dem32.npy]

Writes {"_about", "water_m", "snap_km": {st: km}, "km": {st: {other: km}}}. Run it again when gauges are added
(a gauge missing from the file is checked against no one, and so is never flagged automatically).
"""
import argparse
import csv
import json
import os
import re
import sys
import urllib.parse
import urllib.request

import numpy as np

ROOT = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com"
PREFIX = "dem/Chesapeake_Coned_update_DEM_2016_8656/"
X0, Y0, X1, Y1, RES = 230000, 4000000, 470000, 4330000, 32     # UTM 18N (EPSG:26918): 36.1 to 39.1 N, 77.6 to 75.3 W
# The CoNED topobathy stops at the Atlantic shore: cells without data east of OCEAN_X between the North Carolina line
# and Assateague (OCEAN_Y) are the ocean (west of it, and north of it in Delaware, they are land off the data).
OCEAN_X, OCEAN_Y = 410000, (4047000, 4250000)
MIN_BODY_KM2 = 2.0
# gauges without coordinates in stations.csv (USGS site records, 2026-12-06)
COORDS = {"BCMV": (36.81577778, -76.0609167), "BMCV": (36.71169444, -76.2682222), "NSWV": (37.4763333, -75.9352222)}
HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(HERE, "..", "stormsense", "stations.csv")


def tiles():
    keys, tok = [], None
    while True:
        u = f"{ROOT}/?list-type=2&prefix={PREFIX}" + (f"&continuation-token={urllib.parse.quote(tok)}" if tok else "")
        t = urllib.request.urlopen(u, timeout=120).read().decode()
        keys += re.findall(r"<Key>([^<]+\.tif)</Key>", t)
        m = re.search(r"<NextContinuationToken>([^<]+)", t)
        if not m:
            return keys
        tok = m.group(1)


def mosaic():
    """The CoNED topobathy at 32 m (m NAVD88, NaN off the data) over the box above."""
    import rasterio
    from rasterio.enums import Resampling
    nx, ny = (X1 - X0) // RES, (Y1 - Y0) // RES
    dem = np.full((ny, nx), np.nan, np.float32)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        for k in tiles():
            with rasterio.open(f"/vsicurl/{ROOT}/{k}") as r:
                b = r.bounds
                if b.right < X0 or b.left > X1 or b.top < Y0 or b.bottom > Y1:
                    continue
                h, w = int(round((b.top - b.bottom) / RES)), int(round((b.right - b.left) / RES))
                a = r.read(1, out_shape=(h, w), resampling=Resampling.nearest, masked=True).filled(np.nan)
                c0, r0 = int((b.left - X0) // RES), int((Y1 - b.top) // RES)
                rs, cs = slice(max(r0, 0), min(r0 + h, ny)), slice(max(c0, 0), min(c0 + w, nx))
                dem[rs, cs] = np.fmin(dem[rs, cs], a[rs.start - r0:rs.stop - r0, cs.start - c0:cs.stop - c0])
            print(k.rsplit("/", 1)[-1], flush=True)
    return dem


def distances(dem, stations, water_m=0.3, max_km=150.0):
    from pyproj import Transformer
    from scipy import ndimage
    from skimage.graph import MCP_Geometric
    ny, nx = dem.shape
    dem = dem[:ny // 2 * 2, :nx // 2 * 2]
    d64 = np.fmin.reduce([dem[0::2, 0::2], dem[1::2, 0::2], dem[0::2, 1::2], dem[1::2, 1::2]])
    res = RES * 2
    water = np.nan_to_num(d64, nan=99.0) <= water_m
    x = X0 + (np.arange(water.shape[1]) + 0.5) * res
    y = Y1 - (np.arange(water.shape[0]) + 0.5) * res
    water |= np.isnan(d64) & (x[None, :] > OCEAN_X) & (y[:, None] > OCEAN_Y[0]) & (y[:, None] < OCEAN_Y[1])
    cost = np.where(water, 1.0, np.inf)
    # snap only to water bodies of MIN_BODY_KM2 or more: a gauge in a creek too narrow for the grid must not land in
    # a pond beside it
    lab, n = ndimage.label(water, structure=np.ones((3, 3)))
    size = np.bincount(lab.ravel())
    big = (size >= MIN_BODY_KM2 * 1e6 / res ** 2)[lab] & water
    gap, (ii, jj) = ndimage.distance_transform_edt(~big, return_indices=True)
    to_utm = Transformer.from_crs(4326, 26918, always_xy=True)
    pos = {}
    for st, lat, lon in stations:
        x, y = to_utm.transform(lon, lat)
        i, j = int((Y1 - y) // res), int((x - X0) // res)
        if 0 <= i < water.shape[0] and 0 <= j < water.shape[1]:
            pos[st] = (int(ii[i, j]), int(jj[i, j]), float(gap[i, j]) * res / 1000)
        else:
            print(f"{st}: outside the topobathy", file=sys.stderr)
    km = {}
    for st, (i, j, snap) in pos.items():
        c, _ = MCP_Geometric(cost, fully_connected=True).find_costs([(i, j)])  # whole grid: the cap is deprecated in scikit-image
        km[st] = {o: round(float(c[oi, oj]) * res / 1000 + snap + osnap, 2)
                  for o, (oi, oj, osnap) in pos.items() if o != st and np.isfinite(c[oi, oj])}
        print(st, len(km[st]), flush=True)
    return {"water_m": water_m, "snap_km": {s: round(p[2], 2) for s, p in pos.items()}, "km": km}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--dem", help="a saved 32 m mosaic (.npy); read from NOAA's bucket and saved here if missing")
    ap.add_argument("--water-m", type=float, default=0.3)
    ap.add_argument("--max-km", type=float, default=150.0)
    a = ap.parse_args(argv)
    if a.dem and os.path.exists(a.dem):
        dem = np.load(a.dem)
    else:
        dem = mosaic()
        if a.dem:
            np.save(a.dem, dem)
    rows = [r for r in csv.DictReader(open(TABLE)) if not r["alias_of"] and (r["lat"] or r["station"] in COORDS)]
    where = [(r["station"], *((float(r["lat"]), float(r["lon"])) if r["lat"] else COORDS[r["station"]])) for r in rows]
    doc = distances(dem, where, a.water_m, a.max_km)
    doc = {"_about": ("Water-path distances (km) between gauges through the CoNED topobathy at or below "
                      f"{a.water_m} m NAVD88 (64 m grid), each gauge snapped to the nearest water cell (snap_km, "
                      "added to its distances). Written by tools/water_neighbors.py; read by stormsense/reliability.py."),
           **doc}
    with open(a.out, "w") as fh:
        json.dump(doc, fh, indent=0, sort_keys=True)
        fh.write("\n")


if __name__ == "__main__":
    main()
