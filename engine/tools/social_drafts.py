#!/usr/bin/env python3
"""
social_drafts.py - Instagram and TikTok drafts for approved events, as one Metricool import file.

The posting schedule on Instagram and TikTok:
  each verified event      7 days before it starts
  multi-day conventions    also 14 days before
  Thursdays                "this weekend on the circuit" carousel: events running Friday to Sunday
  Mondays                  next week's library list (the same one post_library.py puts on Facebook)
Only posts dated in the next two weeks are made, so drafts do not go stale. The 14-day post is
skipped once that day has passed; the 7-day post moves to tomorrow. Two posts on one day get different times.
It makes a card for each, puts the pictures online (Metricool needs a public address), and writes a
CSV to ~/Downloads with one Instagram row and one TikTok row (with automatic music) per post, all
marked Draft. Upload it in Metricool (Planning, import CSV). Nothing is scheduled by itself. Run it
weekly, on the weekend. Facebook is left out on purpose: post_due.py already posts there.
No AI, no paid Metricool API.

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
import tempfile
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
import publish_fb  # noqa: E402

MEDIA = ENGINE.parent / "media" / "social"
URL = "https://jamar16.github.io/neko-circuit/social/"
LOG = ENGINE / "private" / "social.csv"
HORIZON = 14      # days ahead that drafts are made for
CARDS = 10        # most pictures in one Metricool post
TIMES = ("18:00:00", "12:00:00", "15:00:00", "20:00:00")
FIELDS = ["Text", "Date", "Time", "Draft", "Facebook", "Instagram", "TikTok",
          *[f for n in range(1, CARDS + 1) for f in (f"Picture Url {n}", f"Alt text picture {n}")],
          "Instagram Post Type", "TikTok Auto Add Music"]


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


def key_for(r, slot):
    return r["id"] if slot == 7 else f"{r['id']}@{slot}"


def post_date(r, today, slot=7):
    """`slot` days before the event. A late 7-day post moves to tomorrow; a late 14-day one is dropped."""
    start = date.fromisoformat(r["start"])
    day, tomorrow = start - timedelta(days=slot), today + timedelta(days=1)
    if day < tomorrow:
        if slot != 7:
            return None
        day = tomorrow
    return day if day <= start else None


def usable(r):
    return (r["status"] in post_due.PUBLISHABLE and not r["recurring"]
            and bool(r["start"] and r["venue"] and r["organizer_url"]))


def slots(r):
    big = r.get("type") == "CON" and (r["end"] or r["start"]) > r["start"]
    return (14, 7) if big else (7,)


def ready(rows, done, today):
    """[(post date, row, slot)] still to make, earliest first."""
    out = []
    for r in rows:
        if not usable(r):
            continue
        for slot in slots(r):
            day = post_date(r, today, slot)
            if day and (day - today).days <= HORIZON and key_for(r, slot) not in done:
                out.append((day, r, slot))
    return sorted(out, key=lambda x: (x[0], x[1]["start"], x[1]["id"]))


def weekend(rows, done, today):
    """(Thursday, events running that Friday to Sunday) for the next Thursday, or None."""
    thursday = today + timedelta(days=(3 - today.weekday()) % 7 or 7)
    first, last = (thursday + timedelta(days=1)).isoformat(), (thursday + timedelta(days=3)).isoformat()
    picks = sorted((r for r in rows if usable(r) and r["start"] <= last and (r["end"] or r["start"]) >= first),
                   key=lambda r: (r["start"], r["id"]))
    return (thursday, picks) if picks and f"weekend:{thursday.isoformat()}" not in done else None


def weekend_caption(picks):
    lines = ["This weekend on the circuit:", ""]
    for r in picks:
        lines.append(f"\U0001F5D3 {post_due.date_text(r)} \u00b7 {r['name']} ({r['city'].strip(', ')})")
    lines += ["", "Plans can change, so check with the organizer before you head out.",
              "", "Stay on the circuit. Full Midwest calendar: dateanime.com", "#313Circuit"]
    return publish_fb.clean("\n".join(lines))


def weekend_card(thursday, picks, out):
    import make_cards  # needs Pillow
    first, last = thursday + timedelta(days=1), thursday + timedelta(days=3)
    img = make_cards.render_card({
        "watermark": "MIDWEST", "pill": "THIS WEEKEND", "title": "This weekend on the circuit",
        "subtitle": f"{first:%b} {first.day} to {last:%b} {last.day}",
        "line1": f"{len(picks)} event{'s' if len(picks) != 1 else ''}", "line2": "Full list in the caption",
        "highlight": "", "footer": "details: dateanime.com",
    })
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"weekend-{thursday.isoformat()}-ig.png"
    img.save(path)
    return path


def event_card(r, day, path, pill=None):
    """Draw in a scratch folder: post_due.card names its file after the event, which may already be online."""
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        post_due.card(r, day, Path(scratch), pill=pill).replace(path)


def weekend_pictures(thursday, picks, out):
    """[(path, alt text)]: the cover, then one card per event, for a swipeable post."""
    cover = weekend_card(thursday, picks, out)
    pictures = [(cover, f"This weekend on the circuit, {len(picks)} events")]
    for r in picks[:CARDS - 1]:
        path = out / f"weekend-{thursday.isoformat()}-{r['id']}-ig.png"
        event_card(r, thursday, path, "THIS WEEKEND")
        pictures.append((path, f"{r['name']} card, {r['city'].strip(', ')}, {post_due.date_text(r)}"))
    return pictures


def library_week(done, today):
    """The coming Monday, if that week's library list has no drafts yet."""
    monday = today + timedelta(days=7 - today.weekday())
    return None if post_library.week_key(monday) in done else monday


def library_programs(monday, today):
    return post_library.pick(collect_dpl.read_all((monday - today).days + 6)[0], monday)


def rows_for(day, text, picture, alt, more=()):
    """`more` is extra (picture, alt text) pairs, which makes the post a carousel."""
    base = {"Text": text, "Date": day.isoformat(), "Time": TIMES[0], "Draft": "true",
            "Facebook": "false", "Instagram": "false", "TikTok": "false",
            }
    for n, (name, words) in enumerate([(picture, alt), *more], 1):
        base[f"Picture Url {n}"], base[f"Alt text picture {n}"] = URL + name, words
    return [dict(base, Instagram="true", **{"Instagram Post Type": "POST"}),
            dict(base, TikTok="true", **{"TikTok Auto Add Music": "true"})]


def picture_name(r, slot):
    return f"{r['id']}-ig.png" if slot == 7 else f"{r['id']}-{slot}-ig.png"


def lines(r, day, slot=7):
    return rows_for(day, post_due.caption(r, day), picture_name(r, slot),
                    f"{r['name']} card, {r['venue']}, {post_due.date_text(r)}")


def spread(rows):
    """Give posts that share a day and network different times."""
    used = {}
    for row in rows:
        k = (row["Date"], row["Instagram"])
        row["Time"] = TIMES[used.get(k, 0) % len(TIMES)]
        used[k] = used.get(k, 0) + 1
    return rows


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
    all_events = events.load()
    todo, ahead = ready(all_events, done, today), weekend(all_events, done, today)
    monday = library_week(done, today)
    if monday:
        try:
            picks = library_programs(monday, today)
        except (SystemExit, OSError):
            warning = "The library listing could not be read, so its list is not in the file."
    if not todo and not picks and not ahead:
        return None, [], warning
    MEDIA.mkdir(parents=True, exist_ok=True)
    paths, rows, ids, names = [], [], [], []
    for day, r, slot in todo:
        path = MEDIA / picture_name(r, slot)
        event_card(r, day, path)
        paths.append(path)
        rows += lines(r, day, slot)
        ids.append(key_for(r, slot))
        names.append(f"{r['name']}, {slot}-day post")
    if ahead:
        thursday, weekend_events = ahead
        pictures = weekend_pictures(thursday, weekend_events, MEDIA)
        paths += [p for p, _ in pictures]
        rows += rows_for(thursday, weekend_caption(weekend_events), pictures[0][0].name, pictures[0][1],
                         [(p.name, words) for p, words in pictures[1:]])
        ids.append(f"weekend:{thursday.isoformat()}")
        names.append(f"Weekend roundup, {thursday:%b} {thursday.day}")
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
        w.writerows(spread(rows))
    record(ids, today)
    return out, names, warning


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="preview", choices=["preview", "make", "done"])
    ap.add_argument("ids", nargs="*")
    a = ap.parse_args(argv)
    today = today_here()
    if a.cmd == "done":
        keys = [k for i in a.ids for k in (i, f"{i}@14")]
        record([k for k in keys if k not in made()], today)
        return 0
    if a.cmd == "preview":
        all_events, done = events.load(), made()
        todo, ahead = ready(all_events, done, today), weekend(all_events, done, today)
        print(f"{len(todo)} event post(s) ready for Instagram and TikTok")
        for day, r, slot in todo:
            print(f"  post {day}  {r['name']} ({slot}-day)")
        if ahead:
            print(f"weekend roundup, post {ahead[0]}: {', '.join(r['name'] for r in ahead[1])}")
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
