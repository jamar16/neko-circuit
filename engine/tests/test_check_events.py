"""Run: python3 engine/tests/test_check_events.py   (needs Pillow; fake sites and a throwaway git repo, nothing is posted)"""
import re, shutil, subprocess, sys, tempfile, threading, unittest, urllib.error, urllib.parse, urllib.request
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / d) for d in ("tools", "scripts")]
import check_events as ce, collect_sources as cs, events as store, local, post_due  # noqa: E401,E402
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
    def press(self, do, rid, **f):
        return urllib.request.urlopen(UI + "/k3y/", urllib.parse.urlencode({"id": rid, "do": do, **f}).encode()).read().decode()
    def form(self, n=30, **k):
        return {"name": "AniVera", "date": d(n), "venue": "Orchid Theatre", "city": "Ferndale, MI", "type": "MEETUP", "organizer_url": "https://x.org/a", **k}
    def said(self, ui): return re.search(r"role=status>(.*?)</div>", ui, re.S)[1]
    def on_github(self): return git(self.remote, "show", "main:engine/data/events.csv")

    def test_three_kinds_are_listed_and_settled_ones_are_not(self):
        rows = [self.row("Soon Old", 30), self.row("Soon Fresh", 30, verified_on=d(-3)), self.row("Far", 200), self.row("Gap", 90, venue="", status="lead"),
                self.row("Gone", -5, status="lead"), self.row("No", 20, status="skip")]
        new = [self.row("Find", 50, status="lead"), self.row("Skipped", 50, status="skip")]
        self.assertEqual([(k, r["name"]) for k, r in cs.to_check(rows, new)], [("recheck", "Soon Old"), ("new", "Find"), ("gap", "Gap")])

    def test_find_to_approved_to_posted(self):
        cs.save_leads([store.blank(id="youmacon-next", name="Youmacon (next edition)", status="lead", source="collect_sources: youmacon", organizer_url=SITE, notes="Page says: secret quote")])
        ui = self.press("approve", "youmacon-next", **self.form(14, name="Youmacon", time="6 PM"))
        self.assertIn("Youmacon approved", self.said(ui)); self.assertNotIn("NOT reach", ui)
        r = store.load()[0]; self.assertEqual((r["id"], r["status"], r["verified_on"], r["notes"]), (f"youmacon-{d(14)}", "verified", T.isoformat(), ""))
        self.assertIn(r["id"], self.on_github()); self.assertNotIn("secret quote", self.on_github()); self.assertEqual(cs.local_leads(), [])
        self.assertEqual([(x["id"], s) for x, s in post_due.due(store.load(), [], T)], [(r["id"], 14)])
        self.assertIn("6 PM", post_due.caption(r, T)); self.assertEqual(git(self.repo, "status", "--short"), "")

    def test_recheck_and_gap_update_the_same_row(self):
        self.public(self.row("Old", 30, status="posted"), self.row("Gap", 90, venue="", status="lead"))
        self.press("approve", store.make_id("Old", d(30)), **self.form(31, name="Old")); self.press("approve", store.make_id("Gap", d(90)), **self.form(90, name="Gap"))
        self.assertEqual([(r["name"], r["start"], r["status"]) for r in store.load()], [("Old", d(31), "posted"), ("Gap", d(90), "verified")])
        self.assertEqual(cs.to_check(store.load(), []), [])

    def test_typed_in_event_and_duplicates(self):
        self.assertIn("approved", self.said(self.press("approve", "", **self.form())))
        self.assertIn("Already on your list", self.said(self.press("approve", "", **self.form(name="AniVera 2027")))); self.assertEqual(len(store.load()), 1)

    def test_refused_form_keeps_what_was_typed(self):
        for bad, why in (({"date": "Oct 28"}, "with its year"), ({"date": d(-3)}, "in the past"), ({"venue": ""}, "missing: venue"), ({"organizer_url": "javascript:alert(1)"}, "https://")):
            ui = self.press("approve", "", **self.form(**bad)); self.assertIn(why, self.said(ui)); self.assertIn("value='AniVera'", ui); self.assertNotIn("href='javascript", ui)
        self.assertEqual(store.load(), [])

    def test_skip_is_remembered_and_removal_stops_posts(self):
        self.public(self.row("Old", 14)); cs.save_leads([self.row("Find", 50, status="lead")])
        self.press("skip", store.make_id("Find", d(50))); self.press("skip", store.make_id("Old", d(14)))
        self.assertEqual(cs.local_leads()[0]["status"], "skip"); self.assertEqual(post_due.due(store.load(), [], T), []); self.assertIn("skip", self.on_github())

    def test_changes_made_on_github_are_kept(self):
        other = self.t / "bot"; subprocess.run(["git", "clone", "-q", self.remote, other], check=True)
        keep, store.DATA = store.DATA, other / "engine/data/events.csv"
        store.save([self.row("From Bot", 80)]); store.DATA = keep
        git(other, "-c", "user.name=b", "-c", "user.email=b@b", "commit", "-qam", "bot"); git(other, "push", "-q")
        self.press("approve", "", **self.form()); self.assertEqual(sorted(r["name"] for r in store.load()), ["AniVera", "From Bot"])

    def test_offline_changes_nothing(self):
        shutil.rmtree(self.remote); self.assertIn("nothing was changed", self.said(self.press("approve", "", **self.form()))); self.assertEqual(store.load(), [])

    def test_page_needs_its_key_and_escapes_text(self):
        cs.save_leads([self.row("<script>x", 50, status="lead", notes="<script>q</script>")])
        for u in ("/", "/wrong/", "/wrong/shot/e"):
            with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + u)
        with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + "/x/", b"id=e&do=skip")
        self.assertNotIn("<script", urllib.request.urlopen(UI + "/k3y").read().decode())
        with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(UI + "/k3y/shot/..%2f..%2fleads")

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
