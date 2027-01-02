"""Keeps a lasting record of who looks at and copies the StormSense repositories.

GitHub shows a repository's clones, views, referrers and popular pages for the last 14 days only. This
script reads them for each repository and merges them into CSV files under data/traffic/, so the record
grows past 14 days as long as it runs at least once a week (repo-traffic.yml runs it every Monday).

  clones.csv     date, repo, count, uniques            (one row per repository per day; newer reads win)
  views.csv      date, repo, count, uniques
  referrers.csv  read_on, repo, referrer, count, uniques   (14-day totals as read that day)
  paths.csv      read_on, repo, path, title, count, uniques
  repos.csv      read_on, repo, private, forks, stars, watchers, size_kb, pushed_at
  forks.csv      repo, fork, owner, created_at, first_seen  (every fork ever seen, kept after it is gone)

Traffic needs a token that can read the repository's administration data (a fine-grained token with
"Administration: Read-only" on these repositories). Our own Actions runs and Claude sessions clone the
repositories too, so clone counts are mostly ours; views and referrers are the better sign of outside
interest.

  GH_TOKEN=... python tools/repo_traffic.py [--repos A,B] [--out data/traffic]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

OWNER = "DerekLoftis"
REPOS = ["StormSense-archive", "StormSense-latest", "StormSense-ensemble", "StormSense_forecastmodel",
         "tidewatch_archive"]
API = "https://api.github.com"


def get(path: str, token: str):
    req = urllib.request.Request(API + path, headers={
        "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "stormsense-repo-traffic"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def merge(path: Path, fields: list[str], key: list[str], new: list[dict]) -> int:
    """Rows of `new` replace old rows with the same key; returns how many keys are new."""
    rows = {tuple(r[k] for k in key): r for r in read_csv(path)}
    before = len(rows)
    for r in new:
        r = {k: str(r.get(k, "")) for k in fields}
        rows[tuple(r[k] for k in key)] = r
    write_csv(path, fields, [rows[k] for k in sorted(rows)])
    return len(rows) - before


def daily(data: dict, field: str, repo: str) -> list[dict]:
    return [{"date": d["timestamp"][:10], "repo": repo, "count": d["count"], "uniques": d["uniques"]}
            for d in data.get(field, [])]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repos", default=os.environ.get("TRAFFIC_REPOS") or ",".join(REPOS))
    ap.add_argument("--out", default="data/traffic")
    a = ap.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("GH_TOKEN is not set")
    out = Path(a.out)
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    clones, views, refs, paths, repos, forks = [], [], [], [], [], []
    failed = []
    for repo in [r.strip() for r in a.repos.split(",") if r.strip()]:
        base = f"/repos/{OWNER}/{repo}"
        try:
            info = get(base, token)
        except urllib.error.HTTPError as e:
            print(f"::warning::{repo}: cannot read the repository ({e.code})")
            failed.append(repo)
            continue
        repos.append({"read_on": today, "repo": repo, "private": info.get("private"),
                      "forks": info.get("forks_count"), "stars": info.get("stargazers_count"),
                      "watchers": info.get("subscribers_count"), "size_kb": info.get("size"),
                      "pushed_at": info.get("pushed_at")})
        for f in get(f"{base}/forks?per_page=100", token):
            forks.append({"repo": repo, "fork": f["full_name"], "owner": f["owner"]["login"],
                          "created_at": f["created_at"], "first_seen": today})
        try:
            clones += daily(get(f"{base}/traffic/clones", token), "clones", repo)
            views += daily(get(f"{base}/traffic/views", token), "views", repo)
            refs += [{"read_on": today, "repo": repo, **r} for r in get(f"{base}/traffic/popular/referrers", token)]
            paths += [{"read_on": today, "repo": repo, **p} for p in get(f"{base}/traffic/popular/paths", token)]
        except urllib.error.HTTPError as e:
            print(f"::warning::{repo}: traffic not readable ({e.code}); the token needs Administration: Read-only")
            failed.append(repo)
        n = info.get("forks_count") or 0
        print(f"{repo}: forks {n}, stars {info.get('stargazers_count')}, watchers {info.get('subscribers_count')}")

    merge(out / "clones.csv", ["date", "repo", "count", "uniques"], ["date", "repo"], clones)
    merge(out / "views.csv", ["date", "repo", "count", "uniques"], ["date", "repo"], views)
    merge(out / "referrers.csv", ["read_on", "repo", "referrer", "count", "uniques"],
          ["read_on", "repo", "referrer"], refs)
    merge(out / "paths.csv", ["read_on", "repo", "path", "title", "count", "uniques"],
          ["read_on", "repo", "path"], paths)
    merge(out / "repos.csv", ["read_on", "repo", "private", "forks", "stars", "watchers", "size_kb", "pushed_at"],
          ["read_on", "repo"], repos)
    # a fork keeps the day it was first seen
    seen = {(r["repo"], r["fork"]) for r in read_csv(out / "forks.csv")}
    new_forks = [f for f in forks if (f["repo"], f["fork"]) not in seen]
    merge(out / "forks.csv", ["repo", "fork", "owner", "created_at", "first_seen"], ["repo", "fork"], new_forks)
    for f in new_forks:
        print(f"::warning::new fork of {f['repo']}: {f['fork']} (created {f['created_at']})")
    return 1 if failed and len(failed) == len(a.repos.split(",")) else 0


if __name__ == "__main__":
    sys.exit(main())
