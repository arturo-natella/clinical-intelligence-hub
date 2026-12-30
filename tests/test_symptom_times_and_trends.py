"""When a symptom comes and whether it grows: said only when the entries say it.

Every entry without a time was counted as "morning", and so was every clock time,
so the page said "peaks morning" for symptoms logged at 9:30 PM. The visit prep
looked for "severity", which entries don't have, and called every trend stable.
Then an entry without a rating counted as moderate, two entries made a symptom
"fairly steady over time", and one entry in four weeks was "0.2 a week".
"""

import json
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.analysis.symptom_analytics import SymptomAnalytics, part_of_day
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
    assert _pattern(rising)["strength"] == "Later entries stronger"
    assert _pattern(falling)["strength"] == "Later entries milder"


def test_an_entry_without_a_rating_is_not_counted_as_moderate():
    symptom = _symptom(("2025-08-05", None, "low"), ("2025-09-10", None, "low"), ("2025-11-15", None, None), ("2025-12-01", None, ""))
    assert _pattern(symptom)["strength"] == "Too few entries"
    ratings = SymptomAnalytics()._severity_distribution([symptom])[0]
    assert (ratings["low"], ratings["mid"], ratings["unrated"], ratings["total"], ratings["strength"]) == (2, 0, 2, 4, None)


def test_entries_of_one_day_dont_make_a_symptom_stronger():
    day = "2025-12-01"
    assert _pattern(_symptom((day, None, "high"), (day, None, "low"), (day, None, "high"), (day, None, "low")))["strength"] == "About the same"


def test_the_last_four_weeks_are_counted_not_turned_into_a_rate():
    today, long_ago = date.today().isoformat(), "2020-01-01"
    assert _pattern(_symptom((today, None, "mid"), (long_ago, None, "mid")))["last_four_weeks"] == "1 entry"
    assert _pattern(_symptom((today, None, "mid"), (today, None, "mid")))["last_four_weeks"] == "2 entries"
    assert _pattern(_symptom((long_ago, None, "mid")))["last_four_weeks"] == "none logged"


def test_the_history_dialog_says_nothing_about_time_from_two_entries():
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = (Path(__file__).parent.parent / "src/ui/static/js/symptoms.js").read_text(encoding="utf-8")
    script = script[script.index("    _renderPatternDetail: function"):script.index("        // Top triggers")]
    said = []
    for entries in ([("2025-12-01", None, "mid"), ("2025-12-08", None, None)],
                    [("2025-08-05", None, "low"), ("2025-09-10", None, "low"), ("2025-11-15", None, "high"), ("2025-12-01", None, "high")]):
        ratings = SymptomAnalytics()._severity_distribution([_symptom(*entries)])
        answer = subprocess.run(["node", "-e", f"""
            const node = () => ({{style: {{}}, kids: [], appendChild(kid) {{ this.kids.push(kid); }}}});
            const document = {{createElement: node}}, text = (one) => [one.textContent || "", ...one.kids.map(text)].join(" ");
            const Symptoms = {{_episodes: (n) => n + " episodes", closePatterns: null, {script} }} }};
            const box = node();
            Symptoms._renderPatternDetail(box, {{severity_distribution: {json.dumps(ratings)}}}, "Tingling");
            console.log(text(box));"""], capture_output=True, text=True, check=True)
        said.append(" ".join(answer.stdout.split()))
    assert said[0].endswith("2 episodes logged: 0 strong, 1 moderate, 0 mild, 1 without a rating.")
    assert said[1].endswith("4 episodes logged: 2 strong, 0 moderate, 2 mild. Later entries were rated stronger than earlier ones.")


def test_the_visit_prep_names_a_time_only_when_one_stands_out():
    assert _pattern(_symptom(("2025-12-01", "21:30", "mid"), ("2025-12-08", "22:00", "mid")))["peak_time_of_day"] == "night"
    assert _pattern(_symptom(("2025-12-01", "21:30", "mid"), ("2025-12-08", "08:00", "mid")))["peak_time_of_day"] is None


def test_recent_entries_are_counted_by_strength():
    """One strong and one moderate entry were "mostly strong", and "severity: HIGH" in the Word file."""
    today = date.today().isoformat()
    def said(*levels):
        return VisitPrepGenerator()._recent_symptoms({"symptoms": [_symptom(*((today, None, level) for level in levels))]})[0]["entries"]
    assert said("high") == "1 entry, strong"
    assert said("mid", "high", "mid") == "3 entries: 1 strong, 2 moderate"
    assert said("low", None) == "2 entries: 1 mild, 1 without a rating"


@pytest.mark.parametrize("days_ago, recent", [(0, True), (27, True), (28, False), (29, False), (-400, False)])
def test_all_pages_mean_the_same_four_weeks(days_ago, recent):
    """"1 entry in the last 30 days" and "none in the last 4 weeks", about one entry on one page."""
    from src.analysis.symptom_monitor import SymptomPatternMonitor

    symptoms = [_symptom(((date.today() - timedelta(days=days_ago)).isoformat(), None, "mid"))]
    prep = VisitPrepGenerator()
    assert bool(prep._recent_symptoms({"symptoms": symptoms})) is recent
    assert prep._symptom_patterns({"symptoms": symptoms})[0]["last_four_weeks"] == ("1 entry" if recent else "none logged")
    assert SymptomPatternMonitor().analyze(symptoms)["per_symptom"][0]["lately"] == int(recent)


def test_an_arrow_beside_a_result_says_what_it_compares():
    """HbA1c 9.4, 9.1, 8.5, 7.8, 8.2: "Trend ↑" in Visit Prep, "falling" on the page of trends."""
    root = Path(__file__).parent.parent / "src"
    for page in ("ui/static/app.js", "analysis/visit_prep.py"):
        text = (root / page).read_text(encoding="utf-8")
        assert '"Since last time"' in text and '"Trend"' not in text and "Last 30 Days" not in text, page


def test_the_strongest_recent_symptom_comes_first():
    today = date.today().isoformat()
    symptoms = [{**_symptom(*((today, None, level) for level in levels)), "symptom_name": name}
                for name, levels in (("Mild twice", ("low", "low")), ("Unrated", (None,)), ("Strong once", ("mid", "high")))]
    order = [row["name"] for row in VisitPrepGenerator()._recent_symptoms({"symptoms": symptoms})]
    assert order == ["Strong once", "Mild twice", "Unrated"]


def test_no_trigger_is_not_listed_as_a_trigger():
    """The History dialog listed "none identified" beside the triggers somebody had noted."""
    symptom = {"symptom_name": "Tingling", "episodes": [
        {"triggers": said} for said in ("None identified", "Unknown", "n/a", "Not sure", "Spicy food, late meal", "late meal", "Noise", None)]}
    found = SymptomAnalytics()._trigger_analysis([symptom])
    assert found == [{"trigger": "late meal", "count": 2}, {"trigger": "spicy food", "count": 1}, {"trigger": "noise", "count": 1}]
