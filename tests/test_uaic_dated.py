import pytest

from calendars.parsers.uaic_dated import TIME_RE, normalise_time_range


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("14:00-18:00", "14:00-18:00"),
        ("10.00- 18.00", "10:00-18:00"),
        ("14.00 -18.00", "14:00-18:00"),
        ("9:00 – 13:00", "09:00-13:00"),
        ("12,00-20,00", "12:00-20:00"),
        ("8h00 - 16h00", "08:00-16:00"),
    ],
)
def test_time_ranges_are_normalised_to_one_standard(raw: str, expected: str) -> None:
    normalised = normalise_time_range(raw)

    assert normalised == expected
    assert TIME_RE.fullmatch(normalised)


def test_dates_are_not_mistaken_for_times() -> None:
    assert normalise_time_range("29.11.2026") == "29.11.2026"
