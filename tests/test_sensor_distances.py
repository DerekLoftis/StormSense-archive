import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import sensor_distances as sd  # noqa: E402


def test_geodesic_matches_known_distance():
    # Sewells Point to Chesapeake Bay Bridge Tunnel, about 23.8 km on WGS84
    km = sd.geodesic_m(36.946667, -76.33, 37.03291, -76.08325) / 1000
    assert 23.5 < km < 24.0


def test_gabriel_links_nearest_and_skips_shadowed_pair():
    pts = [{"lat": 37.0, "lon": -76.0}, {"lat": 37.01, "lon": -75.9}, {"lat": 37.0, "lon": -75.8}, {"lat": 37.5, "lon": -75.9}]
    links = sorted(sd.gabriel(pts))
    assert (0, 1) in links and (1, 2) in links
    assert (0, 2) not in links          # the middle point lies inside the long pair's circle


def test_build(tmp_path):
    sd.main(["--out", str(tmp_path)])
    st = json.load(open(tmp_path / "stations.geojson"))["features"]
    ln = json.load(open(tmp_path / "links.geojson"))["features"]
    labels = [f["properties"]["label"] for f in st]
    assert len(labels) == len(set(labels))
    assert "SWPT" in labels and "CRSM / USAR" in labels and "VIMS" in labels
    assert not any(sd.RETIRED.match(i) for f in st for i in f["properties"]["ids"].split())
    assert {f["properties"]["kind"] for f in ln} == {"tidal", "non-tidal"}
    # every sensor has at least one link
    for f in st:
        assert f["properties"]["links"] >= 1, f["properties"]["label"]
