"""Symptoms → Patterns and Analytics: what the log says, without a reason and without a trend made of two entries.

The page said "Severity increased after starting Metformin" under muscle aches somebody had linked to another
medicine, "getting a bit more intense over time" for two entries, and "I'm going to log this", which it never did.
"""

from datetime import date
from pathlib import Path

from src.analysis.symptom_analytics import SymptomAnalytics, symptoms_together
from src.analysis.symptom_monitor import SymptomPatternMonitor

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 20)
MEDICINES = [
    {"name": "Metformin", "dosage": "500mg", "start_date": "2024-04-01", "end_date": "2026-05-01", "status": "discontinued"},
    {"name": "Metformin", "dosage": "1000mg", "start_date": "2026-05-01", "status": "active"},
    {"name": "Atorvastatin", "dosage": "40mg", "start_date": "2025-06-10", "status": "active"},
]


def symptom(name, *entries, medicine=None):
    return {"symptom_id": name, "symptom_name": name, "episodes": [
        {"episode_date": day, "intensity": strength, "time_of_day": time, "description": note, "linked_medication_id": medicine}
        for day, strength, time, note in ((*entry, None, None)[:4] for entry in entries)]}


def card(found):
    return SymptomPatternMonitor().analyze([found], MEDICINES, TODAY)["per_symptom"][0]


def test_a_medicine_stands_there_only_when_the_person_named_it():
    aches = [("2026-04-10", "low"), ("2026-04-20", "low"), ("2026-08-02", "high"), ("2026-08-30", "high")]
    assert card(symptom("Muscle aches", *aches, medicine="Atorvastatin"))["lines"] == [
        "First on Apr 10, 2026, last on Aug 30, 2026.",
        "Strength, oldest first: mild, mild, strong, strong.",
        "You linked all 4 entries to Atorvastatin."]
    assert "Metformin" not in str(card(symptom("Muscle aches", *aches)))
    noted = card(symptom("Nausea", ("2026-05-03", "mid", None, "Since the higher metformin dose"), ("2026-06-01", "low")))
    assert noted["lines"][-1] == "Your note of May 3, 2026 names Metformin."


def test_some_entries_linked_are_counted_as_some():
    nausea = symptom("Nausea", ("2026-05-03", "mid"), ("2026-05-09", "low"), ("2026-06-01", "low"), medicine="Metformin")
    nausea["episodes"][2]["linked_medication_id"] = None
    assert card(nausea)["lines"][-1] == "You linked 2 of the 3 entries to Metformin."
    nausea["episodes"].pop()
    assert card(nausea)["lines"][-1] == "You linked both entries to Metformin."


def test_two_entries_are_two_entries_and_no_trend():
    found = card(symptom("Headache", ("2026-11-02", "low"), ("2026-12-12", "high")))
    assert found["lines"] == ["First on Nov 2, 2026, last on Dec 12, 2026.", "Strength, oldest first: mild, strong."]
    assert (found["entries"], found["lately"]) == (2, 1)
    assert not {"alerts", "intensity_trend", "frequency", "medication_correlations"} & set(found)


def test_a_strength_nobody_gave_is_not_a_moderate_one():
    assert "Strength, oldest first: mild, not given, strong." in card(
        symptom("Headache", ("2026-11-02", "low"), ("2026-11-20", None), ("2026-12-12", "high")))["lines"]
    assert card(symptom("Headache", ("2026-11-02", None)))["lines"] == ["Logged once, on Nov 2, 2026."]


def test_a_long_log_shows_the_newest_strengths():
    many = symptom("Headache", *[(f"2026-{month:02d}-05", "mid") for month in range(1, 12)], ("2026-12-05", "high"))
    assert "Strength of the newest 8, oldest first: moderate, moderate, moderate, moderate, moderate, moderate, moderate, strong." in card(many)["lines"]


def test_the_time_of_day_comes_with_its_numbers():
    found = card(symptom("Tingling", ("2026-11-02", "low", "21:30"), ("2026-11-09", "low", "22:00"), ("2026-11-20", "low", "08:00"),
                         ("2026-12-12", "low")))
    assert found["peak"] == {"part": "night", "times": 2, "of": 3}


def test_together_means_within_two_days_and_more_than_once():
    """"29% overlap, avg 4.8 days apart" stood under "within 1-2 days"."""
    found = symptoms_together([
        symptom("Heartburn", ("2026-10-05", "mid"), ("2026-12-01", "mid")),
        symptom("Tingling", ("2026-10-04", "mid"), ("2026-12-02", "mid"), ("2026-12-03", "mid")),
        symptom("Headache", ("2026-10-08", "mid"), ("2026-12-05", "mid"))])
    assert [(pair["symptoms"], pair["times"], pair["text"]) for pair in found["pairs"]] == [
        (["Heartburn", "Tingling"], 2, "Heartburn and Tingling: twice, around Oct 4, 2026 and Dec 1, 2026.")]
    assert found["notes"] == [
        "Logged within two days of each other more than once. That they came up together doesn't show why, and among many entries it also happens by chance.",
        "1 more pair came that close once."]
    assert symptoms_together([symptom("Headache", ("2026-10-08", "mid"))]) == {"pairs": [], "notes": []}


def test_one_shared_day_is_not_often():
    """Two symptoms with one entry each on the same day "often come up together"."""
    once = [symptom("Headache", ("2026-10-08", "mid")), symptom("Nausea", ("2026-10-08", "mid"))]
    assert SymptomAnalytics()._rule_based_insights(once)["connections"] == []


def test_the_page_shows_these_sentences_and_promises_nothing():
    page = (ROOT / "src/ui/static/js/symptoms.js").read_text()
    analytics = (ROOT / "src/ui/static/js/symptom_analytics.js").read_text()
    for gone in ("Hey friend", "going to log this", "possible connection", "medication_correlations", "/wk"):
        assert gone not in page
    for gone in ("% overlap", "days apart", "flare together", "peaks "):
        assert gone not in analytics
