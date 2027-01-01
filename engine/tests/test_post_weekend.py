"""post_weekend.py: one post per weekend, Wednesday or Thursday only. Nothing is sent."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import post_weekend as pw  # noqa: E402

EVENT = {"id": "e", "name": "E", "start": "2027-01-09", "end": "", "time": "", "venue": "Hall",
         "city": "Detroit, MI", "organizer_url": "https://example.org", "recurring": "", "status": "verified"}


class Weekend(unittest.TestCase):
    def test_once_per_weekend(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(pw.post_library, "LOG", Path(d) / "log.csv"), \
                mock.patch.object(pw.events, "load", return_value=[EVENT]), \
                mock.patch.object(pw.publish_fb, "post_for", return_value=("1", "")) as post:
            run = lambda cmd, day: pw.main([cmd, "--today", day, "--out", d])
            run("claim", "2027-01-05")                      # Tuesday: nothing
            self.assertEqual(pw.post_library.read_log(), [])
            for day in ("2027-01-06", "2027-01-07"):        # Wednesday, then the second chance
                run("claim", day)
                run("send", day)
            self.assertEqual(post.call_count, 1)
            self.assertEqual(str(post.call_args[0][2]), "2027-01-07")
            self.assertEqual([x["url"] for x in pw.post_library.read_log()], ["weekend:2027-01-07"])


if __name__ == "__main__":
    unittest.main()
