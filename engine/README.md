# Neko Circuit engine

The automation behind the Neko Circuit event calendar: find events, verify them, make
cards, host the images, and schedule the posts. This folder lives in the same public repo
as the website code (the repo root is the site backup; nothing here affects the live site).

| Path | What it is |
|---|---|
| `scripts/events.py` | The event store CLI (`list`, `add`, `set`, `review`, `expire`, `due`, `plan`, `scorecard`). `due --strict` exits 1 when a verified event within 21 days has no post. No AI. |
| `data/events.csv` | One row per event. This is the master list; edit it only here. Public, so keep private remarks out of notes. |
| `cards/make_cards.py` | Generates the 4 files per event (square, story, reel, TikTok) from a CSV. Fonts and base template included. Music is not (licensed per track, kept out of git). |
| `tools/add_metricool_rows.py` | Turns a small JSON plan into Metricool CSV rows and refuses unhosted images, past dates, empty captions and em dashes. Afterward it marks the event (matched by `card_slug`) `scheduled` in the store; `--no-mark` skips that, `--events PATH` picks another store. |
| `tools/check_links.py` | Read-only link check: every upcoming event's `organizer_url` and the media URLs in the Metricool CSV must return 200. Exits 1 on a broken link or a verified event with no organizer URL. Flags: `--events`, `--metricool`, `--days`, `--all`. Stdlib only. |
| `tools/collect_dpl.py` | Reads Detroit Public Library events straight from their site (plain HTTP, no browser, no AI) and lists the gaming/anime/maker programs. Exit 2 = source broken, 3 = unreachable. |
| `private/sources.csv` | One row per page that keeps publishing new events. `hand` rows are never read by a script. |
| `tools/check_events.py` | Start here to check events. Opens a page on your computer with every event as a card: a picture of the organizer's site and the details. Mark each Right or Remove and save them all at once; it pushes `data/events.csv` and `post_due.py` does the posting. Paste a screenshot to add an event. `--no-search`, `--install`. |
| `tools/read_image.py` | Reads the words in screenshots and page pictures on your computer (`sudo apt install tesseract-ocr`). Suggestions only. |
| `data/corrections.csv` | Facts looked up on organizers' pages, with the address. The page offers them; nothing changes until you mark the card Right. |
| `tools/collect_sources.py` | Run by `check_events.py`. Reads the sources and keeps finds and pictures in `private/` (never committed). Obeys robots.txt and never opens the services listed in `tools/local.py`. `--dry-run`, `--only ID`. |
| `tools/post_library.py` | One weekly Facebook post of this week's gaming and maker programs at the library. Run by the `Engine library week` workflow. |
| `tools/post_weekend.py` | Thursday "This weekend on the circuit" Facebook post. Run by the `Engine weekend` workflow. |
| `tools/social_drafts.py` | Writes a Metricool import file of Instagram and TikTok drafts: each approved event 7 days ahead (multi-day conventions also 14), plus a Thursday weekend carousel; two weeks of drafts at a time. Run weekly. Also a button on the Check events page. |
| `tools/discover.py` | Runs the collector from cron once a day at most and shows a desktop note with the number of finds waiting. |
| `tools/publish_fb.py` | Posts one library program to the Facebook Page: re-reads the library first, builds the card, uploads it, records the URL in `data/published.csv` so it never posts twice. Dry run unless `--live`. Run from the `Engine publish` workflow. |
| `tools/meta_setup.py` | One-time: turns a Meta user token into a Page token and stores it in GitHub Secrets (`--facebook-only` until Instagram is set up). |
| `tools/validate_metricool_csv.py` | Guard run before every Metricool import. |
| `docs/` | `RUNBOOK_AND_CITY_PLAYBOOK.md` (weekly loop, link rules, source registry, city-pack plan). |
| `plans/` | Per-event post plans (dates, times, captions). |
| `../media/social/` | Published to GitHub Pages by `.github/workflows/pages.yml`. Only this folder is public-hosted. |

## Hosting images
Anything pushed to `media/` is served at `https://jamar16.github.io/neko-circuit/social/<file>`.
Use that URL base when building rows:

    NEKO_MEDIA_BASE=https://jamar16.github.io/neko-circuit/social/ \
      python3 engine/tools/add_metricool_rows.py engine/plans/youmacon-2026-posts.json

Check a hosted file with `curl -s -o /dev/null -w '%{http_code}' URL` (not `curl -I`).
GitHub's terms say Pages is not for running an online business; treat it as the starting
point and move media to a bucket (e.g. Cloudflare R2) if the project grows. Only the
base URL changes.

## Scheduled checks
`.github/workflows/engine-daily.yml` runs daily at an odd minute. It fails, and GitHub
emails the owner, when a verified event has no scheduled post. A weekly heartbeat commit
stops GitHub from disabling the schedule after 60 days of inactivity.

## Rules
- Only verified events get cards or posts (the organizer's own site is the source of truth).
- No secrets in this repo. Tokens go in GitHub Secrets.
- Every tool is a documented CLI, idempotent, no AI unless noted.
