from datetime import date, time
from pathlib import Path

import pytest

from calendars.parsers.uaic_exams import parse_cell, parse_exams

DATA = Path(__file__).resolve().parent.parent / "source-documents"


@pytest.mark.parametrize(
    ("cell", "day", "start", "end", "form"),
    [
        ("22 ianuarie 2027 / 12-15 / scris", date(2027, 1, 22), time(12), time(15), "scris"),
        ("30 ianuarie 2027,\norele 12-14, oral", date(2027, 1, 30), time(12), time(14), "oral"),
        ("02.02.2027, orele 16.00-\n18.00", date(2027, 2, 2), time(16), time(18), ""),
        ("23.ianuarie.2027, orele\n9-11", date(2027, 1, 23), time(9), time(11), ""),
        ("20 ianuarie 2027 / 16-20 /\nscris + oral", date(2027, 1, 20), time(16), time(20), "scris + oral"),
    ],
)
def test_exam_cells_in_every_format_seen(cell, day, start, end, form) -> None:
    [sitting] = parse_cell(cell)

    assert (sitting["date"], sitting["start"], sitting["end"], sitting["form"]) == (day, start, end, form)
    assert sitting["kind"] == "EXAM"


def test_emailed_work_is_an_all_day_deadline() -> None:
    [sitting] = parse_cell("referatul se trimite pe mail până la data de 07 februarie 2027")

    assert sitting == {**sitting, "date": date(2027, 2, 7), "all_day": True, "kind": "DEADLINE", "form": "referat pe mail"}


def test_single_start_time_gets_an_estimated_end() -> None:
    [sitting] = parse_cell("05.02.2027, ora 14.00, evaluare practică")

    assert (sitting["start"], sitting["end"], sitting["form"]) == (time(14), time(16), "evaluare practică")
    assert sitting["no_end"]


def test_a_cell_can_hold_two_parts() -> None:
    sittings = parse_cell("partea II: 06 februarie 2027 / 11-13 / scris; partea I: portofoliul se trimite pe mail până la 06.02.2027")

    assert [sitting["kind"] for sitting in sittings] == ["EXAM", "DEADLINE"]
    assert sittings[1]["form"] == "portofoliu pe mail"


@pytest.mark.parametrize("cell", ["X", "x", "", "  "])
def test_x_means_no_exam_on_this_track(cell) -> None:
    assert parse_cell(cell) == []


def test_text_without_a_date_is_an_error_for_review() -> None:
    with pytest.raises(ValueError):
        parse_cell("studenţii contactează cadrul didactic")


@pytest.mark.skipif(not (DATA / "Examene-ID-IASI-2-1-16dec2026.pdf").exists(), reason="sample exam PDF not present")
def test_real_year_2_schedule_reads_only_the_id_iasi_column() -> None:
    events, reviews, published = parse_exams(DATA / "Examene-ID-IASI-2-1-16dec2026.pdf")

    assert published == date(2026, 12, 16)
    by_subject = {event.subject: event for event in events}
    # IF-only courses ("X" for ID Iaşi) are absent; the IF sitting of Bizanţ (an exam) is not used.
    assert "Pedagogie II (IF)" not in by_subject
    assert by_subject["Istoria Bizanţului"].all_day
    assert by_subject["Diplomaţia modernă. Congrese şi conferinţe internaţionale"].end == time(18)  # IF says 16-20
    assert by_subject["Limba străină (Limba engleză)"].location == "II.7"
    assert [item.subject for item in reviews] == ["Istoria și civilizația evreilor"]
