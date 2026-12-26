"""Run: python3 engine/tests/test_check_events.py   (needs Pillow; fake sites and a throwaway git repo, nothing is posted)"""
import io, re, shutil, subprocess, sys, tempfile, threading, unittest, urllib.error, urllib.parse, urllib.request
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / d) for d in ("tools", "scripts")]
import check_events as ce, collect_sources as cs, events as store, local, post_due, read_image  # noqa: E401,E402
from PIL import ImageDraw, ImageFont
FONT = Path(__file__).resolve().parents[1] / "cards/fonts/Barlow-Bold.ttf"
try:
    import playwright  # noqa: F401
    BROWSER = True
except ImportError:
    BROWSER = False
T, PAGES = date.today(), {}
def d(n): return (T + timedelta(days=n)).isoformat()

class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        b = PAGES.get(self.path); self.send_response(200 if b else 404); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write((b or "<p>Not here</p>").encode())
    def log_message(self, *a): pass
def serve(h):
    s = HTTPServer(("127.0.0.1", 0), h); threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"
SITE = serve(Site); ce.Handler.key = "k3y"; UI = serve(ce.Handler)
def git(where, *a): return subprocess.run(["git", "-C", str(where), *a], capture_output=True, text=True, check=True).stdout

class Check(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.t, True)
        self.remote, self.repo = self.t / "remote.git", self.t / "repo"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], check=True)
        subprocess.run(["git", "clone", "-q", self.remote, self.repo], capture_output=True, check=True)
        git(self.repo, "config", "user.name", "t"); git(self.repo, "config", "user.email", "t@t")
        (self.repo / "engine/data").mkdir(parents=True); (self.repo / ".gitignore").write_text("engine/private/\n")
        store.DATA, local.PRIVATE = self.repo / "engine/data/events.csv", self.repo / "engine/private"
        PAGES.clear(); local._robots.clear(); self.public()
    def row(self, name, n, **k):
        k = {"venue": "Hall", "city": "Novi, MI", "type": "CON", "organizer_url": SITE + "/x", "status": "verified", "verified_on": d(-60), **k}
        return store.blank(id=store.make_id(name, d(n)), name=name, start=d(n), end=d(n), **k)
    def public(self, *rows):
        store.save(list(rows)); git(self.repo, "add", "-A")
        subprocess.run(["git", "-C", self.repo, "commit", "-qm", "list"], capture_output=True); git(self.repo, "push", "-q", "-u", "origin", "HEAD:main")
    def save(self, c):
        flat = {f"{rid}:{k}": v for rid, f in c.items() for k, v in f.items()}
        return urllib.request.urlopen(UI + "/k3y/", urllib.parse.urlencode(flat).encode()).read().decode()
    def form(self, n=30, do="right", **k):
        return {"do": do, "name": "AniVera", "date": d(n), "venue": "Orchid Theatre", "city": "Ferndale, MI", "type": "MEETUP", "organizer_url": "https://x.org/a", **k}
    def said(self, ui): return " / ".join(re.findall(r"class='msg[^>]*>(.*?)</div>", ui, re.S))
    def on_github(self): return git(self.remote, "show", "main:engine/data/events.csv")
    def commits(self): return len(git(self.remote, "log", "--format=%h", "main").split())
    def lead(self, rid="find", **k): return store.blank(**{"id": rid, "name": "Find", "status": "lead", "source": "collect_sources: x", "organizer_url": SITE, **k})
    def listed(self, public, leads=()): return [(k, r["name"]) for k, r in cs.to_check(public, list(leads))]

    def test_kinds_and_settled_ones(self):
        rows = [self.row("Soon Old", 30), self.row("Soon Fresh", 31, verified_on=d(-3)), self.row("Far", 200), self.row("Gap", 90, venue="", status="lead", organizer_url="https://gap.org"),
                self.row("Gone", -5, status="lead"), self.row("No", 20, status="skip")]
        new = [self.row("Find", 50, status="lead"), self.row("Skipped", 50, status="skip")]
        self.assertEqual(self.listed(rows, new), [("recheck", "Soon Old"), ("new", "Find"), ("gap", "Gap")])

    def test_repeats_and_deadlines_are_hidden_but_new_spans_are_not(self):
        y = T.year + 1
        rows = [self.row("GrandCon", 200, organizer_url="https://grand-con.com"), self.row("ACen", 140, organizer_url="https://www.acen.org")]
        gap = self.row("Anime Central (ACen)", 140, status="lead", organizer_url="https://acen.org/home")
        w = lambda i, n, u, q: self.lead(i, name=f"{n} (next edition)", organizer_url=u, notes=f'Page says: "{q}"')
        self.assertEqual(self.listed(rows + [gap], [w("grandcon-next", "GrandCon", "https://grand-con.com", f"open until August 1st, {y}"),
                         w("fan-next", "Fantasticon", "https://f.org", f"March 13, {y}"), w("grandcon-2-next", "GrandCon", "https://grand-con.com", f"Winter show January 7-9, {y}")]),
                         [("new", "Fantasticon (next edition)"), ("new", "GrandCon (next edition)")])

    def test_one_save_handles_many_in_one_commit(self):
        self.public(self.row("Old", 30, status="posted"), self.row("Gap", 90, venue="", status="lead", organizer_url="https://g.org"), self.row("Bad", 14))
        cs.save_leads([self.lead("youmacon-next", name="Youmacon (next edition)", notes="Page says: secret quote"), self.lead("junk"), self.lead("keep", organizer_url="https://k.org")]); n = self.commits()
        ids = {k: store.make_id(k, d(x)) for k, x in (("Old", 30), ("Gap", 90), ("Bad", 14))}
        ui = self.save(c={ids["Old"]: self.form(31, name="Old"), ids["Gap"]: self.form(90, name="Gap"), ids["Bad"]: {"do": "remove", "name": "Bad"}, "junk": {"do": "remove", "name": "Junk"},
                          "youmacon-next": self.form(14, name="Youmacon", time="6 PM"), "keep": self.form(do="later", name="Typed but later")})
        self.assertNotIn("NOT reach", ui); self.assertIn("value='Typed but later'", ui); self.assertEqual(self.commits(), n + 1)
        self.assertEqual([(r["name"], r["start"], r["status"]) for r in store.load()], [("Bad", d(14), "skip"), ("Youmacon", d(14), "verified"), ("Old", d(31), "posted"), ("Gap", d(90), "verified")])
        self.assertEqual([(r["id"], r["status"]) for r in cs.local_leads()], [("junk", "skip"), ("keep", "lead")])
        self.assertIn("Youmacon", self.on_github()); self.assertNotIn("secret quote", self.on_github()); self.assertEqual(git(self.repo, "status", "--short"), "")
        self.assertEqual([(x["name"], s) for x, s in post_due.due(store.load(), [], T)], [("Youmacon", 14)]); self.assertIn("6 PM", post_due.caption(store.load()[1], T))

    def test_a_bad_card_does_not_stop_the_others_or_lose_typing(self):
        cs.save_leads([self.lead(i, organizer_url=f"https://{i}.org") for i in ("a", "b", "c", "e", "f")])
        ui = self.save(c={"a": self.form(name="Good"), "b": self.form(name="No Year", date="Oct 28"), "c": self.form(name="Past", date=d(-3)), "e": self.form(name="No Place", venue=""), "f": self.form(name="Link", organizer_url="javascript:alert(1)")})
        for why in ("Good: ", "with its year", "in the past", "missing: venue", "official link"): self.assertIn(why, self.said(ui))
        self.assertEqual([r["name"] for r in store.load()], ["Good"]); self.assertIn("value='No Year'", ui); self.assertNotIn("href='javascript", ui); self.assertEqual(len(cs.local_leads()), 4)
        self.assertIn("already on your list", self.said(self.save(c={"b": self.form(name="Good 2027")})))
        self.assertIn("Nothing was marked", self.said(self.save(c={"b": self.form(do="later")})))

    def test_corrections_apply_once_and_never_over_the_owner(self):
        rid = store.make_id("Gap", d(90)); (store.DATA.parent / "corrections.csv").write_text(f"id,field,was,now,source\n{rid},venue,,Expo Hall,https://g.org/place\n")
        gap = self.row("Gap", 90, venue="", status="lead", organizer_url="https://g.org"); self.public(gap)
        ui = urllib.request.urlopen(UI + "/k3y").read().decode(); self.assertIn("value='Expo Hall'", ui); self.assertIn("https://g.org/place", ui); self.assertEqual(store.load()[0]["venue"], "")
        self.assertEqual(cs.pending(dict(gap, venue="Mine"), cs.corrections()), {})
        self.save(c={rid: self.form(90, name="Gap", venue="Expo Hall")}); self.assertEqual(cs.to_check(store.load(), []), [])

    def test_search_running_alongside_keeps_decisions(self):
        cs.save_leads([self.lead("a"), self.lead("b")]); before = cs.local_leads()
        self.save(c={"a": {"do": "remove", "name": "A"}, "b": self.form(name="B")})
        cs.merge_leads([self.lead("new")], {r["id"]: r["notes"] for r in before}); self.assertEqual([(r["id"], r["status"]) for r in cs.local_leads()], [("a", "skip"), ("new", "lead")])

    def test_changes_made_on_github_are_kept(self):
        other = self.t / "bot"; subprocess.run(["git", "clone", "-q", self.remote, other], check=True)
        keep, store.DATA = store.DATA, other / "engine/data/events.csv"
        store.save([self.row("From Bot", 80)]); store.DATA = keep
        git(other, "-c", "user.name=b", "-c", "user.email=b@b", "commit", "-qam", "bot"); git(other, "push", "-q")
        cs.save_leads([self.lead("a")]); self.save(c={"a": self.form()}); self.assertEqual(sorted(r["name"] for r in store.load()), ["AniVera", "From Bot"])

    def test_offline_changes_nothing(self):
        cs.save_leads([self.lead("a")]); shutil.rmtree(self.remote); ui = self.save(c={"a": self.form(name="Kept")})
        self.assertIn("nothing was changed", self.said(ui)); self.assertIn("value='Kept'", ui); self.assertEqual(store.load(), [])

    def test_page_needs_its_key_and_escapes_text(self):
        cs.save_leads([self.row("<script>x", 50, status="lead", notes="<script>q</script>")])
        for u in ("/", "/wrong/", "/wrong/shot/e", "/wrong/status"):
            with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + u)
        for u in ("/x/", "/x/picture", "/x/tabs"):
            with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + u, b"e:do=remove")
        self.assertEqual(urllib.request.urlopen(UI + "/k3y").read().decode().count("<script"), 1)
        with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + "/k3y/shot/..%2f..%2fleads")
        with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + "/k3y/picture", b"not a picture")

    def test_dates_read_from_flyers(self):
        t = date(2026, 12, 25); g = lambda s: read_image.guess_date(s, t)
        self.assertEqual(g("SAT JAN 16 6PM")[0], "Jan 16, 2027"); self.assertIn("fits", g("SAT JAN 16 6PM")[1]); self.assertIn("doesn't match", g("FRI JAN 16")[1])
        self.assertEqual(g("Doors 1/16 at 7")[0], "Jan 16, 2027"); self.assertEqual(g("March 13-14, 2027"), ("Mar 13-14, 2027", "")); self.assertEqual(g("April 30 - May 2, 2027")[0], "Apr 30 - May 2, 2027")
        self.assertEqual(g("Jan 16 7-10pm")[0], "Jan 16, 2027"); self.assertEqual(g("May 1, 2020"), ("", "")); self.assertEqual(g("Feb 30"), ("", ""))
        for s in ("Jan 16, 2027", "Mar 13-14, 2027", "Apr 30 - May 2, 2027"): self.assertTrue(ce.parse_when(s))

    @unittest.skipUnless(read_image.ready(), "no tesseract here")
    def test_screenshot_becomes_a_filled_in_card(self):
        self.public(self.row("Other", 90, venue="Orchid Theatre", city="Ferndale, MI")); when = T + timedelta(days=30)
        im = read_image.Image.new("RGB", (900, 900), "#15151f"); dr = ImageDraw.Draw(im); f = lambda n: ImageFont.truetype(str(FONT), n)
        for y, n, t in ((80, 110, "ANIME RAVE"), (260, 60, f"{when:%a} {when:%B} {when.day}"), (360, 50, "9 PM"), (460, 50, "Orchid Theatre"), (700, 40, "@animerave313")): dr.text((60, y), t, font=f(n), fill="white")
        b = io.BytesIO(); im.save(b, "PNG"); ui = urllib.request.urlopen(UI + "/k3y/picture", b.getvalue()).read().decode()
        for v in ("Anime Rave", f"{when:%b} {when.day}, {when.year}", "9 PM", "Orchid Theatre", "Ferndale, MI", "https://www.instagram.com/animerave313"): self.assertIn(f"value='{v}'", ui)
        rid = cs.local_leads()[0]["id"]; self.assertEqual(git(self.repo, "status", "--short"), ""); cs.take_pictures(cs.to_check(store.load(), cs.local_leads()), []); self.assertTrue((local.PRIVATE / "shots" / f"{rid}.jpg").exists())
        self.save(c={rid: self.form(name="Anime Rave")}); self.assertIn("Anime Rave", self.on_github())

    @unittest.skipUnless(BROWSER, "no browser here")
    def test_pictures_say_whether_the_date_was_read(self):
        when = T + timedelta(days=30); words = f"{when:%B} {when.day}"
        PAGES.update({"/year": f"<h1>Con</h1><p>{words}, {when.year}", "/noyear": f"<div style='position:fixed;inset:0;background:red'>Cookies</div><p style='margin-top:3000px'>{words}", "/art": "<h1>Welcome</h1><img alt=''>"})
        rows = [self.row(n, 30, organizer_url=f"{SITE}/{n}") for n in ("year", "noyear", "art", "gone")]
        cs.take_pictures([("recheck", r) for r in rows], [])
        info = {n: cs.json.loads((local.PRIVATE / "shots" / f"{n}-{d(30)}.json").read_text()) for n in ("year", "noyear", "art", "gone")}
        self.assertEqual({n: i["match"] for n, i in info.items()}, {"year": "year", "noyear": "no year", "art": "", "gone": ""})
        self.assertEqual(info["gone"]["error"], "HTTP 404"); self.assertGreater((local.PRIVATE / "shots" / f"noyear-{d(30)}.jpg").stat().st_size, 3000)

if __name__ == "__main__":
    unittest.main(warnings="ignore")
