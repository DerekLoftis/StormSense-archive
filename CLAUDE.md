# StormSense: project knowledge for Claude

What the StormSense Claude projects have learned (Oct 2026). Since 2026-10-27 all StormSense code lives
in this repo, DerekLoftis/StormSense-archive (public, like all five StormSense repos, checked 2027-01-02; the move of the code to a private StormSense-model is planned); the public repos StormSense-latest and
StormSense-ensemble only hold the published pages and data. Material copied from the old Tidewatch
project's shared folder (skill code, baselines, notes, station sheet, disclosures) is under `handoff/`.

## People and goal

- Owner: Derek (Jon Derek Loftis), research assistant professor at VIMS (William & Mary). Writes in English.
- Write in US English everywhere (Derek, 2026-11-29): chat replies, docs, charts, page labels, code comments and
  commit messages say color, neighbor, harbor, meter, center, labeled, analyze, not the UK spellings.
- StormSense is VIMS's storm tide forecast and sensor service. It grew out of Tidewatch
  (John Boon's harmonic tide + ETSS surge system on web4.vims.edu, which the old project keeps).
- Goal: archive every StormSense forecast separately from Tidewatch and develop StormSense's own 72-hour
  forecast. Derek (2026-10-27) adopted Boon's "Proposed Changes to VIMS TIDEWATCH" for StormSense: m30 line
  back on the 72-h charts, Boon's m30-locked VIMS tide instead of the P-ETSS tide, own observations (no
  web4), calibrated uncertainty, flood-stage chances, XHW peak labels, and scoring of what floods people.
  Derek confers with Dave Forrest about Tidewatch itself; StormSense is Derek's to develop as he likes.

## Architecture (one pipeline, private)

| What | Where | Schedule (UTC) |
|---|---|---|
| The StormSense run: `python -m stormsense.build` | `.github/workflows/stormsense.yml` here | 00:20/06:20/12:20/18:20 via cron-job.org |
| StormSense Latest site (fore72, 7day, 30day) | public DerekLoftis/StormSense-latest, `site` branch, https://derekloftis.github.io/StormSense-latest/ | pushed by the run |
| StormSense Ensemble site (ens72, skill/) | public DerekLoftis/StormSense-ensemble, `site` branch, https://derekloftis.github.io/StormSense-ensemble/ | pushed by the run |
| Archive of the Latest site as published | `archive-latest.yml` here, `stormsense_<build time>.tar.xz` on `stormsense-YYYY-MM`; dispatched by each StormSense run with the `site` commit it pushed (input `site_commits`; also rebuilds missed builds from old site commits, which GitHub keeps fetchable by id) | after each run; :50 every 3 h as fallback |
| Gauge observations, one tarball per day | `archive-obs.yml` here, `obs_YYYY-MM-DD.tar.xz` on `obs-YYYY-MM` | 04:10 daily |
| Harmonic tide refit | `harmonics.yml` here, commits `harmonics/<ST>.json` | 2nd of month |
| Verified obs + rescoring (`archiver/verified.py`) | `verified.yml` here, release `verified-YYYY-MM` (final vs preliminary readings, every change > 0.1 ft, the month's runs rescored); `data/verified/status.csv`, `cadence.csv` | 10th monthly 05:30 (Derek 2026-11-27); each month rechecked until NOAA verifies / USGS approves all of it |
| CREST review pages (`python -m crest.build`) | `crest.yml` here; releases `crest-data` (finished months), `crest-pages` (site zip); Pages at /StormSense-archive/crest/ once var `CREST_PAGES=true` | daily 13:40 via cron-job.org (GitHub cron 14:40 fallback) |
| Inundation maps (`python -m inundation.site`) | `inundation.yml` here; releases `inundation-prepared` (each locality, prepared once), `inundation-pages` (site zip); Pages at /StormSense-archive/inundation/ | after every StormSense run |

- Publishing: the run force-pushes each site as one commit to the public repo's `site` branch and sends a
  `publish` repository_dispatch; the public repo's `deploy.yml` (on main) deploys that branch to Pages
  (the github-pages environment only takes the default branch). Needs secret `STORMSENSE_PUBLISH_TOKEN`
  here (fine-grained, Contents read/write on both public repos); without it the run builds and archives
  and warns "not published". Pages source stays "GitHub Actions".
- Pages are self-contained: jQuery + Highcharts 6.2.0 from the site's own `jslib/` (no CDN; Derek's
  browser hung on CDN scripts). `stormsense/charts.py` writes them (the old styler's JS ported).
- Run archive: `ensemble_<cycle>.tar.gz` (latest.json with `"obs_basis": "stormsense"`, ens72 csv/json,
  members_native.json, skill/) and the cumulative `skill_scores.csv.gz`, `flood_scores.csv.gz`,
  `skill_runs.csv` on this repo's `ensemble-YYYY-MM`; `fore72_history.csv.gz` (hourly record of every
  published fore72, what the cone is built from) on `stormsense-YYYY-MM`. Runs before 2026-10-27 are on the
  public StormSense-ensemble's `ensemble-2026-10` release; `stormsense/releases.py` reads both.
- The run is started by cron-job.org (workflow_dispatch on stormsense.yml at :20 past 00/06/12/18 UTC; Derek
  2026-10-28); GitHub's own schedule was removed from stormsense.yml because it ran late and doubled runs.
  `SCHEDULE` in build.py must match. archive-latest, archive-obs and harmonics keep their GitHub schedules.
- The old DerekLoftis/StormSense_forecastmodel (ssmodel/) was folded in as `stormsense/`.
- Repository traffic (Derek, 2027-01-02): `repo-traffic.yml` (Mondays 09:15Z) runs `tools/repo_traffic.py`, which merges
  GitHub's 14-day clones, views, referrers and popular pages plus forks, stars and watchers of the five repos into
  `data/traffic/*.csv` and warns on a new fork. Needs secret `TRAFFIC_TOKEN` (fine-grained, Administration: Read-only).
  Clones are mostly our own Actions runs and Claude sessions; views and referrers show outside interest.

## The run (`stormsense/`)

- `stations.csv` (first written by `tools/make_stations.py`, edited by hand since): 112 stations, 38 from before plus 37 added
  2026-10-27 (the Tidewatch stand-in stations) and RAPV (Tappahannock, NWPS MLLW stage, P-ETSS est2345) 2026-10-28, and VIMS (Gloucester Point; stand-in alias of YRCG until the boat basin GreenStream gauge is installed) 2026-10-28. `obs` is a source chain tried in order (`coops:<id>`,
  `nwis:<site>` param 62620 NAVD88, `nwps:<LID>` stage via datum, `vdem:<site id>` a sensor on VDEM's map, `thredds`, `floodvision`, `greenstream`);
  `stage_datum`/`stage_to_mllw_ft` convert NWPS stages; `petss_point` (P-ETSS csv point, proxies for
  stations without one); `tidewatch_id` (the Tidewatch f36 member); `alias_of`; `suspect_obs`.
  A source whose newest reading is >2 h old is filled in after it by the next source in the chain
  (`obs._fill_stale`; since 2026-12-28 also one stuck on a value since its last live reading, as NWPS WRDV2 at 0 ft
  from 24 Dec, with the VDEM map behind it, and since 2026-12-29 one whose last 3 h stay within 0.02 ft, as WRSV2
  flickering between 0.00 and 0.01 ft, unless it rests on the station's floor). Since 2026-12-29 (Derek: a fallback for every station where one
  exists) NWPS stands behind every CO-OPS gauge and every USGS gauge NWPS carries (`stage_to_mllw_ft` measured
  against the first source: the USGS "IN MLLW" stages differ from our MLLW by up to 0.17 ft), VDEM's map behind 18
  NWPS gauges that are its own sensors (ARPV, FEDV, RAPV with `sensor_offsets.json`), and CHVM's USGS gage height
  (`nwis:01651730/00065`) behind NWPS; NMDV has `nwps:NMDV2` behind USGS (MLLW = stage - 0.112, Nov 2026 storm outage).
  CRAM/PRLL (VIMS's own sensors, not on VDEM's map) come from GreenStream's public dashboard since 2026-12-05 (Derek):
  `gsdash:<site id>`, `stormsense/gsdash.py` reads the page's ApexCharts `stageChart` with headless Chromium
  (Playwright, installed in stormsense.yml, archive-obs.yml and harmonics.yml), setting the Filter dates for 40+ days;
  readings are ft NAVD88 (Chickahominy matched Tidewatch's GS01/GS02 NAVD88 record to 0.01 ft). A session cannot
  reach the dashboard (proxy 403); Derek's built-in browser can. USAR = CRSM and USNR = NMDV are
  the same USGS sites. Datums ft above MLLW in `data/datums/<ST>.json` (NOAA or VDatum).
- Added 2026-11-29 (Derek, after the gauge inventory of 28 Nov): RESV (Jones Creek at Rescue Road, VDEM, `nwps:RESV2`
  NAVD88), LABV (SW Branch Back River at Langley Marina, USGS 01679024 since May 2026, NWPS LABV2 in MLLW) and WNMV
  (West Neck Creek at Dam Neck Road, USGS 02043155, WNCV2 NAVD88; in Derek's workbook all along). VDatum is not
  reachable from a session, so their datum sheets are carried over from Sewells Point by the difference of the two
  gauges' mean high and low waters over 30 days (`_source` in the file; the same sum gave JLMV's sheet within 0.06 ft
  and LONV's within 0.2). USCB and USSC are `alias_of` CHIV and SAXV: USGS ended its own record at Chincoteague and
  Saxis on 2026-04-01, the gauges report through VDEM and NWPS, and the two ids had published nothing since. An alias
  stands on its gauge's NAVD88 offset and takes its gauge's stored harmonic fit (`build.tide_for`).
- A station that follows another gauge (`data/follows.json`, Derek's pick 2026-11-29): HPKV, Cameron Run at Huntington
  (Fairfax County's gauge, `nwps:HPKV2`, hourly, no published datum, read as NAVD88). Its sensor only sees the top of
  each high tide: above 1.9 ft it reads the Potomac at Alexandria (AXTV) plus 0.31 ft, and a third of the time the
  channel rests on 1.57 ft. The run models it on AXTV's record, tide, members, model member and pick (in ft above MLLW
  the two read the same numbers: HPKV's datum sheet is AXTV's with NAVD88 0.31 ft lower), then publishes it with
  nothing below its floor (`build.hold`), its own readings as Observed and as the truth it is scored on, and no m30
  line. Readings resting on the floor are not a stuck sensor (`obs.qc_flags` `floor`). Its NWS levels (10/11/14/17 ft)
  are for river floods. The 0.31 ft is water, not datum (Derek, 2026-11-29: Cameron Run, like Hooff Run beside it, is
  a rainwater drainage canal into Hunting Creek and on to the Potomac, so its sensor misses the bottom of the tide but
  is invaluable for upper watershed flooding), so `follows.json` marks it `sets_inundation` and the inundation maps put
  the Cameron Run / Hunting Creek watershed (HUC-12 020700100302, Hooff Run included) on the nearer of HPKV and AXTV.
- Sensors on VDEM's map (VFMS, vdem.greenstream.io; Derek 2026-11-29: assume every VFMS sensor broadcasts NAVD88, add
  the VIMS Mathews sensors first, then HRPDC's, then Newport News's and Virginia Beach's GreenStream sites under new
  ids): `stormsense/vdem.py` reads the map's own WebSocket feed (no key) for the source `vdem:<site id without SITE#>`;
  a level is the sensor's surveyed elevation (`sensorElev`) minus the reading, and a reading of no distance is a sensor
  not yet set up. One run asks for all its sensors at once (`observe.gather` calls `vdem.prefetch`). A session cannot
  carry WebSockets: this source only works on Actions, so a local build needs `STORMSENSE_OBS_DIR` files for these
  stations. Added 2026-11-29: RGIV (Ragged Island Creek at US 17; NWPS RGIV2 has NWS's levels and no readings) and
  HRPDC's HRBT, HRCS, HRDP, HRBB, HRBF, HRLY, HRNW, HREC, HRSP, HRWC, HRSW (ids made here, Est. flood levels by MHHW
  transfer only, datum sheets carried over from Sewells Point). Not added: Chisman Creek at Allens Mill Rd (marked
  Local, 1.7 ft below its neighbor), Mapleton Bridge (3.9 ft below West Neck Creek), Lucas Creek at Gwynn Circle (sees
  only the top of the tide) and three Gloucester sensors without an elevation. GreenStream's survey sheets of 17 Nov 2026
  give the Mathews sensors' elevations (East River 5.69, Winter Harbor 5.63, Horn Harbor 7.89, Piankatank at Roane
  Point 8.27 ft NAVD88); the map already uses the first three, and Roane Point was not on it yet. TPLD (East River at
  Town Point Landing), WHLH (Winter Harbor Landing) and HHMH (Horn Harbor Marina) joined on 2026-11-29 with 11 days of
  record: a neighbor's tide carried over, datum sheets from MHW and MLW against Sewells Point with its diurnal
  inequality scaled by the range (do them again at 30 days), Est. flood levels from Derek's workbook. RPLP (Piankatank
  River at Roane Point Landing) joined on 2026-11-30, when the map showed it, the same way (13 days of record; it reads
  0.30 ft above WCKV with the same range; Est. levels by MHHW transfer only; its storm readings include waves and
  readings at its face, which `vdem.levels` drops as readings of no distance; Derek 2026-11-30 saw the control box temperature dip at those times: every no-distance reading carries an error temperature, -40 F at TPLD/WHLH, 30.2 F at RPLP, so it marks the same readings and needs no rule of its own; TPLD's and WHLH's peak gaps were such readings, the water within the sensor's minimum range). RESV has the map's feed (`vdem:`) behind NWPS. Newport News's and Virginia Beach's GreenStream sensors
  (Derek 2026-11-29: all NAVD88) joined the same day under new ids NP (Newport News) and VA (Virginia Beach), so that
  nothing starts NN or VB (the retired ids): NPHP, NPLC, NPSC, NPSK, NPSR and VALI, VACL, VALR, VACB, VALM, VAPH, VASP, VAWC. Five map sensors are
  the same sites as NWPS stations already in (Leeward Marina JLMV, Salters Creek at 25th SLRV, Warwick River WRDV and
  WRSV, Long Creek Canal BBIV, Hunts Pointe HPPV); JLMV and WRDV, whose two records agree, have the map behind NWPS; since 2026-12-29 (Derek, after NWPS held
  WRSV2, SMSV2 and WCKV2 at 0 ft from 24 Dec) so do WRSV, SMSV (map level - 0.38 ft, `sensor_offsets.json`: the first run on the map showed November's +1.16 ft
  wrong by 1.54 ft against Sewells Point and Leeward Marina) and WCKV.
  A sensor whose surveyed elevation is off gets a correction in `data/sensor_offsets.json` (`offsets`, added in
  `obs.read_source`), with its `navd88_above_mllw_ft` set on the corrected readings so its MLLW record is unchanged:
  NPSC (Salters Creek at 16th St, Derek 2026-11-29) read 0.67 ft above Fort Monroe, Sewells Point and Leeward Marina
  with the same range and timing, while the StormSense sensor it replaced (NN02, Derek: NN01 Shellabarger Dr, NN03
  Leeward Marina, NN04 24th St) read 0.08 ft below Sewells Point in Jan 2025; it takes -0.67 ft until GreenStream or
  the city surveys it again (the map gives its face as 21.98 ft NAVD88). SLRV reads about 0.25 ft below the harbor
  gauges (not corrected).
  Not added: Brock Center (0.3 km from LHNV, its tide 0.7 ft above its neighbors), Broad Bay at N Alanton Dr (2 ft
  above its neighbors), Rudee Inlet and Fox Run Canal (records too noisy), and Stoney Run at Old Courthouse Way, Holland
  Road Canal and Wolfsnare Creek at Laskin Road (they see only the top of the tide).
- Just outside Virginia (Derek 2026-11-29, from the inventory's tidal candidates): BLDM, Anacostia River at Bladensburg
  (`nwps:BLDM2`, hourly; its stage is NGVD29: NAVD88 = stage - 0.76 ft by NOAA VERTCON, which puts its high waters
  0.07 to 0.1 ft above Cheverly, Kenilworth and Washington Channel, all NAVD88), datums carried over from WADC by mean
  high and low waters; and CHVM, Beaverdam Creek near Cheverly (USGS 01651730 through `nwps:CHVM2`, gage datum 0.0 ft
  NAVD88), which bottoms out like HPKV: it follows WADC + 0.07 ft with a 0.15 ft NAVD88 floor (`follows.json`; 37% of
  readings rest on 0.13 to 0.18 ft) and rises with rain as well. Est. levels for both by MHHW transfer from WADC and AXTV.
  The inundation maps draw a gauge that follows another but never take their water levels from it (`inundation`
  `tether.stations` leaves out every station with `follows`), except one marked `sets_inundation` (HPKV).
- Station ids renamed 2026-11-29 (Derek: the USGS gauges take the 4-character ids proposed in his workbook's StormSense
  Ensemble tab, GS01 and GS02 become CRAM and PRLL; he moves the VIMS StormSense pages to them within a week):
  USFM FTMV, USJT JSFV, USLI LHNV, USPT ELZV, USSF NMDV, USBK BKNV, USBC BLYV, USHR HMNV, USLB LONV, USLR LRBV, USLN LTCV, USNC NMCV, USTC THAV, USWN WNMV, USSB NCSV (NSWV since 2026-12-09), USMB BCMV, USBM BMCV, USPA EREV, GS01 CRAM, GS02 PRLL.
  `data/renamed.json` is the list. `stations.current` reads every older archive under today's id (run tarballs, scores,
  fore72 history, obs days, CREST's cached runs, prepared inundation tables and static.json, verified state), and
  `stations.former_files` writes each published file under its former name too (a page that forwards, a copy of each
  CSV/JSON; CREST pages `crest_<former>.html` forward) so that outside links keep working. Tidewatch's own ids
  (`tidewatch_id`, the aliasing notes below, tools/hindcast_ensemble.py) stay as Tidewatch has them. Not renamed (not
  highlighted): USAR, USBB, USCB, USSC, USNR. USLN-X became LTCV-X on 2026-12-15 (Derek; Tidewatch's own name
  for the webcam beside LTCV; the VIMS page folder is ltcv-x).
- NCSV became NSWV on 2026-12-09 (Derek): USGS 01484812 is NWS's NSWV2 (Nassawadox Creek near Bayford), the station
  Tidewatch lists as NSWV; Tidewatch Latest and TIDE dropped NCSV/USSB (web4's USSB series is Hampton River's moved
  0.347 ft). renamed.json maps both USSB and NCSV to NSWV, so `stations.FORMER` holds a list of former ids per station
  and files are written under both former names.
- A sensor's false level (`data/false_levels.json`, `obs.qc_flags` flag 5; Derek 2026-11-29): Ragged Island Creek's
  radar falls back to 2.72 to 2.82 ft NAVD88 (328 readings in four months). A reading in a station's band is kept only
  where the water is passing through it (within 0.15 ft of the line between the readings outside the band on either
  side). RESV has the same band on Derek's reading of its chart.
- Flagged sensors (`stormsense/data/flagged.json`, manual; `flagged_auto.json` beside it for the automatic reliability
  check; both read by `stormsense/flags.py`; Derek 2026-12-06): VALR (Laskin Rd) since 2026-11-29 00:00Z, readings wrong
  (likely vandalized, maintenance scheduled by Virginia Beach). A flag never removes a sensor or its archive. While it
  lasts: Latest and Ensemble charts carry a black banner "Flagged: Observation Anomalies at this Sensor May Cause Storm
  Tide Forecasts derived from them to be Temporarily Unreliable" (`flags.MESSAGE`; fore72 JSON `flagged`, index rows
  "Flagged"); the run uses none of its readings inside the flag (Derek's pick, 2026-12-07): its fore72 starts at the
  run's time from its tide (fit and m30 from the readings before the flag) and the guidance, with no residual handover,
  and every chart draws the flagged readings in light gray as "Observed (flagged, not used)"; skill does not use its readings as truth and keeps its pick on P-ETSS; CREST masks its readings and drops
  scores and floods that meet the flag (`crest.build.without_flagged`), keeps it on the maps in black (feeds `flagged`,
  `flag_note`) and lists its forecasts as "Flagged sensor"; the inundation maps draw it black and put its roads and
  buildings on the nearest unflagged gauge (`status.Flagged`, levels.json `flagged`). Set `until` when it is fixed.
- Automatic flags (`stormsense/reliability.py`, Derek's ask 2026-12-06; approved 2026-12-07 to run every 6-h build, PR 64): every run compares each
  gauge's last 72 h with its 4 nearest gauges by water (`data/water_neighbors.json`, least-cost paths through the CoNED
  topobathy at or below 0.3 m NAVD88 on a 64 m grid, `tools/water_neighbors.py`; USBB in Back Bay has none). A
  neighbor's level is carried over by a lagged linear fit on the 21 days before; N = Derek's S of the best neighbor.
  Anomalous = N < 0.45 plus a sensor signature (pinned 3-h stretches, jumps > 4 ft in 3 h the neighbor does not make,
  or a quarter of readings > 1 ft below the neighbor); low N without one is `departs` (rivers after rain: ARPV, FEDV,
  LENM, WNMV after the Thanksgiving nor'easter), never flagged. Two anomalous runs start a flag, two runs with N >= 0.6
  end it; stormsense.yml commits `flagged_auto.json` when it changes; `reliability.json` on the Latest site lists every
  station. Backtest Nov 20 to Dec 5 2026 (64 runs): only VALR, flagged 2 Dec 12:20Z. Weekly forecast S < 0.45 was
  tried and rejected as the trigger (it flags rivers in flood and had no scores for VALR).
- CREST opens on Sewells Point (`crest.schema.HOME`, Derek 2026-12-06): the dashboard's forecast list puts SWPT first
  in each run and flagged sensors last (feed column `home`), its Station report panel opens on SWPT, and the GitHub
  map opens SWPT's popup with SWPT first in the station table.
- A gauge under 29 days old (`tide.carry_over`, used by `build.tide_for`): its tide is the best of its four nearest
  neighbors' stored fits with each tidal band scaled and shifted to fit its record (four days are enough; 0.03 to
  0.07 ft off after 11 days in a test with a surge in the record). Its own 13-constituent fit takes over at 29 days,
  and the monthly refit stores one only from 29 days on.
- `tools/vdem_sites.py` + `tools/sensor_search.py` (workflow `vdem-sites.yml`: by hand, on a pull request that changes
  them, and on the 1st of February, May, August and November, Derek's quarterly search for new sensors): the sensors on
  VDEM's map, a named site's whole record, a tide test of every water level sensor in tidal Virginia with its mean
  high and low waters and false readings (TIDE lines), then every NWPS gauge and USGS water level site in Virginia
  against `tools/sensor_snapshot.json`, the lists at the last search (NEW and GONE lines, SNAPSHOT to commit once the
  new ones have been looked at). Read the job's log (artifacts are not readable from a session). The map carries more
  than VDEM's own gauges: HRPDC's, Virginia Beach's and Newport News's sensors and VIMS's in Mathews.
- `observe.py`/`obs.py`: 40 days of every gauge's own record, QC'd, 6-minute, ft MLLW. No web4. QC: range -4..14 ft
  MLLW, rolling-median spike (0.5 ft off the median of 15 readings; since 2026-12-29, Derek, a reading within 0.25 ft of
  its neighbors' mean or within 0.5 ft of the last reading kept before it still posts, and the readings the check takes
  out go to the 7day/30day `spike_ft` column, never into CREST or skill, which read the QC'd record), step blocks (a jump > 1.5 ft + 1.5 ft/h that jumps back within 6 h, or is still open
  at the record's end; `_step_ok`, added after YRCG's 26 Nov 2026 15.4 ft NAVD plateau on web4/NWPS, which
  CO-OPS's own feed never had), stuck runs.
  `STORMSENSE_OBS_DIR` reads local `<ST>.csv` instead (testing).
- An outage is a gap, never a line (Derek, 2026-11-27): the run's `observed` column (`station.on_grid` with
  `obs_gap`: 30 minutes, or twice the gauge's own reporting step) is blank where the gauge was silent, the charts
  break their Observed and Residual lines there (`charts.pts` with `gap`), and the readers of archived runs
  (`skill.read_run`, `archive.read_run`, `crest/inputs.py`) drop the lines older runs drew (`obs.without_bridges`:
  12 or more readings in one straight line).
- `tide.py`: UTide, 27 constituents no Sa/Ssa (13 under ~6 months), stored fits `harmonics/<ST>.json`
  or fitted per run from 40 days (>=29 d). m30 lock: tide shifted so its mean over the last 30 days of
  observations equals m30 (only when >=15 days observed). m30 drawn on fore72 as a VIMS-teal line.
- `thresholds.py`: NWS categories from NWPS per gauge datum, plus `mllw`; fallback `data/thresholds_fallback.json`.
- Estimated flood categories (Derek, 2026-11-28): where NWS sets none, `stormsense/data/thresholds_estimated.json` (ft NAVD88)
  fills them in, listed under `estimated` in thresholds.json and `flood_levels_estimated` in fore72 JSON; charts label
  them "Est. Action 3.70", the inundation maps "Est." in popups, plots and tables; flood scoring (`skill.run`) keeps NWS's
  own only. Method in the file's `_about` (mean of an MHHW transfer from the 3 nearest NWS tide gauges and impact levels
  from the inundation tables within 3 km; left-one-out MAE 0.44/0.50/0.55/0.78 ft). `same_site`: USCB, USSC, USAR are the
  USGS sites of CHIV2, SAXV2, CRSM2 and LTCV-X is LTCV, so they take those NWS categories. 61 stations have NWS categories (USBB = BGCV2 and NSWV = NSWV2 since
  29 Nov: NWS covered them all along, stations.csv lacked their `nws_lid`); remove a row from the file when NWS sets the gauge's own. A row with `replaces_nws` replaces NWS's own levels where they are wrong (NWS's kept under `nws_own`; then
  that gauge is no longer flood-scored): JLMV (Derek, 2026-12-08: NWS's 7/9/10/11 ft NAVD88 sat 5.8 ft above its MHHW and
  the Thanksgiving 2026 nor'easter, 6.23 ft, never reached Action) takes SLRV2's 3.0/3.5/4.0/5.0, and so does NPHP. ARPV's Moderate/Major (river gauge) are not estimated.
- `members_run.py` + `members.py`/`petss.py`/`etss.py`/`psurge.py`: P-ETSS, ETSS (surge only, tgftp;
  403 from the sandbox), STOFS-2D/3D, CBOFS, NWM short/medium, NWS official, NHC P-Surge, Tidewatch f36
  px30 from web4 (the one web4 read; NAVD CSV + our navd88). `station.py` lines them up with the gauge
  (median obs - member over the last 24 h, >=30 obs; NWS and Tidewatch not shifted); P-ETSS and ETSS also
  keep their surge (`petss_surge_ft`, `etss_surge_ft` in ens72) so the model puts it on our tide.
  Every member must reach the grid's last point (t0 + 72.0 h, 721 steps): P-ETSS stopped at 71.9 h until
  2026-11-28, so the final fore72 value lost it and jumped toward the tide. A member that ends early fades out of the
  StormSense blend over its last 3 h, and fore72 eases wherever its guidance changes, not only at band edges.
- StormSense model member (`surge.py`, `corrector.py`): gauge residual handed over (TAU 12 h) to a
  1/RMSE^2 blend of the members' surges on our tide, then the site predictor-corrector from the last week
  of archived runs. `stormsense_raw` = before the corrector (reference only).
- Primary forecast (fore72, `station.primary`): m30 tide + residual of the picked guidance per band
  (0-12/12-36/36-72, fallback P-ETSS > StormSense > ETSS > baseline, point by point), handed over from the
  gauge's current residual, eased 1 h at band edges. `data/guidance.json`: `{"mode": "adaptive"}` or
  `{"mode": "override", "override": "petss"}`. Chart names its guidance under the disclaimer.
- Cone (`uncertainty.py`): 10th/90th weighted percentiles of StormSense's own past errors (obs - fc) by
  lead hour, 30-day window, weight exp(-age/7 d), other stations x0.1; >=8 verified forecasts or it falls
  back to P-ETSS's spread. Flood chance = weighted share of whole past error trajectories added to the
  forecast whose maximum reaches the level; shown as "Action 2.39 (12%)" on NAVD charts and in fore72
  JSON `chance_of_reaching_within_72h`. The old P-ETSS cone held only 33% of obs at 0-12 h.
- XHW labels (`flood.py`): forecast high waters >= Action - 0.5 ft (NAVD charts) or > HAT (MLLW
  charts), "(XHW: 4.23)" in chart units; also `xhw_peaks` in fore72 JSON.
- Products: fore72 fields `date_time_z, astro_tide_ft, surge_ft, bias_ft, residual_ft, SSforecast_ft,
  SSforecast_p10_ft, SSforecast_p90_ft, surge_p10_ft, surge_p90_ft, m30_ft`; 7day/30day `date_time_z,
  water_level_ft, astro_tide_ft, residual_ft` (our obs, our m30 tide); ens72 one column per member plus
  `primary_ft` (+p10/p90). Every CSV has a .json twin. Metadata PDFs + JSON in `data/metadata/`
  (tools/make_metadata.py; Liberation Sans). Derek said to stop tweaking the PDFs.
- Skill (`skill.py`): every archived run x station x member scored per window: bands 0-12/12-36/36-72
  (pick), 0-36, 0-72, `full` (member's own period), 6-h segments 0-6..66-72; plus high waters (peak-height
  and timing error, hit/miss/false alarm per NWS category, `flood_scores`). Truth = the gauges' own obs;
  runs on Tidewatch's basis (no `obs_basis`) are read from their NAVD CSVs + our navd88. Last 5 days
  rescored each run (`--rescore-all` or old-format cache rescoring all). Three tables per station
  (under each ens72 chart, `skill/tables/<ST>_skill_*.csv|json`) and over all stations (`skill/`),
  ordered by SS-Skill over each forecast's period. Pick: best recent skill (10 d, e-fold 3 d), must lead by
  0.01 for 2 updates; P-ETSS until 7 days verified and >=12 scores. Never picked: tidewatch, baseline,
  tide, stormsense_raw, primary; suspect stations USSC USAR USCB USNR NSWV CRAM USBB stay on P-ETSS.
- Index pages (Derek, 2026-12-03): the Latest and Ensemble index tables list the stations in the order and groups of the
  Tidewatch Latest index (NOAA, USGS, VDEM, StormSense and Other, Legacy Feeds), from `data/index_order.json`
  (`tools/tidewatch_order.py` rewrites it from Tidewatch's index.html; `notes` are by hand). StormSense-group names take
  Tidewatch's source in parentheses ("(HRPDC) ..."), former ids show in gray, and a station without a chart this update
  (or not in StormSense: GNTD, a typo for GTND, dropped 2026-12-05) keeps a gray empty row. As on Tidewatch, `#`
  counts every row and `No.` the rows of each group (Derek, 2026-12-04); the NWS gauge column says just "Est." (its
  categories in a hover title) to keep the column narrow.
- Testing locally: `PYTHONPATH=. STORMSENSE_OBS_DIR=<dir> python -m stormsense.build --now
  2026-10-27T00:20 --stations SWPT,JSFV --latest /tmp/l --ensemble /tmp/e --work /tmp/w [--no-skill]`.
  A pull request runs a dry build of 22 stations (plus the gauges VIMS, USCB, HPKV and CHVM stand on) on Actions and keeps the sites as an artifact.

## Sensor distance map (`tools/sensor_distances.py`, Derek 2026-12-06)

- ArcGIS Online web map "StormSense Sensor Distances" (folder "StormSense Sensor Network", Imagery with Labels):
  StormSense's sensors (cyan, black labels with a 1 px white halo) and the reporting non-tidal gauges of
  `tools/data/nontidal_va.csv` (workbook "Non-tidal VA" tab, purple), each set linked by its Gabriel graph (all pairs
  would be ~6,000 and ~90,000 lines), the geodesic distance at each line's middle with a 1 px black halo.
  `pairs_tidal.csv` has every pair. Non-tidal labels: NWPS id without the state digit, whole id where that is a
  StormSense id (BMCV2), else 4 letters made from the name (`id_estimated`). `sensor-distances.yml` publishes on main
  when stations.csv or these files change, and by hand (`map` = rebuild rewrites the web map); sharing is Derek's.

## Hindcasts and the Catch the King event archive (Derek 2026-12-07)

- `catch the king flooding events/2026/<event>/` (folder names as on Derek's list: "1. Wet Run" Sep 11-13,
  "2. September Full Moon tides" Sep 26-Oct 1, "3. Catch the King" Oct 9-11, "4. October Full Moon tides" Oct 25-30,
  "5. Fall Storm Tides" Sep 23-Oct 24, "6. Thanksgiving nor'easter" Nov 25-29; `events.json` beside them): the
  StormSense forecasts of each mapped flooding event, its window one day wider either side, written by
  `tools/event_archive.py` (hourly forecast table, forecast and observed high waters, 6-minute observations, and the
  whole 6-minute fore72 CSVs for Catch the King). Archived forecasts as published where StormSense has them, a
  hindcast where it does not (`source` column).
- What is archived: ensemble runs from 2026-10-16 00Z (the `stormsense` member from Oct 21 18Z, `primary` from Oct 27
  12Z), Latest fore72 builds from Oct 21 17:26Z (the old system, 38 stations, until Oct 27 06Z; the current pipeline
  after). Nothing before Oct 16: events 1 to 3 and most of 5 are hindcasts.
- `tools/hindcast_replay.py` replays `stormsense.build` cycle by cycle with nothing from after each run's time:
  gauge records from local files, model runs by NOAA's posting time (`tools/hindcast_prefetch.py`: STOFS-2D/3D, NWM,
  CBOFS from the AWS buckets, with each file's Last-Modified), NWS forecasts by issue time and Tidewatch's f36 from
  the tidewatch_archive run tarballs (+ `nws-backfill`), and skill, pick, corrector and cone from the replay's own
  earlier cycles in a local store that stands in for the releases (start a week or more before the first cycle kept).
  P-ETSS, ETSS and P-Surge were archived by nobody before Oct 16 (NOMADS keeps days), so a hindcast's fore72 is the
  StormSense model member or the adaptive pick among STOFS, NWM and NWS, and its guidance line says "Hindcast".
  About 90 s a cycle on one core; stations are independent, so run station groups as separate chains in parallel
  (OMP_NUM_THREADS=1). The replay removes the work folder's `fore72_history.csv.gz` before each cycle: build.py does
  not download it again when it is there, and a stale copy gave cones made from one run.
- `tools/hindcast_obs.py` + `hindcast-obs.yml` (by hand, and on a pull request that changes them) read back the
  records a session cannot reach (VDEM's feed, NWPS stages from the Iowa Environmental Mesonet's HML archive, the
  THREDDS gauge, GreenStream's dashboard) into a tarball on the release `hindcast-inputs`. VDEM's feed only counts
  hours back from now and does not answer for months of a busy sensor's record: half the sensors gave nothing for
  July to October 2026 when asked in December.

## CREST (`crest/`, design: https://claude.ai/artifact/3nm4xQmmyPP1BMSgBUNWob)

- Chart Review and Evaluation Statistics Tool, StormSense's counterpart of Tidewatch's TWiST (tidewatch_archive
  `twist/`). One self-contained `crest_<st>.html` per station (Highcharts + Leaflet inlined, `?embed=1`, `?datum=NAVD`,
  `?units=m`, `?period=`, `?theme=light|dark`, `#tab`), `index.html` map (Esri Ocean basemap, coastline fallback
  inlined), `feeds/` CSV + GeoJSON. `?embed=1&view=forecast#run=<cycle>&show=<member>` is the compact one-forecast
  chart the ArcGIS dashboard embeds (hash arguments re-point it without a reload); `&name=1` keeps the station name.
- Link options (Derek, 2026-12-09, for the VIMS StormSense sensor pages; named like the inundation maps'; a link without
  them opens as before: MLLW, feet, last 30 days, Leaderboard, Sewells Point): station pages take `datum=mllw|navd88`,
  `units=ft|m`, `period=30d|7d|month` (the month so far)`|2026-11|nov-2026` (or `month=11&year=2026`), `tab=` or `view=`
  (leaderboard, lead-time, over-time, forecasts, ensemble, floods, gauge, downloads; `view=forecast` stays the one-chart
  view), `run=<cycle>|latest`, `show=petss,nws`, `conditions=high|calm`; `index.html` takes `period`, `guidance`,
  `color=S|bias|best|cone|coverage`, `station=<id>` (the popup it opens on) and passes datum, units and period to the
  station pages. "Copy link to this view" (`linkNow`) writes the link for the page as it is. Parsing is in `common.js`
  (`datumArg`, `unitsArg`, `periodArg`). The ArcGIS dashboard takes none of these (it has no URL parameters set up).
- ArcGIS Online (VIMS org vims-wm.maps.arcgis.com, folder "StormSense CREST", secrets `ARCGIS_URL` + `ARCGIS_USERNAME`/
  `ARCGIS_PASSWORD` or `ARCGIS_API_KEY`): `crest/schema.py` is the one list of feed columns, types, labels and guidance
  colors (the pages' colors too); `crest/arcgis_push.py` overwrites seven hosted layers in place on every run, typed
  from the schema (Stations, Daily Skill, Flood Events, Leaderboard, Lead Decay, Forecasts, Changes; read-only;
  Forecasts is ~15 MB, and a file over 5 MB that one request does not get in goes up in parts; each layer's line in
  the job log says how long it took, and a publish ArcGIS has not finished in 20 minutes is reported and left to
  finish, never sent again);
  `crest/arcgis_dashboard.py` builds the web map and the ArcGIS Dashboards item "StormSense CREST Forecast Archive" and
  creates them once (edits made in ArcGIS are kept; the workflow's `dashboard` input, `CREST_DASHBOARD=rebuild`,
  writes them again). Sharing is Derek's: never change it from code. Check dashboard edits before a PR with
  `python tools/dashboard_preview.py --site <built site>` + `node tools/dashboard_preview.js` (the real Dashboards
  app against a local stand-in for the layers; nothing is published). What that taught is in arcgis_dashboard.py's
  docstring (Arcade number patterns need `#,##0`, dates print in local time unless Arcade formats them, ...).
  The items are public (Derek, 2026-11-26): a session opens the real dashboard at
  `https://www.arcgis.com/apps/dashboards/<dashboard item id>` (the org's own host is not reachable from a session).
- Reads skill_scores/flood_scores.csv.gz (newest ensemble release), run tarballs (reduced to work/runs/<cycle>.json.gz,
  cached by actions/cache), obs-YYYY-MM day tarballs (`obs_<day>/6min/<ST>.csv`; the newest hours come from the run
  tarballs' own `observed_ft`, since the obs archive is daily), data/index/obs, NWPS levels. Periods 30d, 7d, each month;
  stations start on their `added` day. Default guidance = published fore72 (`primary`). Change markers:
  `crest/changes.csv` (add a row for each model or pipeline change). Derek's decisions 2026-11-25 are in the design doc.
- Floods (`stats.events`): observed water at or above NWS Action, exceedances under 12 h apart are one flood. A flood
  the gauge's record ends in is not over. With its highest water in the record's last 3 h it is `ongoing` (feed
  `status` "In progress", "+" in the dashboard's table): the highest water so far is listed and no guidance's peak
  error is given. After that it is `past_peak` ("Past peak"), scored against its highest water so far; below Action it
  is "Ended". The daily run sees observations to about 12:18Z, so a flood on the run's morning is complete the next
  morning.
- Local test: `python -m crest.build --out /tmp/c --work /tmp/cw --scores scores.csv.gz --floods flood_scores.csv
  --picks picks_history.csv --runs ensemble_*.tar.gz --obs-dir <dir of ST.csv> --offline --stations SWPT`.

## Inundation (`inundation/`, pilot 2026-11-25; details in `inundation/README.md`)

- Derek's ask: tie his HUC-12 depth grids (1 m, -2 to 10 ft NAVD88 in 0.25 ft steps, on an external drive; to be
  hosted on mobjack.vims.edu `VIMS_PHYS`) to the nearest gauge's observations and fore72, and flag roads (VGIN
  centerlines cut into 5 m pieces) and VGIN building footprints. Roads over 0.5 ft deep orange, ponded (0.25 ft)
  yellow, buildings over 0.5 ft red.
- `python -m inundation.prep --fips 51710 --name norfolk --out <dir> --work <dir> [--gdb]` once per area: each piece
  and building gets `ground_ft`, `connect_ft` (lowest level at which water reaches it), `ponded_ft`, `flooded_ft`,
  `huc12`, `station` (nearest gauge; `inundation/tether_overrides.csv` forces a HUC-12 to a gauge). Until Derek's
  grids are hosted, depth comes from the 1 m CoNED topobathy DEM on NOAA's bucket (bathtub joined to tidal water).
  `python -m inundation.status --prepared <dir> --name norfolk --site <Latest site dir> --out <dir>` per run:
  state now / at the forecast peak / at the 90% level, hours flooded, GeoJSON for hosted layers, `levels.json` for
  the area's self-contained map page (`inundation/page.py`, `templates/map.html`).
- Since 2026-11-26 (Derek's asks): water also travels through the city's stormwater pipes (`drainage.py`,
  `drainage_sources.json` per FIPS; static like Norfolk's TITAN), floodwalls from the USACE National Levee Database
  hold it back and cut the pipes (`barriers.py`), a click on a red building names it "Flood Affected Structure" (Derek, 2026-11-27; the "Flooded Building" labels on the map are gone), and buildings get
  year built, assessed value (`value.py`, `value_sources.json`: Norfolk parcels + FY27 assessment roll), the ZIP's
  Zillow typical home value, and "Est. Damage at Max Forecast Depth" from the USACE generic depth-damage curves
  (EGM 01-03 / 04-01; `damage.py`), homes only. No statewide first floor elevations in Virginia: floors are assumed at the
  Hazus crawlspace default (3 ft, 4 ft after the first FIRM) except where HRPDC has an elevation certificate
  (`ffe.py`); Derek's Newport News survey is still to come. `check_titan.py` scores the extent against TITAN's depth tiles (0.72 overlap downtown at 5.5 ft).
- Bridges have no deck in the bare-earth DEM: pieces with `bridge` > 0 and buildings `over_water` are never flagged.
  `bridge` 4 (2026-11-28, `prep.decks`): a deck over low ground found from the road's own profile (a fall of 12 ft
  within 15 m after 20 m of level road is an abutment; Interstate 95 at Petersburg was a flooded road at 4 ft without
  it; 150 m at most on a road that is not a highway or a ramp). A road that stops within 150 m of an abutment at the
  locality's boundary is half of a bridge to the next locality (Four Mile Run; there 10 ft within 20 m is enough).
  Steep dead ends and ravine roads must stay roads: check a change to the rule on saved tables with
  `python -m inundation.check_decks --prepared <dir> --work <prep work dir> --name <name> [--street "..."]`.
  The Mobjack Norfolk SLR services are RGB extent pictures (no depth). Needs `inundation/requirements.txt`.
- Hampton Roads (since 2026-11-26): one `prep` per locality FIPS. `drainage_sources.json` has Norfolk, Newport
  News (`snap_m` 1: pipes stop 0.85 m short of the structures), Virginia Beach, Chesapeake and Hampton (lines only:
  `pipe_ends_open`); Portsmouth publishes inlets and manholes but no pipes, Suffolk nothing found. Values outside
  Norfolk come from HRPDC's regional parcels (`_hrpdc` template in `value_sources.json`; none for Poquoson, Suffolk;
  Hampton's from the city's own ArcGIS Online parcels, Assessor table and footprints since 2026-12-08, joined on `LRSN`); homes are picked by zoning patterns (an assumption per city, not the cities' code tables). `ffe.py` uses
  HRPDC's elevation certificates (5,268 buildings, finished first floor NAVD88) instead of the assumed floor where a
  building has one. Cities over 1.2 billion cells (Virginia Beach) keep the DEM and results on disk (`spread.py`
  `store`). maps.nnva.gov goes down for minutes at a time around 3 AM ET: just run again. A HUC-12 no gauge measures is
  left out (`tether_overrides.csv` station `-`, prefix with `*`): `03010205*`, the Back Bay, North Landing and Northwest
  River watersheds south of the Great Bridge lock, which drain to Currituck Sound. Results per city: README "Numbers".
- Storm drains and values for the 20 localities of 28 Nov (Derek's ask that day; README "What the upriver and Northern
  Virginia localities publish" has the table): drains in 10 (Alexandria, Arlington, Fairfax, Prince William,
  Stafford, King George, Henrico, Chesterfield, Hopewell, Petersburg), values in 11 (Richmond, Henrico,
  Chesterfield, Hanover, Spotsylvania, Fredericksburg, Colonial Heights, King George, Charles City, Fairfax,
  Arlington); nothing found for Surry, Prince George, New Kent and Caroline. Each from the locality's own service
  only (copies on other accounts are not used; "Caroline" on services6 is Caroline County, Maryland). What these
  needed: `vgin.layer_features` (the layer's own object id field, asked of the server where a layer lists two, as
  Norfolk's stormwater structures do; a box for the mapped part of a `--low` county, and
  a completeness check that survives Henrico's server, which counts features just outside a box); a layer's `where`
  to split pipes from open channels kept in one layer; `end_type_fields` (Prince William names the structures on the
  segments, drawn from inflow to outflow); `more` in `value_sources.json` (values, use or year built in tables joined
  by the parcel number: Fairfax's three tables, Richmond's year built, and Arlington's OData service, `"type":
  "odata"`); `land_value` where a roll has no total. Never ask a parcel service for more than the named columns:
  these layers also hold the owners' names. Homes are picked from use codes or zoning read off the counts, and no
  first flood map year is set (every assumed floor 3 ft).
- Map page basemap (Derek, 2026-11-27): Satellite (opens here), Streets or Plain; Esri's Web Mercator tiles are drawn
  into the page's UTM canvas (`drawBase` in `templates/map.html`), and the page falls back to Plain where other hosts
  are blocked (artifacts), so check basemaps on a local build (`python3 -m http.server` over the built site), not in
  an artifact.
- Map page (Derek's asks 2026-11-27): the flood picture is an overview plus 1024-pixel tiles (`page/tiles/`; level,
  gauge and ground per 5 m cell) because one big picture did not draw on phones; depth is colored in Derek's eleven
  blues (to 0.5 ft, then each foot to 10); views Now / Forecast peak (opens here) / Last observed / Historical Floods /
  Scenario (one level for every gauge, -2 to 10 ft); the plot is titled "StormSense Prediction Plot / Anticipated
  Impacts in the Next 72 Hours" with the nearest NOAA gauge's forecast on the left axis and roads and buildings on the
  right (his layout: keep the two right axes). `python -m inundation.page --prepared <page dir> --work <work dir>`
  redraws a prepared area's picture.
- Derek's asks of 2026-11-28 (both pages): Datum (MLLW / NAVD88, opens on NAVD88) and Units (feet / meters) buttons
  before the forecast buttons, followed by every count caption, plot, table, popup and note (data stay ft NAVD88;
  MLLW is each gauge's own offset, `mllw` in levels.json; `?datum=`, `?units=`, remembered in the browser as
  `stormsense-datum`, `stormsense-units`); the water depth layer (tiles `raster.v` 3: a cell wet at an ordinary high
  tide carries its bed on the scale `bed0_ft` 1.3, `bed_step_ft` 0.06, so the rivers and the bay are drawn in the
  same blues at every tide; a page prepared before keeps the old picture until it is prepared again, since the DEM
  is not in the prepared pack); gauge boundaries (gray dashes, `static.json` `zones` from `page.zone_lines`; on by
  default on a locality's page, off on the map of all localities); Scenario runs 0 to 10 ft (0 to 3 m) on the
  selected datum with both ends labeled; on the map of all localities a click on a gauge also narrows the counts and
  the plot to the roads and buildings that follow it (`SC`, `setScope`; "Whole coastal zone" undoes it). Check these
  in a browser on a local build (`python -m inundation.site`, then `python3 -m http.server`), in each datum and unit.
- Derek's asks of 2026-12-05 (both pages): title "StormSense Inundation Map | <place>", subtitle "Projected Storm Tide
  Impacts to Roadways and Buildings in the Next 72 Hours", "|" separators; the map stretches to the height of the right
  column; a gauge click switches the plot and the counts on locality pages too, and the plot's gauge has a pulsing cyan
  ring; the clicked building is outlined in white; plot and slider cover only the hours every counted gauge has a level
  (`span()`), slider as wide as the plot area, right axes in five divisions. "Show Stormwater Drainage" draws
  `page/drains.json` (`inundation.drains`, from the prep layers; on for localities, off on the map of all localities);
  `inundation.yml` input `drains` adds it to already prepared localities without preparing them again.
- Derek's asks of 2026-12-06 (both pages): a "View" menu opening on "Forecast peak"; the plot (and map, counts, slider)
  begins 24 hours before the forecast (`levels.json` `o` readings, `fi` forecast start, `f` before `fi` = readings with
  outages filled by the tide, `page.past_fill`); a locality's plot opens on a gauge inside it, NOAA first, then USGS,
  nearest its center (`page.home_gauge`, `site.home_page`); "How to Read This Plot and Map" is a dialog linked under
  the plot, and the map's layer switches and key are in a card under the plot.
- Derek's asks of 2026-12-08 (both pages): the map and the plot fit one window (`body.fit`; tables and notes in popups,
  details on hover; phones upright stack map over plot); the subtitle follows the view (Scenario Viewer / Historical
  Flood Viewer); a water depth switch with a transparency slider; link options (`view`, `storm`, `level`, `datum`,
  `units`, `forecast`, `gauge`, `scope`, `basemap`, `water`, `transparency`, `rivers`, `boundaries`, `drains`, `play`; on the map of
  all localities also `zoom`, `center`, `bbox`, `embed=fit` and `embed=map` (controls, counts and map only), Derek 2026-12-15, for the iframe on the VIMS station pages;
  README "Link options": Derek shares these links with localities, so keep them stable) and "Copy link to this view".
  Later that day: "Peak at Sewells Point", the storm "2026 Thanksgiving Nor'Easter", NAVD (not NAVD88) on labels, the
  time line above the map, the plot's key and the italic disclaimer (StormSense™) each shrink to stay on one line
  (`fits`), the left axis title "ft above NAVD" turned along the axis, navy link buttons centered under the plot
  ("Gauge Table", "How to Read This Plot and Map", "Copy Link to This View"), the water depth key first in the key card,
  and the bay-wide water layer (`bay.py`, `data/bay_depth.png`, tiles under `bay/` from every site build) under the
  localities' pictures.
- Derek's asks of 2026-12-27 (both pages): "Zoom to my location" (opens the locality's page the reader is in, `center`,
  `zoom=16`, `pin=1`) and a search bar (localities and gauges on the page, addresses and places from OSM Nominatim, no key,
  one request per Enter) at the top left of the map, `templates/find.html` (README "Zoom to my location and the search").
  The ArcGIS Online app has Esri's own Locate and Search widgets, with the same zoom levels.
- Derek's asks of 2027-01-01/02 (both pages): the same corners on locality pages as on the map of all localities (zoom top
  left, locate under it, search right of the zoom, basemaps top right), "+ Route" only under an open search bar; search
  suggests addresses and places as one types from VGIN's Composite Locator (`SSGeo` in `templates/route.html`; Nominatim
  only as a fallback, it was the cause of the slow search and of routes finding no places); a gauge's popup title links
  its vims.edu 72-hour page on the map's datum (`SSVims`, `inundation/data/vims_pages.json`; five old USGS ids have none).
- Route guidance (Derek, 2026-12-29: a "+" right of the search button for a second place, flooding along the route, 2 or 3
  alternates when the shortest floods): `templates/route.html` on both pages and on the ArcGIS map on Pages; road graphs
  `<name>/route.json` from `route.py` at every site build (the pages' own road lines, ends joined across localities, each
  line's flood level from its pieces; `links` bridge the HRBT's 1.2 km gap between Norfolk's and Hampton's maps); link
  options `from`/`to` (README "Route guidance"). No one-way streets or turn rules; a future alert subscription (Derek's
  aim) can reuse the per-line flood levels.
- ArcGIS Online version (Derek, 2026-12-06: "a version that maintains all of the existing functionality of the current map
  that works on ArcGIS Online"; he chose an Experience Builder app on native layers): `inundation/agol/` (README.md there
  has the control-by-control table). `feeds.py` writes `forecast.gdb` (every run) and `reference.gdb` (only when its
  content hash changes), `tiles.py` the depth pictures for the forecast peak, the run's time and the last reading
  (`site/inundation/xyz/`, land only, zoom 8 to 15, deployed with Pages), `push.py` (`inundation.yml` job `arcgis`, main
  only) publishes them as "StormSense Inundation Forecast" and "StormSense Inundation Reference" in folder "StormSense
  Inundation" and creates the web map and the Web Experience once (input `arcgis_app` = rebuild writes them again).
  The app embeds `index.html?plot=1&gauge=<id>` (the map of all localities' plot and counts alone) for the gauge
  selected on the map, and opens with `#data_s=id%3AdataSource_1-ss-gauges%3A1` (Sewells Point, written first). Check
  changes with `tools/inundation_app_preview.py` + `tools/dashboard_preview.js` against the real Experience Builder
  (experience.arcgis.com, allowed in Derek's environment since 2026-12-06). Sharing is Derek's.
  Since 2026-12-27 (Derek: "fully build out all of the functionality"): `tiles.py --static` draws the water at every
  Scenario half foot (2 to 10 ft NAVD88) and at each past flood's highest water (`xyz/s/`, zoom 8 to 13, ~110 MB, kept
  in the Actions cache by `tiles.static_hash`), the web map has the bay layer and a Share button. Not possible in
  Experience Builder (README "What ArcGIS cannot do"): a picture following the time slider (it sets layer times only,
  never the map's) and keeping the plot after a click on open water. ArcGIS matches no app by title ("|" is dropped
  from item titles), so `app.find_app` goes by type. `INUNDATION_PAGES_BASE` (repo variable) moves the pages address.
  Since 2026-12-28 (Derek's pick on a card: "ArcGIS app on Pages + custom widget"): `site/inundation/arcgis/`
  (`templates/arcgis.html`, `site.write_arcgis`) opens the same web map with the ArcGIS Maps SDK from js.arcgis.com
  beside the plot (`index.html?plot=1&sync=1`, which posts its levels, view, time and datum/units), draws the water at
  every 6-minute step from the localities' tiles, sets the map's time or Scenario filter from the plot, and keeps the
  plot on empty clicks (agol README "The ArcGIS map on Pages").
- Historical floods (`history.py`, `events/<id>/`): the 72 hours around the highest water at Sewells Point for the 2026
  Thanksgiving Nor'Easter (from the archived runs, with every forecast), Matthew 2016, Sandy 2012, Irene 2011,
  Nor'Ida 2009, Isabel 2003 and the 1933 Hurricane (NOAA CO-OPS, USGS since 2007; ft NAVD88; the menu lists them
  newest first, Derek 2026-11-27). Run tarballs made before 2026-11-27
  have `observed_ft` interpolated straight across a gauge's outage: `history.unbridged` takes those lines out. A gauge
  without its own record through the peak follows the nearest one that has it. Add a storm as a row in `events/events.json` and run
  `python -m inundation.history noaa --event <id>`.
- USGS high water marks (Derek, 2026-11-27): `python -m inundation.history marks --all` writes `events/<id>/marks.csv`
  (ft NAVD88) from the Flood Event Viewer's service (api.waterdata.usgs.gov/stnservices since stn.wim.usgs.gov only
  forwards; no key needed) and the tables of the USGS open-file reports named in `events.json` `marks` (Sandy
  2013-1043, Irene 2012-1022). Isabel's 99 marks are NGVD29, moved to NAVD88 with NOAA NGS VERTCON per mark
  (geodesy.noaa.gov/api/ncat; -0.82 ft at Sewells Point, not the -1 ft of thumb). The viewer has no Virginia marks for
  Nor'Ida or Matthew. The pages draw them in the Historical Floods view with the difference from the map's highest
  water (Norfolk in Isabel: 21 marks, median 0.03 ft below the map).
- Site (2026-11-27): `inundation/areas.csv` lists the localities (Hampton Roads, the Middle Peninsula, the Northern
  Neck, the Eastern Shore, the upper James, the Fredericksburg area and Northern Virginia: all 45 localities of
  Derek's coastal list since 2026-11-28; add a row to add one). `python -m inundation.site --prepared <dir of <name>/> --latest <Latest site> --out site/inundation`
  writes each locality's page under `<name>/` and `index.html`, the map of all of them (`templates/statewide.html`:
  Leaflet, Esri satellite hybrid or street basemap, opens on the whole coastal zone with every gauge (Derek,
  2026-11-27; a click on a gauge puts its forecast in the plot, Sewells Point's until then), gauges colored by NWS
  flood category with a ring for the highest category forecast, water reprojected from the localities' UTM
  depth tiles, totals from `areas.json` `curves`, each flagged road piece and building from zoom 15 in, read from the
  locality's own `static.json`). `inundation.yml` runs it after every StormSense run and deploys to
  Pages at /StormSense-archive/inundation/ (release `inundation-pages`); Pages is one site per repo, so it and
  `crest.yml` each unpack the other's zip before deploying. Localities are prepared on Actions, once each (manual run,
  `prepare` = names, `missing` or `all`; release `inundation-prepared`), because a session cannot upload release assets.
  A locality that cannot be prepared does not keep the others off Pages (deploy's `!cancelled()`; the first publishing
  run, 27 Nov, built 17 localities and skipped the deploy). Newport News failed that day: the city's
  `Operational/StormwaterManhole` service had no layers, and pipes without their manholes fall apart into pieces
  whose ends count as openings. Derek (27 Nov): build it anyway. A layer with `"saved"` in `drainage_sources.json`
  that cannot be read comes from its copy under `inundation/saved_layers/` (the manholes as read 26 Nov; the log
  warns and `<name>_prep.json` lists it under `drainage.saved_layers`); a layer without a copy still stops prep.
  A manual run of `inundation.yml` from a branch prepares and builds but does not deploy (Pages takes main only).
- Tidal water (2026-11-27): the largest body at -2 ft in the frame plus every body of 5 ha or more that runs off the
  frame's edge (`depth.tidal_seeds`; before that the Piankatank side of Gloucester and the York side of James City
  were land), except one leaving inside a watershed without a gauge (`prep.sea_cells`). `spread.sparse` keeps the
  union-find's untouched pages out of memory (King and Queen's frame is 2.96 billion cells). VGIN has no footprints
  for King and Queen: FEMA USA Structures outlines stand in (`vgin.buildings`). Since 2026-11-27 the FEMA outlines
  that come within 3 m of no VGIN footprint are added everywhere (VGIN has 4,056 footprints in Northumberland where
  FEMA maps 14,101 structures, and lacks about 6,000 in King William and Gloucester and 5,000 in Mathews; table in
  the README; `outline` column, `buildings_fema` in prep.json).
- Water under a deck or a pier (`bridge` 1, `over_water`) is ground below 1 ft NAVD88 or below the gauge's mean
  higher high water where that is lower (`prep.over_water_ft`; 0.52 ft at Tangier, whose lanes lie at 0.7 to 1.5 ft
  and were all bridges under the 1 ft rule).
- Gauges by water (2026-11-27): a `tether_overrides.csv` row can name several gauges joined by `|`, and its
  watersheds take the nearest of those (Eastern Shore sea side CHIV|WACH|CCHV and bay side KIPT|ONAV|SAXV|PRTV|CRSM,
  the lower Potomac, the Rappahannock, the Mattaponi, Pamunkey, Dragon and Piankatank; table in the README). Before
  that Wachapreague was the nearest gauge to much of the bay shore, and it read 8.44 ft NAVD88 on 26 Nov against
  4.93 at Kiptopeke.
- Counties that are mostly water: `prep.land_bounds` cuts the frame to the roads and buildings plus 1.5 km,
  `spread.open_sea` gives each body of open water one union-find node (same answer), and a locality still too large
  is several rows of areas.csv with a `box` (west south east north; `prep --box`): Accomack (4.30 billion cells, over
  the 32-bit node limit) is `accomack_north`, `accomack_south` and `tangier`.
- Counties that are mostly upland (2026-11-28, Derek: "complete the remaining localities in coastal Va"): a row of
  areas.csv with `low` = 1 (`prep --low`: Henrico, Chesterfield, Hanover, Prince George, Caroline, Spotsylvania, Stafford,
  Prince William, Fairfax) keeps only the roads and
  buildings within 1.5 km of ground at or below 10 ft that the tide can be part of (`depth.low_grid` reads one tile
  row every 64 m, `depth.tidal_low` leaves out shut-in pits such as quarry floors below sea level, `prep.near_low`
  cuts the frame). Its tables are not the whole locality. The Town of West Point is inside King William's map.
  `vgin.locality` joins a locality's rows (Prince George's first row is a 2 ha sliver). `depth.read_dem` tries a
  strip again when a read from NOAA's bucket is cut short (King William, 28 Nov). Above the head of tide (Richmond,
  Fredericksburg, Little Falls) river flooding from rain is not in these maps.
- Upriver the elevation data has a river as the water the lidar met, not its bed (the James at Richmond 0 to 2 ft,
  the Appomattox at Petersburg -1.5 ft), and the only ground at -2 ft can be a quarry (Richmond's goes to -290 ft
  and was taken for the sea in the first map). A body at -2 ft is tidal water only inside water that runs off the
  frame's edge at or below 3 ft (`prep.tidal_cells`); a frame without any gets its river lowered to -2 ft
  (`prep.tidal_surface`, `water_surface_ft` in prep.json). Read the log's "tidal water ... from" line for a new area.
- A gauge without a forecast in a run (BRDH on 27 Nov 2026) follows the nearest gauge that has one
  (`status.read_levels`; `stations_following` in the summary, `follows` in levels.json, named on the pages).
- Not wired yet: the push to the AGOL folder "StormSense CREST". Each area's prepared tables and file geodatabase are
  also in the project's shared folder under `inundation/<area>/`.

## Station sources that are not Tidewatch

- CBBT 8638901, MNPT 8639348, DAHL 8635027, WADC 8594900: NOAA CO-OPS. NAVD88 above MLLW: CBBT 1.92,
  MNPT 1.77 (VDatum MDVAchb12), DAHL 1.04, WADC 1.40 (NOAA). Tidewatch's CBBT/MNPT froze 2022-05-27;
  Tidewatch's DAHL and WADC series are another gauge's (see aliasing below). tidewatch_latest keeps its own
  `noaa_override.py` (Tidewatch project).
- BRDH (Back River, VIMS radar gauge): THREDDS https://tds.vims.edu/thredds/dodsC/daveAll/drf/Tidewatch/BRDH.nc
  (1-min since 2017; MLLW = 9.71 - value; QC'd), NAVD88 1.63 ft above MLLW.
- LTCV-X (USLN-X until 2026-12-15): FloodVISION-AI webcam water level at Little Neck Creek, scraped by tidewatch_latest
  `floodvision.py` into `floodvision/USLN-X_YYYY-MM.csv` (NAVD88; model v2 since 2026-10-09), read here
  from raw.githubusercontent.
- CNRC (Accokeek Creek at Crow's Nest): GreenStream/VDEM sensor archived by tidewatch_latest
  `greenstream.py` to `greenstream/CNRC_YYYY-MM.csv` (level NAVD = 5.89 - stage), NAVD88 0.691 above MLLW.
  Since 2026-12-04 (Derek) read first from VDEM's map feed (`vdem:6b097ffa-6db1-4a73-a87d-44acd7c422a8`, whose
  `sensorElev` is the same 5.89 ft), with that archive behind it (Tidewatch's capture stopped 3 Dec 12:00Z).
- Station ids may contain '-'. **LTCV-X (files still named USLN-X) and CNRC history lives in tidewatch_latest**; moving those
  scrapers here is a decision for Derek.

## Datums and station facts

- NOAA stations on NOAA datums (`styler/noaa_datums/<id>.json`); USGS stations plus CRAM/PRLL on VDatum
  (`styler/stations_usgs/_datums/`). The 2024 Virginia VDatum releases put NAVD88 ~1 ft too high; corrected
  with an offset to MDVAchb12. Tidewatch's own MLLW-NAVD offsets differ slightly from NOAA's (DAHL 0.12,
  WMPT 0.05, BISH/YRCG 0.04, WACH 0.03 ft). NAVD charts move MLLW gauges with Tidewatch's offset.
- Retired 2026-10-15 (Derek): NN01-NN10, VB01-VB10, USNW, USPF, USSV. `DROP` in publish.py/ensemble.py.
  Never reintroduce them. (They were a vendor's feed that stopped in 2025. The sensors GreenStream now runs at many
  of those places are on VDEM's map and come in under new ids, on Derek's word of 2026-11-29.)
- Aliasing: Tidewatch publishes identical obs under several ids (DAHL/USNC/USSC, WADC/USAR/USBK,
  USFM/USCB, USSF/USNR, USHR/USSB, GS01/GS02). DAHL's are New Market Creek's; USSB, USCB, USNR aren't
  their sites; Tidewatch's GS01 and GS02 both carry Chickahominy at Mamanahunt (CRAM; checked against
  GreenStream's dashboard 5 Dec 2026), so PRLL's Tidewatch member is Chickahominy's forecast (PRLL is not `suspect_obs`: that would
  also take it off the inundation maps' gauges). USBB repeats values in ~18-min steps. USLI's f36 px30 is
  empty. Exclude Tidewatch's DAHL/WADC from skill comparisons. Details: `handoff/skill/tidewatch-asa/output/aliasing/`.
- NWPS observation datum shifts vs Tidewatch: WMPT +0.044, YRCG +0.045, BISH -0.036, WACH -0.035 ft.
- Model datum gotchas: STOFS SHEF MLLW ft; NWM SHEF NAVD88 ft and 0.6-0.7 ft low everywhere; CBOFS zeta m
  MSL (nearest node <=3 km); STOFS-2D at USGS LIDs FTMV2, JSFV2, NMDV2 sits 0.7-1.3 ft low.

## Skill scoring (reuse; code in `handoff/skill/tidewatch-asa/`)

- Derek's skill formula for every table, plot and deck: S = 0.25[R² + e^(-|Bias|/σ) + e^(-MAE/σ) +
  e^(-RMSE/σ)], σ = population SD of obs in the window; 0-1, 3 decimals, no-skill ~0.45, storm ~0.67,
  calm ~0.75. Site Skill uses the 30-day SD and CRITIC weights. Derek hasn't answered the proposal to
  merge MAE/RMSE and weight R² least; don't change the formula without him.
- Known results: Sept 2026 36-h RMSE NWS 0.24 vs Tidewatch 0.28 ft (NWS better at 10 of 11; nor'easter
  0.29 vs 0.52). King tide 8-12 Oct 2026: NWS 0.21, Tidewatch 0.26, STOFS-2D 0.18 (vs TW 0.22), CBOFS 0.25,
  STOFS-3D 0.31 (bias -0.25), NWM 0.73. First ensemble scores (runs 16-18 Oct 2026, ~1.5 ft surge event,
  mean over stations): 0-12 h RMSE ETSS 0.24, Tidewatch 0.25, STOFS-2D 0.27, P-ETSS 0.32 ft; 36-72 h STOFS-3D
  0.65, STOFS-2D 0.70, P-ETSS 0.86 ft (bias +0.77, everyone high); P-ETSS 10-90% cone held 33% of obs at 0-12 h.
- Event look-backs use Derek's deck format (`handoff/notes/flood-event-validation-format.md`): pptx with
  autoplay mp4 per forecast, station stats table first, ROYGBIV forecast colors, halo-labeled composite.

## Style rules (Derek's)

- StormSense logo, cyan #00E5EE residual, header "StormSense Latest Forecasts and Sensor Observations".
- Disclaimer on every chart: "StormSense(TM) Predictive Plots are computer-generated operational storm
  tide forecasts; the user assumes any and all risk." Guidance name goes on the line below it.
- MLLW charts: gray datum lines (HAT, MHHW, MSL, MLLW, LAT, NAVD88). NAVD charts: NWPS Action/Minor/Moderate/Major plus
  the MLLW line, no tidal datums. Y axis (Derek, 2026-12-03; fore72, 7day, 30day, ens72, CREST's forecast chart;
  Tidewatch's charts follow the same rule): MLLW charts LAT to HAT by default; HAT+1 ... HAT+10 ft only when
  observations, a forecast or its cone reach them, up to the first line above the highest value plotted; LAT-1 ...
  LAT-5 ft the same way below. NAVD charts: MLLW and Action always visible (Derek): the MLLW line to the Action line
  (HAT where no Action), stretched only for the water. Never stretch to a line the water stays well under (Minor and up
  are not drawn until the range reaches them). Residuals stay in view but add no lines. `charts.STYLER`, `crest/templates/station.html` `runAxis`.
  Line labels click to hide/show. The guidance line under the disclaimer is folded behind an ⓘ after the chart title
  (a click on the title shows it), and below 520 px the title shrinks and the legend takes two columns (Derek,
  2026-12-15, reading the VIMS pages on his phone). In a frame (an embed) a chart fills the frame's height (no scrolling inside a
  410 or 560 px iframe) and the ens72 pages leave their skill tables out; each station's tables are also on
  `ens72/<ST>_skill.html` (collapsible, sideways-scrolling, first column fixed), which the VIMS pages embed in a
  collapsible section (Derek, 2026-12-15: phones are how people read the forecasts in storms and outages). Pages are self-contained (libraries inlined in `styler/jslib`)
  because Derek's browser hung on CDN scripts. Tidewatch charts keep VIMS teal #16687E m30 and their own
  disclaimer; don't mix the brands.
- Disclosures (PDF + html source): `handoff/disclosures/` (one "[Derek: confirm]" on GOES telemetry).

## Network and platform limits

- Use Derek's default cloud environment (the one that reaches web4, api.water.noaa.gov, api.weather.gov,
  NOMADS; since 2026-11-25 also mobjack.vims.edu, vginmaps.vdem.virginia.gov, vgin.vdem.virginia.gov and
  services.arcgis.com; since 2026-11-26 gisshare.norfolk.gov, orfmaps.norfolk.gov, data.norfolk.gov,
  services2/services3/services5/services6/services7.arcgis.com, tiles.arcgis.com, geo.vbgov.com, maps.nnva.gov,
  geo.hrsd.com, gis.hrpdcva.gov, property.jamescitycountyva.gov, files.zillowstatic.com and the USACE/HRPDC document
  hosts; since 2026-11-27 api.tidesandcurrents.noaa.gov, waterservices.usgs.gov and nwis.waterservices.usgs.gov, where USGS
  serves readings older than 120 days, plus stn.wim.usgs.gov, apps.usgs.gov, api.waterdata.usgs.gov, pubs.usgs.gov and
  geodesy.noaa.gov for the high water marks; since 2026-11-28 www.fairfaxcounty.gov, gisweb.pwcva.gov,
  portal.henrico.gov, datahub-v2.arlingtonva.us and services1/services8.arcgis.com for the county layers, and
  vdem.greenstream.io, whose page loads but whose sensors come over a WebSocket the session proxy does not carry). No Claude session reaches
  tidesandcurrents.noaa.gov itself, tds.vims.edu or *.github.io; NOAA AWS buckets work.
- GitHub Actions has full internet (except NOMADS ETSS paths, 403), so put blocked downloads in a
  workflow. Read live pages from a workflow, not the sandbox. A finished job's log is readable from a session with
  the GitHub MCP tools (`actions_list` list_workflow_jobs for the run, then `get_job_logs` with the job id and
  `return_content`; a job still running answers 404), and so are check-run annotations; artifacts are not, but a
  public repo's release assets download.
- Claude sessions can't create repos, buckets, releases (from the sandbox), delete branches or change repo
  settings: do release uploads inside workflows; ask Derek for the rest. Dispatching a workflow needs Derek's yes.

## Roadmap

Done: archive of every build (2026-10-20); adaptive pick (phase 2); own observations, own m30 tide,
StormSense model member, calibrated cone, flood chances, XHW labels, peak and flood-stage scoring, one
private pipeline (2026-10-27).
Next: Boon's remaining proposals (see the Claude Doc reviewing them, https://claude.ai/artifact/ChchgM35wx6tKVc9VfUQWf);
phase 3 regime rules (QPF/rivers, NHC advisories, nor'easter winds); phase 4 analog and learned weights from
the archives (ensemble releases, tidewatch_archive model/NWPS releases, AWS STOFS/NWM history, IEM NWS HML);
embeddable interactive archive viewer (iframe for pages like
https://www.vims.edu/people/loftis_jd/StormSense/forecasts/noaa/swpt/), which needs a public-read Cloudflare
R2 or VIMS S3 bucket with its key as repo secrets (Derek creates).

## Where the history lives

- Ensemble runs 2026-10-16 to 27: public StormSense-ensemble's `ensemble-2026-10` release; since then this
  repo's `ensemble-YYYY-MM` releases (with the cumulative skill and flood scores).
- StormSense Latest builds: this repo's `stormsense-YYYY-MM` releases, indexed in `data/index/stormsense-latest/`,
  plus `fore72_history.csv.gz`. Gauge observations: `obs-YYYY-MM`, indexed in `data/index/obs/`.
- Tidewatch f36/3d/30d, Classic, NWPS, NWS CFW and STOFS/NWM/CBOFS model files since 16 Sept 2026: private
  DerekLoftis/tidewatch_archive, releases `archive-YYYY-MM` (one tarball per run; index CSVs in the repo
  under `data/index/`), plus `nws-backfill` (IEM NWS HML for Sept 2026, Oct 2025, Oct 2016) and
  `reference-data` (NOAA datums, VDatum grids).
- LTCV-X (USLN-X files) and CNRC observation archives: DerekLoftis/tidewatch_latest `floodvision/`, `greenstream/`.
- The old project's ASA outputs (decks, animations, papers) stay in that project's shared folder.
