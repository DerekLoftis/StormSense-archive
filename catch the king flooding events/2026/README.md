# Catch the King 2026: StormSense forecasts for the mapped flooding events

The six flooding events volunteers mapped in 2026, each with every StormSense 72-hour forecast of its dates plus one day either side: archived forecasts where StormSense has them (from 21 October 2026), hindcasts reconstructed from archived inputs before that. Folders are named as in the season's event list.

| Event | Dates | Window here | Cycles | Archived only | Archived, with hindcasts for stations added later | Hindcast only | Stations |
|---|---|---|---|---|---|---|---|
| [1. Wet Run](1.%20Wet%20Run/) | Sep 11-13 | Sep 10 to Sep 14 | 20 | 0 | 0 | 20 | 88 |
| [2. September Full Moon tides](2.%20September%20Full%20Moon%20tides/) | Sep 26-Oct 1 | Sep 25 to Oct 2 | 32 | 0 | 0 | 32 | 98 |
| [3. Catch the King](3.%20Catch%20the%20King/) | Oct 9-11, king tide weekend | Oct 8 to Oct 12 | 20 | 0 | 0 | 20 | 103 |
| [4. October Full Moon tides](4.%20October%20Full%20Moon%20tides/) | Oct 25-30 | Oct 24 to Oct 31 | 32 | 18 | 14 | 0 | 103 |
| [5. Fall Storm Tides](5.%20Fall%20Storm%20Tides/) | Sep 23-Oct 24, between events | Sep 22 to Oct 25 | 136 | 0 | 16 | 120 | 103 |
| [6. Thanksgiving nor'easter](6.%20Thanksgiving%20nor'easter/) | Nov 25-29 | Nov 24 to Nov 30 | 28 | 28 | 0 | 0 | 109 |

Each folder's README lists its files. All heights are feet above NAVD88, times UTC. Made by `tools/event_archive.py` from `events.json`; hindcasts by `tools/hindcast_replay.py`.

StormSense(TM) Predictive Plots are computer-generated operational storm tide forecasts; the user assumes any and all risk.
