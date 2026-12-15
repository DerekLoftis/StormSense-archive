"""StormSense chart pages: self-contained Highcharts 6 pages that load jQuery and Highcharts from
the site's own jslib/ (no CDN), with the StormSense styling that used to be added to Tidewatch's
pages afterwards (styler/add_datums.py in StormSense-latest):

  * gray tidal datum lines (HAT, MHHW, MSL, MLLW, LAT, NAVD88) on MLLW charts; the MLLW line and NWS
    Action/Minor/Moderate/Major on NAVD88 charts. MLLW charts run from LAT to HAT (Derek, 2026-12-03);
    HAT+1 ... HAT+10 ft are drawn only when the observations, a forecast or its cone reach them, up to
    the first one above the highest value plotted, and LAT-1 ... LAT-5 ft the same way below. NAVD88
    charts show no tidal datums, so they run from the MLLW line to the Action line (HAT where a gauge
    has no Action) and stretch only for the water plotted (Derek, 2026-12-03: MLLW and Action always
    visible). A line beyond the range (Minor and up while the water stays well under them) is not drawn; Boon's 30-day mean water level (m30) in VIMS teal on the
    72-hour forecasts. A flood line may carry the forecast's chance of reaching it within 72 h,
    shown in parentheses after its label, e.g. "Action 4.50 (12%)".
  * every reference line's label hides or shows the line when clicked
  * the residual in StormSense cyan, the disclaimer and guidance line under the time axis, and
    the StormSense logo faded into the first corner no series crosses
  * forecast high waters labeled "(XHW: 4.23)" (a series point with a dataLabel)
"""
import json
import os
import struct
from zoneinfo import ZoneInfo

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
JSLIB = os.path.join(HERE, "data", "jslib")
LOGO = os.path.join(HERE, "data", "stormsense_logo.png")
LOCAL = ZoneInfo("America/New_York")
DISCLAIMER = ("Disclaimer: StormSense™ Predictive Plots are computer-generated operational storm tide "
              "forecasts; the user assumes any and all risk.")
RESIDUAL = "#00E5EE"
CONE = "rgba(20, 38, 96, 0.5)"
TEAL = "#16687E"
FLOOD = (("action", "Action", "#FFFF00"), ("minor", "Minor", "#FF9900"),
         ("moderate", "Moderate", "#FF0000"), ("major", "Major", "#CC33FF"))
# reference line styles: (dash style, width, color)
STYLE = {
    "HAT": ("Dash", 1, "#8a8a8a"), "MHHW": ("ShortDash", 1, "#8a8a8a"), "MSL": ("LongDash", 1, "#8a8a8a"),
    "LAT": ("Dash", 1, "#8a8a8a"), "MLLW": ("Solid", 1, "#8a8a8a"), "NAVD88": ("Solid", 1, "#8a8a8a"),
    "m30": ("DashDot", 1.5, TEAL), "HAT+": ("Dot", 1, "#b0b0b0"), "LAT-": ("Dot", 1, "#b0b0b0"),
}
STYLE.update({name: ("Solid", 2, color) for _, name, color in FLOOD})
HAT_STEPS, LAT_STEPS = 10, 5   # at most HAT+10 ft and LAT-5 ft
SCRIPTS = ("jquery.min.js", "highcharts.js", "highcharts-more.js", "exporting.js")


def ms(t):
    return int(t.timestamp() * 1000)


def pts(times, vals, gap=None):
    """[[ms, value]] without the NaNs. With gap (a timedelta), a [ms, null] follows a point whose next one is
    further away than that, so the chart breaks the line there instead of drawing it across an outage."""
    out = [[ms(t), round(float(v), 3)] for t, v in zip(times, vals) if not np.isnan(v)]
    if gap is None or len(out) < 2:
        return out
    limit, broken = gap.total_seconds() * 1000, [out[0]]
    for a, b in zip(out, out[1:]):
        if b[0] - a[0] > limit:
            broken.append([a[0] + 1, None])
        broken.append(b)
    return broken


def local_label(t):
    """'2026-10-27 07:36:00 EDT' and the chart's timezoneOffset (minutes west of UTC)."""
    lt = t.astimezone(LOCAL)
    return lt.strftime("%Y-%m-%d %H:%M:%S %Z"), int(-lt.utcoffset().total_seconds() // 60)


def logo_aspect():
    raw = open(LOGO, "rb").read(24)
    w, h = struct.unpack(">II", raw[16:24])
    return h / w


def datum_lines(d, datum, navd88, flood=None, chances=None, m30=None, estimated=()):
    """Reference lines for one chart. d: datums ft above MLLW; datum: 'MLLW' or 'NAVD'; navd88: NAVD88
    zero above MLLW; flood: {category: ft MLLW}; chances: {category: 0-1}; m30: ft MLLW; estimated: the
    flood categories that are StormSense estimates, not NWS's own (labeled "Est. Action 2.40").
    Returns (lines, top, top name) in the chart's datum. MLLW charts: top is HAT (MHHW or MSL where a
    station has none), the HAT+n lines count from it, and the bottom is the line keyed LAT (MLLW where
    there is none). NAVD88 charts: top is the Action line (HAT where there is none), top name None (no
    HAT+n lines), and the bottom is the MLLW line. top None (no datums or flood levels): the chart fits
    its data and lines."""
    if datum == "NAVD" and navd88 is None:
        d = {}                             # no way to put the tidal datums on NAVD88
    shift = 0.0 if datum == "MLLW" else -(navd88 or 0.0)
    est = set(d.get("_estimated", []))
    lines = []

    def tidal(name):
        if d.get(name) is not None:
            lines.append({"name": name + (" (est.)" if name in est else ""), "key": name, "value": round(d[name] + shift, 2)})

    if datum == "MLLW":
        for name in ("HAT", "MHHW", "MSL", "MLLW", "LAT"):
            tidal(name)
        if navd88 is not None:
            lines.append({"name": "NAVD88", "key": "NAVD88", "value": round(navd88, 2)})
    else:
        lines.append({"name": "MLLW", "key": "MLLW", "value": round(shift, 2)})
        for key, name, _ in FLOOD:
            v = (flood or {}).get(key)
            if v is not None:
                line = {"name": ("Est. " if key in estimated else "") + name, "key": name, "value": round(v + shift, 2)}
                if chances and chances.get(key) is not None:
                    line["chance"] = chances[key]
                lines.append(line)
    if m30 is not None:
        lines.append({"name": "m30", "key": "m30", "value": round(m30 + shift, 2)})
    hk = next((k for k in ("HAT", "MHHW", "MSL") if d.get(k) is not None), None)
    if datum == "NAVD":
        action = next((l["value"] for l in lines if l["key"] == "Action"), None)
        if action is not None:
            return lines, action, None
        return lines, (round(d[hk] + shift, 2) if d.get("HAT") is not None else None), None
    return lines, (round(d[hk] + shift, 2) if hk else None), hk


def xhw_points(times, vals, idx):
    """Line data with the points at idx labeled '(XHW: x.xx)'."""
    keep = set(int(i) for i in idx)
    out = []
    for i, (t, v) in enumerate(zip(times, vals)):
        if np.isnan(v):
            continue
        if i in keep:
            out.append({"x": ms(t), "y": round(float(v), 3), "marker": {"enabled": True, "radius": 3},
                        "dataLabels": {"enabled": True, "format": "(XHW: %.2f)" % v, "y": -8,
                                       "style": {"fontSize": "11px", "fontWeight": "bold", "color": "#b00000",
                                                 "textOutline": "2px #ffffff"}}})
        else:
            out.append([ms(t), round(float(v), 3)])
    return out


STYLER = r"""
(function () {
    var cfg = %(cfg)s;
    chart.series.forEach(function (s) {
        if (s.name === 'Residual' || s.name === 'Residual Forecast') s.update({color: cfg.residual}, false);
    });
    // water levels (observations, forecasts, cones) set the range; residuals only keep themselves in view
    var wmax = -1e9, wmin = 1e9, rmax = -1e9, rmin = 1e9;
    chart.series.forEach(function (s) {
        var res = /^Residual/.test(s.name);
        s.yData.forEach(function (v) {
            (Array.isArray(v) ? v : [v]).forEach(function (y) {
                if (y === null || isNaN(y)) return;
                if (res) { rmax = Math.max(rmax, y); rmin = Math.min(rmin, y); }
                else { wmax = Math.max(wmax, y); wmin = Math.min(wmin, y); }
            });
        });
    });
    var pl = [];
    function add(name, value, key, label) {
        var st = cfg.style[key], flood = /^(Action|Minor|Moderate|Major)$/.test(key);
        pl.push({id: 'ref-' + name, value: value, dashStyle: st[0], width: st[1], color: st[2], zIndex: flood ? 2 : 1,
                 label: {text: label, align: 'right', textAlign: 'left', x: 6, y: 3,
                         style: {color: key === 'Action' ? '#a39700' : (key === 'm30' || flood ? st[2] : '#6f6f6f'),
                                 fontSize: '10px', fontWeight: flood ? 'bold' : 'normal'}}});
    }
    cfg.lines.forEach(function (l) {
        var text = l.name + ' ' + l.value.toFixed(2);
        if (l.chance !== undefined && l.chance !== null) text += ' (' + Math.round(l.chance * 100) + '%%)';
        add(l.name, l.value, l.key || l.name, text);
    });
    var pad = 0.25, ymax, ymin;
    if (cfg.hat !== null) {
        // MLLW charts: LAT to HAT, then one foot more for each foot the water goes past them (HAT+10 / LAT-5 at
        // most); NAVD88 charts (no hatName): the MLLW line to the Action line, stretched only for the water
        var steps = cfg.hatName !== null;
        var latLine = cfg.lines.filter(function (l) { return l.key === 'LAT'; })[0] ||
                      cfg.lines.filter(function (l) { return l.key === 'MLLW'; })[0];
        var lat = latLine ? latLine.value : null, latName = latLine ? latLine.key : null;
        var up = steps && wmax > cfg.hat ? Math.min(cfg.hatSteps, Math.ceil(wmax - cfg.hat - 1e-6)) : 0;
        for (var n = 1; n <= up; n++) {
            var v = cfg.hat + n;
            add(cfg.hatName + '+' + n, v, 'HAT+', cfg.hatName + '+' + n + ' ' + v.toFixed(2));
        }
        var dn = steps && lat !== null && wmin < lat ? Math.min(cfg.latSteps, Math.ceil(lat - wmin - 1e-6)) : 0;
        for (var m = 1; m <= dn; m++) {
            var w = lat - m;
            add(latName + '-' + m, w, 'LAT-', latName + '-' + m + ' ' + w.toFixed(2));
        }
        ymax = Math.max(cfg.hat + up, wmax, rmax) + pad;
        ymin = Math.min(lat === null ? cfg.hat : lat - dn, wmin, rmin) - pad;
    } else {  // no tidal datums: fit the data and every line
        var hiLine = cfg.lines.reduce(function (a, l) { return Math.max(a, l.value); }, -1e9);
        var loLine = cfg.lines.reduce(function (a, l) { return Math.min(a, l.value); }, 1e9);
        ymax = Math.ceil(Math.max(wmax, rmax, hiLine) * 2) / 2 + pad;
        ymin = Math.floor(Math.min(wmin, rmin, loLine) * 2) / 2 - pad;
    }
    var ax = chart.yAxis[0];
    chart.update({chart: {marginRight: cfg.marginRight}}, false);
    ax.update({max: ymax, min: ymin, tickInterval: 1, startOnTick: false, endOnTick: false});
    pl = pl.filter(function (p) { return p.value >= ymin && p.value <= ymax; });   // a line off the chart has no label
    // labels sit in the right margin; nudge apart any that would overlap
    var order = pl.slice().sort(function (a, b) { return b.value - a.value; });
    var prev = -1e9, gap = 11;
    order.forEach(function (p) {
        var py = ax.toPixels(p.value), ly = Math.max(py, prev + gap);
        p.label.y = 3 + (ly - py);
        prev = ly;
    });
    ax.update({plotLines: pl});

    // click a line's label to hide or show the line (the label stays, faded)
    var hidden = {};
    var applyToggles = function () {
        ax.plotLinesAndBands.forEach(function (p) {
            var id = p.options.id, off = !!hidden[id];
            if (!id) return;
            if (p.svgElem) p.svgElem.attr({visibility: off ? 'hidden' : 'visible'});
            if (p.label) {
                p.label.attr({opacity: off ? 0.35 : 1}).css({cursor: 'pointer'});
                if (!p.label.twToggle) {
                    p.label.twToggle = true;
                    p.label.on('click', function () { hidden[id] = !hidden[id]; applyToggles(); });
                }
            }
        });
    };
    applyToggles();
    Highcharts.addEvent(chart, 'redraw', applyToggles);

    // the disclaimer under the "Latest Observation" axis title; the guidance line stays folded away behind an
    // information mark after the title, as on the Tidewatch charts built here, so that the chart keeps its height in
    // an iframe on a phone (Derek, 2026-12-15): a click on the title shows or hides it
    var xa = chart.xAxis[0], xBase = xa.options.title.text, gShown = false;
    var xTitle = function () {
        xa.setTitle({text: xBase + '<br/><span style="font-size:10px;color:#6f6f6f">' + cfg.disclaimer + '</span>' +
                     (cfg.guidance && gShown ? '<br/><span style="font-size:10px;color:#14285a">' + cfg.guidance + '</span>' : '')});
    };
    xTitle();
    if (cfg.guidance) {
        chart.setTitle({text: chart.options.title.text + " <span style='font-size:13px;color:#7a7a7a'>\u24d8</span>",
                        style: {cursor: 'pointer'}});
        // listen on the container: a responsive rule redraws the title element
        chart.container.addEventListener('click', function (e) {
            if (e.target.closest && e.target.closest('.highcharts-title')) { gShown = !gShown; xTitle(); }
        });
        var tip = function () {
            var el = chart.title && chart.title.element;
            if (el && !el.querySelector('title'))
                el.appendChild(document.createElementNS('http://www.w3.org/2000/svg', 'title')).textContent =
                    'Click for the forecast guidance and data sources';
        };
        tip(); Highcharts.addEvent(chart, 'redraw', tip);
    }
    if (cfg.note) chart.setTitle(null, {text: cfg.note, style: {color: '#a05a00', fontSize: '11px'}});
    // a flagged sensor (stormsense/data/flagged.json): the warning in black under the title
    if (cfg.flag) chart.setTitle(null, {text: '<span style="background:#000000;color:#ffffff;padding:3px 10px;border-radius:3px">&#9873; ' +
                                         cfg.flag + '</span>', useHTML: true, style: {fontSize: '12px', fontWeight: 'bold'}});

    // faded logo in the first corner that no visible series crosses
    if (cfg.logo) {
        var logoEl = null;
        var placeLogo = function () {
            if (logoEl) { logoEl.destroy(); logoEl = null; }
            var w = Math.min(170, chart.plotWidth * 0.22), h = w * cfg.logoAspect, pad = 8;
            var L = chart.plotLeft, T = chart.plotTop, R = L + chart.plotWidth, B = T + chart.plotHeight;
            var corners = [[R - pad - w, T + pad], [L + pad, T + pad], [R - pad - w, B - pad - h], [L + pad, B - pad - h]];
            var best = null, bestHits = 1e9;
            corners.forEach(function (c) {
                if (best && bestHits === 0) return;
                var hits = 0, x0 = c[0] - 4, x1 = c[0] + w + 4, y0 = c[1] - 4, y1 = c[1] + h + 4;
                chart.series.forEach(function (s) {
                    if (!s.visible) return;
                    s.points.forEach(function (pt) {
                        if (pt.y === null || pt.plotX === undefined) return;
                        var px = L + pt.plotX, py = T + pt.plotY;
                        if (px >= x0 && px <= x1 && py >= y0 && py <= y1) hits++;
                    });
                });
                if (hits < bestHits) { best = c; bestHits = hits; }
            });
            logoEl = chart.renderer.image(cfg.logo, best[0], best[1], w, h).attr({opacity: 0.5, zIndex: 0}).add();
        };
        placeLogo();
        Highcharts.addEvent(chart, 'redraw', placeLogo);
    }
})();
"""


def page(path, title, t_last, datum, series, lines, hat=None, hat_name=None, guidance=None, note=None,
         jsdir="../jslib", after_html="", page_title=None, flag=None, framed_html=""):
    """Write one chart page. t_last: time of the latest observation (x-axis title); datum: 'MLLW' or
    'NAVD'; series: Highcharts series dicts; lines: datum_lines() output; after_html: HTML placed
    below the chart (e.g. skill tables), left out when the page sits in a frame (an embed on another site, where it was
    only found by scrolling inside the frame; Derek, 2026-12-15); framed_html: shown in a frame instead; flag: the warning of a flagged sensor (flags.MESSAGE), shown under the title."""
    label, tz = local_label(t_last)
    option = {
        # 560 px on its own page; in a frame it fills the frame, so a 410 or 560 px embed never scrolls inside
        "chart": {"renderTo": "container", "zoomType": "x"},
        "credits": {"enabled": False},
        "plotOptions": {"series": {"turboThreshold": 0, "marker": {"enabled": False}, "lineWidth": 1.5,
                                   "states": {"hover": {"lineWidth": 2}}}},
        "title": {"text": title},
        "tooltip": {"valueDecimals": 2, "shared": False},
        "xAxis": {"type": "datetime", "title": {"text": f"Latest Observation {label}"}},
        "yAxis": {"title": {"text": "Water Level (feet above %s)" % ("MLLW" if datum == "MLLW" else "NAVD88")}},
        # a narrow frame (a phone): a smaller title and the legend in two columns (Derek, 2026-12-15)
        "responsive": {"rules": [{"condition": {"maxWidth": 520},
                                  "chartOptions": {"title": {"style": {"fontSize": "14px"}},
                                                   "legend": {"itemWidth": 150, "itemStyle": {"fontSize": "10.5px", "textOverflow": None},
                                                              "itemMarginTop": 1}}}]},
    }
    cfg = {"lines": lines, "hat": hat, "hatName": hat_name, "hatSteps": HAT_STEPS, "latSteps": LAT_STEPS, "style": STYLE, "disclaimer": DISCLAIMER,
           "residual": RESIDUAL, "guidance": guidance, "note": note, "flag": flag,
           "marginRight": 136 if any(str(l.get("name", "")).startswith("Est. ") for l in lines) else 112,
           "logo": f"{jsdir}/stormsense_logo.png", "logoAspect": logo_aspect()}
    scripts = "\n".join(f'<script src="{jsdir}/{s}"></script>' for s in SCRIPTS)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{page_title or title}</title>
<script>if (window.self !== window.top) document.documentElement.className += ' inframe';</script>
{scripts}
<style>
body{{margin:0;padding:0;font-family:Arial,'Liberation Sans',sans-serif;color:#1b2533;background:#fff}}
.below{{padding:8px 16px 24px}}
.below h2{{font-size:1.05rem;color:#14285a;margin:18px 0 4px}}
.below p{{margin:4px 0;font-size:.85rem;color:#555;line-height:1.4}}
.wrap{{overflow-x:auto}}
.below table{{border-collapse:collapse;font-size:.8rem;margin-top:4px}}
.below th,.below td{{border:1px solid #d5dbe3;padding:3px 6px;text-align:right;white-space:nowrap}}
.below thead th{{background:#eef6fa;text-align:center}}
.below td.l,.below th.l{{text-align:left}}
.below tr.ss td{{background:#e0fbfc}}
#container{{height:560px}} html.inframe #container{{height:100vh;min-height:340px}}
.framed{{display:none;padding:2px 16px 8px;font-size:.85rem}} .framed a{{color:#0d6e8a}}
html.inframe .framed{{display:block}} html.inframe .below{{display:none}}
</style>
</head>
<body>
<div id="container">Loading....</div>
<script>
$(function () {{
    Highcharts.setOptions({{global: {{timezoneOffset: {tz}}}}});
    var chart = new Highcharts.Chart({json.dumps(option)});
    var data = {json.dumps(series, separators=(",", ":"))};
    for (var ix = 0; ix < data.length; ix++) chart.addSeries(data[ix], false);
    chart.redraw();
{STYLER % {"cfg": json.dumps(cfg)}}
}});
</script>
{('<div class="below">' + after_html + '</div>') if after_html else ''}
{('<div class="framed">' + framed_html + '</div>') if framed_html else ''}
</body>
</html>
"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)


def copy_jslib(site):
    """jQuery, Highcharts and the logo into site/jslib, shared by every page."""
    import shutil
    d = os.path.join(site, "jslib")
    os.makedirs(d, exist_ok=True)
    for n in os.listdir(JSLIB):
        shutil.copy(os.path.join(JSLIB, n), os.path.join(d, n))
    shutil.copy(LOGO, os.path.join(d, "stormsense_logo.png"))
    shutil.copy(LOGO, os.path.join(site, "stormsense_logo.png"))
