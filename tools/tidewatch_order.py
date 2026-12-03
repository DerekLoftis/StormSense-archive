"""Write stormsense/data/index_order.json from the station table of Tidewatch's index page.

The StormSense Latest and Ensemble index pages list their stations in the order and groups of the Tidewatch
Latest index (https://derekloftis.github.io/tidewatch_latest/, the `site` branch of DerekLoftis/tidewatch_latest).
Run this again when Tidewatch's list changes:

    git -C <tidewatch_latest clone> show origin/site:index.html > /tmp/tw_index.html
    python tools/tidewatch_order.py /tmp/tw_index.html
"""
import html
import json
import os
import re
import sys

OUT = os.path.join(os.path.dirname(__file__), "..", "stormsense", "data", "index_order.json")


def parse(page):
    table = page[page.find("<table"):]
    table = table[:table.find("</table>")]  # the first table is the station list
    groups = []
    for m in re.finditer(r'<tr class="sec"><th colspan="\d+">(.*?)</th></tr>'
                         r'|<tr><td>\d+</td><td>\d+</td><th>([A-Za-z0-9-]+)[^<]*(?:<span[^>]*>[^<]*</span>)?</th><td>(.*?)</td>',
                         table):
        if m.group(1):
            groups.append({"title": html.unescape(m.group(1)), "stations": []})
            continue
        name = html.unescape(m.group(3))
        src = re.match(r"\(([^)]+)\) ", name)
        row = {"id": m.group(2), "tidewatch_name": name}
        if src:
            row["source"] = src.group(1)
        groups[-1]["stations"].append(row)
    return groups


def main(path):
    groups = parse(open(path, encoding="utf-8").read())
    doc = {"_about": "Station order and groups of the StormSense Latest and Ensemble index pages, copied from the "
                     "Tidewatch Latest index (https://derekloftis.github.io/tidewatch_latest/) by "
                     "tools/tidewatch_order.py (Derek, 2026-12-03: match the Tidewatch pages exactly). Ids are "
                     "Tidewatch's current ones; `source` is put in parentheses before the name on the StormSense "
                     "pages. A listed station StormSense does not publish keeps an empty row in its place; a "
                     "StormSense station not listed here goes at the end under 'Other Tide Gauges'.",
           "notes": {}, "groups": groups}
    if os.path.exists(OUT):  # notes are written by hand: keep them
        doc["notes"] = json.load(open(OUT)).get("notes", {})
    with open(OUT, "w") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(sum(len(g["stations"]) for g in groups), "stations in", len(groups), "groups")


if __name__ == "__main__":
    main(sys.argv[1])
