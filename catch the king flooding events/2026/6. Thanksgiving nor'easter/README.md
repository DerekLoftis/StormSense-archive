# 6. Thanksgiving nor'easter

Nov 25-29 (2026). Catch the King 2026 flooding event 6 of 6, as mapped by volunteers (Wetlands Watch Sea Level Rise app, Virginia Institute of Marine Science).

StormSense 72-hour forecasts for every 6-hour cycle from 2026-11-24 00Z to 2026-11-30 18Z (the event's dates plus one day either side), with the gauges' observations. All heights are feet above NAVD88; times are UTC.

- Cycles: 28; 28 with archived forecasts, 0 with hindcasts.
- Stations with a forecast: 109; with observations: 109.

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
