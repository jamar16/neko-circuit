#!/usr/bin/env python3
"""
social_drafts.py - Instagram and TikTok drafts for approved events, as one Metricool import file.

Takes verified events starting in the next 35 days that have no drafts yet, makes a card for each,
puts the card pictures online (Metricool needs a public address), and writes a CSV to ~/Downloads
with one Instagram row and one TikTok row (with automatic music) per event, all marked Draft.
Upload it in Metricool (Planning, import CSV). Nothing is scheduled by itself. Facebook is left
out on purpose: post_due.py already posts there. No AI, no paid Metricool API.

Usage:
  social_drafts.py preview            list what would be in the file (default)
  social_drafts.py make               write the file and publish the card pictures
  social_drafts.py done ID [ID ...]   these already have posts in Metricool; leave them out
The record of what was made is private/social.csv; delete a line to make that event again.
Deps: Pillow.
"""
import argparse
import csv
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
for p in (HERE, ENGINE / "scripts"):
    sys.path.insert(0, str(p))
import events  # noqa: E402
import post_due  # noqa: E402

MEDIA = ENGINE.parent / "media" / "social"
URL = "https://jamar16.github.io/neko-circuit/social/"
LOG = ENGINE / "private" / "social.csv"
AHEAD = 35
FIELDS = ["Text", "Date", "Time", "Draft", "Facebook", "Instagram", "TikTok", "Picture Url 1",
          "Alt text picture 1", "Instagram Post Type", "TikTok Auto Add Music"]


def today_here():
    return datetime.now(ZoneInfo("America/Detroit")).date()


def made():
    if not LOG.exists():
        return set()
    with LOG.open(newline="", encoding="utf-8") as f:
        return {r["event_id"] for r in csv.DictReader(f)}


def record(ids, today):
    new = not LOG.exists()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["event_id", "made_on"])
        w.writerows([i, today.isoformat()] for i in ids)


def post_date(r, today):
    """A week before the event, or tomorrow if that has passed. None if it is too late."""
    start = date.fromisoformat(r["start"])
    day = max(start - timedelta(days=7), today + timedelta(days=1))
    return day if day <= start else None


def ready(rows, done, today):
    out = []
    for r in rows:
        if r["status"] not in post_due.PUBLISHABLE or r["recurring"] or r["id"] in done:
            continue
        if not (r["start"] and r["venue"] and r["organizer_url"]):
            continue
        if (date.fromisoformat(r["start"]) - today).days <= AHEAD and post_date(r, today):
            out.append(r)
    return sorted(out, key=lambda r: (r["start"], r["id"]))


def lines(r, today):
    day = post_date(r, today)
    base = {"Text": post_due.caption(r, day), "Date": day.isoformat(), "Time": "18:00:00", "Draft": "true",
            "Facebook": "false", "Instagram": "false", "TikTok": "false",
            "Picture Url 1": f"{URL}{r['id']}-ig.png",
            "Alt text picture 1": f"{r['name']} card, {r['venue']}, {post_due.date_text(r)}"}
    return [dict(base, Instagram="true", **{"Instagram Post Type": "POST"}),
            dict(base, TikTok="true", **{"TikTok Auto Add Music": "true"})]


def git(*cmd):
    r = subprocess.run(["git", "-C", str(ENGINE.parent), *cmd], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300] or f"git {cmd[0]} failed")


def publish_pictures(paths):
    """Commit and push the cards, then wait until each one can be downloaded."""
    git("add", "--", *map(str, paths))
    if subprocess.run(["git", "-C", str(ENGINE.parent), "diff", "--cached", "--quiet", "--", *map(str, paths)]).returncode:
        git("commit", "-qm", "social: cards for Instagram and TikTok", "--", *map(str, paths))
    git("pull", "-q", "--rebase", "--autostash")
    git("push", "-q")
    waiting, end = [URL + p.name for p in paths], time.time() + 300
    while waiting:
        try:
            urllib.request.urlopen(urllib.request.Request(waiting[0], method="HEAD"), timeout=20)
            waiting.pop(0)
        except OSError:
            if time.time() > end:
                raise RuntimeError(f"the card pictures are not online yet ({waiting[0]}). Try again in a few minutes")
            time.sleep(10)


def make(today=None, out_dir=None):
    """Returns (file, event names), or (None, []) when there is nothing to do."""
    today = today or today_here()
    todo = ready(events.load(), made(), today)
    if not todo:
        return None, []
    MEDIA.mkdir(parents=True, exist_ok=True)
    paths = []
    for r in todo:
        path = MEDIA / f"{r['id']}-ig.png"
        post_due.card(r, post_date(r, today), MEDIA).replace(path)
        paths.append(path)
    publish_pictures(paths)
    out_dir = out_dir or Path.home() / "Downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"neko-metricool-{datetime.now():%Y-%m-%d-%H%M}.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in todo:
            w.writerows(lines(r, today))
    record([r["id"] for r in todo], today)
    return out, [r["name"] for r in todo]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="preview", choices=["preview", "make", "done"])
    ap.add_argument("ids", nargs="*")
    a = ap.parse_args(argv)
    today = today_here()
    if a.cmd == "done":
        record([i for i in a.ids if i not in made()], today)
        return 0
    if a.cmd == "preview":
        todo = ready(events.load(), made(), today)
        print(f"{len(todo)} event(s) ready for Instagram and TikTok")
        for r in todo:
            print(f"  post {post_date(r, today)}  {r['name']}")
        return 0
    try:
        out, names = make(today)
    except (RuntimeError, OSError) as err:
        print(f"Not made: {err}", file=sys.stderr)
        return 1
    print(f"{out}\n{len(names)} event(s)" if out else "Nothing to make.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
