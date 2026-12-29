"""social_drafts.py: which events are ready and what the import rows say. Nothing published."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import social_drafts as sd  # noqa: E402


def row(rid, start, status="verified"):
    return {"id": rid, "name": rid, "start": start, "end": "", "time": "", "venue": "Hall", "city": "Detroit, MI",
            "organizer_url": "https://example.org", "recurring": "", "status": status}


class Social(unittest.TestCase):
    today = date(2027, 1, 1)

    def test_ready(self):
        rows = [row("soon", "2027-01-15"), row("far", "2027-06-01"), row("done", "2027-01-20"),
                row("lead", "2027-01-20", "lead"), row("today", "2027-01-01")]
        self.assertEqual([r["id"] for r in sd.ready(rows, {"done"}, self.today)], ["soon"])

    def test_library_week_once(self):
        self.assertEqual(sd.library_week(set(), date(2027, 1, 3)), date(2027, 1, 4))   # Sunday
        self.assertEqual(sd.library_week(set(), date(2027, 1, 4)), date(2027, 1, 11))  # Monday
        self.assertIsNone(sd.library_week({"library-week:2027-W01"}, date(2027, 1, 3)))

    def test_one_draft_per_network_and_no_facebook(self):
        ig, tt = sd.lines(row("soon", "2027-01-15"), self.today)
        self.assertEqual((ig["Date"], ig["Draft"], ig["Facebook"]), ("2027-01-08", "true", "false"))
        self.assertEqual((ig["Instagram"], ig["TikTok"]), ("true", "false"))
        self.assertEqual((tt["Instagram"], tt["TikTok"], tt["TikTok Auto Add Music"]), ("false", "true", "true"))
        self.assertTrue(set(ig) | set(tt) <= set(sd.FIELDS))


if __name__ == "__main__":
    unittest.main()
