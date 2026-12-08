# 5. Fall Storm Tides

Sep 23-Oct 24, between events (2026). Catch the King 2026 flooding event 5 of 6, as mapped by volunteers (Wetlands Watch Sea Level Rise app, Virginia Institute of Marine Science).

StormSense 72-hour forecasts for every 6-hour cycle from 2026-09-22 00Z to 2026-10-25 18Z (the event's dates plus one day either side), with the gauges' observations. All heights are feet above NAVD88; times are UTC.

- Cycles: 136; 16 with archived forecasts (from 2026-10-21T12Z), 136 with hindcasts (16 with both: stations StormSense did not publish yet at the time get a hindcast).
- Stations with a forecast: 103; with observations: 103.

## Files

| File | What |
|---|---|
| `cycles.csv` | each cycle: stations with an archived forecast, stations with a hindcast, the release asset of the archived build |
| `stations.csv` | the stations, their place, NAVD88 above MLLW, flood categories (NWS, or StormSense's estimate where NWS sets none) |
| `forecasts_hourly.csv.gz` | every forecast at lead hours 0 to 72: forecast, its 10% and 90% levels, tide, residual; `source` is `archived` or `hindcast` |
| `forecast_high_waters.csv` | each forecast's high waters |
| `observations_6min.csv.gz` | the gauges' own readings |
| `observed_high_waters.csv` | the observed high waters and the flood category each reached |

## Archived forecasts

Taken as published from the first StormSense Latest build of each cycle, on this repository's `stormsense-YYYY-MM` releases (`cycles.csv` names each asset; the whole build with its charts, the ensemble run on `ensemble-YYYY-MM` and the day's observations on `obs-YYYY-MM` are there too). Builds from 21 to 27 October 2026 06Z are from before the move to one pipeline: 38 stations, P-ETSS or Tidewatch guidance, no m30 column.

## How the hindcasts were made

StormSense archived no forecasts before 16 October 2026, so the forecasts marked `hindcast` were reconstructed in
December 2026 with `tools/hindcast_replay.py`: the StormSense run's own code, started as of each 6-hour cycle with
every input cut off at what existed at that time.

- Observations: each gauge's own record up to the run's time (NOAA CO-OPS, USGS, NWPS stages from the Iowa
  Environmental Mesonet's archive of NWS hydrograph products, VDEM's map feed, the VIMS THREDDS gauge, GreenStream).
- Tide: StormSense's harmonic tide for the gauge, locked to the 30-day mean water level (m30) at the run's time.
- Guidance: the newest STOFS-2D-Global, STOFS-3D-Atlantic, NWM coastal and CBOFS runs NOAA had posted by the run's
  time, the newest NWS official forecast issued by then, and Tidewatch's archived 36-hour forecast.
- P-ETSS and ETSS, which the live forecast leans on first, were not archived by anyone for these dates. The hindcast
  forecast is therefore the StormSense model member (the other guidance's surges blended by recent skill on the m30
  tide, handed over from the gauge's residual, then the site corrector).
- Skill, the corrector, the uncertainty cone and the flood chances come from the replay's own earlier cycles, started
  at least a week before the first cycle kept.

A hindcast shows what StormSense would have published; it is not a record of what was published.
