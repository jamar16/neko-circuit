"""
local.py - shared rules for the parts of the engine that run on the owner's computer.

PRIVATE (engine/private/, never committed) holds leads, pictures of other people's pages
and the report. Only approved events leave it.
"""
import fcntl
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from contextlib import contextmanager
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
PRIVATE = ENGINE / "private"
AGENT = "NekoCircuit-calendar"
UA = f"Mozilla/5.0 (compatible; {AGENT}/1.0; +https://dateanime.com)"

# Services whose terms forbid automated reading. Never fetched and never opened in the
# browser, not even as part of another page. Check them by hand (kind `hand`).
OFF_LIMITS = ("instagram.com", "facebook.com", "fbcdn.net", "linktr.ee", "eventbrite.com", "allevents.in")


class NotAllowed(Exception):
    pass


def off_limits(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in OFF_LIMITS)


@contextmanager
def lock():
    """One program at a time changes the private list (the page and the search run together)."""
    PRIVATE.mkdir(parents=True, exist_ok=True)
    with (PRIVATE / "lock").open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


_robots = {}


def check(url):
    """Raise NotAllowed unless this address may be read by a script."""
    if off_limits(url):
        raise NotAllowed("this service's terms forbid automated reading")
    p = urllib.parse.urlparse(url)
    root = f"{p.scheme}://{p.netloc}"
    if root not in _robots:
        rules = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(root + "/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                rules.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            rules.disallow_all, rules.allow_all = e.code in (401, 403) or e.code >= 500, 400 <= e.code < 500 and e.code not in (401, 403)
            rules.modified()
        except OSError as e:
            raise NotAllowed(f"robots.txt could not be read ({getattr(e, 'reason', e)})")
        _robots[root] = rules
    if not _robots[root].can_fetch(AGENT, url):
        raise NotAllowed("the site's robots.txt says no")

