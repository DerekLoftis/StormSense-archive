"""Download every model run a hindcast replay (tools/hindcast_replay.py) can ask for from NOAA's AWS buckets, each with
the time NOAA posted it (the object's Last-Modified), so that a replayed run only sees what was there at its time.

    python tools/hindcast_prefetch.py 2026-09-01 2026-10-17 MODELS_DIR [stofs2d,cbofs]

MODELS_DIR/<member>/<YYYYMMDDTHH> is the file (CBOFS station files, 50 MB each, are reduced to the nodes within
3 km of a StormSense gauge and pickled), <...>.lm its posting time or "missing".
"""
import sys, os, io, pickle, urllib.request, concurrent.futures as cf, csv
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import numpy as np
ROOT = sys.argv[3]
A = datetime.strptime(sys.argv[1], '%Y-%m-%d').replace(tzinfo=timezone.utc)
B = datetime.strptime(sys.argv[2], '%Y-%m-%d').replace(tzinfo=timezone.utc)
KEYS = {
 'stofs2d': ('noaa-gestofs-pds', 'stofs_2d_glo.{ymd}/stofs_2d_glo.t{hh}z.points.cwl.shef', (0, 6, 12, 18)),
 'stofs3d': ('noaa-nos-stofs3d-pds', 'STOFS-3D-Atl/stofs_3d_atl.{ymd}/stofs_3d_atl.t{hh}z.points.cwl.shef', (12,)),
 'nwm_short': ('noaa-nwm-pds', 'nwm.{ymd}/short_range_coastal_atlgulf/nwm.t{hh}z.short_range_coastal.total_water.atlgulf.shef', (0, 6, 12, 18)),
 'nwm_medium': ('noaa-nwm-pds', 'nwm.{ymd}/medium_range_coastal_atlgulf_mem1/nwm.t{hh}z.medium_range_coastal.total_water.atlgulf.shef', (0, 6, 12, 18)),
 'cbofs': ('noaa-nos-ofs-pds', 'cbofs/netcdf/{y}/{m}/{d}/cbofs.t{hh}z.{ymd}.stations.forecast.nc', (0, 6, 12, 18)),
}
GAUGES = [(float(r['lat']), float(r['lon'])) for r in csv.DictReader(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'stormsense', 'stations.csv'))) if r['lat']]

def reduce_cbofs(data):
    import netCDF4
    with netCDF4.Dataset('cbofs.nc', memory=data) as d:
        t = netCDF4.num2date(d['ocean_time'][:], d['ocean_time'].units, only_use_cftime_datetimes=False)
        t = np.array([datetime(x.year, x.month, x.day, x.hour, x.minute, tzinfo=timezone.utc) for x in t])
        zeta = d['zeta'][:].filled(np.nan)
        lon, lat = d['lon_rho'][:].filled(np.nan), d['lat_rho'][:].filled(np.nan)
    keep = set()
    for la, lo in GAUGES:   # every node within 3 km of a gauge (the run takes the nearest of them)
        dist = np.hypot((lat - la) * 111.0, (lon - lo) * 111.0 * np.cos(np.radians(la)))
        keep |= set(np.flatnonzero(dist <= 3.0).tolist())
    j = np.array(sorted(keep))
    return pickle.dumps({'t': t, 'zeta': zeta[:, j], 'lon': lon[j], 'lat': lat[j]})

def one(job):
    name, c = job
    bucket, key, _ = KEYS[name]
    k = key.format(ymd=c.strftime('%Y%m%d'), hh=c.strftime('%H'), y=c.strftime('%Y'), m=c.strftime('%m'), d=c.strftime('%d'))
    p = os.path.join(ROOT, name, c.strftime('%Y%m%dT%H'))
    if os.path.exists(p + '.lm'):
        return name, c, 'have'
    os.makedirs(os.path.dirname(p), exist_ok=True)
    for i in range(3):
        try:
            with urllib.request.urlopen(f'https://{bucket}.s3.amazonaws.com/{k}', timeout=300) as r:
                data = r.read(); lm = parsedate_to_datetime(r.headers['Last-Modified'])
            break
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                open(p + '.lm', 'w').write('missing'); return name, c, 'missing'
            if i == 2: return name, c, f'ERR {e}'
        except Exception as e:
            if i == 2: return name, c, f'ERR {e}'
    if name == 'cbofs':
        data = reduce_cbofs(data)
    open(p, 'wb').write(data)
    open(p + '.lm', 'w').write(lm.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
    return name, c, 'ok'

jobs = []
c = A
while c < B:
    for name, (_, _, hours) in KEYS.items():
        if c.hour in hours and (len(sys.argv) < 5 or name in sys.argv[4].split(',')):
            jobs.append((name, c))
    c += timedelta(hours=6)
with cf.ThreadPoolExecutor(6) as ex:
    for name, c, r in ex.map(one, jobs):
        if r != 'have': print(name, c.strftime('%Y-%m-%dT%HZ'), r, flush=True)
