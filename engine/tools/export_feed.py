#!/usr/bin/env python3
"""
export_feed.py - write the public event feed that the website and posting tools read.

Only events that passed the rules in events.py (verified or later, with start date,
venue and organizer URL) and have not ended. No notes or other internal fields.

Usage:  export_feed.py [--out media/events.json]
Deps: standard library only.
"""
import argparse
import csv
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUBLISHABLE = {"verified", "carded", "scheduled", "posted"}


def feed(rows, today):
    out = []
    for r in rows:
        end = r["end"] or r["start"]
        if (r["status"] not in PUBLISHABLE or r["recurring"] or end < today
                or not (r["start"] and r["venue"] and r["organizer_url"])):
            continue
        city, _, state = r["city"].partition(",")
        out.append({"id": r["id"], "name": r["name"], "start": r["start"], "end": end,
                    "venue": r["venue"], "city": city.strip(), "state": state.strip(),
                    "type": r["type"], "url": r["organizer_url"], "checked_on": r["verified_on"]})
    return sorted(out, key=lambda e: (e["start"], e["id"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(ROOT / "media" / "events.json"))
    a = ap.parse_args()
    with open(ROOT / "engine" / "data" / "events.csv", newline="", encoding="utf-8") as f:
        events = feed(list(csv.DictReader(f)), date.today().isoformat())
    Path(a.out).write_text(json.dumps({"events": events}, indent=1) + "\n", encoding="utf-8")
    print(f"{len(events)} event(s) -> {a.out}")


if __name__ == "__main__":
    main()
