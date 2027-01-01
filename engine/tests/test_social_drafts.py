"""social_drafts.py: which events are ready and what the import rows say. Nothing published."""
import sys
import tempfile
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
        got = [(r["id"], slot, str(day)) for day, r, slot in sd.ready(rows, {"done", "done@14"}, self.today)]
        self.assertEqual(got, [("soon", 7, "2027-01-08")])

    def test_library_week_once(self):
        self.assertEqual(sd.library_week(set(), date(2027, 1, 3)), date(2027, 1, 4))   # Sunday
        self.assertEqual(sd.library_week(set(), date(2027, 1, 4)), date(2027, 1, 11))  # Monday
        self.assertIsNone(sd.library_week({"library-week:2027-W01"}, date(2027, 1, 3)))

    def test_one_draft_per_network_and_no_facebook(self):
        ig, tt = sd.lines(row("soon", "2027-01-15"), date(2027, 1, 8))
        self.assertEqual((ig["Date"], ig["Draft"], ig["Facebook"]), ("2027-01-08", "true", "false"))
        self.assertEqual((ig["Instagram"], ig["TikTok"]), ("true", "false"))
        self.assertEqual((tt["Instagram"], tt["TikTok"], tt["TikTok Auto Add Music"]), ("false", "true", "true"))
        self.assertTrue(set(ig) | set(tt) <= set(sd.FIELDS))

    def test_fourteen_and_seven_days(self):
        rows = [dict(row("e", "2027-01-20"), type="CON", end="2027-01-21")]
        self.assertEqual([s for _, _, s in sd.ready([row("one-day", "2027-01-20")], set(), self.today)], [7])
        got = [(slot, str(day)) for day, _, slot in sd.ready(rows, set(), self.today)]
        self.assertEqual(got, [(14, "2027-01-06"), (7, "2027-01-13")])
        self.assertEqual([s for _, _, s in sd.ready(rows, {"e"}, self.today)], [14])
        self.assertNotEqual(sd.picture_name(rows[0], 14), sd.picture_name(rows[0], 7))

    def test_weekend_roundup(self):
        rows = [row("sat", "2027-01-09"), row("thu", "2027-01-07"), row("lead", "2027-01-09", "lead")]
        thursday, picks = sd.weekend(rows, set(), date(2027, 1, 3))
        self.assertEqual((str(thursday), [r["id"] for r in picks]), ("2027-01-07", ["sat"]))
        self.assertIsNone(sd.weekend(rows, {"weekend:2027-01-07"}, date(2027, 1, 3)))
        self.assertIsNone(sd.weekend(rows, set(), date(2027, 1, 14)))
        self.assertIn("This weekend on the circuit", sd.weekend_caption(picks))

    def test_only_two_weeks_ahead_and_carousel_columns(self):
        self.assertEqual(sd.ready([row("later", "2027-01-30")], set(), self.today), [])
        ig, tt = sd.rows_for(self.today, "t", "a.png", "a", [("b.png", "b")])
        self.assertTrue(ig["Picture Url 2"].endswith("b.png") and tt["Alt text picture 2"] == "b")
        self.assertTrue(set(ig) <= set(sd.FIELDS))

    def test_drawing_a_card_leaves_other_pictures_alone(self):
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d) / "e.png", Path(d) / "e-ig.png"
            old.write_bytes(b"old")
            sd.event_card(row("e", "2027-01-15"), self.today, new)
            self.assertEqual(old.read_bytes(), b"old")
            self.assertTrue(new.exists())

    def test_same_day_posts_get_different_times(self):
        rows = sd.rows_for(self.today, "a", "a.png", "a") + sd.rows_for(self.today, "b", "b.png", "b")
        self.assertEqual([r["Time"] for r in sd.spread(rows)], ["18:00:00", "18:00:00", "12:00:00", "12:00:00"])


if __name__ == "__main__":
    unittest.main()
