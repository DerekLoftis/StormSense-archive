"""One StormSense run: read every gauge and every forecast, make StormSense's own forecast, score
the archive, and write both public sites and the run's archive.

    python -m stormsense.build [--latest site/latest] [--ensemble site/ensemble] [--work work]
                               [--rescore-all] [--stations SWPT,JSFV]

  1. NWS flood categories (NWPS), every station's own observations (observe.py: CO-OPS, USGS,
     NWPS, the VIMS THREDDS gauge, FloodVISION, GreenStream; 40 days, no web4)
  2. StormSense's harmonic tide per gauge locked to m30 (tide.py; stored fit or fitted now)
  3. members: P-ETSS, ETSS, STOFS-2D/3D, CBOFS, NWM, NWS official, NHC P-Surge, Tidewatch's 36-hour
     forecast (the one thing read from web4), tide + persistence, and the StormSense model
  4. skill.py scores the archived runs and picks each station's guidance per lead band
  5. the StormSense Latest forecast: m30 tide + the picked guidance's residual (station.primary),
     its cone and flood-stage chances from its own archived errors (uncertainty.py), XHW labels
  6. sites: latest/ (fore72, 7day, 30day) and ensemble/ (ens72, skill/), html + csv + json
  7. archive: work/archive/ensemble_<cycle>.tar.gz (ensemble-YYYY-MM release), the fore72 history
     (stormsense-YYYY-MM release), the cumulative skill scores; work/archive/assets.txt lists them
"""
import argparse
import json
import os
import re
import shutil
import tarfile
import traceback
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import (archive as ARC, charts as C, corrector, flags as FL, members_run as MR, observe, products as P, releases,
               reliability as REL,
               skill as SK, station as STN, stations as S, surge as SURGE, thresholds as THR, tide as TIDE,
               uncertainty as U)

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEDULE = "00:20, 06:20, 12:20 and 18:20 UTC"  # keep in step with the cron-job.org schedule that starts stormsense.yml
LATEST_URL = "https://derekloftis.github.io/StormSense-latest/"
ENSEMBLE_URL = "https://derekloftis.github.io/StormSense-ensemble/"
MAX_OBS_AGE = timedelta(hours=12)
HISTORY = "fore72_history.csv.gz"


def guidance_setting():
    """data/guidance.json: {"mode": "adaptive"} follows the skill pick; {"mode": "override",
    "override": "petss"} forces one guidance everywhere."""
    p = os.path.join(HERE, "data", "guidance.json")
    return json.load(open(p)) if os.path.exists(p) else {"mode": "adaptive"}


def cycle_of(now):
    c = now.replace(minute=0, second=0, microsecond=0)
    return c - timedelta(hours=c.hour % 6)


# --- tide ------------------------------------------------------------------------------------------
def tide_for(st, info, ot, ov, t0, table=None):
    """(tide function on times, m30 ft MLLW or None, description) for one station. table: the station
    table, for a new gauge whose record is too short for a fit of its own (a neighbour's tide is carried
    over to it)."""
    coef, how = None, None
    try:  # a station that is another gauge's record takes that gauge's stored fit
        coef, how = TIDE.load(info.get("alias_of") or st), "stored harmonic fit"
    except FileNotFoundError:
        try:
            coef, how = TIDE.fit_from_obs(st, ot, ov, info["lat_f"] or 37.0), "fitted to this run's 40 days"
        except Exception as e:
            print(f"  {st}: tide fit failed ({e})")
        if coef is None and table is not None:
            got = None
            try:
                got = TIDE.carried_from_neighbour(st, table, ot, ov)
            except Exception as e:
                print(f"  {st}: no tide carried over ({e})")
            if got:
                days = (ot[-1] - ot[0]).total_seconds() / 86400
                coef, how = got[0], (f"carried over from {table[got[1]]['name']} ({got[1]}) and fitted to this gauge's "
                                     f"first {days:.0f} days; its own analysis starts at 29 days")
                print(f"  {st}: tide carried over from {got[1]} ({days:.1f} days of record, {got[2]:.0%} of the tidal variance)")
    if coef is None:
        return None, None, None
    level, used = TIDE.m30(ot, ov, t0)
    shift = None
    if not np.isnan(level) and len(used) >= 10 * 24 * TIDE.M30_DAYS / 2:
        shift = level - float(np.mean(TIDE.predict(coef, list(used))))
    add = shift or 0.0
    return (lambda times: TIDE.predict(coef, list(times)) + add), (level if shift is not None else None), \
        f"StormSense harmonic tide ({how}) locked to m30" if shift is not None else f"StormSense harmonic tide ({how})"


def held(x, floor):
    """x with nothing below floor (NaN kept): a station whose channel holds its own water at low tide."""
    return x if floor is None else np.where(np.isnan(x), x, np.maximum(x, floor))


def hold(cols, prim, lo, hi, floor):
    """The forecasts of a station that follows another gauge, as its own sensor can see them: no level
    below its floor. Where the floor cuts the tide or the forecast, the residual is what is left
    between the two and all of it is surge."""
    cut = (prim["astro_tide"] < floor) | (prim["SSforecast"] < floor)
    for k in ("astro_tide", "SSforecast"):
        prim[k] = held(prim[k], floor)
    prim["residual"] = prim["SSforecast"] - prim["astro_tide"]
    prim["bias"] = np.where(cut, 0.0 * prim["bias"], prim["bias"])
    prim["surge"] = prim["residual"] - prim["bias"]
    for k in cols:
        if k != "observed" and not k.endswith("_surge"):
            cols[k] = held(cols[k], floor)
    return held(lo, floor), held(hi, floor)


# --- the StormSense model member --------------------------------------------------------------------
def stormsense_member(st, grid, t0, cols, surges, notes, rmse, past, truth, tide_fn):
    try:
        out, note = SURGE.forecast(grid, t0, STN.model_cols(cols, surges), cols["astro_tide"], rmse or None)
        if np.isnan(out["stormsense"]).all():
            return
        raw = out["stormsense"].copy()
        info = {"applied": False, "runs": 0}
        if past:
            def predict(g, t, c):
                td = tide_fn(g)
                c2 = dict(c)
                for k in ("petss", "etss"):
                    if f"{k}_surge" in c:
                        c2[k] = td + c[f"{k}_surge"]
                return SURGE.forecast(g, t, c2, td, rmse or None)[0]["stormsense"], td
            coefs, info = corrector.correction_for(st, past, {st: truth}, t0, predict)
            corrector.apply(grid, t0, out, cols["astro_tide"], coefs)
        cols.update(out)
        cols["stormsense_raw"] = raw
        notes["stormsense"] = dict(note, tide="StormSense m30 tide", corrector=info,
                                   run=t0.strftime("%Y-%m-%dT%H:%MZ"), aligned_ft=None)
    except Exception as e:
        print(f"  {st}: stormsense model unavailable ({e})")


# --- uncertainty history ---------------------------------------------------------------------------
def load_history(work, table, now):
    """The fore72 history: the newest fore72_history.csv.gz on the stormsense-YYYY-MM releases, or one
    rebuilt from the archived StormSense Latest builds of the last WINDOW_DAYS."""
    path = os.path.join(work, HISTORY)
    try:
        url = releases.newest_asset("stormsense-", HISTORY, (releases.PRIVATE,))
        if url:
            releases.download(url, path)
            h = U.read(path)
            print(f"fore72 history: {h['cycle'].nunique()} runs")
            return h
    except Exception as e:
        print(f"fore72 history unavailable ({e})")
    rows = []
    try:
        since = now - timedelta(days=U.WINDOW_DAYS + 3)
        for tag, assets in releases.assets("stormsense-", (releases.PRIVATE,)).items():
            for name, url in assets.items():
                if name.startswith("stormsense_") and name.endswith(".tar.xz"):
                    try:
                        t = datetime.strptime(name[11:-7], "%Y-%m-%dT%H%MZ").replace(tzinfo=timezone.utc)
                    except ValueError:
                        continue
                    if t < since:
                        continue
                    p = releases.download(url, os.path.join(work, "latest_runs", name))
                    rows += U.bootstrap_rows(p, table)
    except Exception as e:
        print(f"fore72 history bootstrap failed ({e})")
    h = U.append(U.read(None), rows)
    print(f"fore72 history rebuilt from the archived builds: {h['cycle'].nunique() if len(h) else 0} runs")
    return h


def cone_and_chances(model, lead, prim, cols, levels):
    fc = prim["SSforecast"]
    if model is not None and model.ok:
        lo, hi = model.cone(lead, fc)
        lo, hi = np.where(np.abs(lead) < 0.01, fc, lo), np.where(np.abs(lead) < 0.01, fc, hi)
        ch = {k: model.chance(lead, fc, v) for k, v in levels.items()}
        d = model.describe()
        label = (f"10%–90% of StormSense's own past errors at this lead time ({d['trajectories']} forecasts, "
                 f"{d['own']} at this station, last {d['window_days']} days)")
        return lo, hi, label, {k: v for k, v in ch.items() if v is not None}
    fut = lead >= 0
    if "petss_p10" in cols and "petss" in cols:  # P-ETSS's spread around our forecast until there is a record
        lo = np.where(fut, fc - np.nan_to_num(cols["petss"] - cols["petss_p10"]), np.nan)
        hi = np.where(fut, fc + np.nan_to_num(cols["petss_p90"] - cols["petss"]), np.nan)
        return lo, hi, "P-ETSS 10%–90% spread (too few verified StormSense forecasts yet)", {}
    s = SURGE.Z90 * (SURGE.SIGMA0 + SURGE.SIGMA_SLOPE * np.clip(lead, 0, None))
    return (np.where(fut, fc - s, np.nan), np.where(fut, fc + s, np.nan),
            "an error growing with lead time (too few verified StormSense forecasts yet)", {})


def guidance_line(used, pick_doc, setting):
    parts = ", ".join(f"{STN.NAMES.get(used.get(b), used.get(b) or 'persistence')} {b} h" for b, _, _ in STN.BANDS)
    if setting.get("mode") == "override":
        why = f"fixed {STN.NAMES.get(setting.get('override'), setting.get('override'))} override"
    elif pick_doc and pick_doc.get("ready_stations"):
        why = "adaptive pick by recent skill"
    else:
        why = "adaptive pick: P-ETSS until a week of skill history exists"
    return f"Forecast guidance: {parts} ({why}) on the StormSense m30 tide"


# --- index pages -------------------------------------------------------------------------------------
STYLE = """body{font-family:Arial,'Liberation Sans',sans-serif;margin:0 auto;padding:16px;max-width:1100px;color:#1b2533;background:#fff}
header img{width:min(520px,100%);height:auto;display:block}
h1{font-size:1.5rem;margin:12px 0 4px;color:#14285a}
p,li{margin:6px 0;line-height:1.45}
.disc{color:#555;font-size:.92rem}
.wrap{overflow-x:auto;margin-top:14px}
table{border-collapse:collapse;font-size:.92rem}
th,td{border:1px solid #d5dbe3;padding:4px 8px;text-align:left;white-space:nowrap}
thead th{background:#eef6fa;text-align:center}
.code{font-family:ui-monospace,monospace;font-weight:normal;color:#555}
a{color:#0d6e8a}
td.small{font-size:5pt;line-height:1.25;white-space:normal;width:18em;min-width:18em;max-width:18em}
td.small.src{overflow-wrap:anywhere}
tr.sec th{background:#14285a;color:#fff;text-align:left;font-size:.95rem}
tr.empty th,tr.empty td{color:#8a96a3;background:#f7f9fb}
td.num{text-align:right;color:#555}"""
DISC = ('<p class="disc">Disclaimer: StormSense&trade; Predictive Plots are computer-generated operational storm tide '
        'forecasts; the user assumes any and all risk.</p>')


def index_order(stations):
    """The index pages' station groups in the Tidewatch Latest index's order (data/index_order.json):
    [(group title, [(station id, source or None, Tidewatch's name), ...]), ...]. A station of `stations` that the
    file does not list goes at the end under "Other Tide Gauges"."""
    doc = json.load(open(os.path.join(os.path.dirname(__file__), "data", "index_order.json")))
    groups, seen = [], set()
    notes = doc.get("notes", {})
    for g in doc["groups"]:
        rows = [(s["id"], s.get("source"), notes.get(s["id"], s.get("tidewatch_name", ""))) for s in g["stations"]]
        seen.update(r[0] for r in rows)
        groups.append((g["title"], rows))
    rest = [(st, None, "") for st in sorted(stations) if st not in seen]
    if rest:
        groups.append(("Other Tide Gauges", rest))
    return groups


def index_rows(table, have, ncols, cells, name_class="small"):
    """Table rows in Tidewatch's order: a heading row per group, a row per station; a station StormSense does not
    publish this update keeps an empty row in its place. `cells(st)` gives the cells after the name."""
    import html as H
    former = {}
    try:
        for old, new in json.load(open(os.path.join(os.path.dirname(__file__), "data", "renamed.json")))["ids"].items():
            former[new] = f"{former[new]}, {old}" if new in former else old
    except (OSError, KeyError, ValueError):
        pass
    out, n = [], 0
    for title, rows in index_order(have):
        out.append(f'<tr class="sec"><th colspan="{ncols + 4}">{H.escape(title)}</th></tr>')
        for k, (st, src, tw_name) in enumerate(rows, 1):
            n += 1
            num = f'<td class="num">{n}</td><td class="num">{k}</td>'
            name = table[st]["name"] if st in table else (re.sub(r"^\([^)]+\) ", "", tw_name) or st)
            name = H.escape(f"({src}) {name}" if src else name)
            sid = st + (f' <span class="code">({former[st]})</span>' if st in former else "")
            if FL.active(st):       # a flagged sensor (data/flagged.json): its charts carry the warning too
                name += (f' <span title="{H.escape(FL.MESSAGE)}" style="background:#000;color:#fff;border-radius:3px;'
                         'padding:0 5px;font-size:11px;font-weight:bold">Flagged</span>')
            if st in have:
                out.append(f"<tr>{num}<th>{sid}</th>{name_cell(name, name_class)}{cells(st)}</tr>")
            else:
                out.append(f'<tr class="empty">{num}<th>{sid}</th>{name_cell(name, name_class)}' + "<td></td>" * ncols + "</tr>")
    return out


def name_cell(name, cls):
    return f'<td class="{cls}">{name}</td>' if cls else f"<td>{name}</td>"


def links(site, prod, st, datum):
    out = []
    for ext, lab in (("html", "chart"), ("csv", "csv"), ("json", "json")):
        if os.path.exists(os.path.join(site, prod, f"{st}_{prod}_{datum}.{ext}")):
            out.append(f'<a href="{prod}/{st}_{prod}_{datum}.{ext}">{lab}</a>')
    return " ".join(out)


def latest_index(site, table, built, missing, thr, updated):
    import html as H
    prods = (("fore72", "72-hour forecast"), ("7day", "7-day observations"), ("30day", "30-day observations"))
    head1 = "".join(f'<th colspan="2">{lab}<br><span class="code">{p}</span></th>' for p, lab in prods)
    head2 = "".join("<th>MLLW</th><th>NAVD88</th>" for _ in prods)
    def row_cells(st):
        cells = "".join(f"<td>{links(site, p, st, d)}</td>" for p, _ in prods for d in ("MLLW", "NAVD"))
        t = thr.get(st)
        nws = f'<a href="https://water.noaa.gov/gauges/{t["lid"]}">{t["lid"]}</a>' if t and t.get("lid") else ""
        if t and t.get("estimated"):
            what = ", ".join(k.title() for k in t["estimated"])
            nws += (" " if nws else "") + f'<span title="Estimated {H.escape(what)}">Est.</span>'
        src = H.escape(built[st])
        src = f'<td class="small src">{src}</td>' if len(built[st]) > 20 else f"<td>{src}</td>"
        return f"{cells}<td>{nws}</td>{src}"
    rows = index_rows(table, built, 2 * len(prods) + 2, row_cells)
    miss = "".join(f"<li>{st} ({H.escape(table[st]['name'])}): {H.escape(why)}</li>" for st, why in sorted(missing.items()))
    meta = "; ".join(f'{p}: MLLW <a href="metadata/stormsense-metadata-for-{p}-csv-data.pdf">PDF</a> '
                     f'<a href="metadata/stormsense-metadata-for-{p}-csv-data.json">JSON</a>, NAVD88 '
                     f'<a href="metadata/stormsense-metadata-for-{p}-csv-data-NAVD.pdf">PDF</a> '
                     f'<a href="metadata/stormsense-metadata-for-{p}-csv-data-NAVD.json">JSON</a>' for p, _ in prods)
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>StormSense Latest</title><style>{STYLE}</style></head>
<body><header><img src="stormsense_logo.png" alt="StormSense: Forecasting Flooding from Storm Surge, Rain, &amp; Tides"></header>
<h1>StormSense Latest Forecasts and Sensor Observations</h1>
<p>Updated every 6 hours; updated {updated}. Links maintain the same address and are overwritten upon each update at about {SCHEDULE}.</p>
{DISC}
<p class="disc">Observations come straight from each gauge's operator: NOAA CO-OPS, USGS, the NWS National Water Prediction
Service, the VIMS THREDDS server, FloodVISION and GreenStream. The astronomical tide is StormSense's own harmonic tide for
each gauge, locked to the 30-day mean water level (m30, the teal line on the 72-hour forecasts). The forecast adds to that
tide the storm surge of the guidance with the best recent skill at the station and lead time (see the
<a href="{ENSEMBLE_URL}skill/">skill page</a>), starting from the residual the gauge shows now; each chart names its guidance
below the disclaimer. The shaded cone is the 10%&ndash;90% range of StormSense's own past errors at each lead time.</p>
<p class="disc">NAVD88 charts show the NWS flood categories (Action, Minor, Moderate, Major) with the chance of reaching each
within 72 hours in parentheses, and the MLLW line; a category labeled "Est." is StormSense's estimate where NWS has set
none (from the nearest NWS tide gauges' heights above MHHW and the first roads and buildings the elevation data floods
near the gauge; flood_levels_estimated in the JSON) and the MLLW line, and always reach from the MLLW line to the Action line.
MLLW charts show the tidal datums and run from LAT to HAT; HAT+1, HAT+2 ... ft (to HAT+10) are added only when the water plotted
reaches them, and LAT-1 ... LAT-5 ft only when it falls below LAT, so a line the water stays well under is left off. Forecast high waters within 0.5 ft of
Action stage (NAVD88 charts) or above HAT (MLLW charts) are labeled XHW. Click a line's label to hide or show it.</p>
<p class="disc">Field descriptions for the CSV and JSON downloads: {meta}.</p>
<p class="disc">Stations are listed in the order and groups of the <a href="https://derekloftis.github.io/tidewatch_latest/">Tidewatch
pages</a>, former ids in gray; a gray row is a station without a chart this update. # counts every row, No. the rows
in each group. "Est." in the NWS gauge column means StormSense estimates that gauge's flood categories (point at it to see which).</p>
<div class="wrap"><table><thead><tr><th rowspan="2">#</th><th rowspan="2">No.</th><th rowspan="2">Station</th><th rowspan="2">Name</th>{head1}<th rowspan="2">NWS gauge</th><th rowspan="2">Observations</th></tr>
<tr>{head2}</tr></thead><tbody>
{chr(10).join(rows)}
</tbody></table></div>
<p class="disc">Stations without a chart this update:</p><ul class="disc">{miss or '<li>none</li>'}</ul>
</body></html>
"""
    open(os.path.join(site, "index.html"), "w").write(page)


def ensemble_index(site, table, summary, runs, updated):
    import html as H
    rows = index_rows(table, summary, 3, lambda st: "".join(
        f"<td>{links(site, 'ens72', st, d)}</td>" for d in ("MLLW", "NAVD")) + f"<td>{len(summary[st]['members'])}</td>", name_class="")
    run_list = "".join(f"<li>{H.escape(STN.MEMBERS[k][0])}: {v or 'unavailable'}</li>" for k, v in runs.items() if k in STN.MEMBERS)
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>StormSense Ensemble</title><style>{STYLE}</style></head>
<body><header><img src="stormsense_logo.png" alt="StormSense"></header>
<h1>StormSense Ensemble Forecasts</h1>
<p>Every available 72-hour storm tide forecast for each sensor on one chart, updated every 6 hours (updated {updated};
about {SCHEDULE}), with each forecast's skill tables under the chart. Links keep the same address and are overwritten on
each update; each run is also archived.</p>
{DISC}
<p class="disc">Model guidance (P-ETSS, STOFS-2D, STOFS-3D, CBOFS, NWM, ETSS, P-Surge) is lined up with each gauge: the median
difference from the observations over the last 24 hours is added to the whole run, removing datum offsets and standing
bias. The official NWS and VIMS Tidewatch forecasts are shown as issued. Tide + persistence is StormSense's m30 tide plus the
last 3 hours' residual, fading over a day: the baseline a forecast should beat. The StormSense model blends the members'
surges by their recent skill and corrects the blend by its own recent errors at the gauge; the dashed red line is the
published StormSense Latest forecast. Click a legend entry to hide or show it.</p>
<p class="disc"><a href="skill/">Skill of each forecast</a> against the observations that came in after it, over all stations,
and which guidance drives the StormSense Latest forecast at each station.</p>
<p class="disc">Newest runs used (UTC):</p><ul class="disc">{run_list}</ul>
<p class="disc">Stations are listed in the order and groups of the <a href="https://derekloftis.github.io/tidewatch_latest/">Tidewatch
pages</a>, former ids in gray; a gray row is a station without a chart this update.</p>
<div class="wrap"><table><thead><tr><th>#</th><th>No.</th><th>Station</th><th>Name</th><th>MLLW</th><th>NAVD88</th><th>Forecasts</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody></table></div></body></html>
"""
    open(os.path.join(site, "index.html"), "w").write(page)


# --- main --------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--latest", default="site/latest")
    ap.add_argument("--ensemble", default="site/ensemble")
    ap.add_argument("--work", default="work")
    ap.add_argument("--stations", default="")
    ap.add_argument("--rescore-all", action="store_true")
    ap.add_argument("--no-skill", action="store_true", help="skip scoring the archive (testing)")
    ap.add_argument("--now", default="", help="run as of this UTC time, e.g. 2026-10-27T00:20 (testing)")
    a = ap.parse_args(argv)
    now = (datetime.strptime(a.now, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc) if a.now
           else datetime.now(timezone.utc))
    updated = now.strftime("%Y-%m-%d %H:%M UTC")
    cyc = cycle_of(now)
    for d in (a.latest, a.ensemble):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    os.makedirs(a.work, exist_ok=True)
    table = S.load()
    every = table  # the whole table: a new gauge's neighbours are looked for among all stations
    if a.stations:
        keep = set(a.stations.split(","))
        table = {st: r for st, r in table.items()
                 if st in keep or st in {table[x][k] for x in keep if x in table for k in ("alias_of", "follows")}}
    navd = {st: r["navd88"] for st, r in table.items()}

    # 1 thresholds and observations
    thr = THR.build(table)
    json.dump(thr, open(os.path.join(a.latest, "thresholds.json"), "w"), indent=1, sort_keys=True)
    levels = {st: e.get("mllw", {}) for st, e in thr.items()}
    estimated = {st: set(e.get("estimated") or ()) for st, e in thr.items()}
    # flood scoring stays on the categories NWS itself sets
    levels_nws = {st: {k: v for k, v in lv.items() if k not in estimated[st]} for st, lv in levels.items()}
    levels_nws = {st: lv for st, lv in levels_nws.items() if lv}
    spikes = {}   # the readings the spike check took out, per station (the 7day/30day spike_ft column)
    obs, used_src, obs_err = observe.gather(table, now, spikes=spikes)
    print(f"observations: {len(obs)} stations; none at {len(obs_err)}")
    for st, e in sorted(obs_err.items()):
        print(f"  {st}: {e}")

    # sensor reliability (reliability.py): this run's neighbor check carries data/flagged_auto.json forward
    # before any chart is drawn, so a flag it starts is on this run's charts and maps
    try:
        rel = REL.check(obs, now, table)
        REL.update(rel, now)
        REL.report(rel, now, os.path.join(a.latest, "reliability.json"))
        for r in rel:
            if r["verdict"] in ("anomalous", "departs"):
                print(f"reliability: {r['station']} {r['verdict']} (S {r['N']:.2f} against {r['neighbor']}; "
                      f"{', '.join(r.get('faults') or []) or 'no fault signature'})")
        print(f"reliability: flagged now {FL.stations(now)}")
    except Exception:
        traceback.print_exc()

    # 2 members
    nws_off = {}
    for st, e in thr.items():
        d, r = e.get("datum"), table[st]
        if not r.get("nws_lid") and not r.get("alias_of"):
            continue
        nws_off[st] = 0.0 if d == "MLLW" else (r["navd88"] if d == "NAVD88" else r["stage_to_mllw"])
    nws_off = {st: v for st, v in nws_off.items() if v is not None}
    pet_cycle, pet = MR.petss_points(now, table)
    etss_cycle, etss = MR.etss_surge(now, table)
    raw = MR.raw_members(now, table, nws_off)
    tw = MR.tidewatch(table)

    # 3 skill and the pick
    truth = {st: pd.Series(v, index=pd.DatetimeIndex(t)) for st, (t, v) in obs.items()}
    pick_doc, rec = None, pd.DataFrame(columns=SK.REC_COLS)
    frec = pd.DataFrame()
    if not a.no_skill:
        try:
            pick_doc, rec, frec = SK.run(os.path.join(a.ensemble, "skill"), os.path.join(a.work, "skill"),
                                         pd.Timestamp(now), truth, levels_nws, navd, rescore_all=a.rescore_all)
        except Exception:
            traceback.print_exc()
    setting = guidance_setting()
    rmse = {}
    for _, r in rec[rec["band"].isin(SK.PICK_BANDS)].iterrows():
        rmse.setdefault(r["station"], {}).setdefault(r["member"], {})[r["band"]] = r["rmse_ew"]

    # 4 past runs for the corrector, the fore72 history for the cone
    past = None
    try:
        paths = ARC.download_recent(os.path.join(a.work, "past_runs"), now)
        past = ARC.read_runs(paths, navd)
        print(f"corrector: {len(past)} archived runs")
    except Exception as e:
        print(f"corrector: no archived runs ({e})")
    hist = load_history(a.work, table, now)
    trajs = U.trajectories(hist, obs, now) if len(hist) else []
    print(f"uncertainty: {len(trajs)} verified forecasts")

    # 5 stations
    built, missing, summary, new_hist, raw_dump = {}, {}, {}, [], {}
    latest_meta = {}
    for st, info in sorted(table.items()):
        if st not in obs:
            missing[st] = obs_err.get(st, "no observations")
            continue
        # a station that follows another gauge is modelled on that gauge's record (in ft above MLLW the
        # two read the same numbers) and published with its own readings and nothing below its floor
        follow, floor = info.get("follows"), info.get("floor")
        if follow and follow not in obs:
            missing[st] = f"no observations at {follow}, the gauge it follows"
            continue
        own = obs[st]
        ot, ov = obs[follow] if follow else own
        # a flagged sensor (data/flagged.json; Derek 2026-12-06): its readings inside the flag do not steer the
        # forecast. It is built as if the gauge were out, from its tide and the guidance, starting at the run's time;
        # its 7day/30day charts still show what it reads, under the flag's banner
        flagged = FL.active(follow or st, now)
        t_start = None
        if flagged:
            keep = ~FL.flagged_at(follow or st, ot)
            ot, ov = ot[keep], ov[keep]
            if not len(ot):
                missing[st] = "sensor flagged and no readings from before its flag in the last 40 days"
                continue
            t_start = now - timedelta(minutes=now.minute % 6, seconds=now.second, microseconds=now.microsecond)
            print(f"  {st}: sensor flagged since {flagged['since']:%Y-%m-%d %H:%MZ}; forecast from tide and guidance only")
        elif now - ot[-1] > MAX_OBS_AGE:
            missing[st] = f"no observations since {ot[-1]:%Y-%m-%d %H:%MZ}"
            continue
        try:
            t0 = t_start or ot[-1]
            tide_fn, m30, tide_note = tide_for(follow or st, table[follow] if follow else info, ot, ov, t0, every)
            if tide_fn is None:
                missing[st] = "under 29 days of observations for a tide fit"
                continue
            if follow:
                m30 = None  # the followed gauge's mean level lies below this station's floor
            key = info["alias_of"] or follow or st
            raw_st = {k: (run, by[key]) for k, (run, by) in raw.items() if key in by}
            es = (etss_cycle, etss[key]) if key in etss else None
            t0, grid, cols, surges, notes = STN.build((ot, ov), tide_fn, raw_st, pet.get(key), pet_cycle, es, tw.get(st),
                                                      t0=t_start)
            if flagged:      # its latest readings, drawn in light gray on the charts but not used (Derek, 2026-12-07)
                cols["observed_flagged"] = STN.on_grid(own, grid, STN.obs_gap(own, t0))
                cols["observed_flagged"][grid > t0] = np.nan
            truth_st = {t: v for t, v in zip(ot, ov)}
            model_st = follow or st  # whose archived runs and scores the model member and the pick learn from
            stormsense_member(model_st, grid, t0, cols, surges, notes, rmse.get(model_st), past, truth_st, tide_fn)
            picks = {}
            if setting.get("mode") == "override":
                picks = {b: setting.get("override", "petss") for b, _, _ in STN.BANDS}
            elif pick_doc:
                picks = {b: v["member"] for b, v in pick_doc["stations"].get(model_st, {}).items()}
            prim, used, r0 = STN.primary(grid, t0, cols, surges, picks)
            lead = STN.lead_h(grid, t0)
            model = U.Model(trajs, st, now) if trajs else None
            lo, hi, cone_label, chances = cone_and_chances(model, lead, prim, cols, levels.get(st, {}))
            tide_pub = tide_fn
            if follow:
                lo, hi = hold(cols, prim, lo, hi, floor)
                cols["observed"] = STN.on_grid(own, grid, STN.obs_gap(own, t0))
                cols["observed"][grid > t0] = np.nan
                tide_pub = lambda times: held(tide_fn(times), floor)  # noqa: E731
                tide_note = (f"the tide of {table[follow]['name']} ({follow}), which this gauge follows above "
                             f"{floor - info['navd88']:.2f} ft NAVD88, the level its channel holds at low tide ({tide_note})")
            cols["primary"], cols["primary_p10"], cols["primary_p90"] = prim["SSforecast"], lo, hi
            for k in ("petss", "etss"):
                if k in surges:
                    cols[f"{k}_surge"] = surges[k]
            guide = guidance_line(used, pick_doc, setting)
            src = (f"StormSense Latest: {tide_note} plus the residual of "
                   + ", ".join(f"{STN.NAMES.get(used.get(b), used.get(b) or 'persistence')} for {b} h" for b, _, _ in STN.BANDS)
                   + (", with no handover: the sensor is flagged and its readings are not used" if flagged
                      else ", handed over from the gauge's current residual"))
            d = S.datums(st)
            obs_src = used_src.get(st, "")
            xhw = P.fore72(a.latest, st, info, d, grid, t0, cols, prim, (lo, hi, cone_label), chances, m30,
                           levels.get(st, {}), guide, src, updated, estimated=estimated.get(st, set()),
                           extra={"observations": obs_src, "tide": tide_note, "guidance_by_band_h": used})
            for prod, days in (("7day", 7), ("30day", 30)):
                P.hindcast(a.latest, prod, days, st, info, d, own, tide_pub, levels.get(st, {}), updated,
                           f"{obs_src}; astronomical tide: {tide_note}", estimated=estimated.get(st, set()),
                           spikes=spikes.get(st))
            tabs = SK.tables(rec, frec, st) if len(rec) else None
            P.ens72(a.ensemble, st, info, d, grid, t0, cols, notes, levels.get(st, {}), tabs, updated,
                    estimated=estimated.get(st, set()))
            new_hist += U.rows_for(f"{cyc:%Y-%m-%dT%HZ}", st, grid, t0, prim["SSforecast"])
            built[st] = obs_src
            summary[st] = {"t0": P.iso(t0), "members": notes, "observations": obs_src, "tide": tide_note,
                           **({"follows": follow} if follow else {}),
                           "m30_ft": None if m30 is None else round(m30, 3), "guidance": used,
                           "chances": {k: round(v, 3) for k, v in chances.items()}, "xhw": xhw}
            latest_meta[st] = {"guidance": guide, "observations": obs_src, "chances": summary[st]["chances"]}
            raw_dump[st] = {k: {"t": [P.iso(t) for t in v[1][0]], "v": [round(float(x), 3) for x in v[1][1]],
                                "datum": v[1][2]} for k, v in raw_st.items()}
            print(f"  {st}: {len(notes)} members; guidance {used}; cone {'own errors' if cone_label.startswith('10%') else 'fallback'}")
        except Exception:
            traceback.print_exc()
            missing[st] = "build failed (see build_log.txt)"

    # 6 sites
    runs = {k: (r.strftime("%Y-%m-%dT%H:%MZ") if r else None) for k, (r, _) in raw.items()}
    runs["petss"] = pet_cycle.strftime("%Y-%m-%dT%HZ") if pet_cycle else None
    runs["etss"] = etss_cycle.strftime("%Y-%m-%dT%HZ") if etss_cycle else None
    for site in (a.latest, a.ensemble):
        C.copy_jslib(site)
        open(os.path.join(site, ".nojekyll"), "w").close()
    shutil.copytree(os.path.join(HERE, "data", "metadata"), os.path.join(a.latest, "metadata"), dirs_exist_ok=True)
    latest_index(a.latest, table, built, missing, thr, updated)
    ensemble_index(a.ensemble, table, summary, runs, updated)
    json.dump({"updated": updated, "cycle": f"{cyc:%Y-%m-%dT%HZ}", "obs_basis": "stormsense", "runs": runs,
               "guidance_setting": setting, "stations": latest_meta, "missing": missing},
              open(os.path.join(a.latest, "latest.json"), "w"), indent=1)
    json.dump({"updated": updated, "cycle": f"{cyc:%Y-%m-%dT%HZ}", "obs_basis": "stormsense", "runs": runs,
               "stations": summary, "missing": missing},
              open(os.path.join(a.ensemble, "latest.json"), "w"), indent=1, default=str)

    # 7 archive
    arc = os.path.join(a.work, "archive")
    os.makedirs(arc, exist_ok=True)
    assets = []
    json.dump({"updated": updated, "runs": runs, "series": raw_dump},
              open(os.path.join(a.work, "members_native.json"), "w"), separators=(",", ":"))
    tar = os.path.join(arc, f"ensemble_{cyc:%Y-%m-%dT%HZ}.tar.gz")
    with tarfile.open(tar, "w:gz") as t:
        t.add(os.path.join(a.ensemble, "latest.json"), "latest.json")
        t.add(os.path.join(a.work, "members_native.json"), "members_native.json")
        for n in sorted(os.listdir(os.path.join(a.ensemble, "ens72"))) if os.path.isdir(os.path.join(a.ensemble, "ens72")) else []:
            if n.endswith((".csv", ".json")):
                t.add(os.path.join(a.ensemble, "ens72", n), f"ens72/{n}")
        sk = os.path.join(a.ensemble, "skill")
        if os.path.isdir(sk):
            t.add(sk, "skill")
    assets.append((f"ensemble-{cyc:%Y-%m}", tar))
    for n in ("skill_scores.csv.gz", "flood_scores.csv.gz", "skill_runs.csv"):
        p = os.path.join(a.work, "skill", n)
        if os.path.exists(p):
            assets.append((f"ensemble-{cyc:%Y-%m}", p))
    # outside links to a renamed station's former file names keep working (stations.former_files)
    n = sum(S.former_files(d) for d in (a.latest, a.ensemble))
    if n:
        print(f"former names: {n} files written under the ids renamed on 2026-11-29")
    hist = U.append(hist, new_hist)
    hp = os.path.join(arc, HISTORY)
    U.write(hist, hp)
    assets.append((f"stormsense-{cyc:%Y-%m}", hp))
    with open(os.path.join(arc, "assets.txt"), "w") as f:
        for tag, p in assets:
            f.write(f"{tag} {os.path.abspath(p)}\n")
    print(f"built {len(built)} stations; missing {len(missing)}; archive {os.path.basename(tar)} "
          f"({os.path.getsize(tar) // 1024} KB)")
    return 0 if built else 1


if __name__ == "__main__":
    raise SystemExit(main())
