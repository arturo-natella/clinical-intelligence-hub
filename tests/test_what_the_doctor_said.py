"""What a doctor said about a symptom, beside what the person rated when they logged it (December 30, 2026).

The app called low ratings "Contradicts", in green, and high ones "Supports", after a single rating.
Which way a claim points it can't know: little pain speaks for "gabapentin should control the pain".
"""

import json
import re
from datetime import date, timedelta

import pytest

from src.analysis.symptom_analytics import SymptomAnalytics, claim_ratings
from src.analysis.visit_prep import VisitPrepGenerator
from src.ui import app as ui

VERDICT = re.compile(r"contradict|support|verdict|inconclusive", re.I)


def symptom(claim, *values, kind="scale", label=None, name="Tingling in feet", archived=False):
    return {"symptom_id": "s", "symptom_name": name, "counter_definitions": [
                {"counter_id": "c", "doctor_claim": claim, "measure_type": kind, "measure_label": label, "archived": archived}],
            "episodes": [{"episode_id": str(i), "episode_date": str(date.today() - timedelta(days=9 - i)), "intensity": "mid",
                          "counter_values": {} if value is None else {"c": value}} for i, value in enumerate(values)]}


def said(entry):
    return claim_ratings(entry, entry["counter_definitions"][0])


@pytest.mark.parametrize("values, words", [
    ((1,), "Stress level: 1 rating so far (1 of 5). The app sums them up from 4 ratings on."),
    ((1, 5, 2), "Stress level: 3 ratings so far (1, 5 and 2 of 5). The app sums them up from 4 ratings on."),
    ((1, 2, 1, 2), "Stress level: mostly low, 1.5 of 5 on average (4 ratings)."),
    ((5, 4, 5, 2, 4), "Stress level: mostly high, 4 of 5 on average (5 ratings)."),
    ((1, 5, 3, 3), "Stress level: 3 of 5 on average (4 ratings)."),
    ((1, 2, None, 1, 2), "Stress level: mostly low, 1.5 of 5 on average (4 ratings)."),
    ((), ""), ((None, None), ""),
])
def test_ratings_are_summed_up_once_there_are_enough(values, words):
    assert said(symptom("stress", *values, label="Stress level"))["summary"] == words


@pytest.mark.parametrize("values, words", [
    ((True,), "Coffee: 1 answer so far (yes). The app sums them up from 4 answers on."),
    ((False, False, False, False), "Coffee: no each time (4 answers)."),
    ((False, False, True, False), "Coffee: mostly no, 3 of 4 times."), ((True, True, True, False, True), "Coffee: mostly yes, 4 of 5 times."),
    ((True, False, True, False), "Coffee: yes 2 of 4 times."),
])
def test_answers_of_yes_and_no_are_counted(values, words):
    assert said(symptom("coffee", *values, kind="yes_no"))["summary"] == words


def test_notes_are_shown_as_they_were_written():
    assert said(symptom("coffee", "two cups", "none", kind="free_text"))["summary"] == "Coffee: “two cups”, “none”."


def test_the_question_leaves_the_judgment_to_the_doctor():
    asked = said(symptom("Gabapentin should control neuropathy pain", 1, 2, 1, 2, label="Pain level"))["question"]
    assert asked == ("You said about my tingling in feet: “Gabapentin should control neuropathy pain”. When I logged it, "
                     "I rated “Pain level” mostly low, 1.5 of 5 on average (4 ratings). What do you make of that?")
    for few_or_mixed in ((1, 1, 1), (1, 5, 3, 3)):
        assert not said(symptom("stress", *few_or_mixed))["question"]
    assert not said(symptom("stress", 1, 1, 1, 1, archived=True))["question"]
    assert said(symptom("coffee", False, False, False, False, kind="yes_no", name="GERD"))["question"] == (
        "You said about my GERD: “coffee”. When I logged it, I answered “Coffee” no each time (4 answers). "
        "What do you make of that?")


@pytest.mark.parametrize("claim, label", [("stress", "Stress level"), ("Gabapentin should control the pain", "Pain level")])
@pytest.mark.parametrize("value", [1, 5])
def test_no_page_and_no_printout_calls_it_right_or_wrong(claim, label, value, monkeypatch):
    entry = symptom(claim, *[value] * 5, label=label)
    timeline = {"symptoms": [entry]}
    prep = VisitPrepGenerator()
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": timeline})
    shown = {
        "analytics": SymptomAnalytics()._counter_scorecards([entry]), "tracker": ui.app.test_client().get("/api/symptoms").get_json(),
        "insights": SymptomAnalytics()._rule_based_insights([entry]),
        "prep": [prep._counter_evidence_summary(timeline), prep._recent_symptoms(timeline), prep._questions_to_ask({}, timeline)]}
    text = json.dumps(shown, ensure_ascii=False)
    assert text.count(f"{label}: mostly {'low' if value == 1 else 'high'}, {value} of 5 on average (5 ratings).") >= 4
    assert not VERDICT.search(text)
    assert [row["question"] for row in shown["prep"][2] if row["source"] == "counter_evidence"] == [said(entry)["question"]]


@pytest.mark.parametrize("noted, counts", [
    ("No sleep", True), ("no breakfast", True), ("Not enough water", True), ("No air conditioning", True), ("Nothing to eat all day", True),
    ("None", False), ("none identified", False), ("No", False), ("no trigger", False), ("Not sure", False), ("N/A", False),
    ("No obvious trigger", False), ("unknown.", False), ("nothing specific", False), ("No idea", False),
])
def test_a_missing_meal_is_a_trigger_and_a_missing_trigger_is_none(noted, counts):
    entry = {"symptom_name": "Headache", "episodes": [{"episode_date": "2026-11-01", "triggers": noted}]}
    assert bool(SymptomAnalytics()._trigger_analysis([entry])) is counts
