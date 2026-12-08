"""Read back the gauge records a hindcast needs from the sources a Claude session cannot reach, on GitHub Actions
(.github/workflows/hindcast-obs.yml):

    vdem      the sensors on VDEM's map (WebSocket feed), their whole record back to --start
    nwps      NWPS keeps a gauge's stages for 30 days; older ones come from the Iowa Environmental Mesonet's
              archive of the NWS hydrograph (HML) products, the same stages as NWPS showed
    thredds   the VIMS radar gauge at Back River
    gsdash    the VIMS sensors on GreenStream's dashboard

    python tools/hindcast_obs.py --start 2026-07-20 --end 2026-10-24 --out obs [--stations HRBT,WCKV]

Writes obs/<ST>.csv (date_time_z, water_level_ft_mllw; quality-controlled, on the six-minute clock, as the run
reads its gauges) for every station whose first source is one of these, and obs/report.csv. CO-OPS, USGS and the
FloodVISION/GreenStream archives answer a session directly and are not read here.
"""
import argparse
import csv
import io
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stormsense import obs, stations as S  # noqa: E402

IEM = ("https://mesonet.agron.iastate.edu/cgi-bin/request/hml.py?station={lid}&kind=obs&tz=UTC"
       "&sts={a:%Y-%m-%dT%H:%MZ}&ets={b:%Y-%m-%dT%H:%MZ}&fmt=csv")
HERE = ("vdem", "nwps", "thredds", "gsdash")


def iem(lid, a, b):
    """(times, stage ft) of one NWS gauge from the archived HML products."""
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(IEM.format(lid=lid, a=a, b=b),
                                                               headers={"User-Agent": "StormSense (VIMS)"}), timeout=300) as r:
                text = r.read().decode("utf-8", "replace")
            break
        except Exception:
            if i == 2:
                raise
            time.sleep(10)
    pts = {}
    for r in list(csv.reader(io.StringIO(text)))[1:]:
        if len(r) > 2 and r[2] not in ("", "None", "M"):
            try:
                pts[datetime.strptime(r[1], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)] = float(r[2])
            except ValueError:
                continue
    t = np.array(sorted(pts))
    return t, np.array([pts[x] for x in t])


def vdem_records(sensors, a, b, wait=150, shorter=(75, 60)):
    """The map's record of each sensor back to a, one sensor at a time over two lines. The feed only counts hours
    back from now and does not answer for a busy sensor's whole summer however long it is given (Dec 2026: 18 of
    33 sensors, 15 minutes each), so a sensor that fails is asked again for the last `shorter` days: a record that
    starts later is still a record."""
    import asyncio
    from stormsense import vdem
    days = (datetime.now(timezone.utc) - a).total_seconds() / 86400 + 0.1
    spans = [days] + [d for d in shorter if d < days]
    sids = [vdem.site_id(s) for s in sensors]

    async def read():
        first = vdem.Line(vdem.feed_url(), opens=40)
        feats = {f["properties"]["id"]: f for f in (await first.sites())[0]["features"]}
        todo, out, errors = list(dict.fromkeys(sids)), {}, {}

        async def work(line):
            try:
                while todo:
                    sid = todo.pop()
                    if sid not in feats:
                        errors[sid] = "not on VDEM's map"
                        continue
                    for span in spans:
                        try:
                            out[sid] = vdem.levels(feats[sid], await line.history(sid, span, wait))
                            errors.pop(sid, None)
                            print(f"vdem {sid}: {len(out[sid][0])} readings of the last {span:.0f} days", flush=True)
                            break
                        except vdem.FAILED as e:
                            errors[sid] = f"{type(e).__name__} {e}"[:160]
                            print(f"vdem {sid}: {errors[sid]} for the last {span:.0f} days", flush=True)
                            await line.close()
            finally:
                await line.close()
        await asyncio.gather(work(first), work(vdem.Line(first.url, opens=40)))
        return out, errors
    try:
        out, errors = asyncio.run(read())
    except Exception as e:
        out, errors = {}, {s: f"{type(e).__name__} {e}"[:160] for s in sids}
    for s in sids:
        vdem._state["records"][s] = (a, b, out.get(s), errors.get(s))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", default="obs")
    ap.add_argument("--stations", default="")
    ap.add_argument("--sources", default="", help="only these of vdem,nwps,thredds,gsdash")
    a_ = ap.parse_args(argv)
    a = datetime.strptime(a_.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    b = datetime.strptime(a_.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    os.makedirs(a_.out, exist_ok=True)
    table = S.load()
    want = set(a_.stations.split(",")) if a_.stations else None
    todo = {st: r for st, r in table.items() if not r["alias_of"] and r["chain"] and (want is None or st in want)
            and (r["chain"][0][0] in HERE or (want is not None))}
    only = set(a_.sources.split(",")) if a_.sources else set(HERE)
    todo = {st: r for st, r in todo.items() if any(src in only for src, _ in r["chain"])}
    sensors = [sid for r in todo.values() for src, sid in r["chain"] if src == "vdem"] if "vdem" in only else []
    if sensors:
        vdem_records(sensors, a, b)
    boards = [sid for r in todo.values() for src, sid in r["chain"] if src == "gsdash"] if "gsdash" in only else []
    if boards:
        try:
            from stormsense import gsdash
            gsdash.prefetch(boards, a, b)
        except Exception as e:
            print(f"GreenStream's dashboard: {e}")
    report = []
    for st, info in sorted(todo.items()):
        got, errors = None, []
        for src, sid in info["chain"]:
            if src not in HERE or src not in only:
                continue
            try:
                if src == "nwps":
                    t, v = iem(sid, a, b)
                    v = obs.stage_to_mllw(info, t, v) if len(t) else v
                    time.sleep(1)
                else:
                    t, v = obs.read_source(st, info, src, sid, a, b)
            except Exception as e:
                errors.append(f"{src}: {str(e)[:120]}")
                continue
            if len(t) > 10:
                got = (src, sid, t, v)
                break
            errors.append(f"{src}: no readings")
        if got is None:
            report.append((st, "", 0, "", "", "; ".join(errors)))
            print(f"{st}: nothing ({'; '.join(errors)})", flush=True)
            continue
        src, sid, t, v = got
        raw_n = len(t)
        t, v = obs.on_six_minutes(*obs.qc(np.asarray(t), np.asarray(v, float), floor=info.get("floor"),
                                          false=info.get("false_level")))
        if not len(t):
            report.append((st, f"{src}:{sid}", 0, "", "", "no readings after quality control"))
            continue
        obs.write_csv(os.path.join(a_.out, f"{st}.csv"), t, v)
        report.append((st, f"{src}:{sid}", len(t), f"{t[0]:%Y-%m-%dT%H:%MZ}", f"{t[-1]:%Y-%m-%dT%H:%MZ}", "; ".join(errors)))
        print(f"{st}: {src}:{sid} {raw_n} readings, {len(t)} six-minute values {t[0]:%Y-%m-%d %H:%M} to {t[-1]:%Y-%m-%d %H:%M}, "
              f"mean {np.mean(v):.2f} ft MLLW", flush=True)
    with open(os.path.join(a_.out, "report.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station", "source", "six_minute_values", "first", "last", "note"])
        w.writerows(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
