"""
read_image.py - read the words in a flyer, screenshot or page picture with Tesseract, on this
computer. Nothing is uploaded and no AI service is used. Everything it returns is a suggestion
for the owner to check. Without Tesseract (sudo apt install tesseract-ocr) it returns nothing.
"""
import csv
import io
import re
import shutil
import subprocess
from datetime import date

from PIL import Image, ImageOps

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAYS = "mon tue wed thu fri sat sun".split()
MON = r"(jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?"
WORDY = re.compile(rf"\b{MON}\s*(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*(?:-|–|—|to|&|and)\s*(?:{MON}\s*)?(\d{{1,2}})(?:st|nd|rd|th)?(?!\d|:|\s*[ap]\.?m))?(?:,?\s*(20\d\d))?", re.I)
SLASHED = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(?:20)?(\d\d))?(?![\d/])")
CLOCK = r"\d{1,2}(?::\d\d)?\s*(?:[ap]\.?m\.?)"
TIME = re.compile(rf"\b(?:\d{{1,2}}(?::\d\d)?\s*(?:-|–|—|to)\s*)?{CLOCK}(?:\s*(?:-|–|—|to)\s*{CLOCK})?", re.I)
STREET = re.compile(r"\b\d{2,5}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][\w.']*\s+){1,4}?(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Dr|Drive|Hwy|Way|Ln|Pkwy)\b\.?")
SITE = re.compile(r"\b(?:https?://)?((?:[a-z0-9-]+\.)+(?:com|org|net|online|art|gg|events?)(?:/[\w./-]*)?)", re.I)
HANDLE = re.compile(r"(?<![\w.])@([a-z0-9_.]{3,30})", re.I)


def ready():
    return bool(shutil.which("tesseract"))


def read(image):
    """(all words, the biggest line). Reads twice, because small and large lettering need different sizes."""
    if not ready():
        return "", ""
    grey, texts, best = ImageOps.autocontrast(image.convert("L")), [], (0, "")
    for scale in (1, 2):
        im = grey if scale == 1 else grey.resize((grey.width * 2, grey.height * 2))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        try:
            out = subprocess.run(["tesseract", "-", "-", "-l", "eng", "--psm", "11", "tsv"], input=buf.getvalue(), capture_output=True, timeout=60).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        lines = {}
        for w in csv.DictReader(io.StringIO(out.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
            if (w.get("text") or "").strip():
                lines.setdefault((w["block_num"], w["par_num"], w["line_num"]), []).append(w)
        for ws in lines.values():
            line = " ".join(w["text"] for w in ws)
            sure = sum(float(w["conf"]) for w in ws) / len(ws)
            height = max(int(w["height"]) for w in ws) / scale
            if sure > 65 and len(re.findall(r"[A-Za-z]", line)) >= 4 and height > best[0] * 1.05 and not WORDY.search(line):
                best = (height, line)
        texts.append("\n".join(" ".join(w["text"] for w in ws) for ws in lines.values()))
    return "\n".join(texts), best[1]


def guess_date(text, today=None):
    """(date text with a year, what was assumed). Without a year, the next time that day comes round."""
    today = today or date.today()
    found = []
    for m in WORDY.finditer(text):
        a = MONTHS.index(m[1].lower()[:3]) + 1
        found.append((m, a, int(m[2]), MONTHS.index(m[3].lower()[:3]) + 1 if m[3] else a, int(m[4] or 0), int(m[5] or 0)))
    for m in SLASHED.finditer(text):
        found.append((m, int(m[1]), int(m[2]), int(m[1]), 0, 2000 + int(m[3]) if m[3] else 0))
    for m, mon, d, mon2, d2, year in sorted(found, key=lambda f: not f[5]):  # one with a year first
        try:
            start = date(year or today.year, mon, d)
            if not year and start < today:
                start = date(today.year + 1, mon, d)
            end = date(start.year, mon2, d2) if d2 else start
        except ValueError:
            continue
        if start < today or end < start:
            continue
        said = f"{start:%b} {start.day}" + (f"-{end.day}" if d2 and mon == mon2 else f" - {end:%b} {end.day}" if d2 else "") + f", {start.year}"
        if year:
            return said, ""
        near = text[max(0, m.start() - 25):m.end() + 15].lower()
        named = [i for i, n in enumerate(DAYS) if re.search(rf"\b{n}[a-z]*\b", near)]
        if named:
            fits = start.weekday() in named
            return said, f"No year in the picture. {start.year} " + (f"fits, because that day is a {start:%A}." if fits else f"may be wrong: that day is a {start:%A}, which doesn't match the picture.")
        return said, f"No year in the picture, so {start.year} is a guess."
    return "", ""


def guess(text, biggest, known):
    """Suggestions for the form. known: rows already on the list, used to recognise places."""
    low = " ".join(text.lower().split())
    out = dict.fromkeys(("name", "date", "time", "venue", "city", "organizer_url"), "")
    out["name"] = " ".join(biggest.split()).title() if biggest.isupper() else biggest
    out["date"], note = guess_date(text)
    t = TIME.search(text)
    out["time"] = " ".join(re.sub(r"\s*([ap])\.?m\b\.?", lambda m: f" {m[1].upper()}M", t[0], flags=re.I).split()) if t else ""
    place = venue_in(low, known)
    street = STREET.search(text)
    out["venue"] = place["venue"] if place else street[0] if street else ""
    if place:
        out["city"] = place["city"]
    else:
        cities = {r["city"] for r in known if len(r["city"].split(",")[0]) > 3}
        out["city"] = next((c for c in sorted(cities) if re.search(rf"\b{re.escape(c.split(',')[0].lower())}\b", low)), "")
    site = next((m[1] for m in SITE.finditer(text) if not re.search(r"instagram|facebook|tiktok", m[1], re.I)), "")
    handle = HANDLE.search(text)
    out["organizer_url"] = f"https://{site.lower()}" if site else f"https://www.instagram.com/{handle[1].lower().strip('.')}" if handle else ""
    return out, note


def venue_in(low, known):
    """The known place whose name appears in the text."""
    for r in sorted(known, key=lambda r: -len(r["venue"])):
        name = r["venue"].split(",")[0].lower().strip()
        if len(name) > 6 and name in low:
            return r
    return None
