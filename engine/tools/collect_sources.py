#!/usr/bin/env python3
"""
collect_sources.py - read every source in private/sources.csv and save finds as private leads.

This is the step between "I have the links" and "the event is in events.csv". Runs on the
owner's computer. No AI. Finds go to private/leads.csv with a picture; nothing reaches the
public events.csv until the owner approves it (check_events.py).

A source is a page that KEEPS getting new events (an organizer's home page, a venue
calendar). A link to one finished event is not a source: it never changes again.

Kinds in sources.csv:
  dpl    Detroit Public Library listing, through collect_dpl.py
  page   an organizer's own page. Event data embedded in the page (schema.org JSON-LD)
         becomes a dated lead. Otherwise, a future date with a year on the page becomes ONE
         undated lead quoting the page, because it could be a hotel or ticket deadline.
  hand   never fetched; listed for the owner to check. Use this for every service whose
         terms forbid automated reading (see OFF_LIMITS in local.py).

Usage: collect_sources.py [--only ID] [--days N] [--dry-run]

Every source reports one of these, so a failure never looks like "nothing new":
  OK, NOT ALLOWED (terms or robots.txt), BLOCKED (site refused), SHELL (blank page), DOWN, HAND
Exit 1 if nothing could be read, or a source that used to work failed twice in a row.
"""
import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

ENGINE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ENGINE / "scripts"), str(ENGINE / "tools")]
import collect_dpl  # noqa: E402
import events as store  # noqa: E402
import local  # noqa: E402
import look  # noqa: E402
import read_image  # noqa: E402

UA = {"User-Agent": local.UA}
REFUSED = {401, 403, 406, 429}
MONTHS = "january february march april may june july august september october november december".split()
MON = r"(jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?"
DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
# "Oct 28-31, 2027", "October 30 to November 1, 2027", "June 4th, 2027"
DATE = re.compile(rf"\b{MON}\s+{DAY}(?:\s*(?:-|–|—|to|through|&|and)\s*(?:{MON}\s+)?{DAY})?,?\s+(20\d\d)\b", re.I)


STATES = {"illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "michigan": "MI", "minnesota": "MN",
          "missouri": "MO", "nebraska": "NE", "ohio": "OH", "wisconsin": "WI"}


class SourceError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status, self.detail = status, detail


def allowed(url):
    try:
        local.check(url)
    except local.NotAllowed as e:
        raise SourceError("NOT ALLOWED", str(e))


def fetch(url, timeout=30):
    allowed(url)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise SourceError("BLOCKED" if e.code in REFUSED else "DOWN", f"HTTP {e.code}")
    except (OSError, ValueError) as e:
        raise SourceError("DOWN", str(getattr(e, "reason", e))[:80])


def day(s):
    return store.parse_date(str(s or "")[:10])


def text(v):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(v or ""))).split())


# ---------- readers: each returns a list of finds ----------

def read_dpl(src, days):
    allowed(collect_dpl.URL)
    try:
        found, _, _ = collect_dpl.read_all(min(days, 60))
    except SystemExit as e:
        raise SourceError("DOWN", "page layout changed" if e.code == 2 else "unreachable")
    rx, series = re.compile(src["match"] or collect_dpl.MATCH, re.I), {}
    for e in found:
        if e["date"] and rx.search(e["name"] + " " + e["blurb"]):
            series.setdefault((e["name"], e["branch"]), []).append(e)
    out = []
    for (name, branch), es in series.items():  # a weekly club is one lead, not one per week
        es.sort(key=lambda e: e["date"])
        out.append({"name": name, "start": es[0]["date"], "time": es[0]["time"], "venue": branch,
                    "url": es[0]["url"], "recurring": f"{len(es)} dates listed" if len(es) > 1 else ""})
    return out


def jsonld_events(body):
    def walk(n):
        if isinstance(n, list):
            for x in n:
                yield from walk(x)
        elif isinstance(n, dict):
            kinds = n.get("@type") or []
            kinds = [kinds] if isinstance(kinds, str) else kinds
            if n.get("startDate") and any(k.endswith("Event") or k == "Festival" for k in kinds):
                yield n
            else:
                for x in n.values():
                    yield from walk(x)
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", body, re.S | re.I):
        try:
            yield from walk(json.loads(block.strip()))
        except ValueError:
            continue


def future_dates(plain):
    """{start date: quoted text} for every future date on the page that states its year."""
    out = {}
    for m in DATE.finditer(plain):
        month = next(i for i, n in enumerate(MONTHS, 1) if n.startswith(m[1].lower()[:3]))
        try:
            d = date(int(m[5]), month, int(m[2]))
        except ValueError:
            continue
        if d >= date.today():
            out.setdefault(d.isoformat(), plain[max(0, m.start() - 50):m.end() + 20].strip())
    return out


def strip(body):
    return text(re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", body, flags=re.S | re.I))


def browse(url):
    try:
        return look.render(url)
    except look.Refused as e:
        raise SourceError("BLOCKED", str(e)[:80])
    except ImportError:
        raise SourceError("SHELL", "needs the browser (pip install playwright)")
    except Exception as e:
        raise SourceError("DOWN", f"browser: {str(e).splitlines()[0]}"[:80])


def read_page(src, days):
    body = fetch(src["url"])
    if len(strip(body)) < 200 and not any(jsonld_events(body)):
        body = browse(src["url"])
    out = []
    for e in jsonld_events(body):
        loc = e.get("location") or {}
        loc = (loc[0] if loc else {}) if isinstance(loc, list) else loc
        loc = loc if isinstance(loc, dict) else {"name": loc}
        adr = loc.get("address") or {}
        adr = adr if isinstance(adr, dict) else {}
        url = e.get("url") if isinstance(e.get("url"), str) else ""
        out.append({"name": text(e.get("name")) or src["name"], "start": str(e["startDate"])[:10],
                    "end": str(e.get("endDate") or "")[:10], "venue": text(loc.get("name")),
                    "city": ", ".join(x for x in (text(adr.get("addressLocality")), STATES.get(text(adr.get("addressRegion")).lower(), text(adr.get("addressRegion")))) if x),
                    "url": url if url.startswith("http") else src["url"], "recurring": "",
                    "cancelled": "ancel" in str(e.get("eventStatus"))})
    if any(day(f["start"]) and day(f["start"]) >= date.today() for f in out):
        return out
    plain = strip(body)
    dates = future_dates(plain)
    if not dates and len(plain) < 40:
        raise SourceError("SHELL", "blank even in a browser")
    return [{"page_dates": dates}] if dates else []


READERS = {"dpl": read_dpl, "page": read_page}


# ---------- store ----------

def norm(name):
    return re.sub(r"\b20\d\d\b|[^a-z0-9]", "", name.lower())


def host(url):
    return urlparse(url).netloc.lower().removeprefix("www.")


def same_event(row, f):
    """Same start (or both a series) and one name contains the other."""
    a, b = norm(row["name"]), norm(f["name"])
    if not a or not b or not (a in b or b in a):
        return False
    return row["start"] == f["start"] or bool(row["recurring"] and f["recurring"])


def add_dated(rows, src, finds, days, rep):
    rx = re.compile(src["match"], re.I) if src["match"] else None
    for f in finds:
        d = day(f["start"])
        if not d or not date.today() <= d <= date.today() + timedelta(days=days):
            continue
        if rx and not rx.search(f["name"]):
            continue
        match = next((r for r in rows if same_event(r, f) or r["start"] == f["start"] and host(r["organizer_url"]) == host(f["url"]) == host(src["url"])
                      and src["kind"] == "page" and len(finds) == 1), None)
        if f.get("cancelled"):
            if match:
                rep["alerts"].append(f"{match['name']}: the page now says CANCELLED. {f['url']}")
            continue
        if match:
            continue
        moved = next((r for r in rows if r["status"] in store.ACTIVE and not r["recurring"] and r["start"]
                      and not f["recurring"] and r["organizer_url"] == f["url"]
                      and norm(r["name"]) == norm(f["name"])), None)
        if moved:
            rep["alerts"].append(f"{moved['name']}: store says {moved['start']}, page says {f['start']}. {f['url']}")
            continue
        rid = store.make_id(f["name"], "" if f["recurring"] else f["start"])
        if any(r["id"] == rid for r in rows):
            rid = store.make_id(f"{f['name']} {f['venue']}", "" if f["recurring"] else f["start"])
        if any(r["id"] == rid for r in rows):
            continue
        rows.append(store.blank(
            id=rid, name=f["name"], start=f["start"], end=f.get("end", ""), time=f.get("time", ""),
            venue=f["venue"], city=f.get("city") or src["city"], type=src["type"], organizer_url=f["url"],
            source=f"collect_sources: {src['id']}", recurring=f["recurring"], status="lead",
            notes=""))
        rep["leads"].append(f"{f['start']}  {f['name']}  ({f['venue'] or 'no venue listed'})  {f['url']}")


def spans(quote):
    return [m[0] for m in DATE.finditer(quote) if m[4]]


def covered(name, url, rows):
    """Is a coming event by this organizer already on the list?"""
    t, n = date.today().isoformat(), norm(name)
    return any(r["start"] >= t and r["status"] in store.ACTIVE and not r["id"].endswith("-next")
               and (host(r["organizer_url"]) == host(url) or n and (n in norm(r["name"]) or norm(r["name"]) in n)) for r in rows if r["start"])


def add_watch(rows, src, dates, seen, rep):
    """A page now shows a future date. Quote it; never fill in the start date. When this
    organizer's next event is already listed, a single day is nearly always a deadline, so
    only a span of days ("May 7-9") counts."""
    if covered(src["name"], src["url"], rows):
        dates = {d: q for d, q in dates.items() if spans(q)}
    known = {r["start"] for r in rows if r["start"] and host(r["organizer_url"]) == host(src["url"])}
    fresh = {d: q for d, q in dates.items() if d not in known and d not in seen}
    if not fresh:
        return
    quotes = " | ".join(f'"{q}"' for _, q in sorted(fresh.items())[:3])
    rid = f"{store.slug(src['name'])}-next"
    row = next((r for r in rows if r["id"] == rid and r["status"] == "lead"), None)
    if row:
        row["notes"], row["updated"] = f"Page says: {quotes}", date.today().isoformat()
    else:
        if any(r["id"] == rid for r in rows):  # last year's was already reviewed
            rid += f"-{date.today().isoformat()}"
        rows.append(store.blank(id=rid, name=f"{src['name']} (next edition)", city=src["city"], type=src["type"],
                                organizer_url=src["url"], source=f"collect_sources: {src['id']}",
                                status="lead", notes=f"Page says: {quotes}"))
    rep["leads"].append(f"NEW DATE ON PAGE  {src['name']}  {src['url']}\n    {quotes}")


def run(sources, rows, state, days):
    rep = {"leads": [], "alerts": [], "health": []}
    for src in sources:
        if src["kind"] == "hand":
            rep["health"].append((src, "HAND", src["notes"]))
            continue
        st = state.setdefault(src["id"], {"last_ok": "", "fails": 0, "dates": []})
        try:
            finds = READERS[src["kind"]](src, days)
        except SourceError as e:
            st["fails"] += e.status != "HAND"
            rep["health"].append((src, e.status, e.detail))
            continue
        except Exception as e:  # one odd page must not stop the other sources
            st["fails"] += 1
            rep["health"].append((src, "DOWN", f"{type(e).__name__}: {e}"[:80]))
            continue
        st.update(last_ok=date.today().isoformat(), fails=0)
        dates = finds[0]["page_dates"] if finds and "page_dates" in finds[0] else None
        if dates is None:
            add_dated(rows, src, finds, days, rep)
        else:
            add_watch(rows, src, dates, st["dates"], rep)
            st["dates"] = sorted(set(st["dates"]) | set(dates))
        rep["health"].append((src, "OK", f"{len(finds) if dates is None else len(dates)} found on page"))
        time.sleep(1)
    return rep


def report(rep, state):
    ok = sum(s == "OK" for _, s, _ in rep["health"])
    auto = sum(s != "HAND" for _, s, _ in rep["health"])
    out = [f"# Event collector, {date.today()}", "",
           f"**{len(rep['leads'])} new leads. {len(rep['alerts'])} changes to check. {ok} of {auto} sources read.**", ""]
    for title, items in (("New leads (open check_events.py to confirm)", rep["leads"]),
                         ("Changed or cancelled", rep["alerts"])):
        if items:
            out += [f"## {title}", ""] + [f"- {i}" for i in items] + [""]
    bad = [(s, r, d) for s, r, d in rep["health"] if r not in ("OK", "HAND")]
    if bad:
        out += ["## Could not read (this is not the same as nothing new)", ""]
        out += [f"- {r}: [{s['name']}]({s['url']}), {d}, last read {state[s['id']]['last_ok'] or 'never'}" for s, r, d in bad] + [""]
    hand = [s for s, r, _ in rep["health"] if r == "HAND"]
    if hand:
        out += ["## Check by hand", ""] + [f"- [ ] [{s['name']}]({s['url']})" for s in hand] + [""]
    return "\n".join(out)


RECHECK_WITHIN, RECHECK_AFTER = 45, 21  # days before the event; days since it was last checked


def corrections():
    """{event id: {field: (was, now, source)}} for facts looked up on organizers' pages."""
    out, f = {}, store.DATA.parent / "corrections.csv"
    if f.exists():
        with f.open(newline="", encoding="utf-8") as h:
            for x in csv.DictReader(h):
                out.setdefault(x["id"], {})[x["field"]] = (x["was"], x["now"], x["source"])
    return out


def pending(r, fixes):
    """The corrections this row does not have yet. A row the owner has since changed is left alone."""
    return {k: (now, src) for k, (was, now, src) in fixes.get(r["id"], {}).items() if r[k] == was}


def repeats(r, public):
    """Is this lead the same event as one already approved?"""
    return any(x["id"] != r["id"] and x["status"] in store.ACTIVE - {"lead"} and x["start"] and x["start"] == r["start"]
               and (same_event(x, r) or host(x["organizer_url"]) == host(r["organizer_url"]) and not local.off_limits(r["organizer_url"])) for x in public)


def to_check(public, leads):
    """[(kind, row)] for the owner: rechecks first, then new finds, then listed events with gaps."""
    t = date.today()
    soon = lambda r: not r["start"] or r["start"] >= t.isoformat()
    recheck = [r for r in public if r["status"] in store.ACTIVE - {"lead"} and not r["recurring"] and r["start"]
               and 0 <= (day(r["start"]) - t).days <= RECHECK_WITHIN
               and (t - (day(r["verified_on"]) or day(r["added"]) or date.min)).days >= RECHECK_AFTER]
    fixes = corrections()
    fix = [r for r in public if r["status"] in store.ACTIVE - {"lead"} and soon(r) and pending(r, fixes)]
    recheck = [r for r in recheck if r not in fix]
    noise = lambda r: (repeats(r, public) or r["id"].endswith("-next") and not spans(r["notes"]) and covered(r["name"].replace(" (next edition)", ""), r["organizer_url"], public))
    by_date = lambda rs: sorted(rs, key=lambda r: r["start"] or "9998")
    return ([("fix", r) for r in by_date(fix)] + [("recheck", r) for r in by_date(recheck)]
            + [("new", r) for r in by_date(r for r in leads if r["status"] == "lead" and soon(r) and not noise(r))]
            + [("gap", r) for r in by_date(r for r in public if r["status"] == "lead" and soon(r) and not noise(r))])


def on_page(plain, start):
    """Does the page show this start date? "year", "no year", or "" (not found)."""
    d = day(start)
    if not d or start in future_dates(plain):
        return "year" if d else ""
    return "no year" if re.search(rf"\b{d:%b}[a-z]*\.?\s+{d.day}(?!\d)", plain, re.I) else ""


def take_pictures(items, sources, every_days=6):
    """A fresh picture, and the dates read off the page, for each event waiting to be checked."""
    shots = local.PRIVATE / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    page_of = {s["id"]: s["url"] for s in sources}
    keep = {r["id"] + end for _, r in items for end in ("", "-2")}
    for f in shots.iterdir():
        if f.stem not in keep:
            f.unlink()
    todo = [r for _, r in items if r["source"] != "screenshot" and (not (shots / f"{r['id']}.json").exists()
            or time.time() - (shots / f"{r['id']}.json").stat().st_mtime > every_days * 86400)]
    for n, r in enumerate(todo, 1):
        print(f"picture {n} of {len(todo)}: {r['name']}", flush=True)
        url = r["organizer_url"]
        if local.off_limits(url):  # the library links to Eventbrite; picture the library's page
            url = page_of.get(r["source"].removeprefix("collect_sources: "), url)
        d, quoted = day(r["start"]), DATE.search(r["notes"]) if "Page says" in r["notes"] else None
        want = rf"re:\b{d:%b}[a-z]*\.?\s+{d.day}(?!\d)" if d else quoted[0] if quoted else ""
        info = {"taken": date.today().isoformat(), "error": "", "match": "", "dates": []}
        (shots / f"{r['id']}.jpg").unlink(missing_ok=True)
        try:
            seen = look.shoot(url, shots / f"{r['id']}.jpg", [want] if d else [want, r["name"]])
            plain = " ".join(seen["text"].split())
            info["match"], info["dates"] = on_page(plain, r["start"]), list(future_dates(plain).values())[:4]
        except ImportError:
            info["error"] = "the picture tool is not installed"
        except Exception as e:
            info["error"] = str(e)[:100]
        else:
            if d and not info["match"]:  # the date may be part of the artwork
                try:
                    with read_image.Image.open(shots / f"{r['id']}.jpg") as im:
                        info["match"] = "picture" if on_page(" ".join(read_image.read(im)[0].split()), r["start"]) else ""
                except OSError:
                    pass
            place = next((u for rx in (r"venue|location|directions", r"hotel|travel") for words, u in seen["links"]
                          if re.search(rx, words, re.I) and host(u) == host(url) and u.split("#")[0] != url), "")
            if place and not r["venue"] and r["id"] not in corrections():
                info["place_url"] = place
                try:
                    look.shoot(place, shots / f"{r['id']}-2.jpg")
                except Exception:
                    pass  # the link on the page is enough
        (shots / f"{r['id']}.json").write_text(json.dumps(info))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="run one source by id")
    ap.add_argument("--days", type=int, default=400, help="how far ahead to accept dated events")
    ap.add_argument("--dry-run", action="store_true", help="print the report, write nothing")
    a = ap.parse_args()
    with (ENGINE / "private" / "sources.csv").open(newline="", encoding="utf-8") as f:
        every = list(csv.DictReader(f))
    sources = [s for s in every if not a.only or s["id"] == a.only]
    if not sources:
        sys.exit(f"no source with id '{a.only}'")
    state_file = local.PRIVATE / "source-state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    public = store.load()
    ids = {r["id"] for r in public}
    before = local_leads()
    rows = public + before
    rep = run(sources, rows, state, a.days)
    md = report(rep, state)
    print(md)
    if not a.dry_run:
        known = ids | {r["id"] for r in before}
        merge_leads([r for r in rows if r["id"] not in known], {r["id"]: r["notes"] for r in before})
        leads = local_leads()
        state_file.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
        (local.PRIVATE / "report.md").write_text(md, encoding="utf-8")
        take_pictures(to_check(store.load(), leads), every)

    tried = [(s, r) for s, r, _ in rep["health"] if r != "HAND"]
    broke = [s["name"] for s, r in tried if r != "OK" and state[s["id"]]["last_ok"] and state[s["id"]]["fails"] >= 2]
    if broke:
        print("STOPPED WORKING: " + ", ".join(broke), file=sys.stderr)
    if broke or (tried and not any(r == "OK" for _, r in tried)):
        sys.exit(1)


def merge_leads(new, notes):
    """Add finds without undoing anything the owner decided while the search was running."""
    with local.lock():
        now = local_leads()
        for r in now:
            if r["status"] == "lead" and notes.get(r["id"]):
                r["notes"] = notes[r["id"]]
        save_leads(now + [r for r in new if r["id"] not in {x["id"] for x in now}])


def with_leads(work):
    keep, store.DATA = store.DATA, local.PRIVATE / "leads.csv"
    try:
        return work()
    finally:
        store.DATA = keep


def local_leads():
    return with_leads(store.load)


def save_leads(rows):
    with_leads(lambda: store.save(rows))


if __name__ == "__main__":
    main()
