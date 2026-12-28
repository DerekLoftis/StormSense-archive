# The inundation map in ArcGIS Online

Derek, 2026-12-06: "can you please develop a version that maintains all of the existing functionality of the
current map that works on ArcGIS Online?" He chose an Experience Builder app on native hosted layers. This folder
writes the layers, the depth pictures, the web map and the app; the Pages site stays as it is.

## The ArcGIS map on Pages (Derek, 2026-12-28)

Experience Builder on experience.arcgis.com cannot draw the water at the time on its slider, switch datum and units
outside the plot, or keep the plot after a click on open water (see below). Derek chose, on 28 Dec, an ArcGIS app
served from Pages instead: `site/inundation/arcgis/index.html` (`inundation/templates/arcgis.html`, written by
`site.write_arcgis` on every site build), at https://derekloftis.github.io/StormSense-archive/inundation/arcgis/.

- The map is the same ArcGIS web map (`app.WEBMAP_ID`, `?webmap=<id>` for another) and its hosted layers, opened with
  the ArcGIS Maps SDK for JavaScript from js.arcgis.com (`app.JSAPI`; Experience Builder loads the same SDK there).
  It needs the web map and both services shared like the Experience Builder app does.
- Beside it is the map of all localities' own plot (`../index.html?plot=1&sync=1`). With `sync=1` the plot sends each
  change (`syncOut` in statewide.html: the level at every gauge in ft NAVD88, the view, the time, the Scenario level,
  datum and units), and the map:
  - draws the water from the localities' depth tiles at that level, every 6-minute step (the pages' own drawing, in a
    `BaseTileLayer`), with a water depth switch, a transparency slider and "Rivers and bay";
  - shows the web map's roads and buildings for the plot's view: Selected time (the map's time set to the plot's
    time), Scenario (the level filter set to the plot's level), Last reading; gauges in their NWS category within half
    an hour of the selected time (the hosted levels are hourly);
  - offers the web map's past flood pictures in a "Past flood" menu.
- A click within 14 pixels of a gauge puts it in the plot (the plot then counts that gauge's roads and buildings, as
  on the pages); any other click leaves the plot as it is. A pulsing cyan ring marks the plot's gauge.
- Top left: search (an expanding bar: addresses and places from Esri's World Geocoder, localities, gauges), zoom to my
  location (zoom 16; inside a locality the address becomes `?locality=<name>&center=...&zoom=16` and a note links the
  locality's own map), home. Layer list top right, Imagery / Streets bottom right, "Copy link to this view" in the water
  card (folded behind a button on phones).
- Link options: `gauge`, `center=lat,lon`, `zoom`, `bbox`, `locality`, `water=off`, `transparency`, `rivers=off`,
  `basemap=streets`, `storm=<event layer>`, `embed=1`, and the plot's own `datum`, `units`, `view`, `level`,
  `forecast`, `scope`, `play`, passed to it.
- Check a change with `tools/inundation_app_preview.py` and `node tools/dashboard_preview.js --url
  "https://derekloftis.github.io/StormSense-archive/inundation/arcgis/index.html?webmap=<the preview's map id>"`:
  the routes serve the local site and the local layers.

## What runs

| Step | Command | Where |
|---|---|---|
| Layers | `python -m inundation.agol.feeds --site site/inundation --out agol` | `inundation.yml` publish job, after `inundation.site` |
| Depth pictures | `python -m inundation.agol.tiles --site site/inundation` | same job; written to `site/inundation/xyz/`, so they go out with the pages |
| Scenario and past flood pictures | `python -m inundation.agol.tiles --site site/inundation --static` | same job; `xyz/s/`, kept in the Actions cache and drawn again only when a locality is prepared again or a past flood changes (about 8 minutes, 110 MB) |
| Load | `python -m inundation.agol.push agol` | `inundation.yml` arcgis job, main only, with the ArcGIS secrets |

`feeds` writes two file geodatabases (`forecast.gdb.zip`, `reference.gdb.zip`) that `push` publishes as two hosted
feature services in the folder "StormSense Inundation" (`ARCGIS_INUNDATION_FOLDER`), overwritten in place:

- **StormSense Inundation Forecast**, every run (about 1 MB): gauges (category now and at the peak, levels, flood
  levels, the plot link), the gauge levels every hour from 24 h before the forecast to its end (time-enabled), the
  flagged roads and buildings of this forecast (states and depths now, at the peak, at the last reading and at the
  high forecast; one row per time under water, time-enabled), and the counts every 30 minutes per gauge and for the
  whole coastal zone.
- **StormSense Inundation Reference**, only when the prepared localities or the past floods change (a hash of the
  content is kept on the item as `stormsense_hash`; about 60 MB for all 46 areas): localities, gauge boundaries,
  every road segment and building with the lowest Scenario level that ponds or floods it (ft and m, NAVD88 and each
  gauge's MLLW) and its state in each of the seven past floods (`ev_<id>`), storm drain lines and points.

Roads are the pages' 5 m pieces joined into segments where they go under at the same levels and times, so a
Scenario level in the pages' 0.25 ft steps flags exactly the roads the pages flag (checked: Norfolk at 3, 4.5, 6 and
8 ft gives the `areas.json` curves to the foot; the forecast peak gives the pages' 0.04 mi flooded, 0.04 mi ponded
and 8 buildings).

The pages, the plot and the pictures are read from `https://derekloftis.github.io/StormSense-archive/inundation/`
(`app.BASE`). If they move, set the repository variable `INUNDATION_PAGES_BASE` to the new address and run `inundation.yml` with
`arcgis_app` = `rebuild`.

`push` creates the web map "StormSense Inundation Map" and the Web Experience "StormSense Inundation Map | Virginia
Coastal Zone" once, then leaves them alone, so edits made in ArcGIS are kept. The workflow input `arcgis_app` =
`rebuild` writes both again from `app.py` (edits are lost). **Sharing is Derek's**: nothing here shares or unshares
an item; the job log names the items whose sharing differs, since the app works only for people who can see all of
them.

The app's address is `https://experience.arcgis.com/experience/<id>/#data_s=id%3AdataSource_1-ss-gauges%3A1`: the
part after `#` selects Sewells Point (object id 1 of the gauges; `feeds` writes it first) so the plot opens on its
forecast. Without a selected gauge the Embed widget has no address and shows its placeholder.

## How each control of the pages carries over

| The pages | ArcGIS Online |
|---|---|
| View menu (Forecast peak, Now, Last observed, Historical Floods, Scenario) | the "View" group in the map's layer list, one view at a time: Forecast peak (opens here), At the time of this run, Last reading, Selected time, Historical floods (one storm at a time), Scenario |
| Time slider and Play 72 hours | the Timeline under the map (24 h back to 72 h ahead, 30-minute steps) drives "Selected time": roads and buildings under water and the gauges' categories at that time. The plot keeps its own slider |
| Scenario level, 0 to 10 ft | the "Scenario level" filter over the map: one level for every gauge, ft NAVD88 (on by default) or ft MLLW, m NAVD88, m MLLW as separate entries; the water depth picture for each half foot from 2 to 10 ft NAVD88 is its own layer in the Scenario group (5.5 ft shown first, pick one) |
| Datum and Units buttons | inside the embedded plot (its own buttons); popups give each level in ft and m, NAVD88 and MLLW |
| Water depth layer (eleven blues) | pictures drawn per run for the forecast peak, the time of the run and the last reading (`xyz/<view>/{z}/{x}/{y}.png`, zoom 8 to 15); for each Scenario half foot and each past flood's highest water (`xyz/s/<set>/`, zoom 8 to 13, enlarged closer in) |
| Rivers and bay | the pages' bay layer (`bay/`, an ordinary high tide), under the views |
| Water depth on/off | the layer list's eye on each picture (the built-in layer list has no transparency slider) |
| Copy link to this view | the Share button under the map's tools; with "Include URL parameters" the link keeps the selected gauge |
| Flagged roads (orange, yellow) and Flood Affected Structures (red) | feature layers with popups: depth, ground, gauge, chance, hours flooded, year built, values, est. damage |
| Show Stormwater Drainage | the group of that name (off; pipes from 1:72,000 in, inlets and outfalls from 1:18,000) |
| Gauge boundaries | "Gauge boundaries" (off) |
| Gauge dot and ring | gauges colored by the NWS category at the time of the run, ring for the highest category in 72 h; a flagged sensor (levels.json `flagged`, from `stormsense/data/flagged.json`) is black, with the flag's message in its popup |
| A gauge click switches the plot and the counts | the gauge selected on the map feeds the embedded plot `index.html?plot=1&gauge=<id>`, which shows that gauge's forecast and counts its roads and buildings |
| Counts (roads flooded, ponded, buildings, damage) | in the embedded plot, as on the pages; also the Counts table for dashboards |
| How to read this chart and map | the link under the plot and in the notes |
| Satellite / Streets / Plain | the basemap gallery (opens on Imagery Hybrid) |

What ArcGIS cannot do the way the pages do, and the closest equivalent used:

- **The water picture at any time or level.** The pages recolor their depth tiles in the browser for any time, any
  forecast (low, forecast, high) and any Scenario level. ArcGIS Online has no such layer type, so the pictures are
  drawn ahead of time: the three fixed moments every run, each Scenario half foot from 2 to 10 ft NAVD88 and each
  past flood's highest water when the localities change. "Selected time" shows the flagged roads, buildings and
  gauges without the blue: Experience Builder's time slider sets the time of time-aware layers only, never the map's,
  so a picture cannot follow it (tried with the layers' `visibilityTimeExtent`, Dec 2026), and a picture per half hour
  would be several GB a run. Drawing the water as polygons instead was tried too: 600,000 polygons for Norfolk and
  Poquoson alone.
- **Water over open water.** Only water over land is drawn (the rivers and the bay at an ordinary tide are left to
  the basemap), which keeps the pictures to a few thousand tiles a run.
- **Datum and units on the map itself.** Experience Builder has no switch that relabels every popup and filter, so
  popups carry both datums and both units, and the Scenario filter has one entry per datum and unit.
- **The plot after a click on open water.** A click that meets no feature clears the selected gauge, and the Embed
  then shows its address in place of the plot until another gauge is clicked (the pages keep the last gauge). A click
  on land meets the localities layer and keeps the gauge. Tried and dropped: a clear polygon over the whole coast
  (Experience Builder ignores a layer without a popup) and the gauges' default data view (it always gives the first
  gauge). Reloading the app's address brings Sewells Point back.
- **Low and high forecast.** Popups give the high (90%) forecast peak's depth and the chance of flooding; the plot
  keeps the Low/Forecast/High buttons.

## Checking a change before a pull request

`tools/inundation_app_preview.py` is a stand-in for ArcGIS Online (the two services answered from the geodatabases,
the web map and the app built from `app.py` on every request); `tools/dashboard_preview.js` opens the real Experience
Builder from experience.arcgis.com against it and takes screenshots. Nothing is published.

    python -m inundation.agol.feeds --site <built site> --out /tmp/agol --only norfolk,poquoson
    python -m inundation.agol.tiles --site <built site> --out /tmp/agol/xyz --only norfolk,poquoson
    python tools/inundation_app_preview.py --agol /tmp/agol --site <built site> --port 8766 [--extent=-76.33,36.835,-76.25,36.875] &
    node tools/dashboard_preview.js --port 8766 --wait 35000 --out app.png \
        --url "https://experience.arcgis.com/experience/$(curl -s localhost:8766/ids | python3 -c 'import json,sys; print(json.load(sys.stdin)["app"])')/#data_s=id%3AdataSource_1-ss-gauges%3A1"

Steps (`--steps`) click, scroll (`wheel`) and take more screenshots. What the real app taught: an Embed's expression
must use the gauges' `-selection` data view; the Filter's ask-for-value `value` is a list of `{value, label}`; the
Timeline needs a start and end (`NOW` with offsets) or it says it has no valid time settings; the layer list shows a
group's last layer first.
