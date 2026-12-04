#!/usr/bin/env python3
"""
collect_dpl.py - read Detroit Public Library events straight from their site.

Plain HTTP, no browser, no AI. The events-search page is server-rendered and
each event links to its Eventbrite listing. Read-only: it writes a JSON file
of matches and never touches the event store or posts anything.

Usage:
  collect_dpl.py [--out FILE] [--days N] [--match REGEX] [--max-pages N]

Exit codes: 0 ok; 2 the source looks broken (no events parsed); 3 the site could
not be reached. A scheduled run must treat both as failures, never as "nothing new".
Only /events-search is requested (robots.txt allows it); one request a second.
"""
import argparse
import html
import json
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

URL = "https://detroitpubliclibrary.org/events-search"
MATCH = r"anime|manga|cosplay|comic|gam(e|ing)\b|smash|pok[eé]mon|3d |fandom"
LINK = re.compile(r'<a href="(https://www\.eventbrite\.com/e/[^"]+)" target="_blank"[^>]*>([^<]+)</a>')
WHEN = re.compile(r"<span>([^<]*?[ap]m[^<]*)</span>.*?<span>\s*(\w+day),\s+(\w+ \d+)\s*</span", re.S)


def fetch(page, tries=3):
    """One listing page. The site is sometimes slow (7s+), so retry with backoff."""
    req = urllib.request.Request(f"{URL}?page={page}", headers={"User-Agent": "Mozilla/5.0 NekoCircuit-calendar"})
    for n in range(1, tries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except OSError as e:
            if n == tries:
                print(f"SOURCE UNREACHABLE: page {page}: {e}", file=sys.stderr)
                sys.exit(3)
            time.sleep(5 * n)


def to_date(month_day, weekday):
    """The page omits the year; pick the one whose weekday matches."""
    for year in (date.today().year, date.today().year + 1):
        d = datetime.strptime(f"{month_day} {year}", "%B %d %Y").date()
        if d.strftime("%A") == weekday:
            return d
    return None


def parse(page_html):
    out = []
    for block in page_html.split('<div class="event">')[1:]:
        link, when = LINK.search(block), WHEN.search(block)
        if not (link and when):
            continue
        d = to_date(when.group(3), when.group(2))
        paras = [html.unescape(p).strip() for p in re.findall(r"<p>([^<]+)</p>", block)]
        out.append({
            "name": html.unescape(link.group(2)).strip(),
            "date": d.isoformat() if d else "",
            "time": " ".join(when.group(1).split()),
            "branch": paras[0] if paras else "",
            "blurb": paras[1] if len(paras) > 1 else "",
            "url": link.group(1).split("?")[0],
        })
    return out


def read_all(days, max_pages=90):
    """Every listed event up to `days` ahead. Exits 2 or 3 if the source is broken."""
    horizon = date.today() + timedelta(days=days)
    events, pages, unparsed = [], 0, 0
    for page in range(1, max_pages + 1):
        body = fetch(page)
        found = parse(body)
        pages, unparsed = page, unparsed + body.count('<div class="event">') - len(found)
        events += found
        dated = [e["date"] for e in found if e["date"]]
        if not found or (dated and min(dated) > horizon.isoformat()):
            break
        time.sleep(1)
    if not events:
        print("SOURCE BROKEN: no events parsed from the library page", file=sys.stderr)
        sys.exit(2)
    return events, pages, unparsed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "dpl-events.json"))
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--match", default=MATCH, help="regex on name and blurb")
    ap.add_argument("--max-pages", type=int, default=90)
    a = ap.parse_args()

    horizon = date.today() + timedelta(days=a.days)
    events, pages, unparsed = read_all(a.days, a.max_pages)
    rx = re.compile(a.match, re.I)
    hits = {e["url"]: e for e in events
            if e["date"] and e["date"] <= horizon.isoformat() and rx.search(e["name"] + " " + e["blurb"])}
    hits = sorted(hits.values(), key=lambda e: (e["date"], e["name"]))
    Path(a.out).write_text(json.dumps(hits, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    last = max(e["date"] for e in events if e["date"])
    print(f"pages read: {pages}  events parsed: {len(events)}  unparsed blocks: {unparsed}  covers through: {last}")
    print(f"matches within {a.days} days: {len(hits)} -> {a.out}")
    for e in hits:
        print(f"  {e['date']} {e['time']:19} {e['branch'][:22]:22} {e['name'][:60]}")


if __name__ == "__main__":
    main()
