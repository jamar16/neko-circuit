#!/usr/bin/env python3
"""
post_library.py - one weekly Facebook post listing the library's nerd-scene programs.

Reads the Detroit Public Library listing (collect_dpl.py), keeps programs in the next seven days
whose NAME matches gaming, anime, comics, Lego or maker words, and builds one card and caption.
At most one post per ISO week. No AI.
A Sunday run hands Monday's post to Facebook, which publishes it at 9 AM.

Usage:
  post_library.py preview [--out DIR]   card and caption for this week; sends nothing (default)
  post_library.py claim                 record this week before sending (commit and push next)
  post_library.py send                  post the claimed week; needs META_PAGE_TOKEN and META_PAGE_ID

The week is claimed before it is sent and never retried by itself, so a crash cannot double post.
To retry, delete that week's line in engine/data/published.csv.
Exit 0 ok (including nothing to post); 1 Meta error; 2/3 library page broken or unreachable.
Deps: Pillow.
"""
import argparse
import csv
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
for p in (HERE, ENGINE / "cards"):
    sys.path.insert(0, str(p))
import collect_dpl  # noqa: E402
import publish_fb  # noqa: E402

LOG = ENGINE / "data" / "published.csv"
NAMES = re.compile(r"anime|manga|cosplay|comic|gam(e|es|ing)\b|smash|pok[eé]mon|lego|3d |fandom|d&d|dungeons", re.I)
MOST = 8


def pick(events, today):
    """This week's matching programs, soonest first, each name and branch once."""
    last, seen, out = (today + timedelta(days=6)).isoformat(), set(), []
    for e in sorted(events, key=lambda e: (e["date"], e["name"])):
        key = (e["name"].lower(), e["branch"].lower())
        if today.isoformat() <= e["date"] <= last and NAMES.search(e["name"]) and key not in seen:
            seen.add(key)
            out.append(e)
    return out[:MOST]


def week_key(today):
    y, w, _ = today.isocalendar()
    return f"library-week:{y}-W{w:02d}"


def day(e):
    return publish_fb.when_text(date.fromisoformat(e["date"]))


def caption(picks):
    lines = ["This week at the Detroit Public Library:", ""]
    for e in picks:
        lines.append(f"\U0001F5D3 {day(e)}, {e['time'].replace(' - ', '-')} · {publish_fb.clean(e['name'])} ({e['branch']})")
    lines += ["", "Times can change. Check the library's listing before you go:", collect_dpl.URL,
              "", "Stay on the circuit. Full Midwest calendar: dateanime.com", "#313Circuit #Detroit"]
    return publish_fb.clean("\n".join(lines))


def card(picks, today, out):
    import make_cards
    img = make_cards.render_card({
        "pill": "LIBRARY", "title": "This week at the library", "subtitle": "Detroit Public Library",
        "line1": f"{day(picks[0])} to {day(picks[-1])}",
        "line2": f"{len(picks)} gaming and maker program{'s' if len(picks) != 1 else ''}",
        "highlight": "", "footer": "more info: detroitpubliclibrary.org",
    })
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"library-{today.isoformat()}.png"
    img.save(path)
    return path


def read_log():
    if not LOG.exists():
        return []
    with LOG.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_log(rows):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=publish_fb.LOG_FIELDS)
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="preview", choices=["preview", "claim", "send"])
    ap.add_argument("--today", default=datetime.now(ZoneInfo("America/Detroit")).date().isoformat())
    ap.add_argument("--out", default=str(Path(os.environ.get("TMPDIR", "/tmp")) / "neko_library"))
    a = ap.parse_args(argv)
    today, log = date.fromisoformat(a.today), read_log()
    if today.weekday() == 6:          # Sunday's run prepares Monday's post
        today += timedelta(days=1)
    key = week_key(today)
    mine = next((x for x in log if x["url"] == key), None)
    if a.cmd == "send" and (not mine or mine["post_id"]):
        print(f"nothing claimed to send for {key}")
        return 0
    if a.cmd == "claim" and mine:
        print(f"already claimed: {key}")
        return 0

    picks = pick(collect_dpl.read_all(7)[0], today)
    if not picks:
        print(f"{key}: no matching programs this week; nothing to post")
        return 0
    if a.cmd == "claim":
        write_log(log + [{"url": key, "date": today.isoformat(), "name": f"{len(picks)} library programs",
                          "post_id": "", "posted_at": ""}])
        print(f"claimed {key}")
        return 0
    png, text = card(picks, today, Path(a.out)), caption(picks)
    print(f"{key}: {len(picks)} program(s)\ncard: {png}\n\n{text}\n")
    if a.cmd == "preview":
        return 0
    failed = False
    try:
        post_id, link = publish_fb.post_for(png, text, today)
    except (SystemExit, OSError) as err:
        post_id, link, failed = f"FAILED: {err}"[:200], "", True
    mine.update(post_id=post_id or "sent", posted_at=datetime.now().isoformat(timespec="seconds"))
    write_log(log)
    print(post_id if failed else f"POSTED {key} {link}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
