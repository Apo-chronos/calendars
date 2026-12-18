from datetime import date, time
from pathlib import Path

import pytest

from calendars import cli
from calendars.models import UAIC_NAMING, ParseResult, ReviewItem, ScheduleEvent
from calendars.subjects import load_enrolment, normalise_subject, select_events, select_reviews, subjects_by_year


def _event(subject: str, year: int, day: int = 20) -> ScheduleEvent:
    return ScheduleEvent(date(2027, 1, day), time(10), time(12), subject, "", "II.3", year)


PDF_EVENTS = [
    _event("Istorie medievală universală", 2, 20),
    _event("Arhivistică", 2, 22),
    _event("Introducere în muzeologie (optional 1)", 2, 23),
    _event("Istoria românilor în antichitate", 1, 21),
    _event("Introducere în arheologie", 1, 24),
]


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "history-id-2-1.yaml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def enrolment(tmp_path: Path):
    return load_enrolment(_write(tmp_path, """
year: 2
subjects:
  - Istorie medievala universala   # typed without diacritics
  - ARHIVISTICĂ
carried_over:
  - name: Istoria românilor în antichitate
    year: 1
"""))


def test_names_compare_without_diacritics_case_or_spacing() -> None:
    assert normalise_subject("Istoria  Românilor – în Antichitate") == normalise_subject("istoria romanilor - in antichitate")
    # Both Romanian ș forms (comma and cedilla) are the same letter.
    assert normalise_subject("Istoria școlii") == normalise_subject("Istoria şcolii")


def test_only_selected_subjects_are_kept_including_carried_over(enrolment) -> None:
    kept, unmatched = select_events(PDF_EVENTS, enrolment)

    assert sorted(event.subject for event in kept) == [
        "Arhivistică", "Istoria românilor în antichitate", "Istorie medievală universală",
    ]
    assert unmatched == []


def test_a_partial_name_does_not_match(tmp_path: Path) -> None:
    kept, unmatched = select_events(PDF_EVENTS, load_enrolment(_write(tmp_path, "year: 2\nsubjects: [Istorie]\n")))

    assert kept == []
    assert [selection.name for selection in unmatched] == ["Istorie"]


def test_subject_from_the_wrong_year_is_reported_not_imported(tmp_path: Path) -> None:
    # "Introducere în arheologie" is a year-1 exam; listed as current year it must not match.
    enrolment = load_enrolment(_write(tmp_path, "year: 2\nsubjects: [Introducere în arheologie]\n"))

    kept, unmatched = select_events(PDF_EVENTS, enrolment)

    assert kept == []
    assert unmatched[0].year == 2


def test_reviews_for_unselected_subjects_are_dropped(enrolment) -> None:
    reviews = [
        ReviewItem("Programare ulterioară", 3, "Introducere în arheologie", 1),
        ReviewItem("Programare ulterioară", 2, "Arhivistica", 2),
        ReviewItem("Could not read the row dated 20.01.2027.", 4),
    ]

    kept = select_reviews(reviews, enrolment)

    assert [item.source_page for item in kept] == [2, 4]


def test_subject_list_is_grouped_by_year_as_spelled_in_the_pdf() -> None:
    listing = subjects_by_year(PDF_EVENTS + [_event("ARHIVISTICA", 2)])

    assert listing[1] == ["Introducere în arheologie", "Istoria românilor în antichitate"]
    assert listing[2][0] == "Arhivistică"  # first spelling kept, duplicates merged
    assert len(listing[2]) == 3


@pytest.mark.parametrize(
    "text",
    ["subjects: [A]\n", "year: 2\n", "year: 2\ncarried_over:\n  - name: A\n", "year: 2\nsubject: [A]\n"],
)
def test_malformed_subject_files_are_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError):
        load_enrolment(_write(tmp_path, text))


class _FakeParser:
    name = "fake"
    feed_label = "study year"
    naming = UAIC_NAMING

    def available_feeds(self, pdf_path: Path) -> list[str]:
        return ["1", "2"]

    def parse(self, pdf_path: Path, options: dict) -> ParseResult:
        return ParseResult(PDF_EVENTS, [ReviewItem("later", 5, "Introducere în arheologie", 1)])


def test_cli_writes_one_assessment_feed_with_only_selected_subjects(tmp_path: Path, monkeypatch, capsys, enrolment) -> None:
    pdf = tmp_path / "examene.pdf"
    pdf.write_bytes(b"")
    monkeypatch.setattr(cli, "get_parser", lambda name: _FakeParser())

    cli.main([
        "--file", str(pdf), "--format", "fake", "--domain", "history", "--class-type", "id",
        "--semester", "1", "--published-date", "2027-01-05", "--kind", "assessments",
        "--subjects-file", str(enrolment.source), "--reminder", "P3D", "--reminder", "P1D",
        "--docs-root", str(tmp_path / "docs"),
    ])

    feed = tmp_path / "docs/history-id/history-assessments-2-1-iasi-current.ics"
    content = feed.read_text(encoding="utf-8")
    assert (tmp_path / "docs/history-id/history-assessments-2-1-iasi-2027-01-05.ics").exists()
    assert content.count("BEGIN:VEVENT") == 3
    assert "arheologie" not in content and "muzeologie" not in content
    assert "X-WR-CALNAME:History ID - Year 2 - Assessments" in content
    assert content.count("TRIGGER:-P3D") == 3 and content.count("TRIGGER:-P1D") == 3
    assert "CATEGORIES:ASSESSMENT" in content
    assert "REVIEW" not in capsys.readouterr().err  # the only review was for an unselected subject


def test_cli_warns_about_a_selected_subject_missing_from_the_pdf(tmp_path: Path, monkeypatch, capsys) -> None:
    pdf = tmp_path / "examene.pdf"
    pdf.write_bytes(b"")
    subjects = _write(tmp_path, "year: 2\nsubjects: [Arhivistică, Paleografie latină]\n")
    monkeypatch.setattr(cli, "get_parser", lambda name: _FakeParser())

    cli.main([
        "--file", str(pdf), "--format", "fake", "--domain", "history", "--class-type", "id", "--semester", "1",
        "--published-date", "2027-01-05", "--kind", "assessments", "--subjects-file", str(subjects),
        "--docs-root", str(tmp_path / "docs"),
    ])

    assert 'WARNING: "Paleografie latină" (study year 2) has no entry in this PDF' in capsys.readouterr().err


def test_list_subjects_prints_every_year(tmp_path: Path, monkeypatch, capsys) -> None:
    pdf = tmp_path / "examene.pdf"
    pdf.write_bytes(b"")
    monkeypatch.setattr(cli, "get_parser", lambda name: _FakeParser())

    cli.main(["--file", str(pdf), "--format", "fake", "--domain", "history", "--semester", "1", "--list-subjects"])

    output = capsys.readouterr().out
    assert "Study year 1:\n  - Introducere în arheologie" in output
    assert "  - Arhivistică" in output
    assert not (tmp_path / "docs").exists()

