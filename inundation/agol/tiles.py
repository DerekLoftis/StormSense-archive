"""Water depth pictures for ArcGIS Online: the pages' depth blues drawn into ordinary web map tiles, so an ArcGIS
map can show them as a tile layer (`WebTiledLayer`) from the published site:

    python -m inundation.agol.tiles --site site/inundation [--views peak,now,obs] [--max-zoom 15]

writes <site>/xyz/<view>/<z>/<x>/<y>.png (Web Mercator, 256 pixels) and <site>/xyz/<view>/meta.json.

The pages color each 5 m cell from its locality's tiles (level index, gauge, ground; page.write_raster) at the level
the slider or the View menu sets, in the browser. ArcGIS cannot do that, so the pictures are drawn here once per run
for fixed moments: "peak" (each gauge's forecast peak, what the pages open on), "now" (the time of the run) and "obs"
(each gauge's last reading). Only water standing on land is drawn (cells above the ordinary high tide,
`raster.water_index`): drawing the rivers and the bay too would fill tens of thousands of tiles every run, and in
ArcGIS the basemap already shows the water. Each locality is cut to its own outline, as on the map of all localities.
Tiles with nothing to draw are not written (a tile layer leaves them empty).

    python -m inundation.agol.tiles --site site/inundation --static

draws the pictures that change only when the localities do (`xyz/s/<set>/`, zoom 8 to 13; ArcGIS enlarges zoom 13
when the map is closer): the water at every Scenario level from 2 to 10 ft NAVD88 in half-foot steps, the same level at
every gauge as on the pages, and at the highest water of each past flood. The set is drawn again only when the hash
in `xyz/s/meta.json` differs from the localities' own (`static_hash`). Zoom 13 keeps them to a few MB each, so the
Pages site stays far under its 1 GB limit. A picture for "Selected time" cannot be had: Experience Builder's time
slider sets the time of time-aware layers only, never the map's, so a tile layer cannot follow it (tried with
`visibilityTimeExtent`, Dec 2026).
"""
import argparse
import json
import math
import os
import shutil

import numpy as np

from . import schema
from .feeds import Levels, load

ALPHA = 225


def rgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


PALETTE = np.array([rgb(h) + [ALPHA] for h in schema.DEPTH] + [[0, 0, 0, 0]], np.uint8)   # index 11: nothing


def depth_class(d):
    """The pages' classes, d in hundredths of a ft: up to 0.5 ft, to 1 ft, then each foot to 10 ft and over."""
    return np.where(d <= 50, 0, np.where(d <= 100, 1, np.where(d >= 1000, 10, np.ceil(d / 100.0)))).astype(np.uint8)


def view_levels(L, sids, view):
    """Each gauge's level for the view, hundredths of a ft NAVD88 (None: no level)."""
    out = []
    for sid in sids:
        s = L.st.get(sid)
        v = None
        if s:
            if view == "peak":
                v, _ = L.peak(sid)
            elif view == "now":
                a = L.arr(sid)
                v = None if a is None or not np.isfinite(a[L.now_i]) else float(a[L.now_i])
            elif view == "obs":
                v = s.get("obs_ft")
        out.append(None if v is None else round(v * 100))
    return out


def area_cells(site, a, lv):
    """(easting, northing, depth class) of every land cell of the area under water at the zones' levels lv."""
    from PIL import Image
    st = load(os.path.join(site, a["name"], "static.json"))
    ra = st["raster"]
    if ra.get("v", 0) < 3:
        wi = -1
    else:
        wi = ra["water_index"]
    lvl0, lstep = st["levels"]["start"], st["levels"]["step"]
    K = np.array([-1 if v is None else math.floor((v / 100.0 - lvl0) / lstep + 1e-9) for v in lv] + [-1] * 256, np.int64)
    Lh = np.array([-32000 if v is None else v for v in lv] + [-32000] * 256, np.int64)
    g0, gs, cell, T = ra["ground0_ft"] * 100, ra["ground_step_ft"] * 100, ra["cell_m"], ra["tile"]
    E, N, C = [], [], []
    for r in range(ra["rows"]):
        for c in range(ra["cols"]):
            p = os.path.join(site, a["name"], ra["dir"], f"t_{r}_{c}.png")
            if not os.path.exists(p):
                continue
            im = np.asarray(Image.open(p).convert("RGB"))
            lev, zone, gnd = (im[..., k].astype(np.int64) for k in range(3))
            land = (lev > wi) & (lev != 255) & (zone != ra["no_zone"]) & (gnd > 0)
            if wi < 0:
                land &= gnd > 0
            zz = np.where(land, zone, 0)
            reach = land & (lev <= K[zz]) & (K[zz] >= 0)
            if not reach.any():
                continue
            yy, xx = np.nonzero(reach)
            d = Lh[zz[yy, xx]] - (g0 + (gnd[yy, xx] - 1) * gs)
            ok = d > 0
            yy, xx, d = yy[ok], xx[ok], d[ok]
            E.append(st["x0"] + ((c * T + xx) + 0.5) * cell)
            N.append(st["ytop"] - ((r * T + yy) + 0.5) * cell)
            C.append(depth_class(d))
    if not E:
        return None
    return st["epsg"], np.concatenate(E), np.concatenate(N), np.concatenate(C), cell


def merc(lon, lat, z):
    n = 2 ** z
    x = (np.asarray(lon) + 180.0) / 360.0 * n
    la = np.radians(lat)
    y = (1.0 - np.log(np.tan(la) + 1.0 / np.cos(la)) / math.pi) / 2.0 * n
    return x, y


def draw(site, out, view, L, A, max_zoom=15, log=print):
    """One view's tiles. Each wet cell is painted as the square it covers on the deepest zoom (at least one pixel)."""
    import shapely
    from pyproj import Transformer
    tiles = {}
    wet = 0
    for a in A["areas"]:
        res = area_cells(site, a, view_levels(L, a["stations"], view))
        if res is None:
            continue
        epsg, E, N, C, cell = res
        inv = Transformer.from_crs(epsg, 4326, always_xy=True).transform
        lon, lat = inv(E, N)
        poly = shapely.MultiPolygon([shapely.Polygon(r) for r in a["outline"] if len(r) >= 4]).buffer(0)
        inside = shapely.contains_xy(poly, lon, lat)
        lon, lat, C = lon[inside], lat[inside], C[inside]
        if not len(C):
            continue
        wet += len(C)
        # the cell's square on the deepest zoom: its half-width in pixels there
        x, y = merc(lon, lat, max_zoom)
        half = cell / (2 * 40075016.686 * np.cos(np.radians(lat)) / 2 ** max_zoom / 256)
        px, py = x * 256, y * 256
        r = max(int(np.ceil(half.max())), 0)
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                m = (np.abs(dx) <= half + 0.5) & (np.abs(dy) <= half + 0.5)
                qx, qy = np.floor(px[m] + dx).astype(np.int64), np.floor(py[m] + dy).astype(np.int64)
                tx, ty, ix, iy = qx // 256, qy // 256, qx % 256, qy % 256
                for key in set(zip(tx.tolist(), ty.tolist())):
                    if key not in tiles:
                        tiles[key] = np.full((256, 256), 11, np.uint8)
                keys = tx * (1 << 31) + ty
                order = np.argsort(keys, kind="stable")
                ks = keys[order]
                cuts = np.flatnonzero(np.diff(ks)) + 1
                for grp in np.split(order, cuts):
                    t = tiles[(int(tx[grp[0]]), int(ty[grp[0]]))]
                    cur = t[iy[grp], ix[grp]]
                    t[iy[grp], ix[grp]] = np.where(cur == 11, C[m][grp], np.maximum(np.where(cur == 11, 0, cur), C[m][grp]))
    root = os.path.join(out, view)
    shutil.rmtree(root, ignore_errors=True)
    n = write_pyramid(root, tiles, max_zoom)
    meta = {"view": view, "made_utc": L.lv["made_utc"], "wet_cells": int(wet), "tiles": n, "max_zoom": max_zoom,
            "min_zoom": MIN_ZOOM, "colors": schema.DEPTH, "labels_ft": schema.DEPTH_LABEL}
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "meta.json"), "w") as fh:
        json.dump(meta, fh)
    log(f"xyz {view}: {wet} wet land cells, {n} tiles")
    return meta


MIN_ZOOM = 8


def write_pyramid(root, tiles, max_zoom):
    """The deepest zoom's class grids, then each zoom above from the one below (the deepest class of each 2x2 block).
    Tiles are palette PNGs (a third the size of RGBA ones)."""
    from PIL import Image
    n = 0
    level = tiles
    for z in range(max_zoom, MIN_ZOOM - 1, -1):
        for (x, y), t in level.items():
            if (t == 11).all():
                continue
            d = os.path.join(root, str(z), str(x))
            os.makedirs(d, exist_ok=True)
            im = Image.fromarray(t, "P")
            im.putpalette(PALETTE[:, :3].ravel().tolist())
            im.save(os.path.join(d, f"{y}.png"), optimize=True, transparency=bytes(PALETTE[:, 3].tolist()))
            n += 1
        if z == MIN_ZOOM:
            break
        up = {}
        for (x, y), t in level.items():
            k = (x // 2, y // 2)
            if k not in up:
                up[k] = np.full((256, 256), 11, np.uint8)
            q = np.where(t == 11, -1, t.astype(np.int16)).reshape(128, 2, 128, 2).max(axis=(1, 3))
            oy, ox = (y % 2) * 128, (x % 2) * 128
            blk = up[k][oy:oy + 128, ox:ox + 128]
            up[k][oy:oy + 128, ox:ox + 128] = np.where(q >= 0, np.maximum(np.where(blk == 11, 0, blk), q), blk).astype(np.uint8)
        level = up
    return n


SCEN_LEVELS = [k / 2 for k in range(4, 21)]        # Scenario pictures, ft NAVD88
STATIC_ZOOM = 13


def scen_key(level):
    return f"scen_{round(level * 10):03d}"


def static_hash(site, A):
    """What the static pictures depend on: each locality's static.json and events.json, the levels and this code's zoom."""
    import hashlib
    h = hashlib.sha256(json.dumps([SCEN_LEVELS, STATIC_ZOOM, MIN_ZOOM, schema.DEPTH, 2]).encode())
    for a in A["areas"]:
        for fn in ("static.json", "events.json"):
            p = os.path.join(site, a["name"], fn)
            if os.path.exists(p):
                with open(p, "rb") as fh:
                    h.update((a["name"] + fn).encode() + hashlib.sha256(fh.read()).digest())
    return h.hexdigest()[:16]


def static_sets(site, A):
    """[(key, title, {area: [level per gauge of the area, hundredths of a ft NAVD88 or None]})]"""
    from .feeds import ev_field
    out = [(scen_key(v), f"{v:.1f} ft NAVD88", {a["name"]: [round(v * 100)] * len(a["stations"]) for a in A["areas"]})
           for v in SCEN_LEVELS]
    ev = {}
    for a in A["areas"]:
        p = os.path.join(site, a["name"], "events.json")
        if not os.path.exists(p):
            continue
        for e in load(p).get("events", []):
            k = ev_field(e["id"])
            if k not in ev:
                ev[k] = (e["name"], {})
            st = e.get("stations") or {}
            lv = []
            for sid in a["stations"]:
                f = [v for v in ((st.get(sid) or {}).get("f") or []) if v is not None]
                lv.append(round(max(f) * 100) if f else None)
            ev[k][1][a["name"]] = lv
    for k in sorted(ev, reverse=True):
        out.append((k, ev[k][0], ev[k][1]))
    return out


def area_land(site, a, kmax):
    """Every land cell of the area that water reaches at or below level index kmax: (lon, lat, level index, zone,
    ground in hundredths of a ft), cut to the locality's outline; None if there is none."""
    from PIL import Image
    import shapely
    from pyproj import Transformer
    st = load(os.path.join(site, a["name"], "static.json"))
    ra = st["raster"]
    wi = ra["water_index"] if ra.get("v", 0) >= 3 else -1
    g0, gs, cell, T = ra["ground0_ft"] * 100, ra["ground_step_ft"] * 100, ra["cell_m"], ra["tile"]
    E, N, K, Z, G = [], [], [], [], []
    for r in range(ra["rows"]):
        for c in range(ra["cols"]):
            p = os.path.join(site, a["name"], ra["dir"], f"t_{r}_{c}.png")
            if not os.path.exists(p):
                continue
            im = np.asarray(Image.open(p).convert("RGB"))
            lev, zone, gnd = im[..., 0], im[..., 1], im[..., 2]
            ok = (lev > wi) & (lev != 255) & (lev <= kmax) & (zone != ra["no_zone"]) & (gnd > 0)
            if not ok.any():
                continue
            yy, xx = np.nonzero(ok)
            E.append(st["x0"] + ((c * T + xx) + 0.5) * cell)
            N.append(st["ytop"] - ((r * T + yy) + 0.5) * cell)
            K.append(lev[yy, xx].astype(np.int16))
            Z.append(zone[yy, xx])
            G.append((g0 + (gnd[yy, xx].astype(np.int32) - 1) * gs).astype(np.int32))
    if not E:
        return None
    lon, lat = Transformer.from_crs(st["epsg"], 4326, always_xy=True).transform(np.concatenate(E), np.concatenate(N))
    poly = shapely.MultiPolygon([shapely.Polygon(r) for r in a["outline"] if len(r) >= 4]).buffer(0)
    inside = shapely.contains_xy(poly, lon, lat)
    lvl = st["levels"]
    return (lon[inside], lat[inside], np.concatenate(K)[inside], np.concatenate(Z)[inside], np.concatenate(G)[inside],
            lvl["start"], lvl["step"])


def draw_static(site, out, A, zoom=STATIC_ZOOM, log=print):
    """Every static set in one pass over the localities' tiles (each locality is read once)."""
    sets = static_sets(site, A)
    grids = {k: {} for k, _, _ in sets}
    for a in A["areas"]:
        lv_all = [v for _, _, m in sets for v in m.get(a["name"], []) if v is not None]
        if not lv_all:
            continue
        st = load(os.path.join(site, a["name"], "static.json"))
        l0, ls = st["levels"]["start"], st["levels"]["step"]
        kmax = math.floor((max(lv_all) / 100.0 - l0) / ls + 1e-9)
        res = area_land(site, a, min(kmax, 254))
        if res is None:
            continue
        lon, lat, K, Zn, G, l0, ls = res
        x, y = merc(lon, lat, zoom)
        px, py = np.floor(x * 256).astype(np.int64), np.floor(y * 256).astype(np.int64)
        x0, y0 = px.min(), py.min()
        w, h = int(px.max() - x0 + 1), int(py.max() - y0 + 1)
        flat = (py - y0) * w + (px - x0)
        for key, _, m in sets:
            lv = m.get(a["name"])
            if not lv:
                continue
            Kz = np.array([-1 if v is None else math.floor((v / 100.0 - l0) / ls + 1e-9) for v in lv] + [-1] * 256, np.int64)
            Lz = np.array([-10 ** 6 if v is None else v for v in lv] + [-10 ** 6] * 256, np.int64)
            zi = Zn.astype(np.int64)
            d = Lz[zi] - G
            wet = (Kz[zi] >= 0) & (K <= Kz[zi]) & (d > 0)
            if not wet.any():
                continue
            canvas = np.zeros(w * h, np.uint8)
            np.maximum.at(canvas, flat[wet], depth_class(d[wet]) + 1)
            canvas = canvas.reshape(h, w)
            tl = grids[key]
            for ty in range(y0 // 256, (y0 + h - 1) // 256 + 1):
                for tx in range(x0 // 256, (x0 + w - 1) // 256 + 1):
                    ya, xa = max(ty * 256, y0), max(tx * 256, x0)
                    yb, xb = min(ty * 256 + 256, y0 + h), min(tx * 256 + 256, x0 + w)
                    blk = canvas[ya - y0:yb - y0, xa - x0:xb - x0]
                    if not blk.any():
                        continue
                    t = tl.setdefault((tx, ty), np.full((256, 256), 11, np.uint8))
                    cur = t[ya - ty * 256:yb - ty * 256, xa - tx * 256:xb - tx * 256]
                    new = blk.astype(np.int16) - 1
                    cur[...] = np.where(new < 0, cur, np.where(cur == 11, new, np.maximum(cur, new))).astype(np.uint8)
        log(f"xyz static: {a['name']} done")
    index = []
    for key, title, _ in sets:
        root = os.path.join(out, key)
        shutil.rmtree(root, ignore_errors=True)
        n = write_pyramid(root, grids.pop(key), zoom)
        os.makedirs(root, exist_ok=True)
        index.append({"key": key, "title": title, "tiles": n})
        log(f"xyz static {key} ({title}): {n} tiles")
    return index


def ensure_static(site, A, out=None, force=False, log=print):
    """Draw the static sets into <site>/xyz/s unless its meta.json already has the localities' hash."""
    out = out or os.path.join(site, "xyz", "s")
    h = static_hash(site, A)
    mp = os.path.join(out, "meta.json")
    if not force and os.path.exists(mp) and load(mp).get("hash") == h:
        log(f"xyz static: up to date ({h})")
        return load(mp)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)
    index = draw_static(site, out, A, log=log)
    meta = {"hash": h, "max_zoom": STATIC_ZOOM, "min_zoom": MIN_ZOOM, "sets": index, "scenario_ft": SCEN_LEVELS}
    with open(mp, "w") as fh:
        json.dump(meta, fh, indent=1)
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--site", required=True)
    ap.add_argument("--out", default="", help="default <site>/xyz")
    ap.add_argument("--views", default="peak,now,obs")
    ap.add_argument("--max-zoom", type=int, default=15)
    ap.add_argument("--only", default="")
    ap.add_argument("--static", action="store_true", help="draw the Scenario and past flood pictures (xyz/s) if they are out of date")
    ap.add_argument("--force", action="store_true", help="with --static: draw them even if they are up to date")
    a = ap.parse_args()
    out = a.out or os.path.join(a.site, "xyz")
    L = Levels(a.site)
    A = load(os.path.join(a.site, "areas.json"))
    if a.only:
        A["areas"] = [r for r in A["areas"] if r["name"] in set(a.only.split(","))]
    if a.static:
        ensure_static(a.site, A, os.path.join(out, "s"), a.force)
        return
    for v in a.views.split(","):
        draw(a.site, out, v, L, A, a.max_zoom)


if __name__ == "__main__":
    main()
