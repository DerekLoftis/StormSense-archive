import csv, importlib.util, os
from datetime import datetime, timezone

spec = importlib.util.spec_from_file_location(
    "obs_archive", os.path.join(os.path.dirname(__file__), "..", "archiver", "obs_archive.py"))
oa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oa)


def _index(tmp_path):
    d = tmp_path / "obs"
    oa.append_rows(str(d), "days", "2026-12", oa.DAY_FIELDS, [
        {"day": "2026-12-03", "gauges_ok": 105}, {"day": "2026-12-04", "gauges_ok": 97}])
    base = {k: "" for k in oa.STATION_FIELDS}
    oa.append_rows(str(d), "stations", "2026-12", oa.STATION_FIELDS, [
        {**base, "day": "2026-12-03", "station": "SWPT", "readings": 240},
        {**base, "day": "2026-12-03", "station": "CCHV", "readings": 0, "error": "no readings this day"},
        {**base, "day": "2026-12-04", "station": "SWPT", "readings": 0,
         "error": "RuntimeError: coops:8638610: HTTP Error 504: Gateway Timeout"},
        {**base, "day": "2026-12-04", "station": "CBBT", "readings": 240}])
    return str(d)


def test_a_day_a_server_error_left_short_is_archived_again(tmp_path):
    done, retry = oa.read_index_days(_index(tmp_path))
    assert done == {"2026-12-03": 105, "2026-12-04": 97}
    assert retry == {"2026-12-04"}          # a gauge without readings, no server error: not asked again
    now = datetime(2026, 12, 7, 19, tzinfo=timezone.utc)
    since = datetime(2026, 12, 3, tzinfo=timezone.utc)
    todo = [d.strftime("%Y-%m-%d") for d in oa.days_to_archive(done, now, since, retry=retry)]
    assert todo == ["2026-12-04", "2026-12-05", "2026-12-06"]   # 3 Dec is done, 4 Dec asked again


def test_drop_rows_takes_out_only_that_day(tmp_path):
    d = _index(tmp_path)
    oa.drop_rows(d, "stations", "2026-12", "2026-12-04")
    with open(os.path.join(d, "stations_2026-12.csv"), newline="") as f:
        assert [r["day"] for r in csv.DictReader(f)] == ["2026-12-03", "2026-12-03"]
