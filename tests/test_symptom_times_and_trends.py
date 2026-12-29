"""When a symptom comes and whether it grows: said only when the entries say it.

Every entry without a time was counted as "morning", and so was every clock time,
so the page said "peaks morning" for symptoms logged at 9:30 PM. The visit prep
looked for "severity", which entries don't have, and called every trend stable.
"""

import pytest

from src.analysis.symptom_analytics import SymptomAnalytics, part_of_day
from src.analysis.symptom_monitor import SymptomPatternMonitor
from src.analysis.visit_prep import VisitPrepGenerator


def _symptom(*entries):
    return {"symptom_id": "s", "symptom_name": "Tingling", "episodes": [
        {"episode_date": day, "time_of_day": time, "intensity": level} for day, time, level in entries]}


@pytest.mark.parametrize("said, part", [
    ("morning", "morning"), ("Night", "night"), ("21:30", "night"), ("9:30 PM", "night"), ("19:30", "evening"),
    ("10:30", "morning"), ("12:15 am", "night"), ("12:15 pm", "afternoon"), ("04:59", "night"), ("05:00", "morning"),
    (None, None), ("", None), ("after lunch", None), ("25:00", None),
])
def test_the_part_of_the_day(said, part):
    assert part_of_day(said) == part


def _heatmap(symptom):
    return SymptomAnalytics()._time_of_day_heatmap([symptom])[0]


def test_an_entry_without_a_time_is_not_counted_as_morning():
    result = _heatmap(_symptom(("2025-12-01", None, "mid"), ("2025-12-08", None, "mid")))
    assert result["max_count"] == 0 and result["peak"] is None


def test_a_peak_is_two_entries_in_one_place_and_none_with_as_many():
    mondays_at_night = _symptom(("2025-12-01", "21:30", "mid"), ("2025-12-08", "22:00", "mid"), ("2025-12-03", "08:00", "mid"))
    assert _heatmap(mondays_at_night)["peak"] == "night, Mon"
    assert _heatmap(_symptom(("2025-12-01", "21:30", "mid")))["peak"] is None


def _pattern(symptom):
    return VisitPrepGenerator()._symptom_patterns({"symptoms": [symptom]})[0]


def test_the_visit_prep_sees_a_symptom_getting_stronger():
    days = ("2025-08-05", "2025-09-10", "2025-11-15", "2025-12-01")
    rising = _symptom(*zip(days, ("21:00",) * 4, ("low", "mid", "high", "high")))
    falling = _symptom(*zip(days, ("21:00",) * 4, ("high", "high", "mid", "low")))
    assert _pattern(rising)["intensity_trend"] == "worsening"
    assert _pattern(falling)["intensity_trend"] == "improving"


def test_the_visit_prep_names_a_time_only_when_one_stands_out():
    assert _pattern(_symptom(("2025-12-01", "21:30", "mid"), ("2025-12-08", "22:00", "mid")))["peak_time_of_day"] == "night"
    assert _pattern(_symptom(("2025-12-01", "21:30", "mid"), ("2025-12-08", "08:00", "mid")))["peak_time_of_day"] is None


def test_the_patterns_page_reads_clock_times():
    counted = str(SymptomPatternMonitor()._time_of_day_patterns(_symptom(("2025-12-01", "21:30", "mid"))["episodes"]))
    assert "'night': 1" in counted
