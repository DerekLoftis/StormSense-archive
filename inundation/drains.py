"""The storm drains drawn on the map pages: pipes, ditches, inlets and outfalls (Derek, 2026-12-05).

prep.py reads a locality's drainage layers to let water through the pipes, but keeps only what the flood levels need.
This writes what the pages draw under "Show Stormwater Drainage", `<page>/drains.json`, from the same layers
(drainage_sources.json) and the page's own frame and coordinate unit (static.json), so it can be added to a prepared
locality without preparing it again:

    python -m inundation.drains --page <prepared>/<name>/page --fips 51710 [--box w,s,e,n] [--low]

The lines are in the page's 16-bit units (static.json `unit_m`, origin `x0`, `ytop`), cut at the frame and thinned to
a third of a unit; a locality without drainage layers gets no file and its pages have no drainage switch.

drains.json: {"v": 1, "unit_m", "source", "read_utc", "lines": {"n", "count" (uint16 vertices per line, base64),
"xy" (uint16 x, y pairs), "kind" (uint8 per line: 0 pipe, 1 ditch)}, "points": {"n", "xy", "kind" (uint8: 0 inlet
or other opening, 1 outfall or pipe end)}}. Manholes and other closed structures are not drawn.
"""
import argparse
import datetime as dt
import json
import os

import numpy as np

from . import drainage, page

OUTFALL_WORDS = ["outfall", "endwall", "end wall", "headwall", "head wall", "end section", "flared end", "pipe end",
                 "culvert end", "end treatment", "outlet", "discharge", "outflow"]
DRAIN_PAD_DEG = 0.02


def _cut(xy, w, h):
    """A line in page units cut where it leaves the frame [0, w] x [0, h]: the parts inside."""
    inside = (xy[:, 0] >= 0) & (xy[:, 0] <= w) & (xy[:, 1] >= 0) & (xy[:, 1] <= h)
    out, start = [], None
    for i, ok in enumerate(inside):
        if ok and start is None:
            start = i
        if not ok and start is not None:
            out.append(xy[start:i]); start = None
    if start is not None:
        out.append(xy[start:])
    return [p for p in out if len(p) >= 2]


def build(page_dir, fips, box=None, low=False, log=print):
    src = drainage.sources().get(str(fips))
    path = os.path.join(page_dir, "drains.json")
    if not src:
        log(f"no drainage layers for {fips}")
        return None
    from pyproj import Transformer
    with open(os.path.join(page_dir, "static.json")) as fh:
        st = json.load(fh)
    epsg, x0, ytop, unit = st["epsg"], st["x0"], st["ytop"], st["unit_m"]
    w_u, h_u = st["width_m"] / unit, st["height_m"] / unit
    fwd = Transformer.from_crs(4326, epsg, always_xy=True).transform
    inv = Transformer.from_crs(epsg, 4326, always_xy=True).transform
    bbox = None
    if low or box:                                   # a county's mapped part, as prep reads it
        w, s = inv(x0, ytop - st["height_m"]); e, n = inv(x0 + st["width_m"], ytop)
        bbox = (w - DRAIN_PAD_DEG, s - DRAIN_PAD_DEG, e + DRAIN_PAD_DEG, n + DRAIN_PAD_DEG)
    layers = drainage.fetch(src, log, bbox)

    def to_units(lonlat):
        a = np.asarray([q[:2] for q in lonlat], float)
        x, y = fwd(a[:, 0], a[:, 1])
        return np.column_stack([(np.asarray(x) - x0) / unit, (ytop - np.asarray(y)) / unit])

    counts, xy, kinds = [], [], []
    seen = set()
    for k, layer in ((0, "pipes"), (1, "ditches")):
        for f, part in drainage._lines(layers.get(layer, [])):
            key = (f["properties"].get("_layer"), json.dumps(part[:2]), len(part))
            if key in seen:                          # pipes and channels kept in one layer are read twice
                continue
            seen.add(key)
            for piece in _cut(to_units(part), w_u, h_u):
                piece = page.simplify(piece, 0.35)
                q = np.clip(np.round(piece), 0, 65535).astype(np.uint16)
                q = q[np.r_[True, np.any(q[1:] != q[:-1], axis=1)]]
                if len(q) < 2:
                    continue
                for a in range(0, len(q) - 1, 65534):        # a line of more than 65,535 vertices is split
                    seg = q[a:a + 65535]
                    counts.append(len(seg)); xy.append(seg); kinds.append(k)
    net = drainage.network(layers, fwd, src)
    px, py, pk = [], [], []
    if net is not None:
        for j in np.flatnonzero(net["open"] & ~net["ditch"]):
            ux, uy = (net["x"][j] - x0) / unit, (ytop - net["y"][j]) / unit
            if not (0 <= ux <= w_u and 0 <= uy <= h_u):
                continue
            kind = net["kind"][j]
            out = (net["free"][j] and not kind) or drainage._is(kind, OUTFALL_WORDS)
            px.append(round(ux)); py.append(round(uy)); pk.append(1 if out else 0)
    if not counts and not px:
        log("drainage layers have nothing inside the frame")
        return None
    doc = {"v": 1, "unit_m": unit, "source": src.get("source", ""),
           "read_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "lines": {"n": len(counts), "count": page.b64(counts, np.uint16),
                     "xy": page.b64(np.concatenate(xy) if xy else np.zeros((0, 2)), np.uint16), "kind": page.b64(kinds, np.uint8)},
           "points": {"n": len(px), "xy": page.b64(np.column_stack([px, py]) if px else np.zeros((0, 2)), np.uint16),
                      "kind": page.b64(pk, np.uint8)}}
    with open(path, "w") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    log(f"drains.json: {len(counts):,} lines, {len(px):,} openings ({sum(pk):,} outfalls or pipe ends), "
        f"{os.path.getsize(path) / 1e6:.1f} MB")
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--page", required=True, help="the prepared locality's page folder (holding static.json)")
    ap.add_argument("--fips", required=True)
    ap.add_argument("--box", help="west,south,east,north: the part of the locality mapped (areas.csv `box`)")
    ap.add_argument("--low", action="store_true", help="a county mapped only near low ground (areas.csv `low`)")
    a = ap.parse_args(argv)
    build(a.page, a.fips, a.box, a.low)


if __name__ == "__main__":
    main()
