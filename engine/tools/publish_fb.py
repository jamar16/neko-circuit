#!/usr/bin/env python3
"""
publish_fb.py - post one Detroit Public Library program to the Facebook Page.
=============================================================================
Reads the library's own listing again right before posting, builds a card and a
caption from what the library says, and uploads the card to the Page through the
Graph API. No AI. Dry run unless --live is given.

Usage:
  publish_fb.py EVENT_URL [--live] [--unpublished] [--max-days N] [--out DIR] [--log CSV]

  EVENT_URL      the Eventbrite link the library lists for that date (see collect_dpl.py)
  (no flag)      dry run: builds the card and prints the caption, touches nothing on Meta
  --live         publishes to the Page. Needs META_PAGE_TOKEN and META_PAGE_ID in the environment
  --unpublished  uploads the photo hidden from the public (credential check only; not logged)
  --max-days N   refuse events further out than N days (default 14)

Safety rules (all enforced here):
  - The event must still be listed by the library today, with a future date. If it is gone or
    the page cannot be read, nothing is posted and the exit code is non-zero.
  - One post per event URL, ever: a posted URL is recorded in the log and skipped next time.
  - Captions never contain em dashes. Secrets are read from the environment and never printed.

Exit codes: 0 ok (including "already posted"); 1 bad input or Meta error; 2/3 source broken or
unreachable (from collect_dpl); 4 event no longer listed or not postable.
Deps: Pillow (make_cards.py) is needed to build the card; everything else is standard library.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
sys.path.insert(0, str(HERE))
import collect_dpl  # noqa: E402

VERSION = os.environ.get("META_API_VERSION", "v27.0")
GRAPH = f"https://graph.facebook.com/{VERSION}"
LOG_FIELDS = ["url", "date", "name", "post_id", "posted_at"]


def clean(text):
    return text.replace("—", ", ").replace("–", "-").strip()


def when_text(d):
    return d.strftime("%a, %b ") + str(d.day)


def caption(e, d):
    lines = [
        f"{clean(e['name'])} at the Detroit Public Library.",
        "",
        clean(e["blurb"]),
        "",
        f"\U0001F5D3 {when_text(d)} · {e['time'].replace(' - ', '-')}",
        f"\U0001F4CD {e['branch']}, Detroit Public Library",
        f"\U0001F517 {e['url']}",
        "",
        "Stay on the circuit. Full Midwest calendar: dateanime.com",
        "#313Circuit #Detroit",
    ]
    text = "\n".join(lines)
    assert "—" not in text
    return text


def build_card(e, d, out):
    slug = "DPL_" + d.strftime("%Y%m%d") + "_" + re.sub(r"[^A-Z0-9]+", "_", e["name"].upper()).strip("_")
    row = {
        "pill": "LIBRARY", "title": clean(e["name"]).upper(), "subtitle": e["branch"],
        "line1": f"{when_text(d)} · {e['time'].replace(' - ', '-')}",
        "line2": "Detroit Public Library", "highlight": "",
        "footer": "more info: detroitpubliclibrary.org", "slug": slug,
    }
    out.mkdir(parents=True, exist_ok=True)
    src = out / f"{slug}.csv"
    with src.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        w.writeheader()
        w.writerow(row)
    r = subprocess.run([sys.executable, str(ENGINE / "cards" / "make_cards.py"), str(src),
                        "--out", str(out), "--no-video"], capture_output=True, text=True)
    png = next(out.rglob(f"{slug}_IG_square.png"), None)
    if r.returncode or not png:
        sys.exit(f"card build failed: {(r.stderr or r.stdout)[-300:]}")
    return png


def multipart(fields, filename, data):
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="source"; filename="{filename}"\r\n'
                 "Content-Type: image/png\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def meta(req):
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body)["error"]["message"]
        except Exception:
            msg = body[:200]
        sys.exit(f"Meta API error: {msg}")


def post_photo(png, text, published):
    token, page = os.environ.get("META_PAGE_TOKEN", "").strip(), os.environ.get("META_PAGE_ID", "").strip()
    if not token or not page:
        sys.exit("Set META_PAGE_TOKEN and META_PAGE_ID (GitHub Secrets, stored by meta_setup.py).")
    body, ctype = multipart({"caption": text, "published": "true" if published else "false",
                             "access_token": token}, png.name, png.read_bytes())
    res = meta(urllib.request.Request(f"{GRAPH}/{page}/photos", data=body, headers={"Content-Type": ctype}))
    post_id = res.get("post_id") or res.get("id", "")
    link = ""
    if published and post_id:
        q = urllib.parse.urlencode({"fields": "permalink_url", "access_token": token})
        try:
            link = meta(urllib.request.Request(f"{GRAPH}/{post_id}?{q}")).get("permalink_url", "")
        except SystemExit:
            pass
    return post_id, link


def publish_time(day, now=None):
    """Unix time of 9 AM Detroit on that day, or None when that is too close or past (post now)."""
    zone = ZoneInfo("America/Detroit")
    when = datetime(day.year, day.month, day.day, 9, tzinfo=zone)
    now = now or datetime.now(zone)
    return int(when.timestamp()) if when - now >= timedelta(minutes=15) else None


def post_for(png, text, day):
    """Hand the post to Facebook to publish on `day`, so a late job does not mean a late post.
    Returns (post id, link). A scheduled post has no link yet."""
    when = publish_time(day)
    if when is None:
        return post_photo(png, text, published=True)
    token, page = os.environ.get("META_PAGE_TOKEN", "").strip(), os.environ.get("META_PAGE_ID", "").strip()
    if not token or not page:
        sys.exit("Set META_PAGE_TOKEN and META_PAGE_ID (GitHub Secrets, stored by meta_setup.py).")
    body, ctype = multipart({"published": "false", "temporary": "true", "access_token": token},
                            png.name, png.read_bytes())
    photo = meta(urllib.request.Request(f"{GRAPH}/{page}/photos", data=body, headers={"Content-Type": ctype}))["id"]
    form = urllib.parse.urlencode({
        "message": text, "attached_media[0]": json.dumps({"media_fbid": photo}), "published": "false",
        "scheduled_publish_time": when, "unpublished_content_type": "SCHEDULED", "access_token": token})
    res = meta(urllib.request.Request(f"{GRAPH}/{page}/feed", data=form.encode()))
    return res.get("id", ""), f"(scheduled for 9 AM {day.isoformat()})"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--unpublished", action="store_true")
    ap.add_argument("--max-days", type=int, default=14)
    ap.add_argument("--out", default=str(Path(os.environ.get("TMPDIR", "/tmp")) / "neko_publish"))
    ap.add_argument("--log", default=str(ENGINE / "data" / "published.csv"))
    a = ap.parse_args()
    if a.live and a.unpublished:
        sys.exit("--live and --unpublished are different modes; pick one")

    url = a.url.split("?")[0]
    log = Path(a.log)
    rows = list(csv.DictReader(log.open(newline="", encoding="utf-8"))) if log.exists() else []
    if any(r["url"] == url for r in rows):
        print(f"already posted: {url} (nothing to do)")
        return

    events, _, unparsed = collect_dpl.read_all(a.max_days)
    e = next((x for x in events if x["url"] == url), None)
    if not e or not e["date"]:
        print(f"NOT POSTED: the library no longer lists {url}", file=sys.stderr)
        sys.exit(4)
    d = datetime.strptime(e["date"], "%Y-%m-%d").date()
    if d < date.today() or (d - date.today()).days > a.max_days:
        print(f"NOT POSTED: {e['date']} is outside today..+{a.max_days} days", file=sys.stderr)
        sys.exit(4)

    png, text = build_card(e, d, Path(a.out)), caption(e, d)
    print(f"{e['name']} | {e['date']} | {e['time']} | {e['branch']}\ncard: {png}\n\n{text}\n")
    if not (a.live or a.unpublished):
        print("dry run: nothing sent to Meta (add --live to publish)")
        return

    post_id, link = post_photo(png, text, published=a.live)
    if a.unpublished:
        print(f"uploaded hidden (id {post_id}); delete it in Meta Business Suite. Not logged.")
        return
    log.parent.mkdir(parents=True, exist_ok=True)
    new = not log.exists()
    with log.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"url": url, "date": e["date"], "name": e["name"], "post_id": post_id,
                    "posted_at": datetime.now().isoformat(timespec="seconds")})
    print(f"POSTED {post_id}\n{link or '(open the Page to find it)'}\nOpen that link signed out to confirm the public can see it.")


if __name__ == "__main__":
    main()
