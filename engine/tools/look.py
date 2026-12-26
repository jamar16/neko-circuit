#!/usr/bin/env python3
"""
look.py - open a page in a browser to read it or take its picture.
  look.py render URL                    print the page's HTML after its scripts ran
  look.py shoot URL OUT.jpg [TEXT ...]  save a picture with the first matching TEXT (or re:PATTERN)
                                        outlined, and print the page's words and links
Exit 3: the page may not be read or refused us. Exit 4: playwright is not installed.

Other tools call render() and shoot(), which run this file as a separate process with a
clean environment, so no token is ever near an outside page.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local  # noqa: E402


class Refused(Exception):
    pass


def _run(*args):
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR", "PLAYWRIGHT_BROWSERS_PATH")}
    r = subprocess.run([sys.executable, __file__, *args], env=env, capture_output=True, text=True, timeout=120)
    if r.returncode == 3:
        raise Refused(r.stderr.strip())
    if r.returncode == 4:
        raise ImportError("playwright")
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["browser failed"])[-1][:120])
    return r.stdout


def render(url):
    return _run("render", url)


def shoot(url, out, find=()):
    """{"text": the page's words, "links": [[words, address], ...]}"""
    return json.loads(_run("shoot", url, str(out), *filter(None, find)))


@contextmanager
def opened(url):
    local.check(url)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        own = next(filter(None, map(shutil.which, ("chromium", "google-chrome", "chromium-browser"))), None)
        b = p.chromium.launch(executable_path=own)  # the installed browser, else playwright's own
        try:
            page = b.new_page(viewport={"width": 1000, "height": 1100}, user_agent=local.UA)
            page.route("**/*", lambda r: r.abort() if local.off_limits(r.request.url) else r.continue_())
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception:
                raise Refused("their page did not open")
            if resp and resp.status >= 400:
                raise Refused(f"HTTP {resp.status}")
            page.wait_for_timeout(3000)  # let scripts draw the page
            yield page
        finally:
            b.close()


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("render", "shoot"):
        sys.exit(__doc__)
    try:
        with opened(sys.argv[2]) as page:
            if sys.argv[1] == "render":
                print(page.content())
                return
            for text in sys.argv[4:]:
                try:
                    page.get_by_text(re.compile(text[3:], re.I) if text.startswith("re:") else text).locator("visible=true").first.evaluate(
                        "e => { e.style.outline='6px solid #ff2d78'; e.style.outlineOffset='6px'; e.scrollIntoView({block:'center'}) }", timeout=1500)
                    break
                except Exception:
                    continue
            # pop-ups that float over the page would hide the date
            page.evaluate("document.querySelectorAll('body *').forEach(e => { if (getComputedStyle(e).position === 'fixed') e.style.visibility = 'hidden' })")
            page.wait_for_timeout(300)
            Path(sys.argv[3]).parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=sys.argv[3], type="jpeg", quality=75)
            print(json.dumps({"text": page.inner_text("body"), "links": page.eval_on_selector_all("a[href]", "as => as.map(a => [a.textContent.trim().slice(0, 60), a.href])")}))
    except (Refused, local.NotAllowed) as e:
        print(e, file=sys.stderr)
        sys.exit(3)
    except ImportError:
        sys.exit(4)


if __name__ == "__main__":
    main()
