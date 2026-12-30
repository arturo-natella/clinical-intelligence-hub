"""Each medicine, before and now: what the page and the printout say about it.

They put two results and a medicine side by side. They don't say that the medicine did it,
and they don't rate how well somebody gets along with a medicine by counting entries.
"""

import re
from datetime import date

import pytest

from src.analysis.med_lab_mapping import DOSED_BY_KIDNEYS, MED_LAB_EFFECTS
from src.report.treatment_response import compare
from src.ui import app as ui

TODAY = date(2025, 12, 20)


def _lab(name, value, day, unit="%", low=4.0, high=5.6, **more):
    return {"name": name, "value": value, "unit": unit, "test_date": day, "reference_low": low, "reference_high": high,
            "provenance": {"source_file": "labs.pdf", "source_page": 1}, **more}


def _egfr(value, day):
    return _lab("eGFR", value, day, unit="mL/min", low=90, high=120)


def _med(name, start=None, end=None, dose="", status="active"):
    return {"name": name, "start_date": start, "end_date": end, "dosage": dose, "status": status}


def _log(name, *entries, medicine=None):
    return {"symptom_name": name, "episodes": [
        {"episode_date": day, "intensity": strength, "description": said, "triggers": trigger, "linked_medication_id": medicine}
        for day, strength, said, trigger in entries]}


def _about(meds, labs=(), symptoms=()):
    """{medicine: its row}"""
    timeline = {"medications": list(meds), "labs": list(labs), "symptoms": list(symptoms)}
    return {row["name"]: row for row in compare(timeline, TODAY)["medicines"]}


def _words(row):
    return " ".join([row["since"], row["kidneys"], row["alone"], row["question"], *(f"{felt['name']}, {felt['text']}" for felt in row["felt"]),
                     *(f"{test['name']}: {test['text']} {test['also']}" for test in row["tests"])])


METFORMIN = _med("Metformin", "2025-04-01", dose="1000mg")


# ── The two results ───────────────────────────────────────────

def test_the_result_before_the_medicine_stands_beside_the_newest_one():
    row = _about([METFORMIN], [_lab("HbA1c", 9.1, "2025-03-01"), _lab("HbA1c", 8.5, "2025-06-01"),
                               _lab("HbA1c", 7.8, "2025-09-01"), _lab("HbA1c", 8.2, "2025-12-01")])["Metformin"]
    test, = row["tests"]
    assert test["name"] == "HbA1c"
    assert test["text"] == ("9.1 % (Mar 1, 2025) before, 8.2 % (Dec 1, 2025) now, in between 8.5 and 7.8. "
                            "Closer to the typical range (4 to 5.6 %) than before.")
    assert row["since"] == "Taken since Apr 2025."


@pytest.mark.parametrize("before, now, said", [
    (5.0, 5.2, "Inside the typical range (4 to 5.6 %) both times."),
    (9.1, 5.2, "Now inside the typical range (4 to 5.6 %)."),
    (5.0, 7.0, "Now outside the typical range (4 to 5.6 %)."),
    (7.0, 9.1, "Farther from the typical range (4 to 5.6 %) than before."),
    (9.1, 9.1, "About as far from the typical range (4 to 5.6 %) as before."),
])
def test_only_the_range_says_which_way_a_result_went(before, now, said):
    test, = _about([METFORMIN], [_lab("HbA1c", before, "2025-03-01"), _lab("HbA1c", now, "2025-12-01")])["Metformin"]["tests"]
    assert test["text"].endswith(said)


def test_without_a_range_nothing_is_said_about_the_direction():
    test, = _about([METFORMIN], [_lab("HbA1c", 9.1, "2025-03-01", low=None, high=None),
                                 _lab("HbA1c", 8.2, "2025-12-01", low=None, high=None)])["Metformin"]["tests"]
    assert test["text"] == "9.1 % (Mar 1, 2025) before, 8.2 % (Dec 1, 2025) now."


def test_a_missing_before_or_after_is_named_once_for_all_tests():
    after = _about([METFORMIN], [_lab("HbA1c", 8.2, "2025-12-01"), _lab("Glucose", 156, "2025-12-01", "mg/dL", 70, 100)])["Metformin"]
    assert after["tests"] == []
    assert after["alone"] == ("Glucose 156 mg/dL (Dec 1, 2025), above the typical range; HbA1c 8.2 % (Dec 1, 2025), above the typical range. "
                              "The records hold no result from before Apr 1, 2025 to compare with.")
    inside = _about([METFORMIN], [_lab("HbA1c", 5.2, "2025-12-01"), _lab("Glucose", 90, "2025-12-01", "mg/dL", 70, 100)])["Metformin"]
    assert inside["alone"].startswith("Glucose 90 mg/dL (Dec 1, 2025) and HbA1c 5.2 % (Dec 1, 2025). The records hold no result")
    before = _about([METFORMIN], [_lab("HbA1c", 9.1, "2025-03-01")])["Metformin"]
    assert before["tests"][0]["text"] == "9.1 % (Mar 1, 2025) before, above the typical range. The records hold no result since then."


def test_a_medicine_without_a_start_has_no_before():
    """Most records list medicines without dates. Nothing is made up for them."""
    sugar = [_lab("HbA1c", 9.1, "2025-03-01"), _lab("HbA1c", 8.2, "2025-12-01")]
    found = compare({"medications": [_med("Glipizide", dose="5mg")], "labs": sugar}, TODAY)
    assert (found["medicines"], found["undated"], found["nothing"]) == ([], ["Glipizide 5mg"], [])
    row = _about([_med("Metformin")], [*sugar, _egfr(78, "2025-12-01")])["Metformin"]
    assert row["since"] == "The records don't say since when it's taken." and row["tests"] == [] and row["alone"] == ""
    assert row["kidneys"] == "Its dose depends on the kidneys. eGFR: 78 mL/min (Dec 1, 2025), below its range."


def test_a_changed_dose_is_compared_with_the_time_before_the_change():
    row = _about([_med("Metformin", "2023-04-01", "2025-04-01", "500mg", "discontinued"), METFORMIN],
                 [_lab("HbA1c", 9.9, "2023-03-01"), _lab("HbA1c", 9.1, "2025-03-01"), _lab("HbA1c", 8.2, "2025-12-01")])["Metformin"]
    assert row["dose"] == "1000mg"
    assert row["since"] == "At this dose since Apr 2025, before that 500mg."
    assert "9.1 %" in row["tests"][0]["text"] and "9.9" not in row["tests"][0]["text"]


def test_only_the_named_test_in_one_unit_is_compared():
    iron = _about([_med("Ferrous sulfate", "2025-04-01")], [
        _lab("Hemoglobin", 9.6, "2025-03-01", unit="g/dL", low=12, high=16), _lab("Hemoglobin A1c", 5.4, "2025-09-01")])
    assert [test["name"] for test in iron["Ferrous sulfate"]["tests"]] == ["Hemoglobin"]
    sugar = _about([METFORMIN], [_lab("Hemoglobin A1c", 8.4, "2025-01-10"), _lab("Hemoglobin A1c", 58, "2025-03-10", unit="mmol/mol"),
                                 _lab("Hemoglobin A1c", 6.9, "2025-09-10"), _lab("Hemoglobin A1c", 64, "2025-12-10", unit="mmol/mol")])
    text = sugar["Metformin"]["tests"][0]["text"]
    assert text.startswith("58 mmol/mol (Mar 10, 2025) before, 64 mmol/mol (Dec 10, 2025) now")


def test_what_else_changed_in_that_time_is_named_when_it_acts_on_the_same_test():
    """Glucose went up after metoprolol: so did the insulin dose, and prednisone came in between."""
    others = [_med("Insulin Glargine", "2025-03-05", "2025-10-01", "18 units", "discontinued"),
              _med("Insulin Glargine", "2025-10-01", dose="24 units"),
              _med("Prednisone", "2025-11-08", "2025-11-15", "40mg", "discontinued"),
              _med("Omeprazole", "2025-10-05", dose="20mg")]
    row = _about([_med("Metoprolol Succinate", "2025-09-08", dose="50mg"), *others],
                 [_lab("Fasting Glucose", 142, "2025-09-01", "mg/dL", 70, 100), _lab("Fasting Glucose", 156, "2025-12-01", "mg/dL", 70, 100)])
    assert row["Metoprolol Succinate"]["tests"][0]["also"] == (
        "Also in that time: Insulin Glargine changed from 18 units to 24 units (Oct 2025), "
        "Prednisone 40mg (Nov 8 to Nov 15, 2025).")
    assert "Omeprazole" not in _words(row["Metoprolol Succinate"])


def test_each_result_keeps_its_source_and_no_raw_text():
    medicine = {**METFORMIN, "provenance": {"source_file": "list.pdf", "source_page": 2, "confidence": 0.96, "raw_text": "private"}}
    row = _about([medicine], [_lab("HbA1c", 9.1, "2025-03-01", provenance={"source_file": "a.pdf", "source_page": 3, "raw_text": "x"}),
                              _lab("HbA1c", 8.2, "2025-12-01", provenance={"source_file": "b.pdf", "source_page": 2})])["Metformin"]
    assert row["tests"][0]["source"] == "a.pdf, page 3; b.pdf, page 2"
    assert row["confidence"] == 0.96
    assert row["provenance"] == {"source_file": "list.pdf", "source_page": 2, "confidence": 0.96}


# ── Medicines whose dose depends on the kidneys ───────────────

@pytest.mark.parametrize("name", DOSED_BY_KIDNEYS)
def test_a_medicine_isnt_blamed_for_kidney_values_it_doesnt_change(name):
    assert not {"creatinine", "egfr"} & MED_LAB_EFFECTS.get(name, set())
    row = _about([_med(name.title(), "2024-01-15", dose="300mg")], [_egfr(92, "2024-01-01"), _egfr(78, "2025-12-01")])[name.title()]
    assert row["tests"] == []
    assert row["kidneys"] == "Its dose depends on the kidneys. eGFR: 92 mL/min (Jan 1, 2024) before, 78 mL/min (Dec 1, 2025) now, below its range."
    assert row["question"] == f"My eGFR went from 92 to 78 mL/min. Is {name.title()} 300mg still the right dose for me?"


def test_a_steady_kidney_value_is_no_reason_to_ask():
    row = _about([_med("Gabapentin", "2024-01-15")], [_egfr(98, "2024-01-01"), _egfr(96, "2025-12-01")])["Gabapentin"]
    assert "96 mL/min" in row["kidneys"] and row["question"] == ""


def test_a_missing_kidney_value_is_worth_asking_for():
    row = _about([_med("Gabapentin", "2024-01-15")])["Gabapentin"]
    assert row["kidneys"] == "Its dose depends on the kidneys. The records hold no eGFR or creatinine."
    assert "kidney" in row["question"] and row["question"].endswith("?")


def test_a_kidney_value_printed_as_more_than_sixty_is_not_overlooked():
    """Many labs print an eGFR of 60 and more as ">60": the page said "The records hold no eGFR or creatinine"."""
    printed = {**_egfr(None, "2025-11-20"), "value_text": ">60"}
    row = _about([_med("Gabapentin", "2024-01-15")], [printed])["Gabapentin"]
    assert row["kidneys"] == "Its dose depends on the kidneys. eGFR: >60 mL/min (Nov 20, 2025)." and row["question"] == ""
    # Beside older numbers, the newest result is the one that counts.
    row = _about([_med("Gabapentin", "2024-01-15")], [_egfr(98, "2024-01-01"), _egfr(82, "2024-06-01"), printed])["Gabapentin"]
    assert row["kidneys"].endswith("eGFR: >60 mL/min (Nov 20, 2025).") and row["question"] == ""
    low = {**_egfr(None, "2025-11-20"), "value_text": "<15", "flag": "Low"}
    asked = _about([_med("Gabapentin", "2024-01-15", dose="300mg")], [low])["Gabapentin"]["question"]
    assert asked == "My eGFR was <15 mL/min (Nov 20, 2025), marked Low in the records. Is Gabapentin 300mg still the right dose for me?"
    # An eGFR in words doesn't hide a creatinine that is marked.
    creatinine = _lab("Creatinine", 1.4, "2025-11-20", unit="mg/dL", low=0.6, high=1.3, flag="High")
    row = _about([_med("Gabapentin", "2024-01-15", dose="300mg")], [printed, creatinine])["Gabapentin"]
    assert row["kidneys"] == ("Its dose depends on the kidneys. eGFR: >60 mL/min (Nov 20, 2025). "
                              "Creatinine: 1.4 mg/dL (Nov 20, 2025), above its range.")
    assert row["question"] == ("My Creatinine was 1.4 mg/dL (Nov 20, 2025), above its range. "
                               "Is Gabapentin 300mg still the right dose for me?")


def test_a_first_result_after_the_start_is_not_called_before():
    row = _about([_med("Gabapentin", "2024-01-15")], [_egfr(98, "2024-06-01"), _egfr(82, "2025-12-01")])["Gabapentin"]
    assert row["kidneys"] == ("Its dose depends on the kidneys. eGFR: 98 mL/min (Jun 1, 2024) first, 82 mL/min (Dec 1, 2025) now, below its range. "
                              "The records hold none from before you started it.")
    assert "went from 98 to 82" in row["question"]


# ── What the person logged ────────────────────────────────────

ACHES = _log("Muscle aches", ("2024-08-02", "low", "Legs feel heavy", None), ("2025-08-30", "high", "Can't do stairs like I used to", None),
             medicine="Atorvastatin")


def test_linked_entries_are_told_with_dates_and_in_the_persons_words():
    row = _about([_med("Atorvastatin", "2024-06-10", dose="40mg")], symptoms=[ACHES])["Atorvastatin"]
    assert row["felt"] == [{"name": "Muscle aches", "text":
                            "linked by you: twice, Aug 2, 2024 to Aug 30, 2025, the newest strong. “Can't do stairs like I used to”"}]
    assert row["question"] == ("I've logged “Muscle aches” and linked it to Atorvastatin. "
                               "Could the two have to do with each other, and what can we do about it?")


def test_what_has_faded_or_was_only_named_in_a_note_doesnt_push_ahead():
    faded = _log("Nausea", ("2025-07-15", "low", "Mostly gone", None), medicine="Metformin")
    noted = _log("Excessive thirst", ("2025-11-22", "mid", "Dry mouth", "Missed metformin dose"))
    aches = _log("Cramps", ("2025-11-20", "high", "Every night", None), medicine="Metformin")
    kidneys = [_egfr(92, "2025-01-01"), _egfr(78, "2025-12-01")]
    assert "eGFR" in _about([METFORMIN], kidneys, [faded])["Metformin"]["question"]
    question = _about([METFORMIN], kidneys, [faded, noted, aches])["Metformin"]["question"]
    assert "“Cramps” and linked it" in question and "thirst" not in question and "Nausea" not in question
    assert "“Excessive thirst”, and my note names Metformin" in _about([METFORMIN], kidneys, [noted])["Metformin"]["question"]


def test_a_note_that_names_the_medicine_is_told_although_nobody_linked_it():
    """The sample's near-fall stood nowhere in the printout: its note blames metoprolol, no link was set."""
    dizzy = _log("Dizziness on standing", ("2025-12-11", "mid", "Lightheaded, had to grab wall", "possible orthostatic from metoprolol"))
    row = _about([_med("Metoprolol Succinate", "2025-09-08"), _med("Lisinopril", "2020-02-15")], symptoms=[dizzy])
    assert row["Metoprolol Succinate"]["felt"] == [{"name": "Dizziness on standing", "text":
        "your note names it: Dec 11, 2025, moderate. “Lightheaded, had to grab wall. possible orthostatic from metoprolol”"}]
    assert "Lisinopril" not in row


@pytest.mark.parametrize("on_the_list, linked", [("Lisinopril", "Zestril"), ("Zestril 20 mg", "Lisinopril"), ("Zestril", "zestril")])
def test_a_link_counts_under_either_name_of_the_medicine(on_the_list, linked):
    row = _about([_med(on_the_list, "2024-01-15")], symptoms=[_log("Dizziness", ("2025-10-03", "mid", "", None), medicine=linked)])
    assert [felt["name"] for felt in row[ui_name(on_the_list)]["felt"]] == ["Dizziness"]


def ui_name(name):
    return re.sub(r" \d.*", "", name)


def test_a_link_to_a_medicine_that_is_not_on_the_list_is_named():
    timeline = {"medications": [METFORMIN], "symptoms": [
        _log("Dizziness", ("2025-10-03", "mid", "", None), ("2025-10-10", "high", "", None), medicine="Prednisone 10 mg")]}
    assert compare(timeline, TODAY)["not_listed"] == ["“Dizziness” to Prednisone"]


@pytest.mark.parametrize("medicine, note", [
    ("Regular Insulin", "Not my regular self"), ("Allergy Relief", "Worse in allergy season"),
    ("Children's Aspirin", "After the children's school play"), ("Vitamin D3", "Took a vitamin"),
])
def test_an_everyday_word_names_no_medicine(medicine, note):
    assert medicine not in _about([_med(medicine, "2024-01-15")], symptoms=[_log("Tired", ("2025-10-03", "mid", note, None))])


@pytest.mark.parametrize("medicine, note", [
    ("Regular Insulin", "Right after my insulin"), ("Children's Aspirin", "Took aspirin before"), ("Warfarin", "Forgot the Coumadin"),
    ("Coumadin", "Forgot the warfarin"), ("Insulin Glargine", "After insulin adjustment"), ("Diclofenac Gel", "Used diclofenac gel"),
])
def test_a_note_names_a_medicine_the_way_people_write_it(medicine, note):
    row = _about([_med(medicine, "2024-01-15")], symptoms=[_log("Tired", ("2025-10-03", "mid", note, None))])
    assert row[medicine]["felt"][0]["text"].startswith("your note names it: ")


def test_an_entry_nobody_connected_with_the_medicine_isnt_counted_against_it():
    row = _about([METFORMIN], [_egfr(98, "2025-12-01")], [_log("Headache", ("2025-11-05", "low", "Mild", "Stress at work"))])["Metformin"]
    assert row["felt"] == []


def test_a_stopped_medicine_is_named_only_for_what_was_logged_with_it():
    stopped = _med("Glipizide", "2019-04-01", "2023-05-15", "5mg", "discontinued")
    sugar = [_lab("HbA1c", 9.1, "2019-03-01"), _lab("HbA1c", 8.2, "2025-12-01")]
    assert "Glipizide" not in _about([stopped], sugar)
    row = _about([stopped], sugar, [_log("Shaky", ("2023-05-01", "high", "Low sugar at night", None), medicine="Glipizide")])["Glipizide"]
    assert row["since"] == "Taken from Apr 2019 to May 15, 2023." and row["tests"] == [] and len(row["felt"]) == 1


def test_an_old_complaint_comes_after_what_is_out_of_range_now():
    nausea = _log("Nausea", ("2025-04-08", "high", "Much worse", None), medicine="Metformin")
    sugar = [_lab("HbA1c", 9.1, "2025-03-01"), _lab("HbA1c", 8.2, "2025-12-01")]
    assert _about([METFORMIN], sugar, [nausea])["Metformin"]["question"] == (
        "My HbA1c was 8.2 % (Dec 1, 2025), above the typical range. Is that where we want it with Metformin 1000mg?")
    assert "Nausea" in _about([METFORMIN], [], [nausea])["Metformin"]["question"]


def test_what_is_fine_gets_no_question_and_what_has_nothing_beside_it_is_named():
    timeline = {"medications": [METFORMIN, _med("Aspirin", "2020-02-15", dose="81mg")],
                "labs": [_lab("HbA1c", 5.2, "2025-03-01"), _lab("HbA1c", 5.1, "2025-12-01"), _egfr(98, "2025-03-01"), _egfr(99, "2025-12-01")]}
    found = compare(timeline, TODAY)
    assert [(row["name"], row["question"]) for row in found["medicines"]] == [("Metformin", "")]
    assert found["nothing"] == ["Aspirin 81mg"]


# ── Nothing is rated and nothing is blamed ────────────────────

JUDGED = re.compile(r"improv|worse(?!\b.*”)|tolerab|side effect|effective|respon[ds]|work(?:s|ing) well|\bcaus|due to|because", re.I)


def test_nothing_in_the_sample_is_rated_or_blamed_on_a_medicine():
    found = compare(ui._sample_to_open(TODAY)["clinical_timeline"], TODAY)
    assert len(found["medicines"]) >= 6
    for row in found["medicines"]:
        own_words = re.sub(r"“[^”]*”", "", _words(row))
        assert not JUDGED.search(own_words), own_words
    assert "doesn't mean" in found["about"]


def test_the_page_says_the_same_as_the_printout(monkeypatch):
    monkeypatch.setattr(ui, "_profile_data", ui._sample_to_open())
    assert ui.app.test_client().get("/api/treatment-response").get_json() == compare(ui._sample_to_open()["clinical_timeline"])
