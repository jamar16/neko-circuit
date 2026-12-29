#!/usr/bin/env python3
"""
social_drafts.py - Instagram and TikTok drafts for approved events, as one Metricool import file.

Takes verified events starting in the next 35 days that have no drafts yet, plus next week's library
list (the same one post_library.py puts on Facebook; dated that Monday), makes a card for each,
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
import collect_dpl  # noqa: E402
import events  # noqa: E402
import post_due  # noqa: E402
import post_library  # noqa: E402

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


def library_week(done, today):
    """The coming Monday, if that week's library list has no drafts yet."""
    monday = today + timedelta(days=7 - today.weekday())
    return None if post_library.week_key(monday) in done else monday


def library_programs(monday, today):
    return post_library.pick(collect_dpl.read_all((monday - today).days + 6)[0], monday)


def rows_for(day, text, picture, alt):
    base = {"Text": text, "Date": day.isoformat(), "Time": "18:00:00", "Draft": "true",
            "Facebook": "false", "Instagram": "false", "TikTok": "false",
            "Picture Url 1": URL + picture, "Alt text picture 1": alt}
    return [dict(base, Instagram="true", **{"Instagram Post Type": "POST"}),
            dict(base, TikTok="true", **{"TikTok Auto Add Music": "true"})]


def lines(r, today):
    day = post_date(r, today)
    return rows_for(day, post_due.caption(r, day), f"{r['id']}-ig.png",
                    f"{r['name']} card, {r['venue']}, {post_due.date_text(r)}")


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
    """Returns (file, names, warning). The file is None when there is nothing to do."""
    today = today or today_here()
    done, warning, picks = made(), "", []
    todo = ready(events.load(), done, today)
    monday = library_week(done, today)
    if monday:
        try:
            picks = library_programs(monday, today)
        except (SystemExit, OSError):
            warning = "The library listing could not be read, so its list is not in the file."
    if not todo and not picks:
        return None, [], warning
    MEDIA.mkdir(parents=True, exist_ok=True)
    paths, rows, ids, names = [], [], [], []
    for r in todo:
        path = MEDIA / f"{r['id']}-ig.png"
        post_due.card(r, post_date(r, today), MEDIA).replace(path)
        paths.append(path)
        rows += lines(r, today)
        ids.append(r["id"])
        names.append(r["name"])
    if picks:
        path = MEDIA / f"library-{monday.isoformat()}-ig.png"
        post_library.card(picks, monday, MEDIA).replace(path)
        paths.append(path)
        rows += rows_for(monday, post_library.caption(picks), path.name,
                         f"Detroit Public Library programs, week of {monday:%b} {monday.day}")
        ids.append(post_library.week_key(monday))
        names.append(f"Library list, week of {monday:%b} {monday.day}")
    publish_pictures(paths)
    out_dir = out_dir or Path.home() / "Downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"neko-metricool-{datetime.now():%Y-%m-%d-%H%M}.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    record(ids, today)
    return out, names, warning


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
        monday = library_week(made(), today)
        if monday:
            picks = library_programs(monday, today)
            print(f"library list, week of {monday}: {len(picks)} program(s)" + (f", post {monday}" if picks else ", nothing to post"))
        return 0
    try:
        out, names, warning = make(today)
    except (RuntimeError, OSError) as err:
        print(f"Not made: {err}", file=sys.stderr)
        return 1
    print(f"{out}\n{len(names)} post(s)" if out else "Nothing to make.")
    if warning:
        print(warning, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
