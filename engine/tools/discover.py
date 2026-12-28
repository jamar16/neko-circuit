#!/usr/bin/env python3
"""
discover.py - run the event collector on a schedule and say what is waiting.

For cron, on the owner's computer. Runs collect_sources.py at most once a day (several cron
times are fine: a computer that was off catches up), then shows a desktop note with the number
of finds waiting on the Check events page. Nothing is published. No AI.

Usage: discover.py [--force]     Output is appended to private/discover.log.
"""
import argparse
import csv
import os
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parent / "private"
STAMP, LOG = PRIVATE / "discover.stamp", PRIVATE / "discover.log"


def waiting():
    f = PRIVATE / "leads.csv"
    if not f.exists():
        return 0
    with f.open(newline="", encoding="utf-8") as h:
        return sum(1 for r in csv.DictReader(h) if r["status"] == "lead" and r["start"] >= date.today().isoformat())


def note(text):
    if shutil.which("notify-send"):
        bus = f"unix:path=/run/user/{os.getuid()}/bus"       # cron has no desktop session of its own
        subprocess.run(["notify-send", "Neko Circuit", text], env={**os.environ, "DBUS_SESSION_BUS_ADDRESS": bus}, check=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="run even if it already ran today")
    a = ap.parse_args()
    PRIVATE.mkdir(exist_ok=True)
    today = date.today().isoformat()
    if not a.force and STAMP.exists() and STAMP.read_text().strip() == today:
        return 0
    r = subprocess.run([sys.executable, str(HERE / "collect_sources.py")], capture_output=True, text=True, timeout=1800)
    with LOG.open("a", encoding="utf-8") as h:
        h.write(f"\n=== {datetime.now():%F %T} exit {r.returncode}\n{r.stdout}{r.stderr}")
    if "# Event collector" not in r.stdout:                    # it crashed: try again at the next cron time
        note("The event search did not run. See engine/private/discover.log.")
        return 1
    STAMP.write_text(today + "\n")
    n = waiting()
    note(f"{n} event find(s) waiting. Open Check events." + (" Some sources failed." if r.returncode else ""))
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
