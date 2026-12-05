"""The run's reader of GreenStream's dashboard (stormsense/gsdash.py) against a stand-in page that draws its chart
the way the dashboard does (an ApexCharts instance `stageChart`, a Filter panel with two date fields and OK)."""
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from stormsense import gsdash, obs

NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)


def stand_in(start_days=45):
    """The page: its last 7 days at first, from the chosen start date once OK is pressed (values as strings)."""
    return """<!doctype html><html><body>
<div class="drawer"><input type="radio" name="filter" value="7"><input type="date" name="DateField">
<input type="date" name="DateField"><div>OK</div><div>Cancel</div></div>
<script>
const now = %d, first = now - %d * 86400000;
const pts = (a) => { const out = []; for (let x = now; x >= Math.max(a, first); x -= 720000)
  out.push({x: x, y: (Math.sin(x / 3.6e6 / 12.42 * 2 * Math.PI)).toFixed(2)}); out.push({x: now - 360000, y: null}); return out; };
const chart = {id: 'stageChart', chart: {w: {config: {series: []}}}};
window.Apex = {_chartInstances: []};
setTimeout(() => { chart.chart.w.config.series = [{name: 'stage', data: pts(now - 7 * 86400000)}];
  window.Apex._chartInstances.push(chart); }, 300);
const ok = document.querySelectorAll('.drawer div')[0];
ok.addEventListener('click', () => { const s = document.querySelectorAll('input[type=date]')[0].value;
  setTimeout(() => { chart.chart.w.config.series = [{name: 'stage', data: pts(Date.parse(s + 'T00:00:00Z'))}]; }, 300); });
</script></body></html>""" % (int(NOW.timestamp() * 1000), start_days)


@pytest.fixture
def board(monkeypatch):
    pw = pytest.importorskip("playwright.sync_api")
    exe = os.environ.get("STORMSENSE_CHROMIUM") or ("/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else "")
    if exe:
        monkeypatch.setenv("STORMSENSE_CHROMIUM", exe)
    real = pw.sync_playwright

    class Routed:
        """sync_playwright, with every page of the dashboard answered by the stand-in."""
        def __enter__(self):
            self.cm = real()
            p = self.cm.__enter__()
            launch = p.chromium.launch

            def routed_launch(**kw):
                b = launch(**kw)
                new_page = b.new_page

                def page(**k):
                    pg = new_page(**k)
                    pg.route("https://dashboard.greenstream.cloud/**",
                             lambda r: r.fulfill(status=200, content_type="text/html", body=stand_in()))
                    return pg
                b.new_page = page
                return b
            p.chromium.launch = routed_launch
            return p

        def __exit__(self, *a):
            return self.cm.__exit__(*a)
    monkeypatch.setattr(pw, "sync_playwright", lambda: Routed())
    gsdash._state["records"].clear()
    try:
        with real() as p:
            p.chromium.launch(executable_path=exe or None).close()
    except Exception as e:
        pytest.skip(f"no Chromium for Playwright: {e}")
    return gsdash


def test_points_drop_empty_values():
    pts = gsdash.points([[1795000000000, "0.41"], [1795000720000, None], [1795001440000, "x"], [1795002160000, -1.2]])
    assert list(pts.values()) == [0.41, -1.2]
    assert min(pts) == datetime(2026, 11, 18, 11, 6, 40, tzinfo=timezone.utc)


def test_site_id():
    assert gsdash.site_id("SITE#abc") == "abc" and gsdash.site_id("abc") == "abc"


def test_reads_beyond_the_pages_week(board):
    a = NOW - timedelta(days=40)
    board.prefetch(["SITE#d3906d8a"], a, NOW)
    t, v = board.record("d3906d8a", a, NOW)
    assert t[0] <= a + timedelta(hours=1) and t[-1] == NOW
    assert len(t) > 40 * 24 * 4 and np.all(np.abs(v) <= 1.0)


def test_obs_source_goes_to_mllw(board):
    a = NOW - timedelta(days=2)
    info = {"chain": [("gsdash", "d3906d8a")], "navd88": 1.651, "note": ""}
    t, v = obs.fetch_raw("PRLL", a, NOW, info)
    _, raw = board.record("d3906d8a", a, NOW)
    assert np.allclose(v, raw + 1.651)


def test_stations_csv_names_the_dashboard_sites():
    table = obs.stations()
    assert table["CRAM"]["chain"][0] == ("gsdash", "2d4b9e98-b49a-4785-9762-e06698a64abc")
    assert table["PRLL"]["chain"][0] == ("gsdash", "d3906d8a-46a1-423b-8e12-dc37022b8cef")
