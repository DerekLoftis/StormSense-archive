/* CREST shared helpers: colors, units, pills, sortable tables, CSV download, theme for Highcharts. */
var COL = __COLORS__;
var DISCLAIMER = "StormSense(TM) Predictive Plots are computer-generated operational storm tide forecasts; the user assumes any and all risk.";
var Q = new URLSearchParams(location.search);
/* Link options (Derek, 2026-12-09; named as on the inundation maps): datum=mllw|navd88 (or navd), units=ft|m (or feet,
   meters), period=30d|7d|month|2026-12|dec-2026 (or month=12&year=2026). A link without them opens as before: MLLW, feet,
   the last 30 days. */
function datumArg(v){ v = String(v || "").toUpperCase().replace(/[^A-Z]/g, ""); return /^NAVD|^NAV$/.test(v) ? "NAVD" : "MLLW"; }
function unitsArg(v){ return /^m(eters?|etres?)?$/i.test(String(v || "").trim()) ? "m" : "ft"; }
var U = {datum: datumArg(Q.get("datum")), units: unitsArg(Q.get("units"))};
var MONTHS = ["jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"];
/* the period a link asks for, as one of the ids in `ids` (["30d", "7d", "2026-12", "2026-11", ...]), or null */
function periodArg(ids){
  var v = String(Q.get("period") || "").trim().toLowerCase().replace(/[\s_.]+/g, "-"), mo = String(Q.get("month") || "").trim().toLowerCase(), yr = String(Q.get("year") || "").trim();
  var months = ids.filter(function(i){ return /^\d{4}-\d{2}$/.test(i); }).sort().reverse();
  if (!v && (mo || yr)) v = (yr || "") + "|" + mo;
  if (!v) return null;
  if (ids.indexOf(v) >= 0) return v;
  var d = /^(?:last-?)?(\d+)(?:-?d(?:ays?)?)?$/.exec(v); if (d && ids.indexOf(d[1] + "d") >= 0) return d[1] + "d";
  if (/^(month|this-?month|current|so-?far|month-?so-?far|latest-?month)$/.test(v)) return months[0] || null;
  var y = (/(\d{4})/.exec(v) || [])[1], m = null, mm;
  if ((mm = /^\d{4}-(\d{1,2})$/.exec(v)) || (mm = /^(\d{1,2})-\d{4}$/.exec(v)) || (mm = /\|(\d{1,2})$/.exec(v))) m = +mm[1];
  else MONTHS.forEach(function(n, i){ if (v.replace(/\d+|[-|]/g, "").indexOf(n) === 0) m = i + 1; });
  if (!m) return null;
  var want = months.filter(function(i){ return +i.slice(5) === m && (!y || i.slice(0, 4) === y); });
  return want[0] || null;     // without a year, the newest month of that name
}
/* the link options to carry to another CREST page, and the link to this page as it is now */
function linkOpts(period){ var p = [];
  if (U.datum !== "MLLW") p.push("datum=navd88"); if (U.units !== "ft") p.push("units=m"); if (period) p.push("period=" + period);
  ["theme"].forEach(function(k){ if (Q.get(k)) p.push(k + "=" + encodeURIComponent(Q.get(k))); });
  return p; }
function copyLink(btn, url){ var label = btn.textContent, done = function(t){ btn.textContent = t; setTimeout(function(){ btn.textContent = label; }, 2500); };
  try { history.replaceState(null, "", url); } catch (e) {}
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(function(){ done("Link copied"); }, function(){ done("Link is in the address bar"); }); else done("Link is in the address bar"); }
if (Q.get("embed") === "1") document.body.classList.add("embed");
if (Q.get("name") === "1") document.body.classList.add("named");
if (Q.get("theme") === "light" || Q.get("theme") === "dark") document.documentElement.setAttribute("data-theme", Q.get("theme"));
/* "#run=2026-11-25T18Z&show=petss" style arguments: a page embedded in a dashboard is re-pointed by its hash alone, without reloading */
function hashArgs(){ var h = location.hash.slice(1); return new URLSearchParams(h.indexOf("=") >= 0 ? h : ""); }
function arg(k){ return hashArgs().get(k) || Q.get(k); }
function $(id){return document.getElementById(id)}
function css(v){return getComputedStyle(document.documentElement).getPropertyValue(v).trim()}
function col(m){return COL[m] || "#888"}
function k(){return U.units === "m" ? 0.3048 : 1}
function lvl(v, navd){ if (v == null) return null; var x = v - (U.datum === "NAVD" && navd != null ? navd : 0); return x * k(); }
function len(v){ return v == null ? null : v * k(); }
function ul(){ return U.units === "m" ? "m" : "ft"; }
function fx(v, n){ return v == null || isNaN(v) ? "–" : Number(v).toFixed(n == null ? 3 : n); }
function sgn(v, n){ return v == null ? "–" : (v > 0 ? "+" : "") + Number(v).toFixed(n == null ? 2 : n); }
function pill(v){ return v == null ? '<span class="pill n">–</span>' : '<span class="pill ' + (v >= 0.75 ? "g" : v >= 0.45 ? "f" : "p") + '">' + v.toFixed(3) + '</span>'; }
function sw(m){ return '<span class="sw" style="background:' + col(m) + '"></span>'; }
function esc(s){ return String(s == null ? "" : s).replace(/[&<>"]/g, function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]}); }
function seg(groupId, values, cur, onPick){
  var g = $(groupId); g.innerHTML = values.map(function(v){return '<button data-v="' + v[0] + '" aria-pressed="' + (v[0] === cur) + '">' + v[1] + '</button>'}).join("");
  g.querySelectorAll("button").forEach(function(b){ b.onclick = function(){ g.querySelectorAll("button").forEach(function(x){x.setAttribute("aria-pressed", x === b)}); onPick(b.dataset.v); }; });
}
function hcTheme(){
  var muted = css("--muted"), line = css("--line"), ink = css("--ink");
  Highcharts.setOptions({
    chart: {backgroundColor: "transparent", style: {fontFamily: css("--body")}},
    title: {text: null}, credits: {enabled: false}, exporting: {enabled: false},
    legend: {itemStyle: {color: ink, fontWeight: "normal"}, itemHiddenStyle: {color: line}},
    xAxis: {labels: {style: {color: muted}}, lineColor: line, tickColor: line, gridLineColor: line, title: {style: {color: muted}}},
    yAxis: {labels: {style: {color: muted}}, gridLineColor: line, title: {style: {color: muted}}},
    tooltip: {backgroundColor: css("--panel"), borderColor: line, style: {color: ink}},
    plotOptions: {line: {marker: {enabled: false}}, arearange: {marker: {enabled: false}}},
    time: {useUTC: true}
  });
}
/* sortable table: cols = [{k, label, fmt(row), num, title}] */
function table(el, cols, rows, opt){
  opt = opt || {};
  var st = el._sort || {k: opt.sortKey, dir: opt.dir || -1};
  function val(r, c){ return c.val ? c.val(r) : r[c.k]; }
  var rs = rows.slice();
  if (st.k){ var c0 = cols.find(function(c){return c.k === st.k}); rs.sort(function(a, b){ var x = val(a, c0), y = val(b, c0);
    if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * st.dir; }); }
  el.innerHTML = "<thead><tr>" + cols.map(function(c){ return '<th class="sort' + (c.k === st.k ? " on" : "") + (c.t ? '" style="text-align:left' : "") + '" data-k="' + c.k + '"' + (c.title ? ' title="' + esc(c.title) + '"' : "") + ">" + c.label + (c.k === st.k ? (st.dir < 0 ? " ↓" : " ↑") : "") + "</th>"; }).join("") + "</tr></thead><tbody>" +
    rs.map(function(r){ return '<tr' + (opt.rowAttr ? opt.rowAttr(r) : "") + ">" + cols.map(function(c){ return '<td class="' + (c.t ? "t" : "") + '">' + (c.fmt ? c.fmt(r) : esc(val(r, c))) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody>";
  el.querySelectorAll("th.sort").forEach(function(th){ th.onclick = function(){ var key = th.dataset.k; st = {k: key, dir: st.k === key ? -st.dir : (key === cols[0].k ? 1 : -1)}; el._sort = st; table(el, cols, rows, opt); }; });
  if (opt.onRow) el.querySelectorAll("tbody tr").forEach(function(tr, i){ tr.onclick = function(){ opt.onRow(rs[i]); }; tr.onkeydown = function(e){ if (e.key === "Enter") opt.onRow(rs[i]); }; });
  el._csv = {cols: cols, rows: rs, val: val};
}
function downloadCSV(el, name){
  var t = el._csv; if (!t) return;
  var lines = [t.cols.map(function(c){return c.label.replace(/<[^>]+>/g, "")}).join(",")].concat(t.rows.map(function(r){ return t.cols.map(function(c){ var v = c.u ? c.fmt(r).replace(/<[^>]+>/g, "").replace("–", "") : t.val(r, c); return v == null ? "" : '"' + String(v).replace(/"/g, '""') + '"'; }).join(","); }));
  var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([lines.join("\n")], {type: "text/csv"})); a.download = name; document.body.appendChild(a); a.click(); a.remove();
}
function getJSON(url, cb){ fetch(url).then(function(r){ if (!r.ok) throw new Error(r.status); return r.json(); }).then(cb).catch(function(e){ cb(null, e); }); }
