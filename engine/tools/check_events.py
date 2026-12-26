#!/usr/bin/env python3
"""
check_events.py - one page for checking events: a picture of the organizer's site next to
the details, with an Approve button.

  check_events.py              look for new events (at most once a day), then open the page
  check_events.py --no-search  open the page straight away
  check_events.py --install    add "Check events" to this computer's app menu

Approve saves the event as verified in data/events.csv and pushes that one file to GitHub.
post_due.py then posts it on schedule. Nothing is posted from here. Only this computer can
open the page, and only through the address it prints. Ctrl+C to stop.
"""
import argparse
import html
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ENGINE / "scripts"), str(ENGINE / "tools")]
import collect_sources as cs  # noqa: E402
import events as store  # noqa: E402
import local  # noqa: E402
import post_due  # noqa: E402

FIELDS = ("name", "time", "venue", "city", "type", "organizer_url")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")


def git(*cmd):
    """Run git in this repo. Returns the error text, or "" when it worked."""
    r = subprocess.run(["git", "-C", str(store.DATA.parent), *cmd], capture_output=True, text=True)
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()[:300] or f"git {cmd[0]} failed"


def sync():
    return git("pull", "-q", "--rebase", "--autostash")


def publish(what):
    err = git("commit", "-qm", what, "--", str(store.DATA)) or sync() or git("push", "-q")
    return f" Saved on this computer, but it did NOT reach GitHub: {err}" if err else ""


def parse_when(s):
    """(start, end) as ISO text, or None. The year must be written out."""
    iso = re.findall(r"\b20\d\d-\d\d-\d\d\b", s)
    if iso:
        got = [store.parse_date(x) for x in iso[:2]]
    else:
        m = cs.DATE.search(s)
        if not m:
            return None

        def num(name):
            return next(i for i, n in enumerate(cs.MONTHS, 1) if n.startswith(name.lower()[:3]))
        try:
            got = [date(int(m[5]), num(m[1]), int(m[2]))]
            if m[4]:
                got.append(date(int(m[5]), num(m[3] or m[1]), int(m[4])))
        except ValueError:
            return None
    if not all(got) or got[-1] < got[0] or got[-1] < date.today():
        return None
    return got[0].isoformat(), got[-1].isoformat()


def post_days(r):
    """When post_due.py will post this event, in words."""
    if r["recurring"]:
        return "Repeating events are not posted automatically yet."
    start, t = store.parse_date(r["start"]), date.today()
    days = [start - timedelta(days=s) for s in post_due.SLOTS]
    show = [f"{d:%b} {d.day}" for d in days if d > t]
    if days[0] <= t:
        show.insert(0, "at the next daily run")
    return "Posts: " + ", ".join(show) + " (when posting is on)."


def approve(rid, form):
    """Returns (ok, message). rid "" adds an event the owner typed in."""
    err = sync()
    if err:
        return False, f"Could not get the latest list from GitHub, so nothing was changed: {err}"
    public, leads = store.load(), cs.local_leads()
    old = next((r for r in public if r["id"] == rid), None)
    found = next((r for r in leads if r["id"] == rid and r["status"] == "lead"), None)
    if rid and not old and not found:
        return False, "That one was already decided."
    r = dict(old or found or store.blank(status="lead", source="added by owner"))
    for k in FIELDS:
        r[k] = " ".join(form.get(k, "").split())
    if not r["name"]:
        return False, "Still missing: name."
    if not r["organizer_url"].startswith(("https://", "http://")):
        return False, "The official link must start with https://"
    if not r["recurring"]:
        got = parse_when(form.get("date", ""))
        if not got:
            return False, f"Write the date with its year, like Oct 28-31, {date.today().year + 1}. It can't be in the past."
        r["start"], r["end"] = got
    need = store.verifiable(r)
    if need:
        return False, "Still missing: " + ", ".join(need) + "."
    if not old:
        r["id"] = store.make_id(r["name"], "" if r["recurring"] else r["start"])
        twin = next((x for x in public if x["id"] == r["id"] or cs.same_event(x, r)), None)
        if twin:
            return False, f"Already on your list as {twin['name']}, {twin['start'] or 'repeating'}."
    r["notes"] = r["notes"] if old else ""  # text quoted from other people's pages stays private
    r["verified_on"] = date.today().isoformat()
    # a changed row keeps its stage, so an event that already posted does not go back a step
    store.apply_set(r, [f"status={r['status'] if r['status'] in post_due.PUBLISHABLE else 'verified'}"])
    store.save([x for x in public if x["id"] != rid or not rid] + [r])
    if found:
        cs.save_leads([x for x in leads if x["id"] != rid])
    return True, f"{r['name']} approved for {post_due.date_text(r) if r['start'] else r['time']}. {post_days(r)}" + publish(f"Checked: {r['name']}")


def skip(rid, form):
    leads = cs.local_leads()
    hit = next((r for r in leads if r["id"] == rid), None)
    if hit:
        hit["status"], hit["notes"] = "skip", ""  # remembered, so it is not suggested again
        cs.save_leads(leads)
        return True, f"{hit['name']} skipped."
    err = sync()
    if err:
        return False, f"Could not get the latest list from GitHub, so nothing was changed: {err}"
    rows = store.load()
    hit = next((r for r in rows if r["id"] == rid), None)
    if not hit:
        return False, "That one was already decided."
    store.apply_set(hit, ["status=skip"])
    store.save(rows)
    return True, f"{hit['name']} removed. It will not be posted." + publish(f"Skipped: {hit['name']}")


CSS = """body{margin:0;background:#f4f5f7;color:#1c1f24;font:17px/1.5 system-ui,sans-serif}main{max-width:1240px;margin:auto;padding:24px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:21px;margin:0 0 8px}.ev{display:grid;grid-template-columns:1.35fr 1fr;gap:24px;background:#fff;border:1px solid #d9dde3;border-radius:10px;padding:20px;margin:20px 0}
.ev img,.none{width:100%;border:1px solid #d9dde3;border-radius:6px;box-sizing:border-box}.none{padding:60px 24px;text-align:center;color:#555}
label{display:block;font-weight:600;margin:0 0 10px}input{display:block;width:100%;box-sizing:border-box;font:inherit;padding:8px 10px;margin-top:3px;border:1px solid #8a929d;border-radius:6px}.big input{font-size:22px;font-weight:700}
button,.btn{font:inherit;font-weight:600;padding:11px 18px;border-radius:6px;border:1px solid #8a929d;background:#fff;color:#1c1f24;cursor:pointer;margin-right:8px}.go{background:#0b6e4f;border-color:#0b6e4f;color:#fff}
.note{margin:0 0 14px;padding:10px 12px;border-radius:6px;background:#eef0f3;overflow-wrap:anywhere}.yes{background:#dff3e8}.no{background:#fff1d6}.msg{padding:14px 18px;border-radius:8px;background:#dff3e8;margin:18px 0}.bad{background:#fde4e1}
.why{margin:0 0 12px;color:#4a515b}a{color:#0b57a4;overflow-wrap:anywhere}form{margin:0}summary{cursor:pointer;font-weight:600;font-size:19px}.add{background:#fff;border:1px solid #d9dde3;border-radius:10px;padding:18px 20px;margin:20px 0}.add form{max-width:560px;margin-top:14px}@media(max-width:820px){.ev{grid-template-columns:1fr}}"""

WHY = {"recheck": "Coming up soon. Is this still right?", "new": "New find.", "gap": "On your list, but not checked or missing details, so it won't post."}
GO = {"recheck": "Still correct", "new": "Approve", "gap": "Approve"}
NO = {"recheck": "Cancelled or wrong: remove", "new": "Skip", "gap": "Remove"}


def e(s):
    return html.escape(str(s), True)


def field(k, label, v, hint="", big=False):
    return f"<label{' class=big' if big else ''}>{label}<input name={k} value='{e(v)}' placeholder='{e(hint)}'></label>"


def inputs(r, when):
    return (field("name", "Event", r["name"].replace(" (next edition)", ""))
            + (field("date", "Date", when, f"Oct 28-31, {date.today().year + 1}", True) if not r["recurring"] else "")
            + field("time", "Time (optional)", r["time"]) + field("venue", "Venue", r["venue"])
            + field("city", "City", r["city"], "Detroit, MI") + field("type", "Type", r["type"], "CON, GAMING, MEETUP")
            + field("organizer_url", "Official link", r["organizer_url"], "https://"))


def verdict(r, info):
    """What the computer could read on the page, compared with the date on the list."""
    if info.get("error") or not info:
        return ""
    if info["match"] == "year":
        return "<p class='note yes'>This date is written on their page, with the year.</p>"
    if info["match"] == "no year":
        return "<p class='note no'>The day matches, but their page doesn't show the year next to it. Check the picture.</p>"
    seen = " | ".join(info["dates"])
    return "<p class='note no'>" + ("The date isn't in the page's text. " if r["start"] else "")\
        + (f"Dates found there: {e(seen)}" if seen else "It may be part of an image, so look at the picture.") + "</p>"


def page(base, msg=None, typed=None):
    """typed: what the owner had entered when a form was refused, so nothing is lost."""
    items, typed = cs.to_check(store.load(), cs.local_leads()), typed or {}
    out = [f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Check events</title><style>{CSS}</style><main>",
           f"<h1>{len(items)} event{'s' * (len(items) != 1)} to check</h1><p>Match the date and place to the picture, fix anything wrong, then approve.</p>"]
    if msg:
        out.append(f"<div class='msg{'' if msg[0] else ' bad'}' role=status>{e(msg[1])}</div>")
    items.sort(key=lambda x: x[1]["id"] != typed.get("id"))  # a refused one goes on top
    blank = store.blank(**{k: typed.get(k, "") for k in FIELDS} if typed.get("id") == "" else {})
    out.append(f"<details class=add{' open' if typed.get('id') == '' else ''}><summary>Add an event you saw on Instagram, Facebook or a flyer</summary><form method=post action='{base}/'>"
               f"<input type=hidden name=id value=''>{inputs(blank, typed.get('date', ''))}<button class=go name=do value=approve>Add and approve</button></form></details>")
    for kind, r in items:
        rid, shot = r["id"], local.PRIVATE / "shots" / f"{r['id']}.jpg"
        try:
            info = json.loads(shot.with_suffix(".json").read_text())
        except (OSError, ValueError):
            info = {}
        when = (post_due.date_text(dict(r, time="")) if r["start"] and not r["recurring"] else "")
        if typed.get("id") == rid:
            r, when = dict(r, **{k: typed.get(k, "") for k in FIELDS}), typed.get("date", "")
        link = e(r["organizer_url"]) if r["organizer_url"].startswith("http") else ""
        pic = (f"<a href='{base}/shot/{e(rid)}' target=_blank><img src='{base}/shot/{e(rid)}' alt='The organizer page for {e(r['name'])}'></a>"
               f"<p class=why>Picture taken {e(info.get('taken', ''))}. Pink outline marks the date, when it could be found.</p>") if shot.exists() else (
               f"<div class=none>No picture{': ' + e(info['error']) if info.get('error') else ' yet'}.<br>Open the official page to check this one.</div>")
        note = "" if not r["notes"] or kind != "new" else f"<p class=note>{e(r['notes'])}</p>"
        out.append(f"<section class=ev><div>{pic}</div><form method=post action='{base}/'><h2>{e(r['name'].replace(' (next edition)', ''))}</h2><p class=why>{WHY[kind]}</p>"
                   f"<input type=hidden name=id value='{e(rid)}'>{verdict(r, info)}{note}{inputs(r, when)}"
                   + (f"<p><a href='{link}' target=_blank rel='noopener noreferrer'>Open their page</a></p>" if link else "")
                   + f"<button class=go name=do value=approve>{GO[kind]}</button><button name=do value=skip>{NO[kind]}</button></form></section>")
    with (ENGINE / "data" / "sources.csv").open(newline="", encoding="utf-8") as f:
        hand = [s for s in cs.csv.DictReader(f) if s["kind"] == "hand"]
    out.append("<h2>Look at these yourself</h2><p>These sites don't allow automatic reading. If you see an event, add it at the top.</p><ul>"
               + "".join(f"<li><a href='{e(s['url'])}' target=_blank rel='noopener noreferrer'>{e(s['name'])}</a> ({e(urllib.parse.urlparse(s['url']).netloc.removeprefix('www.'))})" for s in hand) + "</ul></main>")
    return "".join(out)


class Handler(BaseHTTPRequestHandler):
    key = ""

    def send(self, body, kind="text/html; charset=utf-8", code=200):
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def parts(self):
        """The address must contain this run's key, so no other website can press the buttons."""
        p = urllib.parse.unquote(self.path).strip("/").split("/")
        return p[1:] if secrets.compare_digest(p[0].encode(), self.key.encode()) else None

    def do_GET(self):
        p = self.parts()
        if p is None:
            return self.send(b"Use the address printed in the terminal.", "text/plain", 403)
        if not p:
            return self.send(page(f"/{self.key}").encode())
        if len(p) == 2 and p[0] == "shot" and SAFE_ID.fullmatch(p[1]):
            f = local.PRIVATE / "shots" / f"{p[1]}.jpg"
            if f.exists():
                return self.send(f.read_bytes(), "image/jpeg")
        self.send(b"Not found", "text/plain", 404)

    def do_POST(self):
        if self.parts() is None:
            return self.send(b"No", "text/plain", 403)
        size = min(int(self.headers.get("Content-Length") or 0), 100_000)
        form = dict(urllib.parse.parse_qsl(self.rfile.read(size).decode("utf-8", "replace"), keep_blank_values=True))
        work = {"approve": approve, "skip": skip}.get(form.get("do"))
        if not work:
            return self.send(b"No", "text/plain", 400)
        try:
            msg = work(form.get("id", ""), form)
        except SystemExit as err:  # events.py refuses bad rows this way
            msg = (False, str(err))
        self.send(page(f"/{self.key}", msg, None if msg[0] else form).encode())

    def log_message(self, *a):
        pass


def install():
    f = Path.home() / ".local/share/applications/neko-check-events.desktop"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'[Desktop Entry]\nType=Application\nName=Check events\nComment=Neko Circuit event approvals\nTerminal=true\nExec="{sys.executable}" "{Path(__file__).resolve()}"\nCategories=Office;\n')
    print('Added "Check events" to your app menu.')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8313)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--no-search", action="store_true")
    ap.add_argument("--install", action="store_true")
    a = ap.parse_args()
    if a.install:
        return install()
    try:
        srv = HTTPServer(("127.0.0.1", a.port), Handler)
    except OSError:
        sys.exit("The page is already open in another window. Close that one first.")
    err = sync()
    if err:
        print(f"Could not get the latest list from GitHub: {err}", file=sys.stderr)
    report = local.PRIVATE / "report.md"
    if not a.no_search and not (report.exists() and time.time() - report.stat().st_mtime < 20 * 3600):
        print("Looking for new events. This can take several minutes...", flush=True)
        subprocess.run([sys.executable, str(ENGINE / "tools" / "collect_sources.py")])
    Handler.key = secrets.token_urlsafe(16)
    url = f"http://127.0.0.1:{a.port}/{Handler.key}"
    print(f"\nOpen {url}\nKeep this window open while you check. Ctrl+C to stop.", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
