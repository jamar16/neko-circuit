"""Run: python3 engine/tests/test_collect_sources.py   (no network: serves fake sites locally)"""
import csv, json, sys, threading, unittest, warnings
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ENGINE / "tools"), str(ENGINE / "scripts")]
import collect_dpl  # noqa: E402
import collect_sources as cs  # noqa: E402
import events as store  # noqa: E402

cs.time.sleep = collect_dpl.time.sleep = lambda s: None
T = date.today()
def d(n): return (T + timedelta(days=n)).isoformat()
NEXT = T.year + 1
PAGES = {}

class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        code, body = PAGES.get(self.path, PAGES.get(self.path.split("?")[0], (404, "")))
        self.send_response(code); self.end_headers(); self.wfile.write(body.encode())
    def log_message(self, *a): pass

srv = HTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"

def ld(*evs):
    return f'<html><script type="application/ld+json">{json.dumps({"itemListElement": [{"item": e} for e in evs]})}</script></html>'
def ev(name, start, **k):
    return {"@type": "SocialEvent", "name": name, "startDate": start + "T21:00:00-05:00", "url": f"{BASE}/e/{name[:4]}",
            "location": {"name": "Orchid Theatre", "address": {"addressLocality": "Ferndale", "addressRegion": "MI"}}, **k}
def src(kind, path="/p", **k):
    return {"id": "x", "name": "Youmacon", "kind": kind, "url": BASE + path, "city": "Detroit, MI", "type": "CON", "match": "", "notes": "", **k}

class Collect(unittest.TestCase):
    def setUp(self): PAGES.clear(); self.rows, self.state = [], {}
    def go(self, s, days=120): return cs.run([s], self.rows, self.state, days)

    def test_embedded_events_become_leads_once(self):
        PAGES["/p"] = 200, ld(ev("AniVera Winter Wonderland", d(20)), ev("Old Rave", d(-20)))
        self.go(src("page")); self.go(src("page"))
        self.assertEqual([(r["name"], r["start"], r["venue"], r["city"], r["status"]) for r in self.rows],
                         [("AniVera Winter Wonderland", d(20), "Orchid Theatre", "Ferndale, MI", "lead")])

    def test_changed_and_cancelled_are_reported_not_overwritten(self):
        PAGES["/p"] = 200, ld(ev("AniVera", d(20))); self.go(src("page"))
        PAGES["/p"] = 200, ld(ev("AniVera", d(27)))
        self.assertIn(f"page says {d(27)}", self.go(src("page"))["alerts"][0])
        PAGES["/p"] = 200, ld(ev("AniVera", d(20), eventStatus="https://schema.org/EventCancelled"))
        self.assertIn("CANCELLED", self.go(src("page"))["alerts"][0])
        self.assertEqual([r["start"] for r in self.rows], [d(20)])

    def test_next_year_date_makes_one_undated_lead(self):
        PAGES["/p"] = 200, f"<p>Thanks for a great {T.year}!</p><h1>Youmacon returns October 28-31, {NEXT}</h1>"
        self.go(src("page")); self.go(src("page"))
        self.assertEqual(len(self.rows), 1)
        self.assertEqual(self.rows[0]["start"], "")
        self.assertIn(f"October 28-31, {NEXT}", self.rows[0]["notes"])
        self.assertEqual(store.verifiable(self.rows[0]), ["start", "venue"])

    def test_date_already_in_store_is_quiet(self):
        self.rows.append(store.blank(id="i", name="IsshoCon", start=f"{NEXT}-06-04", organizer_url=BASE + "/", status="verified"))
        PAGES["/p"] = 200, f"IsshoCon June 4 to June 6, {NEXT}"
        self.assertEqual(self.go(src("page"))["leads"], [])

    def test_failures_are_named(self):
        PAGES.update({"/b": (403, ""), "/s": (200, "<div id=root></div>")})
        got = [self.go(src(k, p))["health"][0][1] for k, p in (("page", "/b"), ("page", "/s"), ("page", "/gone"))]
        self.assertEqual(got, ["BLOCKED", "SHELL", "DOWN"])

    def test_library_series_is_one_lead(self):
        def block(n):
            x = T + timedelta(days=n)
            return (f'<div class="event"><span>4:30pm - 5:30pm</span> <span> {x:%A}, {x:%B} {x.day} </span>'
                    f'<a href="https://www.eventbrite.com/e/a-{n}?aff=1" target="_blank">Anime Club</a><p>Wilder</p><p>Fun</p></div>')
        PAGES["/lib"] = 200, block(3) + block(10)
        collect_dpl.URL = BASE + "/lib"
        real, collect_dpl.read_all = collect_dpl.read_all, lambda days: real(days, 1)
        try: self.go(src("dpl")); self.go(src("dpl"))
        finally: collect_dpl.read_all = real
        self.assertEqual([(r["name"], r["start"], r["venue"], r["recurring"]) for r in self.rows], [("Anime Club", d(3), "Wilder", "2 dates listed")])

    def test_forbidden_services_and_robots_are_never_read(self):
        for u in ("https://www.instagram.com/p/x/", "https://linktr.ee/glotaku", "https://www.eventbrite.com/o/1", "https://allevents.in/org/b", "https://m.facebook.com/x"):
            self.assertEqual(self.go(dict(src("page"), url=u))["health"][0][1], "NOT ALLOWED")
            with self.assertRaises(cs.look.Refused): cs.look.render(u)
        PAGES.update({"/robots.txt": (200, "User-agent: *\nDisallow: /private"), "/private": (200, ld(ev("Secret", d(5)))), "/p": (200, ld(ev("Open", d(5))))})
        cs.local._robots.clear()
        self.assertEqual(self.go(src("page", "/private"))["health"][0][1], "NOT ALLOWED")
        with self.assertRaises(cs.look.Refused): cs.look.shoot(BASE + "/private", "/tmp/never.jpg")
        self.go(src("page")); self.assertEqual([r["name"] for r in self.rows], ["Open"])
        cs.local._robots.clear()

    def test_no_automatic_source_is_off_limits(self):
        path = ENGINE / "private/sources.csv"
        if not path.exists(): self.skipTest("the source list is private and not in this checkout")
        with path.open(newline="") as f:
            for s in csv.DictReader(f):
                if s["kind"] in ("page", "dpl"): self.assertFalse(cs.local.off_limits(s["url"]), s["id"])

if __name__ == "__main__":
    warnings.simplefilter("ignore")
    unittest.main(warnings="ignore")
