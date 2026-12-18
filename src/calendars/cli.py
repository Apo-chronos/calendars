from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
from datetime import date
from pathlib import Path

from .ics import render_ics
from .models import FeedMetadata, ParseResult
from .parsers import detect_parser, get_parser
from .profiles import load_profile
from .subjects import load_enrolment, normalise_subject, select_events, select_reviews, subjects_by_year

DEFAULTS = {
    "format": "auto",
    "location": "iasi",
    "docs_root": "docs",
    "cache_file": "data/source-schedule.pdf",
}


def _slug(value: str) -> str:
    value = value.strip().lower()
    if not value or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in value):
        raise argparse.ArgumentTypeError("Use lowercase letters, numbers, and hyphens only.")
    return value


def _download(url: str, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=30) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output)
    return destination


def _choose(prompt: str, available: list[str]) -> list[str]:
    if not sys.stdin.isatty():
        raise ValueError(f"{prompt}: none selected. Available: {', '.join(available)}.")
    answer = input(f"{prompt} ({', '.join(available)}): ").strip()
    lookup = {value.casefold(): value for value in available}
    selected = [lookup.get(value.strip().casefold(), value.strip()) for value in answer.split(",") if value.strip()]
    invalid = set(selected) - set(available)
    if not selected or invalid:
        raise ValueError(f"Choose one or more of: {', '.join(available)}.")
    return selected


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create selected ICS feeds from schedule PDFs.")
    parser.add_argument("--profile", help="Settings file: a name in sources/ (without .yaml) or a path.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--file", type=Path, action="append", help="Path to a downloaded schedule PDF; repeat to combine PDFs.")
    source.add_argument("--url", action="append", help="Public URL of a schedule PDF to download; repeat to combine PDFs.")
    parser.add_argument("--format", help="Parser to use: uaic, asc-weekly, or auto (default).")
    parser.add_argument("--domain", type=_slug)
    parser.add_argument("--class-type", type=_slug)
    parser.add_argument("--year", dest="feeds", action="append", help="Study year to import (UAIC); repeat for more.")
    parser.add_argument("--class", dest="feeds", action="append", help="Class to import, e.g. 9B (school timetables).")
    parser.add_argument("--semester", type=_slug, help="1, 2, or full.")
    parser.add_argument("--location", type=_slug)
    parser.add_argument("--published-date", type=date.fromisoformat)
    parser.add_argument("--optional", type=int, action="append", help="Optional group to include; repeat as needed.")
    parser.add_argument("--school-year", type=Path, help="School-year file for weekly timetables.")
    parser.add_argument("--from-date", type=date.fromisoformat, help="First date to generate for weekly timetables (default: publishing date).")
    parser.add_argument("--kind", type=_slug, help="Feed kind used in file names: calendar (default) or assessments.")
    parser.add_argument("--subjects-file", type=Path, help="Subject list (subjects/*.yaml): keep only these courses.")
    parser.add_argument("--reminder", dest="reminders", action="append", help="Alert before each event, ISO duration such as P3D or PT2H; repeat as needed.")
    parser.add_argument("--list-subjects", action="store_true", help="Print every subject in the PDF by year, then stop.")
    parser.add_argument("--docs-root", type=Path)
    parser.add_argument("--cache-file", type=Path)
    return parser


def _settings(args: argparse.Namespace) -> dict:
    settings = dict(DEFAULTS)
    if args.profile:
        settings.update(load_profile(args.profile))
    if args.file or args.url:  # a source given on the command line replaces the profile's
        settings.pop("file", None)
        settings.pop("url", None)
    settings.update({key: value for key, value in vars(args).items() if value not in (None, False) and key != "profile"})
    for key in ("file", "url"):
        if settings.get(key) is not None and not isinstance(settings[key], list):
            settings[key] = [settings[key]]
    if settings.get("file"):
        settings["file"] = [Path(value) for value in settings["file"]]
    for key in ("school_year", "docs_root", "cache_file", "subjects_file"):
        if settings.get(key) is not None:
            settings[key] = Path(settings[key])
    return settings


def main(argv: list[str] | None = None) -> int:
    settings = _settings(build_parser().parse_args(argv))
    for key in ("domain", "semester"):
        if not settings.get(key):
            raise SystemExit(f"Missing --{key} (or '{key}' in the profile).")
    if settings.get("file"):
        sources = settings["file"]
    elif settings.get("url"):
        cache = settings["cache_file"]
        sources = [
            _download(url, cache if index == 0 else cache.with_name(f"{cache.stem}-{index + 1}{cache.suffix}"))
            for index, url in enumerate(settings["url"])
        ]
    else:
        raise SystemExit("Give a PDF with --file or --url (or 'file'/'url' in the profile).")
    for path in sources:
        if not path.exists():
            raise FileNotFoundError(f"Schedule PDF not found: {path}")

    schedule_parser = detect_parser(sources[0]) if settings["format"] == "auto" else get_parser(settings["format"])
    print(f"Format: {schedule_parser.name}")
    source_path = _Sources(sources)
    schedule_parser = _combined(schedule_parser)

    available = schedule_parser.available_feeds(source_path)

    if settings.get("list_subjects"):
        result = schedule_parser.parse(source_path, {**settings, "feeds": available})
        for year, names in subjects_by_year(result.events, result.reviews).items():
            print(f"{schedule_parser.feed_label.capitalize()} {year}:")
            for name in names:
                print(f"  - {name}")
        return 0

    if settings.get("subjects_file"):
        return _write_selected(schedule_parser, source_path, available, settings)

    feeds = settings.get("feeds") or _choose(f"Choose {schedule_parser.feed_label}(s)", available)
    lookup = {value.casefold(): value for value in available}
    invalid = [feed for feed in feeds if feed.casefold() not in lookup]
    if invalid:
        raise ValueError(f"PDF has no {schedule_parser.feed_label} {', '.join(invalid)}. Available: {', '.join(available)}")
    feeds = [lookup[feed.casefold()] for feed in feeds]

    result = schedule_parser.parse(source_path, {**settings, "feeds": feeds})
    published = _published(settings, result)

    selected_events = [event for event in result.events if event.feed_key in feeds]
    available_optionals = sorted({event.optional_group for event in selected_events if event.optional_group is not None})
    optionals = settings.get("optional")
    if optionals is None and available_optionals and sys.stdin.isatty():
        answer = input(f"Optional groups available: {', '.join(map(str, available_optionals))}. Include (comma-separated, blank for none): ").strip()
        optionals = [int(value.strip()) for value in answer.split(",") if value.strip()]
    optionals = optionals or []
    selected_events = [
        event for event in selected_events if event.optional_group is None or event.optional_group in optionals
    ]

    for feed in feeds:
        feed_events = [event for event in selected_events if event.feed_key == feed]
        if not feed_events:
            print(f"No events for {schedule_parser.feed_label} {feed}; nothing written.", file=sys.stderr)
            continue
        _write_feed(schedule_parser, feed_events, settings, feed_events[0].year, feed, published)

    _print_reviews(result.reviews)
    return 0


class _Sources:
    """Several PDFs of one format, read as one: feeds and events are combined."""

    def __init__(self, paths: list[Path]) -> None:
        self.paths = paths


def _combined(schedule_parser):
    """Wrap a parser so it accepts a _Sources and merges the results."""

    class Combined:
        name = schedule_parser.name
        feed_label = schedule_parser.feed_label
        naming = schedule_parser.naming

        @staticmethod
        def available_feeds(sources: _Sources) -> list[str]:
            feeds: list[str] = []
            for path in sources.paths:
                feeds += [feed for feed in schedule_parser.available_feeds(path) if feed not in feeds]
            return feeds

        @staticmethod
        def parse(sources: _Sources, options: dict) -> ParseResult:
            results = [schedule_parser.parse(path, options) for path in sources.paths]
            dates = [result.published_date for result in results if result.published_date]
            return ParseResult(
                [event for result in results for event in result.events],
                [item for result in results for item in result.reviews],
                max(dates) if dates else None,
            )

    return Combined()


def _published(settings: dict, result) -> date:
    published = settings.get("published_date") or result.published_date
    if published is None:
        raise SystemExit("Missing --published-date: the PDF does not state when it was published.")
    return published


def _metadata(schedule_parser, settings: dict, year: int, feed: str, published: date) -> FeedMetadata:
    return FeedMetadata(
        settings["domain"], settings.get("class_type") or _slug(feed), year, settings["semester"],
        settings["location"], published, schedule_parser.naming, feed,
        settings.get("kind") or "calendar", tuple(settings.get("reminders") or ()),
    )


def _write_feed(schedule_parser, events, settings: dict, year: int, feed: str, published: date) -> None:
    metadata = _metadata(schedule_parser, settings, year, feed, published)
    dated_path, current_path = metadata.output_paths(settings["docs_root"])
    dated_path.parent.mkdir(parents=True, exist_ok=True)
    content = render_ics(events, metadata)
    dated_path.write_text(content, encoding="utf-8", newline="")
    current_path.write_text(content, encoding="utf-8", newline="")
    print(f"Wrote {len(events)} events: {dated_path}")
    print(f"Updated stable feed: {current_path}")


def _write_selected(schedule_parser, source_path: Path, available: list[str], settings: dict) -> int:
    """One feed holding only the subjects in the subject file, from any year in the PDF."""
    enrolment = load_enrolment(settings["subjects_file"])
    result = schedule_parser.parse(source_path, {**settings, "feeds": available})
    published = _published(settings, result)
    events, unmatched = select_events(result.events, enrolment)
    events.sort(key=lambda event: (event.date, event.start, event.subject))
    reviews = select_reviews(result.reviews, enrolment)
    explained = {(item.year, normalise_subject(item.subject)) for item in reviews if item.subject}
    unmatched = [selection for selection in unmatched if selection.key not in explained]  # the review says why
    print(f"Subjects: {len(enrolment.selections)} selected from {enrolment.source}")
    for selection in unmatched:
        print(
            f'WARNING: "{selection.name}" ({schedule_parser.feed_label} {selection.year}) has no entry in this PDF. '
            "Check the spelling with --list-subjects, or it is not scheduled yet.",
            file=sys.stderr,
        )
    if events:
        _write_feed(schedule_parser, events, settings, enrolment.year, str(enrolment.year), published)
    else:
        print("No events for the selected subjects; nothing written.", file=sys.stderr)
    _print_reviews(reviews)
    return 0


def _print_reviews(reviews) -> None:
    for item in reviews:
        print(f"REVIEW [page {item.source_page}]: {item.message}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
