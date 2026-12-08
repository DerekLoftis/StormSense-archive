"""The water of the whole Chesapeake Bay and the Virginia coast in the water depth blues, under the localities' own
depth pictures (Derek, 2026-12-08): each locality's picture stops at the edge of its frame, and the open water beyond
was the bare satellite picture, a seam in the middle of the bay and the rivers. This layer fills them.

The CoNED Chesapeake Bay topobathy (the DEM the maps use, NOAA's bucket) is read at its 32 m overview over the box of
`tools/water_neighbors.py` (36.1 to 39.1 N, 77.6 to 75.3 W, UTM 18N); a cell is water where its bed lies at or below
an ordinary high tide (BED0_FT, the same 1.3 ft NAVD88 the localities' pictures start their bed scale from) in a body
of MIN_BODY_KM2 or more, and off the data east of the Atlantic shore (the ocean). Its depth below that tide is colored
in the same eleven blues (to 0.5 ft, then each foot to 10 ft and deeper), so the layer meets each locality's picture
at an ordinary tide without a seam. It does not move with the forecast: the localities' pictures, drawn over it, do.

    python -m inundation.bay grid --parts <dir of the 32 m tile reads> --out inundation/data/bay_depth.png
    python -m inundation.bay tiles --out <site>/bay           (inundation.site does this for every build)

`grid` keeps the depth classes as an 8-bit PNG in the repository (0: no water, 1 to 11: the classes); `tiles` turns it
into Web Mercator tiles, zoom 6 to MAX_Z, with `tiles.json` listing the tiles that hold water (pages ask for no other).
"""
import argparse
import glob
import json
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
GRID = os.path.join(HERE, "data", "bay_depth.png")
X0, Y0, X1, Y1, RES = 230000, 4000000, 470000, 4330000, 32      # UTM 18N (EPSG:26918), as tools/water_neighbors.py
OCEAN_X, OCEAN_Y = 410000, (4047000, 4250000)                   # east of this, off the data, is the Atlantic
BED0_FT = 1.3                                                   # = page.BED0_FT
MIN_BODY_KM2 = 2.0
MIN_Z, MAX_Z = 6, 12
DEPTH = ["#bfe6f5", "#a6d5ef", "#8cc3e9", "#73b0e2", "#5c9bd9", "#4885cf", "#386fc2", "#2b59b2", "#20449f", "#172f8a", "#0f1c73"]


def classes(dem_m):
    """Depth class + 1 (0: no water) of each 32 m cell from the topobathy in m NAVD88 (NaN off the data)."""
    from scipy import ndimage
    ny, nx = dem_m.shape
    ft = dem_m / 0.3048
    x = X0 + (np.arange(nx) + 0.5) * RES
    y = Y1 - (np.arange(ny) + 0.5) * RES
    ocean = np.isnan(ft) & (x[None, :] > OCEAN_X) & (y[:, None] > OCEAN_Y[0]) & (y[:, None] < OCEAN_Y[1])
    wet = (np.nan_to_num(ft, nan=99.0) <= BED0_FT) | ocean
    lab, _ = ndimage.label(wet, structure=np.ones((3, 3)))
    size = np.bincount(lab.ravel())
    size[0] = 0
    wet &= (size >= MIN_BODY_KM2 * 1e6 / RES ** 2)[lab]
    d = np.where(ocean, 99.0, BED0_FT - np.nan_to_num(ft, nan=BED0_FT))
    k = np.where(d <= 0.5, 0, np.where(d <= 1, 1, np.clip(np.ceil(d), 2, 10))).astype(np.uint8)
    return np.where(wet, k + 1, 0).astype(np.uint8)


def mosaic(parts):
    """The 32 m mosaic from the per-tile reads (`.npz` with `a`, `left`, `top`), lowest value where tiles overlap."""
    ny, nx = (Y1 - Y0) // RES, (X1 - X0) // RES
    dem = np.full((ny, nx), np.nan, np.float32)
    for p in sorted(glob.glob(os.path.join(parts, "*.npz"))):
        z = np.load(p)
        a, left, top = z["a"], float(z["left"]), float(z["top"])
        h, w = a.shape
        c0, r0 = int((left - X0) // RES), int((Y1 - top) // RES)
        rs, cs = slice(max(r0, 0), min(r0 + h, ny)), slice(max(c0, 0), min(c0 + w, nx))
        if rs.start >= rs.stop or cs.start >= cs.stop:
            continue
        dem[rs, cs] = np.fmin(dem[rs, cs], a[rs.start - r0:rs.stop - r0, cs.start - c0:cs.stop - c0])
    # a tile's width is not a whole number of cells: a one-cell gap between two tiles takes the lower of its neighbors
    gap = np.isnan(dem)
    for sh in ((0, 1), (1, 0)):
        lo = np.roll(dem, sh, (0, 1)); hi = np.roll(dem, (-sh[0], -sh[1]), (0, 1))
        fill = gap & np.isfinite(lo) & np.isfinite(hi)
        dem[fill] = np.fmin(lo, hi)[fill]
    return dem


def read_parts(out_dir, workers=12, log=print):
    """Read every CoNED tile in the box at 32 m into `out_dir` (one `.npz` each; tiles already there are kept)."""
    import concurrent.futures as cf
    import sys
    sys.path.insert(0, os.path.join(HERE, "..", "tools"))
    import rasterio
    import water_neighbors as W
    os.makedirs(out_dir, exist_ok=True)

    def one(k):
        out = os.path.join(out_dir, k.rsplit("/", 1)[-1] + ".npz")
        if os.path.exists(out):
            return k, "kept"
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="5", GDAL_HTTP_RETRY_DELAY="3"):
            with rasterio.open(f"/vsicurl/{W.ROOT}/{k}") as r:
                b = r.bounds
                if b.right < X0 or b.left > X1 or b.top < Y0 or b.bottom > Y1:
                    return k, "outside"
                # the tiles are 1 m strips without overviews (3 GB each): read the one row at the middle of each
                # 32 m row of cells and take the middle cell of each 32 m column
                from rasterio.windows import Window
                h, w = r.height // RES, r.width // RES
                a = np.full((h, w), np.nan, np.float32)
                for i in range(h):
                    row = r.read(1, window=Window(0, i * RES + RES // 2, w * RES, 1))[0, RES // 2::RES][:w].astype(np.float32)
                    if r.nodata is not None:
                        row[row == r.nodata] = np.nan
                    row[row < -1000] = np.nan
                    a[i] = row
        np.savez_compressed(out, a=a, left=b.left, top=b.top)
        return k, a.shape

    with cf.ThreadPoolExecutor(workers) as ex:
        for k, s in ex.map(one, W.tiles()):
            log(k.rsplit("/", 1)[-1], s)


def write_grid(cls, path=GRID):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.fromarray(cls, "L").save(path, optimize=True)


def load_grid(path=GRID):
    from PIL import Image
    return np.asarray(Image.open(path).convert("L"))


def _tile_range(z):
    """Tile columns and rows (inclusive) that cover the box at zoom z."""
    from pyproj import Transformer
    tr = Transformer.from_crs(26918, 4326, always_xy=True)
    lon, lat = tr.transform([X0, X1, X0, X1], [Y0, Y0, Y1, Y1])
    n = 2 ** z
    tx = lambda lo: int(np.floor((lo + 180) / 360 * n))
    ty = lambda la: int(np.floor((1 - np.log(np.tan(np.radians(la)) + 1 / np.cos(np.radians(la))) / np.pi) / 2 * n))
    return tx(min(lon)), tx(max(lon)), ty(max(lat)), ty(min(lat))


def write_tiles(out, grid=None, log=print):
    """Web Mercator PNG tiles of the grid under `out` (`<z>/<x>/<y>.png`) and `tiles.json`: {"min_z", "max_z",
    "tiles": {z: ["x/y", ...]}}. A pixel takes the class of the 32 m cell under its center; at the smaller zooms the
    deepest class of the cells it covers would hide the narrow creeks, so the center stands there too."""
    from PIL import Image
    from pyproj import Transformer
    g = load_grid() if grid is None else grid
    ny, nx = g.shape
    pal = np.zeros((12, 4), np.uint8)
    for i, h in enumerate(DEPTH):
        pal[i + 1] = [int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16), 255]
    tr = Transformer.from_crs(3857, 26918, always_xy=True)
    R = 6378137.0 * np.pi
    index = {}
    for z in range(MIN_Z, MAX_Z + 1):
        x0, x1, y0, y1 = _tile_range(z)
        size = 2 * R / 2 ** z
        q = (np.arange(256) + 0.5) / 256
        have = []
        for ty in range(y0, y1 + 1):
            my = R - (ty + q) * size
            for tx in range(x0, x1 + 1):
                mx = -R + (tx + q) * size
                X, Y = np.meshgrid(mx, my)
                e, n = tr.transform(X.ravel(), Y.ravel())
                c = ((np.asarray(e) - X0) // RES).astype(np.int64)
                r = ((Y1 - np.asarray(n)) // RES).astype(np.int64)
                ok = (c >= 0) & (c < nx) & (r >= 0) & (r < ny)
                k = np.zeros(c.shape, np.uint8)
                k[ok] = g[r[ok], c[ok]]
                if not k.any():
                    continue
                d = os.path.join(out, str(z), str(tx))
                os.makedirs(d, exist_ok=True)
                Image.fromarray(pal[k.reshape(256, 256)], "RGBA").save(os.path.join(d, f"{ty}.png"), optimize=True)
                have.append(f"{tx}/{ty}")
        index[str(z)] = have
        log(f"bay: zoom {z}, {len(have)} tiles")
    with open(os.path.join(out, "tiles.json"), "w") as f:
        json.dump({"min_z": MIN_Z, "max_z": MAX_Z, "bed_ft_navd88": BED0_FT, "tiles": index}, f, separators=(",", ":"))
    return index


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("grid")
    g.add_argument("--parts", required=True, help="directory of the 32 m reads (made here when missing)")
    g.add_argument("--out", default=GRID)
    t = sub.add_parser("tiles")
    t.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "grid":
        read_parts(a.parts)
        cls = classes(mosaic(a.parts))
        write_grid(cls, a.out)
        print(f"bay: {int((cls > 0).sum()):,} water cells of {cls.size:,}; {a.out}")
    else:
        write_tiles(a.out)


if __name__ == "__main__":
    main()
