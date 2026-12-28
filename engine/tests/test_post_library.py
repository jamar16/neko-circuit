"""post_library.py: what gets picked, and one post per week. No network, nothing sent."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import post_library as pl  # noqa: E402


def ev(name, day, branch="Main"):
    return {"name": name, "date": day, "time": "4:00 pm - 5:00 pm", "branch": branch, "blurb": "", "url": "u"}


EVENTS = [ev("Game On! Board Games", "2027-01-05"), ev("Knitting Circle", "2027-01-05"),
          ev("Lego Club", "2027-01-04"), ev("Lego Club", "2027-01-07"), ev("Anime Club", "2027-01-20")]


class Library(unittest.TestCase):
    def test_pick_keeps_matching_names_this_week_once(self):
        got = pl.pick(EVENTS, date(2027, 1, 4))
        self.assertEqual([e["name"] for e in got], ["Lego Club", "Game On! Board Games"])

    def test_one_post_per_week(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(pl, "LOG", Path(d) / "published.csv"), \
             mock.patch.object(pl.collect_dpl, "read_all", return_value=(EVENTS, 1, 0)), \
             mock.patch.object(pl, "card", return_value=Path(d) / "c.png"), \
             mock.patch.object(pl.publish_fb, "post_photo", return_value=("123", "")) as post:
            args = ["--today", "2027-01-04", "--out", d]
            self.assertEqual(pl.main(["send"] + args), 0)          # nothing claimed yet
            for cmd in ("claim", "send", "claim", "send"):
                self.assertEqual(pl.main([cmd] + args), 0)
            self.assertEqual(post.call_count, 1)

    def test_caption_has_no_long_dash(self):
        self.assertNotIn("\u2014", pl.caption([ev("Lego \u2014 Club", "2027-01-04")]))


if __name__ == "__main__":
    unittest.main()
