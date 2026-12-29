"""Road graphs for the route guidance on the inundation maps (Derek, 2026-12-29: a "+" beside the search adds a
second place; the map suggests a route between the two, names where the shortest one floods and offers two or
three routes that stay out of the water).

Each locality's page gets `route.json`: its road lines as the page already draws them (static.json `roads`), with
a node id at each end that is the same in every locality (ends within NODE_TOL_M of one another are one node, so a
road that crosses from Norfolk into Virginia Beach carries on), and for each line the lowest water level at which
any piece of it floods (more than `flooded_ft` deep and reached by the water, the rule the map colors pieces by),
the lowest at which it ponds, its lowest ground and the gauge it follows. The page reads the files of the
localities between the two places, joins them by node id, and runs the search in the browser (templates/route.html).

VGIN's centerlines end at every intersection (checked 29 Dec 2026: of Norfolk's 1,477 dead ends, 2 lie within
3 m of another line's inner vertex), so the line ends are the network's nodes. Bridges and tunnels are never
flooded: the map leaves them out of its pieces. Where a limited-access road stops at one locality's map and goes on
in the next one within LINK_M, a straight link joins the two ends (`links`): the I-64 Hampton Roads Bridge-Tunnel is
1.2 km short between Norfolk's and Hampton's maps. The graph has no one-way streets or turn rules (VGIN's layer as
prep reads it has neither), and an upland county's map (areas.csv `low`) holds only its roads near low ground.

    python -m inundation.route --site <built site/inundation>
"""
import argparse
import base64
import json
import os

import numpy as np

NODE_TOL_M = 1.5          # page coordinates are whole half meters in each locality's own frame
LINK_M = 2500             # the longest gap a limited-access road may have between two localities' maps (a tunnel)
NEVER = 32767
NO_GAUGE = 255


def arr(b, dtype):
    return np.frombuffer(base64.b64decode(b), dtype)


def b64(a, dtype):
    return base64.b64encode(np.ascontiguousarray(np.asarray(a).astype(dtype)).tobytes()).decode("ascii")


def lines(st):
    """(start index of each line in xy, xy in meters of the page frame) of a static.json's road lines."""
    r = st["roads"]
    count = arr(r["count"], "<u2").astype(np.int64)
    xy = arr(r["xy"], "<u2").reshape(-1, 2).astype(float) * st["unit_m"]
    return np.concatenate([[0], np.cumsum(count)]), xy


def to_lonlat(st, xy):
    from pyproj import Transformer
    inv = Transformer.from_crs(st["epsg"], 4326, always_xy=True).transform
    lon, lat = inv(st["x0"] + xy[:, 0], st["ytop"] - xy[:, 1])
    return np.column_stack([lon, lat])


def thresholds(st):
    """Per road line: the gauge (index into st['stations'], NO_GAUGE where no piece of it can flood), the lowest level
    at which a piece floods and at which one ponds, and the lowest ground of those pieces (hundredths of a foot NAVD88)."""
    n = st["roads"]["n"]
    P = st["pieces"]
    road = arr(P["road"], "<u4" if P.get("road_bytes") == 4 else "<u2").astype(np.int64)
    g = arr(P["ground"], "<i2").astype(np.int64)
    c = arr(P["connect"], "<i2").astype(np.int64)
    s = arr(P["station"], "u1").astype(np.int64)
    ok = c != st["no_level"]
    fd, pd = round(st["flooded_ft"] * 100), round(st["ponded_ft"] * 100)
    flood = np.where(ok, np.maximum(c, g + fd + 1), NEVER)          # the map: flooded where level >= connect and level - ground > flooded_ft
    pond = np.where(ok, np.maximum(c, g + pd), NEVER)
    fl = np.full(n, NEVER, np.int64)
    pdl = np.full(n, NEVER, np.int64)
    gd = np.full(n, NEVER, np.int64)
    np.minimum.at(fl, road, flood)
    np.minimum.at(pdl, road, pond)
    np.minimum.at(gd, road[ok], g[ok])
    # the gauge of the piece that floods first (a line that crosses a boundary between gauges keeps one)
    sta = np.full(n, NO_GAUGE, np.int64)
    order = np.lexsort((flood, road))                               # per road, lowest threshold first
    if len(order):
        first = np.concatenate([[True], road[order][1:] != road[order][:-1]])
        sta[road[order][first]] = s[order][first]
    sta[pdl >= NEVER] = NO_GAUGE
    return sta, fl, pdl, gd


def build(site, names=None, log=print):
    """Write <name>/route.json for every locality page under site (or those named) and return the names written."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    names = names or sorted(d for d in os.listdir(site) if os.path.exists(os.path.join(site, d, "static.json")))
    pages, ends = [], []
    for name in names:
        with open(os.path.join(site, name, "static.json")) as fh:
            st = json.load(fh)
        r = st["roads"]
        if len(arr(r["name_of"], "<u2")) != r["n"]:      # one line per VGIN feature: a piece's road index is its line
            log(f"route: {name} has multipart roads, left out")
            continue
        start, xy = lines(st)
        ll = to_lonlat(st, np.vstack([xy[start[:-1]], xy[start[1:] - 1]]))
        pages.append((name, st, start, xy))
        ends.append(ll)
    if not pages:
        return []
    allp = np.vstack(ends)
    lat0 = np.radians(np.mean(allp[:, 1]))
    m = np.column_stack([allp[:, 0] * 111320 * np.cos(lat0), allp[:, 1] * 110574])
    pairs = cKDTree(m).query_pairs(NODE_TOL_M, output_type="ndarray")
    k = len(m)
    _, node = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(k, k)), directed=False)
    links = tunnel_links(pages, ends, node, log)
    at = 0
    for (name, st, start, xy), ll in zip(pages, ends):
        n = len(start) - 1
        a, b = node[at:at + n], node[at + n:at + 2 * n]
        at += 2 * n
        seg = np.hypot(*np.diff(xy, axis=0).T)
        cum = np.concatenate([[0], np.cumsum(seg)])
        length = cum[start[1:] - 1] - cum[start[:-1]]
        sta, fl, pdl, gd = thresholds(st)
        r = st["roads"]
        doc = {"v": 1, "name": name, "epsg": st["epsg"], "x0": st["x0"], "ytop": st["ytop"], "unit_m": st["unit_m"],
               "n": n, "count": r["count"], "xy": r["xy"], "cls": r["cls"], "names": r["names"], "name_of": r["name_of"],
               "a": b64(a, "<u4"), "b": b64(b, "<u4"), "len": b64(np.clip(np.round(length * 10), 1, 4294967295), "<u4"),   # decimeters
               "stations": [g["id"] for g in st["stations"]], "st": b64(sta, "u1"),
               "fl": b64(fl, "<i2"), "pd": b64(pdl, "<i2"), "gd": b64(gd, "<i2"),
               "links": links.get(name, []), "never": NEVER, "no_gauge": NO_GAUGE, "flooded_ft": st["flooded_ft"], "ponded_ft": st["ponded_ft"]}
        with open(os.path.join(site, name, "route.json"), "w") as fh:
            json.dump(doc, fh, separators=(",", ":"))
    log(f"route: {len(pages)} road graphs, {sum(len(p[2]) - 1 for p in pages):,} lines, {len(np.unique(node)):,} nodes")
    return [p[0] for p in pages]


def tunnel_links(pages, ends, node, log=print):
    """{locality: [link]}: a straight link between the dead ends of a limited-access road of the same name on two
    localities' maps, each the other's nearest within LINK_M. A link is in both localities' files."""
    from scipy.spatial import cKDTree
    name, area, cls, at = [], [], [], 0
    for (nm, st, start, xy), ll in zip(pages, ends):
        r = st["roads"]
        nm_of = [r["names"][i] for i in arr(r["name_of"], "<u2")]
        c = arr(r["cls"], "u1") & 3
        name += nm_of * 2
        area += [nm] * (2 * len(nm_of))
        cls.append(np.concatenate([c, c]))
    cls = np.concatenate(cls)
    allp = np.vstack(ends)
    deg = np.bincount(node)
    cand = np.flatnonzero((deg[node] == 1) & (cls == 2))
    lat0 = np.radians(np.mean(allp[:, 1]))
    m = np.column_stack([allp[:, 0] * 111320 * np.cos(lat0), allp[:, 1] * 110574])
    best = {}
    for i, j in cKDTree(m[cand]).query_pairs(LINK_M, output_type="ndarray"):
        x, y = cand[i], cand[j]
        if area[x] == area[y] or name[x] != name[y] or not name[x]:
            continue
        d = float(np.hypot(*(m[x] - m[y])))
        for u, v in ((x, y), (y, x)):
            if u not in best or d < best[u][0]:
                best[u] = (d, v)
    out = {}
    for u, (d, v) in best.items():
        if u < v and best.get(v, (0, -1))[1] == u:
            link = {"a": int(node[u]), "b": int(node[v]), "m": round(d, 1), "name": name[u],
                    "pts": [[round(float(allp[u, 1]), 6), round(float(allp[u, 0]), 6)], [round(float(allp[v, 1]), 6), round(float(allp[v, 0]), 6)]]}
            for a in {area[u], area[v]}:
                out.setdefault(a, []).append(link)
            log(f"route: linked {name[u]} between {area[u]} and {area[v]} ({d:.0f} m)")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--site", required=True, help="the built inundation site (one <name>/static.json per locality)")
    ap.add_argument("--names", help="comma-separated localities (default: all)")
    a = ap.parse_args(argv)
    build(a.site, a.names.split(",") if a.names else None)


if __name__ == "__main__":
    main()
