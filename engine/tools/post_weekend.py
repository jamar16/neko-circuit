#!/usr/bin/env python3
"""
post_weekend.py - the Thursday "This weekend on the circuit" Facebook post.

Lists approved events running Friday to Sunday (same list, caption and card that
social_drafts.py uses for Instagram and TikTok). A Wednesday run hands the post to Facebook,
which publishes it Thursday at 9 AM; a Thursday run is the second chance. Nothing on other days,
or when no event runs that weekend. No AI.

Usage:
  post_weekend.py preview [--out DIR]   card and caption for the coming Thursday; sends nothing (default)
  post_weekend.py claim                 record this week before sending (commit and push next)
  post_weekend.py send                  post the claimed week; needs META_PAGE_TOKEN and META_PAGE_ID
  Option: --today YYYY-MM-DD

The week is claimed before it is sent and never retried by itself, so a crash cannot double post.
To retry, delete that line in engine/data/published.csv.
Deps: Pillow.
"""
import argparse
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import post_library  # noqa: E402  (the shared published.csv log)
import social_drafts  # noqa: E402
import events  # noqa: E402
import publish_fb  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="preview", choices=["preview", "claim", "send"])
    ap.add_argument("--today", default=datetime.now(ZoneInfo("America/Detroit")).date().isoformat())
    ap.add_argument("--out", default=str(Path(os.environ.get("TMPDIR", "/tmp")) / "neko_weekend"))
    a = ap.parse_args(argv)
    today = date.fromisoformat(a.today)
    if a.cmd != "preview" and today.weekday() not in (2, 3):
        print("the weekend post is only made on Wednesday or Thursday")
        return 0
    thursday = today + timedelta(days=(3 - today.weekday()) % 7)
    key, log = f"weekend:{thursday.isoformat()}", post_library.read_log()
    mine = next((x for x in log if x["url"] == key), None)
    if a.cmd == "send" and (not mine or mine["post_id"]):
        print(f"nothing claimed to send for {key}")
        return 0
    if a.cmd == "claim" and mine:
        print(f"already claimed: {key}")
        return 0

    found = social_drafts.weekend(events.load(), set(), thursday - timedelta(days=1))
    if not found:
        print(f"{key}: no approved events that weekend; nothing to post")
        return 0
    picks = found[1]
    if a.cmd == "claim":
        post_library.write_log(log + [{"url": key, "date": thursday.isoformat(), "name": f"{len(picks)} weekend events",
                                       "post_id": "", "posted_at": ""}])
        print(f"claimed {key}")
        return 0
    png = social_drafts.weekend_card(thursday, picks, Path(a.out))
    text = social_drafts.weekend_caption(picks)
    print(f"{key}: {len(picks)} event(s)\ncard: {png}\n\n{text}\n")
    if a.cmd == "preview":
        return 0
    failed = False
    try:
        post_id, link = publish_fb.post_for(png, text, thursday)
    except (SystemExit, OSError) as err:
        post_id, link, failed = f"FAILED: {err}"[:200], "", True
    mine.update(post_id=post_id or "sent", posted_at=datetime.now().isoformat(timespec="seconds"))
    post_library.write_log(log)
    print(post_id if failed else f"POSTED {key} {link}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
