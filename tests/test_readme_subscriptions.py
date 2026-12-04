"""The README must list exactly the public `-current.ics` feeds, and no dated snapshots."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
BASE_URL = "https://apo-chronos.github.io/calendars/"


def _published_current_feeds() -> set[str]:
    return {BASE_URL + p.relative_to(DOCS).as_posix() for p in DOCS.rglob("*-current.ics")}


def _readme_feed_urls() -> set[str]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    return set(re.findall(re.escape(BASE_URL) + r"[^\s`)>]+\.ics", text))


def test_readme_lists_every_current_feed() -> None:
    missing = _published_current_feeds() - _readme_feed_urls()
    assert not missing, f"Add these subscription addresses to README.md: {sorted(missing)}"


def test_readme_lists_only_existing_current_feeds() -> None:
    listed = _readme_feed_urls()
    dated = {url for url in listed if not url.endswith("-current.ics")}
    assert not dated, f"Dated snapshots must not be listed in README.md: {sorted(dated)}"
    stale = listed - _published_current_feeds()
    assert not stale, f"README.md lists feeds that are not in docs/: {sorted(stale)}"
