#!/usr/bin/env python3
"""
post_due.py - post event cards to the Facebook Page from the master event list.

An event is posted 14, 7, 2 and 0 days before it starts, if it passed the rules in events.py
(verified or later, with start date, venue and organizer URL). Only the latest due slot is
posted, so a late start never sends a burst.

Usage:
  post_due.py preview [--out DIR]   cards and captions for what is due; sends nothing (default)
  post_due.py claim                 record what is about to be posted (commit and push next)
  post_due.py send                  post the claimed rows; needs META_PAGE_TOKEN and META_PAGE_ID
  Options: --today YYYY-MM-DD, --max N (posts per run, default 3)

A slot is claimed before it is sent and is never retried by itself, so a crash cannot double post.
To retry a failed one, delete its line in engine/data/posts.csv.
Deps: Pillow.
"""
import argparse
import csv
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
for p in (HERE, ENGINE / "scripts", ENGINE / "cards"):
    sys.path.insert(0, str(p))
import events  # noqa: E402
import publish_fb  # noqa: E402

LOG = ENGINE / "data" / "posts.csv"
LOG_FIELDS = ["event_id", "slot", "claimed_on", "result"]
SLOTS = (14, 7, 2, 0)
PUBLISHABLE = {"verified", "carded", "scheduled", "posted"}


def read_log():
    if not LOG.exists():
        return []
    with LOG.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_log(rows):
    with LOG.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        w.writeheader()
        w.writerows(rows)


def due(rows, log, today):
    """[(row, slot)] soonest event first."""
    done = {(x["event_id"], int(x["slot"])) for x in log}
    out = []
    for r in rows:
        if r["status"] not in PUBLISHABLE or r["recurring"] or not (r["start"] and r["venue"] and r["organizer_url"]):
            continue
        left = (date.fromisoformat(r["start"]) - today).days
        reached = [s for s in SLOTS if 0 <= left <= s]
        if reached and (r["id"], min(reached)) not in done:
            out.append((r, min(reached)))
    return sorted(out, key=lambda x: (x[0]["start"], x[0]["id"]))


def date_text(r):
    s = date.fromisoformat(r["start"])
    e = date.fromisoformat(r["end"] or r["start"])
    first = f"{s:%b} {s.day}"
    if e == s:
        return f"{first}, {s.year}" + (f", {r['time'].strip()}" if (r.get("time") or "").strip() else "")
    return f"{first}-{e.day}, {s.year}" if e.month == s.month else f"{first} - {e:%b} {e.day}, {e.year}"


def lead_in(r, today):
    left = (date.fromisoformat(r["start"]) - today).days
    return "Today" if left == 0 else "Tomorrow" if left == 1 else f"{left} days away"


def caption(r, today):
    return publish_fb.clean("\n".join([
        f"{lead_in(r, today)}: {r['name']}",
        "",
        f"\U0001F5D3 {date_text(r)}",
        f"\U0001F4CD {r['venue']}, {r['city'].strip(', ')}",
        f"\U0001F517 {r['organizer_url']}",
        "",
        "Stay on the circuit. Full Midwest calendar: dateanime.com",
        "#313Circuit",
    ]))


def card(r, today, out, pill=None):
    import make_cards  # needs Pillow
    local = r["city"].strip(", ").endswith("MI")  # Detroit branding only on Michigan events
    img = make_cards.render_card({
        "kicker": "" if local else "MIDWEST NERD SCENE", "watermark": "DETROIT" if local else "MIDWEST",
        "pill": pill or lead_in(r, today).upper(), "title": r["name"], "subtitle": r["city"].strip(", "),
        "line1": date_text(r), "line2": r["venue"].split(",")[0], "highlight": "",
        "footer": "details: dateanime.com",
    })
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{r['id']}.png"
    img.save(path)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="preview", choices=["preview", "claim", "send"])
    ap.add_argument("--today", default=datetime.now(ZoneInfo("America/Detroit")).date().isoformat())
    ap.add_argument("--max", type=int, default=3)
    ap.add_argument("--out", default=str(Path(os.environ.get("TMPDIR", "/tmp")) / "neko_posts"))
    a = ap.parse_args(argv)
    today, out = date.fromisoformat(a.today), Path(a.out)
    rows, log = events.load(), read_log()

    # today's posts go out now (or at 9 AM); tomorrow's are handed to Facebook to publish at 9 AM
    days = [today, today + timedelta(days=1)]
    if a.cmd != "send":
        planned = list(log)
        for day in days:
            todo = due(rows, planned, day)[: a.max]
            print(f"{len(todo)} post(s) due on {day}")
            for r, slot in todo:
                planned.append({"event_id": r["id"], "slot": slot, "claimed_on": day.isoformat(), "result": ""})
                if a.cmd == "preview":
                    print(f"\n--- {r['id']} (day-{slot} slot)\ncard: {card(r, day, out)}\n{caption(r, day)}")
        if a.cmd == "claim" and planned != log:
            write_log(planned)
        return 0

    by_id, failed = {r["id"]: r for r in rows}, 0
    for x in log:
        if x["result"] or x["claimed_on"] not in {d.isoformat() for d in days} or x["event_id"] not in by_id:
            continue
        r, day = by_id[x["event_id"]], date.fromisoformat(x["claimed_on"])
        try:
            post_id, link = publish_fb.post_for(card(r, day, out), caption(r, day), day)
        except (SystemExit, OSError) as err:
            x["result"], failed = f"FAILED: {err}"[:200], failed + 1
        else:
            x["result"] = post_id or "sent"
            events.apply_set(r, ["status=posted"])
            events.save(rows)
            print(f"POSTED {r['id']} {link}")
        write_log(log)
    if failed:
        print(f"{failed} post(s) failed; see engine/data/posts.csv", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
