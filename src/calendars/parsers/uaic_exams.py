"""UAIC exam schedules ("PROGRAMAREA EXAMENELOR"): one PDF per study year.

Each PDF is a single table with one row per exam sitting and one column group
per study track (IF, ID Iaşi, ID Focşani), each followed by its room column.
Only the selected track's column is read (option ``track``, default
``id-iasi``). A cell holds one of:

* an exam: "22 ianuarie 2027 / 12-15 / scris", "02.02.2027, orele 16.00-18.00";
* an emailed deadline: "referatul se trimite pe mail până la 05.02.2027"
  (written as an all-day event);
* "X" or nothing: no exam on this track.

Cells are located by geometry, not text order, because merged cells span
rows (a subject with several sittings) and columns (one deadline for both
ID tracks).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pdfplumber

from ..models import UAIC_NAMING, ParseResult, ReviewItem, ScheduleEvent

MONTHS = {
    "ianuarie": 1, "februarie": 2, "martie": 3, "aprilie": 4, "mai": 5, "iunie": 6,
    "iulie": 7, "august": 8, "septembrie": 9, "octombrie": 10, "noiembrie": 11, "decembrie": 12,
}
DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*[.\s]\s*(" + "|".join(MONTHS) + r"|\d{1,2})\s*[.\s]\s*(\d{4})",
    re.IGNORECASE,
)
TIME_RANGE_RE = re.compile(r"(?<![\d.])(\d{1,2})(?:[.:,](\d{2}))?\s*-\s*(\d{1,2})(?:[.:,](\d{2}))?(?![\d.])")
SINGLE_TIME_RE = re.compile(r"\bora\s+(\d{1,2})(?:[.:,](\d{2}))?")
YEAR_RE = re.compile(r"Anul de studiu\s+(\d)")
SIGNED_RE = re.compile(r"\b[A-Z]{1,4}/(\d{2}\.\d{2}\.\d{4})\b")
DEADLINE_RE = re.compile(r"\b(pana la|se trimite)\b")
FORMS = (
    ("scris + oral", "scris + oral"), ("prezentare portofoliu", "prezentare portofoliu"),
    ("evaluare practica", "evaluare practică"), ("scris", "scris"), ("oral", "oral"),
)
DEADLINE_WHAT = (("portofoliu", "portofoliu"), ("referat", "referat"), ("proiect", "proiect"))
TRACK_HEADERS = {"if": "if - licenta", "id-iasi": "id iasi", "id-focsani": "id focsani"}
NO_EXAM = {"", "x"}
DEFAULT_LENGTH = timedelta(hours=2)


def _plain(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return re.sub(r"\s+", " ", "".join(c for c in decomposed if not unicodedata.combining(c))).strip().casefold()


def _clean(value: str) -> str:
    value = re.sub(r"\s+", " ", value.replace("‐", "-").replace("–", "-")).strip()
    value = re.sub(r"(?<=[^\W\d_])- (?=[^\W\d_])", "-", value)  # "Mircea- Cristian" wrapped at a hyphen
    return re.sub(r"\s*\+\s*", " + ", value)


def parse_date(text: str) -> tuple[date, re.Match] | None:
    match = DATE_RE.search(_plain(text))
    if not match:
        return None
    day, month, year = match.groups()
    month_number = int(month) if month.isdigit() else MONTHS[month.lower()]
    return date(int(year), month_number, int(day)), match


def _time(hour: str, minute: str | None) -> time:
    return time(int(hour), int(minute or 0))


def parse_cell(text: str) -> list[dict]:
    """Turn one track cell into sittings: date, start/end or all-day, form and label.

    Returns an empty list for "no exam here"; raises ValueError for text that
    names no date (e.g. "studenţii contactează cadrul didactic").
    """
    text = _clean(text)
    if _plain(text) in NO_EXAM:
        return []
    sittings = []
    for part in [segment for segment in re.split(r";", text) if segment.strip()]:
        plain = _plain(part)
        found = parse_date(part)
        if not found:
            raise ValueError(f"no date in “{part.strip()}”")
        day, match = found
        rest = plain[: match.start()] + " " + plain[match.end():]
        if DEADLINE_RE.search(plain):
            what = next((label for key, label in DEADLINE_WHAT if key in plain), "lucrare")
            sittings.append({"date": day, "all_day": True, "kind": "DEADLINE", "form": f"{what} pe mail", "text": part.strip()})
            continue
        form = next((label for key, label in FORMS if key in plain), "")
        range_match = TIME_RANGE_RE.search(rest)
        single_match = SINGLE_TIME_RE.search(rest)
        if range_match:
            start, end = _time(*range_match.group(1, 2)), _time(*range_match.group(3, 4))
            sittings.append({"date": day, "start": start, "end": end, "kind": "EXAM", "form": form, "text": part.strip()})
        elif single_match:
            start = _time(*single_match.groups())
            end = (datetime.combine(day, start) + DEFAULT_LENGTH).time()
            sittings.append({"date": day, "start": start, "end": end, "kind": "EXAM", "form": form, "text": part.strip(), "no_end": True})
        else:
            sittings.append({"date": day, "all_day": True, "kind": "EXAM", "form": form, "text": part.strip(), "no_time": True})
    return sittings


def _covering(cells: list[tuple], x: float, y: float) -> tuple | None:
    for cell in cells:
        if cell[0] <= x <= cell[2] and cell[1] <= y <= cell[3]:
            return cell
    return None


def _text(page, cell: tuple | None, loose: bool = False) -> str:
    if cell is None:
        return ""
    # within_bbox: only characters wholly inside this cell, not a neighbour's edge.
    text = _clean(page.within_bbox(cell).extract_text() or "")
    if not text and loose:
        # Some names are drawn across the border of two rows; take what touches the cell.
        text = _clean(page.crop(cell).extract_text() or "")
    return text


def _columns(page, table, track: str) -> tuple[float, float, float, float, float]:
    """x mid-points of: subject, instructor, track, track room; plus the header row bottom."""
    wanted = TRACK_HEADERS[track]
    for row in table.rows:
        labels = [(_plain(_text(page, cell)), cell) for cell in row.cells if cell is not None]
        if not any(label.startswith("denumirea disciplinei") for label, _ in labels):
            continue
        mid = lambda cell: (cell[0] + cell[2]) / 2  # noqa: E731
        subject = next(cell for label, cell in labels if label.startswith("denumirea disciplinei"))
        instructor = next(cell for label, cell in labels if label.startswith("cadrul didactic"))
        track_index = next((index for index, (label, _) in enumerate(labels) if label.startswith(wanted)), None)
        if track_index is None:
            raise ValueError(f"No '{track}' column in the exam table.")
        track_cell = labels[track_index][1]
        room_cell = labels[track_index + 1][1] if track_index + 1 < len(labels) and labels[track_index + 1][0].startswith("sala") else None
        return mid(subject), mid(instructor), mid(track_cell), mid(room_cell) if room_cell else -1, row.bbox[3]
    raise ValueError("Could not find the exam table's header row.")


def parse_exams(pdf_path: Path, track: str = "id-iasi") -> tuple[list[ScheduleEvent], list[ReviewItem], date | None]:
    events: list[ScheduleEvent] = []
    reviews: list[ReviewItem] = []
    published: date | None = None
    with pdfplumber.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text() or ""
            signed = SIGNED_RE.findall(page_text)
            if signed:
                published = datetime.strptime(signed[-1], "%d.%m.%Y").date()
            year_match = YEAR_RE.search(page_text)
            for table in page.find_tables():
                try:
                    subject_x, instructor_x, track_x, room_x, header_bottom = _columns(page, table, track)
                except ValueError:
                    continue
                if not year_match:
                    reviews.append(ReviewItem("Could not find 'Anul de studiu' for the exam table.", page_number))
                    continue
                year = int(year_match.group(1))
                seen: set[tuple] = set()
                for row in table.rows:
                    top, bottom = row.bbox[1], row.bbox[3]
                    if top < header_bottom - 1:
                        continue
                    y = (top + bottom) / 2
                    track_cell = _covering(table.cells, track_x, y)
                    if track_cell is None or track_cell in seen:
                        continue  # a cell merged down from the row above was already read
                    seen.add(track_cell)
                    subject = _text(page, _covering(table.cells, subject_x, y), loose=True)
                    if not subject or subject.startswith("DECAN"):
                        continue
                    instructor = _text(page, _covering(table.cells, instructor_x, y), loose=True)
                    room_cell = _covering(table.cells, room_x, y) if room_x > 0 else None
                    room = "" if room_cell is None or room_cell == track_cell else _text(page, room_cell)
                    try:
                        sittings = parse_cell(_text(page, track_cell))
                    except ValueError as error:
                        reviews.append(ReviewItem(f"{subject} (year {year}): {error}; not imported.", page_number, subject, year))
                        continue
                    for sitting in sittings:
                        events.append(_event(sitting, subject, instructor, room.rstrip("."), year, page_number))
                        if sitting.get("no_time"):
                            reviews.append(ReviewItem(f"{subject} (year {year}): no time given; added as an all-day event.", page_number, subject, year))
    events.sort(key=lambda event: (event.year, event.date, event.start, event.subject))
    return events, reviews, published


def _event(sitting: dict, subject: str, instructor: str, room: str, year: int, page_number: int) -> ScheduleEvent:
    all_day = sitting.get("all_day", False)
    label = f"{sitting['kind']} - {subject}" + (f" ({sitting['form']})" if sitting["form"] else "")
    notes = [f"Schedule text: {sitting['text']}"]
    if sitting.get("no_end"):
        notes.append("The schedule gives only a start time; the end time is an estimate.")
    return ScheduleEvent(
        date=sitting["date"],
        start=time(0) if all_day else sitting["start"],
        end=time(0) if all_day else sitting["end"],
        subject=subject,
        instructor=instructor,
        location=room,
        year=year,
        source_page=page_number,
        notes=tuple(notes),
        categories=(sitting["kind"],),
        title=label,
        all_day=all_day,
    )


class UaicExamsParser:
    name = "uaic-exams"
    feed_label = "study year"
    naming = UAIC_NAMING

    def detect(self, first_page_text: str) -> bool:
        return "PROGRAMAREA EXAMENELOR" in first_page_text.upper()

    def available_feeds(self, pdf_path: Path) -> list[str]:
        with pdfplumber.open(pdf_path) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        return sorted({match for match in YEAR_RE.findall(text)})

    def parse(self, pdf_path: Path, options: dict) -> ParseResult:
        events, reviews, published = parse_exams(pdf_path, options.get("track") or "id-iasi")
        return ParseResult(events, reviews, published)
