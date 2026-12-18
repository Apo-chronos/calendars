"""Per-semester subject lists (``subjects/<feed>-<year>-<semester>.yaml``).

A subject file says which courses the student actually takes, so a feed can
keep only those events and drop everything else in the PDF:

    year: 2                       # current year of study
    subjects:                     # taken this year
      - Istorie medievală universală
    carried_over:                 # owed from earlier years
      - name: Istoria românilor în antichitate
        year: 1

Names are compared ignoring diacritics, letter case, dashes and spacing, but
otherwise exactly: a partial name never matches, so nothing unselected leaks in.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import ReviewItem, ScheduleEvent

KNOWN_KEYS = {"year", "subjects", "carried_over"}


@dataclass(frozen=True)
class Selection:
    name: str
    year: int

    @property
    def key(self) -> tuple[int, str]:
        return self.year, normalise_subject(self.name)


@dataclass(frozen=True)
class Enrolment:
    year: int
    selections: tuple[Selection, ...]
    source: Path | None = None


def normalise_subject(name: str) -> str:
    """Comparable form of a course name: no diacritics, case or extra spaces."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(character for character in decomposed if not unicodedata.combining(character))
    stripped = re.sub(r"[‐‑–—-]", "-", stripped)
    stripped = re.sub(r"\s*-\s*", " - ", stripped)
    return re.sub(r"\s+", " ", stripped).strip().casefold()


def load_enrolment(path: Path) -> Enrolment:
    if not path.exists():
        raise FileNotFoundError(f"Subject file not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    unknown = set(data) - KNOWN_KEYS
    if unknown:
        raise ValueError(f"Unknown key(s) in {path}: {', '.join(sorted(unknown))}")
    if not isinstance(data.get("year"), int):
        raise ValueError(f"{path}: 'year' (current year of study) must be a number.")
    year = data["year"]

    selections: list[Selection] = []
    for name in data.get("subjects") or []:
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{path}: every entry under 'subjects' must be a course name.")
        selections.append(Selection(name.strip(), year))
    for entry in data.get("carried_over") or []:
        if not isinstance(entry, dict) or not str(entry.get("name", "")).strip() or not isinstance(entry.get("year"), int):
            raise ValueError(f"{path}: every 'carried_over' entry needs a 'name' and a numeric 'year'.")
        selections.append(Selection(str(entry["name"]).strip(), entry["year"]))
    if not selections:
        raise ValueError(f"{path}: no subjects listed.")
    return Enrolment(year, tuple(selections), path)


def select_events(events: Iterable[ScheduleEvent], enrolment: Enrolment) -> tuple[list[ScheduleEvent], list[Selection]]:
    """Keep events for the selected subjects; also return selections that matched nothing."""
    wanted = {selection.key for selection in enrolment.selections}
    kept = [event for event in events if (event.year, normalise_subject(event.subject)) in wanted]
    found = {(event.year, normalise_subject(event.subject)) for event in kept}
    unmatched = [selection for selection in enrolment.selections if selection.key not in found]
    return kept, unmatched


def select_reviews(reviews: Iterable[ReviewItem], enrolment: Enrolment) -> list[ReviewItem]:
    """Drop reviews about unselected subjects; keep general parsing problems."""
    wanted = {selection.key for selection in enrolment.selections}
    return [
        item for item in reviews
        if not item.subject or (item.year, normalise_subject(item.subject)) in wanted
    ]


def subjects_by_year(events: Iterable[ScheduleEvent], reviews: Iterable[ReviewItem] = ()) -> dict[int, list[str]]:
    """Every distinct subject name in the PDF, as spelled there, grouped by year.

    Subjects that only produced a review (no usable date yet) are included, so
    they can be selected and their review shown.
    """
    grouped: dict[int, dict[str, str]] = {}
    named = [(event.year, event.subject) for event in events]
    named += [(item.year, item.subject) for item in reviews if item.subject and item.year is not None]
    for year, subject in named:
        grouped.setdefault(year, {}).setdefault(normalise_subject(subject), subject)
    return {year: sorted(names.values(), key=normalise_subject) for year, names in sorted(grouped.items())}
