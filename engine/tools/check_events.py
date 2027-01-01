#!/usr/bin/env python3
"""
check_events.py - one page for checking events. Every event is a card with a picture of the
organizer's page; mark each one Right or Remove, then save them all at once. Paste or drop a
screenshot to add an event from Instagram, Facebook or a flyer.

  check_events.py              open the page; look for new events in the background (once a day)
  check_events.py --no-search  open the page without looking for new events
  check_events.py --install    add "Check events" to this computer's app menu

"Right" saves the event as verified in data/events.csv and pushes that one file to GitHub.
post_due.py then posts it on schedule. Nothing is posted from here. Only this computer can
open the page, and only through the address it prints. Ctrl+C to stop.
"""
import argparse
import html
import io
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
import social_drafts  # noqa: E402
import read_image  # noqa: E402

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


def approve(public, leads, rid, form):
    """Change the two lists in place. Returns (ok, message)."""
    old = next((r for r in public if r["id"] == rid), None)
    found = next((r for r in leads if r["id"] == rid and r["status"] == "lead"), None)
    if not old and not found:
        return False, "already decided."
    r = dict(old or found)
    for k in FIELDS:
        r[k] = " ".join(form.get(k, "").split())
    if not r["name"]:
        return False, "the name is missing."
    if not r["organizer_url"].startswith(("https://", "http://")):
        return False, "add the official link (open More). It must start with https://"
    if not r["recurring"]:
        got = parse_when(form.get("date", ""))
        if not got:
            return False, f"write the date with its year, like Oct 28-31, {date.today().year + 1}. It can't be in the past."
        r["start"], r["end"] = got
    need = store.verifiable(r)
    if need:
        return False, "still missing: " + ", ".join(need) + "."
    if not old:
        r["id"] = store.make_id(r["name"], "" if r["recurring"] else r["start"])
        twin = next((x for x in public if x["id"] == r["id"] or cs.same_event(x, r)), None)
        if twin:
            return False, f"already on your list as {twin['name']}, {twin['start'] or 'repeating'}. Mark this one Remove."
        r["notes"] = ""  # text quoted from other people's pages stays private
    r["verified_on"] = date.today().isoformat()
    # a changed row keeps its stage, so an event that already posted does not go back a step
    store.apply_set(r, [f"status={r['status'] if r['status'] in post_due.PUBLISHABLE else 'verified'}"])
    public[:] = [x for x in public if x["id"] != rid] + [r]
    leads[:] = [x for x in leads if x is not found]
    return True, f"{post_due.date_text(r) if r['start'] else r['time']}. {post_days(r)}"


def remove(public, leads, rid, form):
    hit = next((r for r in leads if r["id"] == rid), None)
    if hit:
        hit["status"], hit["notes"] = "skip", ""  # remembered, so it is not suggested again
        return True, "removed."
    hit = next((r for r in public if r["id"] == rid), None)
    if not hit:
        return False, "already decided."
    store.apply_set(hit, ["status=skip"])
    return True, "removed. It will not be posted."


def save_all(form):
    """Every card marked Right or Remove, as one change. Returns [(ok, message)], cards still open."""
    cards = {}
    for k, v in form.items():
        rid, _, field_name = k.rpartition(":")
        if SAFE_ID.fullmatch(rid):
            cards.setdefault(rid, {})[field_name] = v
    marked = {i: f for i, f in cards.items() if f.get("do") in ("right", "remove")}
    if not marked:
        return [(False, "Nothing was marked. Choose Right or Remove on at least one event.")], cards
    err = sync()
    if err:
        return [(False, f"Could not get the latest list from GitHub, so nothing was changed: {err}")], cards
    out, done = [], []
    with local.lock():
        public, leads = store.load(), cs.local_leads()
        before = json.dumps(public)
        for rid, f in marked.items():
            name = " ".join(f.get("name", "").split()) or rid
            try:
                ok, msg = (approve if f["do"] == "right" else remove)(public, leads, rid, f)
            except SystemExit as e:  # events.py refuses bad rows this way
                ok, msg = False, str(e)
            out.append((ok, f"{name}: {msg}"))
            if ok:
                done.append(name)
                cards.pop(rid)
        cs.save_leads(leads)
        if json.dumps(public) != before:
            store.save(public)
            err = publish("Checked: " + (done[0] if len(done) == 1 else f"{len(done)} events"))
            if err:
                out.append((False, err.strip()))
    return out, cards


def add_picture(raw):
    """A pasted or dropped screenshot becomes a card, filled in from the words in the picture."""
    try:
        with read_image.Image.open(io.BytesIO(raw)) as im:
            im = read_image.ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1800, 3200))
    except Exception:
        return None
    rid = f"shot-{date.today().isoformat()}-{secrets.token_hex(3)}"
    text, biggest = read_image.read(im)
    guess, note = read_image.guess(text, biggest, [r for r in store.load() if r["venue"] or r["city"]])
    if not read_image.ready():
        note = "To fill this in from the picture, install the reader: sudo apt install tesseract-ocr"
    shots = local.PRIVATE / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    im.save(shots / f"{rid}.jpg", quality=85)
    (shots / f"{rid}.json").write_text(json.dumps({"taken": date.today().isoformat(), "guess": guess, "note": note}))
    with local.lock():
        cs.save_leads(cs.local_leads() + [store.blank(id=rid, name="", status="lead", source="screenshot")])
    return rid


CSS = """*{box-sizing:border-box}body{margin:0;background:#f4f5f7;color:#1c1f24;font:16px/1.45 system-ui,sans-serif}main{max-width:1600px;margin:auto;padding:20px 24px 110px}
h1{font-size:25px;margin:0 0 2px}h2{font-size:20px;margin:34px 0 8px}p{margin:0 0 10px}a{color:#0b57a4;font-weight:600}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(350px,1fr));gap:18px;align-items:start}
.ev{background:#fff;border:1px solid #d5d9df;border-radius:10px;padding:14px}.ev:has(.right:checked){border-color:#0b6e4f;box-shadow:0 0 0 2px #0b6e4f}.ev:has(.remove:checked){border-color:#a33;box-shadow:0 0 0 2px #a33}
.pic{display:block;height:330px;border:1px solid #d5d9df;border-radius:6px;overflow:hidden;background:#eef0f3}.pic img{width:100%;height:100%;object-fit:cover;object-position:center 40%;display:block}.shot img{object-fit:contain}.none{padding:120px 20px 0;text-align:center;color:#555}
.links{display:flex;gap:16px;flex-wrap:wrap;margin:8px 0}.why{color:#4a515b;font-size:15px;margin:0 0 6px}.note{padding:7px 10px;border-radius:6px;background:#eef0f3;font-size:15px;overflow-wrap:anywhere}.yes{background:#dff3e8}.no{background:#fff1d6}
label{display:block;font-weight:600;font-size:14px;margin:0 0 7px}input[type=text]{display:block;width:100%;font:inherit;font-size:16px;font-weight:400;padding:6px 9px;margin-top:2px;border:1px solid #8a929d;border-radius:6px}.date input[type=text]{font-size:20px;font-weight:700}
summary{cursor:pointer;font-weight:600;font-size:15px;margin:4px 0 8px}fieldset{border:0;padding:0;margin:10px 0 0;display:grid;grid-template-columns:repeat(3,1fr);gap:6px}fieldset label{margin:0;font-size:16px}fieldset input{position:absolute;opacity:0}
fieldset span{display:block;text-align:center;padding:9px 4px;border:1px solid #8a929d;border-radius:6px;cursor:pointer}input:focus-visible+span{outline:3px solid #0b57a4;outline-offset:2px}.right:checked+span{background:#0b6e4f;color:#fff}.remove:checked+span{background:#a33;color:#fff}.later:checked+span{background:#e3e6ea}
button{font:inherit;font-weight:600;padding:10px 16px;border-radius:6px;border:1px solid #8a929d;background:#fff;color:#1c1f24;cursor:pointer}.go{background:#0b6e4f;border-color:#0b6e4f;color:#fff}.bar{position:fixed;inset:auto 0 0;background:#fff;border-top:1px solid #c6cbd2;padding:12px 24px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.drop{border:2px dashed #8a929d;border-radius:10px;background:#fff;padding:16px 20px;margin:14px 0 18px}.over{border-color:#0b6e4f;background:#dff3e8}.msg{padding:10px 14px;border-radius:8px;background:#dff3e8;margin:8px 0}.bad{background:#fde4e1}"""

JS = """const base=BASE,grid=document.querySelector('.grid'),drop=document.querySelector('.drop'),say=t=>document.querySelector('#say').textContent=t;
const count=()=>{const n=document.querySelectorAll('.right:checked,.remove:checked').length;document.querySelector('#save').textContent=n?`Save ${n} choice${n>1?'s':''}`:'Save choices';
 const h=document.querySelectorAll('.ev').length;document.querySelector('h1').textContent=`${h} event${h==1?'':'s'} to check`};
async function add(files){for(const f of files){if(!f.type.startsWith('image/'))continue;say('Reading the picture...');const r=await fetch(base+'/picture',{method:'POST',body:f});
 if(!r.ok){say('That file could not be read as a picture.');continue}grid.insertAdjacentHTML('afterbegin',await r.text());say('Added. Check what was filled in.');grid.firstElementChild.scrollIntoView({behavior:'smooth',block:'center'});count()}}
addEventListener('paste',e=>{const f=[...e.clipboardData.files];if(f.length){e.preventDefault();add(f)}});
addEventListener('dragover',e=>{e.preventDefault();drop.classList.add('over')});addEventListener('dragleave',e=>{if(!e.relatedTarget)drop.classList.remove('over')});
addEventListener('drop',e=>{e.preventDefault();drop.classList.remove('over');add([...e.dataTransfer.files])});
document.querySelector('#file').addEventListener('change',e=>{add([...e.target.files]);e.target.value=''});
document.addEventListener('change',count);count();
document.querySelector('#match').addEventListener('click',()=>{let n=0;document.querySelectorAll('.ev[data-match]').forEach(c=>{if(c.querySelector('.later').checked&&[...c.querySelectorAll('[data-need]')].every(i=>i.value.trim())){c.querySelector('.right').checked=true;n++}});say(n?`Marked ${n}. Look them over, then save.`:'Nothing left to mark.');count()});
document.querySelector('#social')?.addEventListener('click',ev=>{ev.target.textContent='Working, this takes a few minutes';setTimeout(()=>ev.target.disabled=true)});
document.querySelector('#tabs').addEventListener('click',()=>fetch(base+'/tabs',{method:'POST'}));
const poll=async()=>{try{const s=await(await fetch(base+'/status')).json(),el=document.querySelector('#busy');if(s.busy){el.hidden=false;el.textContent='Looking for new events in the background. '+s.line;setTimeout(poll,4000)}
 else if(!el.hidden){el.textContent='Finished looking. Save your choices, then reload this page to see what it found.'}}catch{}};poll();"""

WHY = {"fix": "Already approved, but a detail needs correcting.", "recheck": "Coming up soon. Is this still right?", "new": "New find.", "gap": "On your list, but not approved yet."}


def e(s):
    return html.escape(str(s), True)


def field(rid, k, label, v, hint="", need=False, cls=""):
    return f"<label class='{cls}'>{label}<input type=text name='{e(rid)}:{k}' value='{e(v)}' placeholder='{e(hint)}'{' data-need' if need else ''}></label>"


def verdict(r, info):
    """What the computer could read on the page, compared with the date on the list."""
    if not info or info.get("error") or "guess" in info:
        return ""
    if info["match"] in ("year", "picture"):
        return "<p class='note yes'>" + ("Date found on their page." if info["match"] == "year" else "Date found in the picture. Check the year.") + "</p>"
    if info["match"] == "no year":
        return "<p class='note no'>The day matches, but the page doesn't show the year next to it.</p>"
    seen = " | ".join(info["dates"])
    return "<p class='note no'>" + ("Couldn't find this date on the page. " if r["start"] else "")\
        + (f"Dates there: {e(seen)}" if seen else "Look for it in the picture.") + "</p>"


def card(base, kind, r, typed=None, fixes=None):
    rid, shots = r["id"], local.PRIVATE / "shots"
    try:
        info = json.loads((shots / f"{rid}.json").read_text())
    except (OSError, ValueError):
        info = {}
    v = {k: r[k] for k in FIELDS}
    v["name"] = v["name"].replace(" (next edition)", "")
    v["date"] = post_due.date_text(dict(r, time="")) if r["start"] and not r["recurring"] else ""
    notes = []
    if "guess" in info:
        v.update({k: g for k, g in info["guess"].items() if g})
        notes.append("Filled in from the picture. Check every box." + (f" {info['note']}" if info.get("note") else ""))
    span = cs.spans(r["notes"]) if kind == "new" else []
    if not v["date"] and len(span) == 1:
        v["date"] = span[0]
        notes.append("Date copied from their page. Make sure it's the event and not something else.")
    elif span or kind == "new" and r["notes"]:
        notes.append(r["notes"])
    fix = cs.pending(r, fixes or {})
    if fix:
        v.update({k: now for k, (now, _) in fix.items()})
        words = {"organizer_url": "link"}
        notes.append(f"Looked up on their site: {', '.join(words.get(k, k) for k in fix)}.")
    if typed:
        v.update({k: typed.get(k, v.get(k, "")) for k in v})
    do = (typed or {}).get("do", "later")
    jpg = (shots / f"{rid}.jpg").exists()
    pic = (f"<a class='pic{' shot' if r['source'] == 'screenshot' else ''}' href='{base}/shot/{e(rid)}' target=_blank title='Open the picture full size'><img loading=lazy src='{base}/shot/{e(rid)}' alt='Picture for {e(v['name'])}'></a>" if jpg else
           f"<div class='pic none'>No picture{': ' + e(info['error']) if info.get('error') else ' yet'}.<br>Open their page to check.</div>")
    link = lambda u, t: f"<a href='{e(u)}' target=_blank rel='noopener noreferrer'>{t} \u2197</a>" if u.startswith("http") else ""
    source = next((s for _, s in fix.values()), "")
    links = link(v["organizer_url"], "Open their page") + (link(source, "Where I found it") if source and source.rstrip("/") != v["organizer_url"].rstrip("/") else "") + link(info.get("place_url", ""), "Their location page")
    if (shots / f"{rid}-2.jpg").exists():
        links += f"<a href='{base}/shot/{e(rid)}-2' target=_blank>Picture of location page \u2197</a>"
    pick = lambda val, text: f"<label><input type=radio class={val} name='{e(rid)}:do' value={val}{' checked' if do == val else ''}><span>{text}</span></label>"
    more = not v["organizer_url"].startswith("http")
    return (f"<section class=ev{' data-match' if info.get('match') in ('year', 'picture') else ''}>{pic}<div class=links>{links}</div><p class=why>{'From your screenshot.' if r['source'] == 'screenshot' else WHY[kind]}</p>"
            + verdict(r, info) + "".join(f"<p class=note>{e(n)}</p>" for n in notes)
            + field(rid, "name", "Event", v["name"], need=True)
            + (field(rid, "date", "Date", v["date"], f"Oct 28-31, {date.today().year + 1}", True, "date") if not r["recurring"] else "")
            + field(rid, "venue", "Venue", v["venue"], need=True) + field(rid, "city", "City", v["city"], "Detroit, MI", True)
            + f"<details{' open' if more else ''}><summary>More: link, time, type</summary>" + field(rid, "organizer_url", "Official link", v["organizer_url"], "https://", True)
            + field(rid, "time", "Time (optional)", v["time"]) + field(rid, "type", "Type", v["type"], "CON, GAMING, MEETUP") + "</details>"
            + "<fieldset>" + pick("right", "Right") + pick("later", "Later") + pick("remove", "Remove") + "</fieldset></section>")


def hand_links():
    with (ENGINE / "private" / "sources.csv").open(newline="", encoding="utf-8") as f:
        return [s for s in cs.csv.DictReader(f) if s["kind"] == "hand"]


def social_section(base):
    today = social_drafts.today_here()
    rows, done = store.load(), social_drafts.made()
    todo, ahead = social_drafts.ready(rows, done, today), social_drafts.weekend(rows, done, today)
    head = "<h2>Instagram and TikTok</h2>"
    monday = social_drafts.library_week(social_drafts.made(), today)
    if not todo and not monday and not ahead:
        return head + "<p>Nothing waiting. Approved events show up here when their post is two weeks away.</p>"
    names = "".join(f"<li>{e(r['name'])}, {e(post_due.date_text(r))} ({slot}-day post on {day:%b} {day.day})" for day, r, slot in todo)
    if ahead:
        names += f"<li>Weekend roundup, {len(ahead[1])} events (post on {ahead[0]:%b} {ahead[0].day})"
    if monday:
        names += f"<li>Library list for the week of {monday:%b} {monday.day}, if there are programs (post on {monday:%b} {monday.day})"
    return (head + f"<ul>{names}</ul><p>This puts the card pictures online and saves a file in Downloads. In Metricool, import that file; "
            f"the posts arrive as drafts for you to approve.</p><form method=post action='{base}/social'><button id=social>Make the Metricool file</button></form>")


def page(base, nonce, msgs=(), typed=None):
    """typed: {event id: what was entered} for cards that are still open, so nothing is lost."""
    typed, fixes = typed or {}, cs.corrections()
    items = cs.to_check(store.load(), cs.local_leads())
    items.sort(key=lambda x: (typed.get(x[1]["id"], {}).get("do") not in ("right", "remove"), x[1]["source"] != "screenshot"))
    hand = "".join(f"<li><a href='{e(s['url'])}' target=_blank rel='noopener noreferrer'>{e(s['name'])}</a> ({e(urllib.parse.urlparse(s['url']).netloc.removeprefix('www.'))})" for s in hand_links())
    return (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Check events</title><style>{CSS}</style><main>"
            f"<h1>{len(items)} events to check</h1><p>Compare each picture with the details under it. Mark it Right or Remove, then save them all at once.</p><p id=busy class=note role=status hidden></p>"
            + "".join(f"<div class='msg{'' if ok else ' bad'}' role=status>{e(m)}</div>" for ok, m in msgs)
            + "<div class=drop><p><strong>Saw an event online?</strong> Take a screenshot, click this page and press Ctrl+V. You can also drop pictures here, several at once.</p>"
            "<label>Or choose pictures <input id=file type=file accept='image/*' multiple></label></div>"
            f"<form method=post action='{base}/' autocomplete=off><div class=grid>" + "".join(card(base, k, r, typed.get(r["id"]), fixes) for k, r in items)
            + "</div><div class=bar><button class=go id=save>Save choices</button><button type=button id=match>Mark every matching date as Right</button><span id=say role=status></span></div></form>"
            + social_section(base)
            + f"<h2>Look at these yourself</h2><p>These sites don't allow automatic reading. Open them, then paste a screenshot of anything good.</p><p><button type=button id=tabs>Open all of them in tabs</button></p><ul>{hand}</ul></main>"
            f"<script nonce={nonce}>{JS.replace('BASE', json.dumps(base), 1)}</script>")


SEARCH = {"run": None}


def start_search():
    report = local.PRIVATE / "report.md"
    unseen = [r for _, r in cs.to_check(store.load(), cs.local_leads()) if not (local.PRIVATE / "shots" / f"{r['id']}.json").exists()]
    if not unseen and report.exists() and time.time() - report.stat().st_mtime < 20 * 3600:
        return
    local.PRIVATE.mkdir(parents=True, exist_ok=True)
    with (local.PRIVATE / "search.log").open("w") as log:
        SEARCH["run"] = subprocess.Popen([sys.executable, "-u", str(ENGINE / "tools" / "collect_sources.py")], stdout=log, stderr=log)
    print("Looking for new events in the background. You can start checking now.")


def search_status():
    busy = bool(SEARCH["run"] and SEARCH["run"].poll() is None)
    try:
        last = [x for x in (local.PRIVATE / "search.log").read_text().splitlines() if x.startswith("picture ")][-1:]
    except OSError:
        last = []
    return {"busy": busy, "line": last[0].capitalize() if busy and last else ""}


class Handler(BaseHTTPRequestHandler):
    key = ""

    def send(self, body, kind="text/html; charset=utf-8", code=200, nonce=""):
        self.send_response(code)
        script = f"script-src 'nonce-{nonce}'; connect-src 'self'; " if nonce else ""
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", f"default-src 'none'; {script}img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def show(self, *a):
        nonce = secrets.token_urlsafe(12)
        self.send(page(f"/{self.key}", nonce, *a).encode(), nonce=nonce)

    def parts(self):
        """The address must contain this run's key, so no other website can press the buttons."""
        p = urllib.parse.unquote(self.path).strip("/").split("/")
        return p[1:] if secrets.compare_digest(p[0].encode(), self.key.encode()) else None

    def do_GET(self):
        p = self.parts()
        if p is None:
            return self.send(b"Use the address printed in the terminal.", "text/plain", 403)
        if not p:
            return self.show()
        if p == ["status"]:
            return self.send(json.dumps(search_status()).encode(), "application/json")
        if len(p) == 2 and p[0] == "shot" and SAFE_ID.fullmatch(p[1]):
            f = local.PRIVATE / "shots" / f"{p[1]}.jpg"
            if f.exists():
                return self.send(f.read_bytes(), "image/jpeg")
        self.send(b"Not found", "text/plain", 404)

    def do_POST(self):
        p, size = self.parts(), int(self.headers.get("Content-Length") or 0)
        if p is None:
            return self.send(b"No", "text/plain", 403)
        if size > 25_000_000:
            return self.send(b"Too big", "text/plain", 413)
        raw = self.rfile.read(size)
        if p == ["picture"]:
            rid = add_picture(raw)
            if not rid:
                return self.send(b"Not a picture", "text/plain", 415)
            return self.send(card(f"/{self.key}", "new", next(r for r in cs.local_leads() if r["id"] == rid)).encode())
        if p == ["tabs"]:
            for s in hand_links():
                webbrowser.open_new_tab(s["url"])
            return self.send(b"ok", "text/plain")
        if p == ["social"]:
            try:
                out, names, warning = social_drafts.make()
                msg = (True, f"Saved {out} ({len(names)} posts). Import it in Metricool. {warning}") if out else (not warning, warning or "Nothing to make.")
            except (RuntimeError, OSError) as err:
                msg = (False, f"The file was not made: {err}")
            return self.show([msg], {})
        if p:
            return self.send(b"Not found", "text/plain", 404)
        self.show(*save_all(dict(urllib.parse.parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))))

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
    if not a.no_search:
        start_search()
    Handler.key = secrets.token_urlsafe(16)
    url = f"http://127.0.0.1:{a.port}/{Handler.key}"
    print(f"\nOpen {url}\nKeep this window open while you check. Ctrl+C to stop.", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if SEARCH["run"] and SEARCH["run"].poll() is None:
            SEARCH["run"].terminate()


if __name__ == "__main__":
    main()
