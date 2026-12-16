from datetime import datetime
from types import SimpleNamespace

from virtual_surgeon.interfaces.cli.history import format_history


def m(day: int, angle: float, deficit: float):
    return SimpleNamespace(measured_at=datetime(2026, 12, day, 9, 30), angle_deg=angle, deficit_deg=deficit)


def test_empty_history_explains_how_to_start():
    assert "No measurements yet" in format_history([])


def test_rows_show_date_angle_and_degrees_left():
    out = format_history([m(12, 155.0, 25.0)])
    assert "2026-12-12" in out
    assert "155" in out
    assert "25" in out


def test_change_since_previous_measurement():
    out = format_history([m(12, 155.0, 25.0), m(14, 159.0, 21.0)])
    assert "-4.0" in out  # four degrees less to go


def test_summary_compares_first_and_latest():
    out = format_history([m(12, 155.0, 25.0), m(14, 159.0, 21.0), m(16, 161.0, 19.0)])
    assert "6.0° better" in out


def test_summary_says_when_it_got_worse():
    out = format_history([m(12, 160.0, 20.0), m(14, 156.0, 24.0)])
    assert "4.0° worse" in out


def test_worsening_suggests_telling_the_surgeon():
    out = format_history([m(12, 160.0, 20.0), m(14, 156.0, 24.0)])
    assert "surgeon" in out
