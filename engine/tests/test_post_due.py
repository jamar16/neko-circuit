"""Run: python3 engine/tests/test_post_due.py  (no network; nothing is sent)"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import post_due  # noqa: E402


def row(**kv):
    base = {f: "" for f in post_due.events.FIELDS}
    base.update(id="x-2027-01-29", name="X Con", start="2027-01-29", end="2027-01-31", venue="Hall",
                city="Ypsilanti, MI", organizer_url="https://example.org", status="verified")
    base.update(kv)
    return base


class PostDue(unittest.TestCase):
    def slots(self, today, log=(), **kv):
        return [s for _, s in post_due.due([row(**kv)], list(log), date.fromisoformat(today))]

    def test_slots(self):
        self.assertEqual(self.slots("2027-01-14"), [])
        self.assertEqual(self.slots("2027-01-15"), [14])
        self.assertEqual(self.slots("2027-01-25"), [7])   # late start: only the latest slot
        self.assertEqual(self.slots("2027-01-29"), [0])
        self.assertEqual(self.slots("2027-01-30"), [])

    def test_never_twice_and_only_checked_events(self):
        done = [{"event_id": "x-2027-01-29", "slot": "14", "claimed_on": "2027-01-15", "result": ""}]
        self.assertEqual(self.slots("2027-01-16", done), [])
        self.assertEqual(self.slots("2027-01-15", status="lead"), [])
        self.assertEqual(self.slots("2027-01-15", venue=""), [])

    def test_posts_at_nine_unless_that_has_passed(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        zone, day = ZoneInfo("America/Detroit"), date(2027, 1, 15)
        nine = int(datetime(2027, 1, 15, 9, tzinfo=zone).timestamp())
        self.assertEqual(post_due.publish_fb.publish_time(day, datetime(2027, 1, 14, 18, tzinfo=zone)), nine)
        self.assertIsNone(post_due.publish_fb.publish_time(day, datetime(2027, 1, 15, 8, 50, tzinfo=zone)))

    def test_claim_then_send_once(self):
        rows, sent = [row()], []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(post_due, "LOG", Path(d) / "posts.csv"), \
                mock.patch.object(post_due.events, "load", lambda: rows), \
                mock.patch.object(post_due.events, "save", lambda r: None), \
                mock.patch.object(post_due, "card", lambda *a: Path(d) / "c.png"), \
                mock.patch.object(post_due.publish_fb, "post_for",
                                  lambda *a, **k: (sent.append(a[1]) or "123", "")):
            args = ["--today", "2027-01-15"]
            for cmd in ("claim", "send", "claim", "send"):
                self.assertEqual(post_due.main([cmd, *args]), 0)
        self.assertEqual(len(sent), 1)
        self.assertEqual(rows[0]["status"], "posted")
        self.assertNotIn("\u2014", sent[0])


if __name__ == "__main__":
    unittest.main()
