"""Lab values, medicines and symptoms on one time axis (src/report/one_axis.py).

A doctor asked for this chart, and what it shows gets carried into a doctor's office. So
everything on it has to come from the records, a symptom counts whether or not somebody
linked it to a medicine, and nothing may read as if one thing had led to another.
"""

import json
import re
from datetime import date

import pytest
from docx import Document

from src.analysis.med_lab_mapping import acts_on
from src.report import one_axis
from src.report.lab_charts import add_lab_charts

TODAY = date(2026, 12, 1)


def _lab(name, *results, low=None, high=None, unit="%"):
    return [{"name": name, "test_date": day, "value": value, "unit": unit, "reference_low": low, "reference_high": high}
            for day, value in results]


def _med(name, dosage=None, start=None, end=None, status=None, **more):
    return {"name": name, "dosage": dosage, "start_date": start, "end_date": end,
            "status": status or ("discontinued" if end else "active"), **more}


def _symptom(name, *days, medicine=None, strength="mid", text=""):
    return {"symptom_name": name, "episodes": [{"episode_date": day, "intensity": strength, "description": text,
                                                "linked_medication_id": medicine} for day in days]}


A1C = _lab("HbA1c", ("2026-01-10", 7.0), ("2026-04-10", 7.6), ("2026-07-10", 9.0), ("2026-10-10", 8.1), low=4, high=5.6)
DOSES = [_med("Metformin", "500 mg", "2020-04-01", "2026-05-20"), _med("Metformin", "1000 mg", "2026-05-20")]


def _sheet(labs=A1C, years=None, readings=(), **timeline):
    return one_axis.sheet({"labs": labs, **timeline}, years, TODAY, readings)


def _rows(data, i=0):
    medicines, others = one_axis.rows_of(data, data["cards"][i])
    return {row["name"]: [felt["name"] for felt in linked] for row, linked in medicines}, [row["name"] for row in others]


def _strings(value):
    if isinstance(value, dict):
        value = list(value.values())
    return [value] if isinstance(value, str) else [t for v in value for t in _strings(v)] if isinstance(value, list) else []


# What belongs on a card

def test_lab_medicines_and_symptoms_share_the_dates_of_the_card():
    data = _sheet(medications=DOSES, symptoms=[_symptom("Nausea", "2026-05-25", "2026-06-02", medicine="Metformin"),
                                               _symptom("Fatigue", "2026-09-30")])
    card, = data["cards"]
    assert (card["name"], card["medicines"], card["range"]) == ("HbA1c", ["Metformin"], "4 to 5.6 %")
    assert _rows(data) == ({"Metformin": ["Nausea"]}, ["Fatigue"])  # also the one nobody linked
    days = ([point["date"] for point in card["points"]] + [c["date"] for m in data["medicines"] for c in m["changes"]]
            + [entry["date"] for row in data["symptoms"] for entry in row["entries"]])
    assert len(days) == 8 and all(2 <= one_axis.place(card, day) <= 98 for day in days)
    assert [one_axis.place(card, card[side]) for side in ("start", "end")] == [2, 98]


@pytest.mark.parametrize("medicine, test, acts", [
    ("atorvastatin", "Fasting Glucose", False),  # "ast" is a part of "fasting"
    ("atorvastatin", "AST", True), ("atorvastatin", "LDL Cholesterol", True), ("metformin", "Fasting Glucose", True),
    ("metformin", "Glucose, Urine", False), ("lisinopril", "Blood Pressure (Systolic)", True),
    ("metformin", "Hemoglobin A1c", True), ("ferrous sulfate", "Hemoglobin A1c", False), ("ferrous sulfate", "Hemoglobin", True),
])
def test_which_medicine_acts_on_which_test(medicine, test, acts):
    assert acts_on(medicine, test) is acts


def test_the_others_are_shown_when_no_medicine_is_known_to_act_on_a_test():
    data = _sheet(labs=_lab("Ferritin", ("2026-01-01", 20), ("2026-02-01", 25), ("2026-03-01", 30), unit="ng/mL"),
                  medications=[_med("Gabapentin", "300 mg", "2026-01-15")])
    assert data["cards"][0]["medicines"] == [] and list(_rows(data)[0]) == ["Gabapentin"]


def test_a_brand_or_a_longer_name_is_the_same_medicine():
    data = _sheet(medications=[_med("Glucophage 500 mg tablet", start="2026-02-01", generic_name="metformin"),
                               _med("Metformin HCl", "500 mg", "2026-03-01")],
                  symptoms=[_symptom("Nausea", "2026-03-05", medicine="metformin")])
    assert len(data["medicines"]) == 1 and len(data["medicines"][0]["bars"]) == 1
    assert [row["medicine"] for row in data["symptoms"]] == [data["medicines"][0]["name"]]


def test_nothing_from_the_future_and_nothing_ruled_out():
    data = _sheet(labs=A1C + _lab("HbA1c", ("2027-02-01", 6.0), low=4, high=5.6), medications=[_med("Insulin", start="2027-01-01")],
                  symptoms=[_symptom("Nausea", "2027-01-01")], diagnoses=[
                      {"name": "Pneumonia", "date_diagnosed": "2026-08-01", "status": "ruled out"},
                      {"name": "Bronchitis", "date_diagnosed": "2026-08-02", "status": "resolved"}])
    assert data["end"] == "2026-10-10" and not data["medicines"] and not data["symptoms"]
    assert [event["text"] for event in data["events"]] == ["Bronchitis"]


def test_a_test_measured_on_fewer_days_has_no_course_but_the_rest_still_meets():
    data = _sheet(labs=A1C[:2], medications=DOSES, symptoms=[_symptom("Nausea", "2026-05-25", medicine="Metformin")])
    card, = data["cards"]
    assert (card["name"], card["points"], card["state"]) == ("Medicines and symptoms", [], None)
    assert _rows(data) == ({"Metformin": ["Nausea"]}, []) and one_axis.has_page(data)
    assert one_axis.draw(data, card).read(4) == b"\x89PNG"


@pytest.mark.parametrize("timeline, compares", [
    ({}, False), ({"labs": A1C}, False), ({"symptoms": [_symptom("Rash", "2026-05-01")]}, False),
    ({"medications": DOSES}, False), ({"labs": A1C, "medications": DOSES}, True),
    ({"labs": A1C, "symptoms": [_symptom("Rash", "2026-05-01")]}, True),
])
def test_a_page_needs_two_things_to_compare(timeline, compares):
    doc = Document()
    assert one_axis.has_page(one_axis.sheet(timeline, today=TODAY)) is compares
    assert bool(one_axis.add_one_axis(doc, timeline)) is compares and bool(doc.paragraphs) is compares


# Medicines

@pytest.mark.parametrize("one, other", [
    ({"dosage": "500 mg", "frequency": "twice daily"}, {"dosage": "500mg twice daily"}),
    ({"dosage": "Take 1 tablet (500 mg total) by mouth 2 times a day"}, {"dosage": "500 mg", "frequency": "BID"}),
    ({"dosage": "2 tablets", "name": "Metformin 500 mg"}, {"dosage": "1000 mg"}), ({"dosage": "0.5 mg"}, {"dosage": "500 mcg"}),
])
def test_one_dose_written_in_two_ways_is_no_change(one, other):
    data = _sheet(medications=[{**_med("Metformin", start="2026-02-01"), **one}, {**_med("Metformin", start="2026-06-01"), **other}])
    medicine, = data["medicines"]
    assert len(medicine["bars"]) == 1 and [change["date"] for change in medicine["changes"]] == ["2026-02-01"]


def test_what_happened_to_a_medicine_is_said_in_words_and_arrows():
    data = _sheet(medications=[_med("Insulin", "10 units", "2026-02-03", "2026-04-05"), _med("Insulin", "18 units", "2026-04-05", "2026-08-06"),
                               _med("Insulin", "12 units", "2026-08-06", "2026-09-07")])
    assert [(change["day"], change["short"]) for change in data["medicines"][0]["changes"]] == [
        ("Feb 3, 2026", "Insulin started"), ("Apr 5, 2026", "Insulin ↑ 18 units"), ("Aug 6, 2026", "Insulin ↓ 12 units"),
        ("Sep 7, 2026", "Insulin stopped")]
    assert [bar["to"] for bar in data["medicines"][0]["bars"]] == ["2026-04-05", "2026-08-06", "2026-09-07"]


def test_a_medicine_without_dates_gets_no_bar():
    """Most records only list medicines. The day of the record is all that is known."""
    page = {"provenance": {"source_file": "a.pdf", "source_page": 3}}
    labs = [{**lab, **(page if lab["test_date"] == "2026-07-10" else {})} for lab in A1C]
    data = _sheet(labs=labs, medications=[{**_med("Metformin", "500 mg"), **page}, _med("Sertraline"), _med("Warfarin", status="stopped")])
    medicine, = data["medicines"]
    assert medicine["bars"] == medicine["changes"] == [] and [mark["date"] for mark in medicine["seen"]] == ["2026-07-10"]
    assert data["undated"] == ["Sertraline", "Warfarin (stopped on an unknown day)"]
    said = data["cards"][0]["points"][2]["around"]["groups"]
    assert said == [{"title": "Medicines", "lines": ["Named in a record from that time: Metformin 500 mg"], "more": 0}]


# The five checks for a symptom that was linked to a medicine

def _fits(medicines, *symptoms, genetics=()):
    data = _sheet(medications=medicines, symptoms=list(symptoms), genetics=list(genetics))
    return next(row["checks"] for row in data["symptoms"] if row["medicine"])


LOGGED_BEFORE = _symptom("Headache", "2019-12-05", "2026-03-05")


def test_everything_that_fits_is_said_and_so_is_everything_that_does_not():
    often = ("2026-05-10", "2026-05-25", "2026-06-02", "2026-06-20")
    checks = _fits(DOSES, _symptom("Upset stomach", *often, medicine="Metformin"), LOGGED_BEFORE, _symptom("Rash", "2026-08-20"))
    assert [check["fits"] for check in checks] == [True, True, True, False, True]
    assert checks[1]["text"] == "First logged after Metformin was started (Apr 2020)"
    checks = _fits([_med("Metformin", "500 mg", "2026-06-01")], _symptom("Hair loss", "2026-03-01", medicine="Metformin"))
    assert not any(check["fits"] for check in checks[:4])
    assert checks[0]["text"] == "Hair loss isn't on the app's short list of side effects of Metformin"


def test_a_log_that_starts_after_the_medicine_cant_say_which_came_first():
    """"Began after the medicine" was ticked for tablets taken since 2020, because the first entry ever was from 2026.
    One lone entry from 2016 doesn't say that anybody was keeping a log in 2020."""
    linked = _symptom("Nausea", "2026-05-25", medicine="Metformin")
    for symptoms in ([linked], [linked, _symptom("Headache", "2016-05-10")]):
        check = _fits(DOSES, *symptoms)[1]
        assert check["fits"] is None and check["short"] == "no log from before"
        assert check["text"] == ("The symptom log holds nothing from the year before Metformin was started (Apr 2020), "
                                 "so it can't say which came first")


@pytest.mark.parametrize("medicine, said", [
    ("Lisinopril", "Swollen lips"), ("Lisinopril", "My face is swelling"), ("Warfarin", "Nosebleeds"), ("Warfarin", "Black stools"),
    ("Warfarin", "Bruises on my arms"), ("Aspirin", "Bruise easily"), ("Aspirin", "Ringing in the ears"), ("Amlodipine", "Swollen ankles"),
    ("Metoprolol", "Slow heartbeat"), ("Prednisone", "High blood sugar"), ("Atorvastatin", "Leg cramps"), ("Ferrous sulfate", "Black stools"),
    ("Furosemide", "Peeing a lot"), ("Levothyroxine", "Racing heart"),
])
def test_everyday_words_are_found_on_the_list_of_side_effects(medicine, said):
    checks = _fits([_med(medicine, start="2026-01-01")], _symptom(said, "2026-05-25", medicine=medicine))
    assert checks[0]["fits"], checks[0]["text"]


def test_the_first_time_a_symptom_was_logged_is_looked_for_in_the_whole_record():
    """Years before the time shown, and not linked to anything: it still was there before the medicine."""
    medicine = [_med("Metformin", "500 mg", "2020-06-01")]
    linked = _symptom("Nausea", "2026-05-25", medicine="Metformin")
    assert _fits(medicine, linked, LOGGED_BEFORE)[1]["fits"]
    check = _fits(medicine, linked, _symptom("nausea", "2019-03-01"))[1]
    assert not check["fits"] and "before Metformin was started, as far as the records say" in check["text"]


def test_more_after_a_higher_dose_counts_what_was_logged_before_it_too():
    linked, later = _symptom("Nausea", "2026-05-25", medicine="Metformin"), _symptom("Rash", "2026-08-20")
    after = _symptom("Nausea", "2026-06-02", "2026-06-12", "2026-06-20")
    assert _fits(DOSES, linked, LOGGED_BEFORE, later, after)[2]["fits"]
    before = _symptom("Nausea", "2026-03-20", "2026-04-02", "2026-04-20", "2026-05-01")
    assert _fits(DOSES, linked, LOGGED_BEFORE, later, before)[2]["fits"] is False


def test_too_few_entries_say_nothing_about_a_higher_dose():
    """One entry after it and none before was "Stronger or more often after the dose went up"."""
    check = _fits(DOSES, _symptom("Nausea", "2026-05-25", medicine="Metformin"), LOGGED_BEFORE, _symptom("Rash", "2026-08-20"))[2]
    assert check["fits"] is None and check["short"] == "too few entries"
    assert check["text"] == "Too few entries around the day the dose went up to compare (May 20, 2026)"


def test_the_time_after_a_higher_dose_is_compared_with_as_much_time_before_it():
    """Twenty days after a higher dose, three months before it always held more entries: "Not stronger or more often"."""
    before = _symptom("Nausea", "2026-03-01", "2026-03-10", "2026-03-20", "2026-04-02")
    recent = _symptom("Headache", "2026-05-10")
    after = _symptom("Nausea", "2026-05-22", "2026-05-28", "2026-06-02", "2026-06-09", medicine="Metformin")
    assert _fits(DOSES, after, before, recent)[2]["fits"]


def test_a_log_that_starts_after_the_higher_dose_shows_nothing_about_it():
    """An empty log isn't a time without the symptom."""
    linked = _symptom("Nausea", "2026-05-25", medicine="Metformin")
    for symptoms in ([linked], [linked, _symptom("Headache", "2026-05-21", "2025-05-10")]):
        check = _fits(DOSES, *symptoms)[2]
        assert check["fits"] is None and check["short"] == "no log from before"
        assert check["text"] == "The symptom log holds nothing from shortly before the dose went up (May 20, 2026)"


def test_no_gene_result_is_denied_that_the_records_may_hold():
    """The sample has an SLC22A1 result, which is about metformin; the app's short list doesn't know that gene."""
    check = _fits(DOSES, _symptom("Nausea", "2026-05-25", medicine="Metformin"),
                  genetics=[{"gene": "SLC22A1", "variant": "rs622342 A/C"}])[3]
    assert check["text"] == "None of your gene results is on the app's list for Metformin" and check["short"] == "none on the app's list"


def test_a_dose_that_depends_on_the_kidneys_is_said_and_not_shown_as_acting_on_them():
    data = _sheet(labs=_lab("eGFR", ("2026-01-10", 92), ("2026-05-10", 84), ("2026-10-10", 78), low=90, high=120, unit="mL/min"),
                  medications=[*DOSES, _med("Gabapentin", "300 mg", "2025-01-15"), _med("Lisinopril", "20 mg", "2021-02-15")])
    card, = data["cards"]
    assert card["medicines"] == ["Lisinopril"]
    assert card["summary"]["lab"][-1] == "The right dose of Metformin and Gabapentin depends on this value."


def test_another_medicine_with_the_same_side_effect_counts_even_without_dates():
    linked = _symptom("Nausea", "2026-05-25", medicine="Metformin")
    for other, when in ((_med("Aspirin", start="2026-01-01"), "taken at the same time"), (_med("Aspirin"), "with no dates in the records")):
        check = _fits(DOSES + [other], linked)[4]
        assert not check["fits"] and check["text"] == f"Also on the list of Aspirin, {when}"
    assert _fits(DOSES + [_med("Aspirin", start="2021-01-01", end="2022-01-01")], linked)[4]["fits"]


@pytest.mark.parametrize("form, matters", [("Intermediate function", True), ("Normal function", False)])
def test_only_a_gene_result_that_is_not_normal_matters(form, matters):
    checks = _fits([_med("Atorvastatin", "40 mg", "2026-01-01")], _symptom("Muscle aches", "2026-05-25", medicine="Atorvastatin"),
                   genetics=[{"gene": "SLCO1B1", "variant": "rs4149056", "phenotype": form}])
    assert checks[3]["fits"] is matters


# What was going on before a result

def test_the_weeks_before_a_result_and_a_question_for_the_doctor():
    data = _sheet(medications=[*DOSES, _med("Prednisone", "40 mg", "2026-06-20", "2026-06-27")],
                  symptoms=[_symptom("Bad cold", "2026-06-18", text="Fever"), _symptom("Rash", "2025-12-30")],
                  diagnoses=[{"name": "Bronchitis", "date_diagnosed": "2026-06-20", "status": "resolved"}],
                  readings=one_axis.readings_of({"vitals_log": [
                      {"timestamp": f"2026-06-2{i}", "vital_type": "blood_glucose", "value": 150 + i, "unit": "mg/dL"} for i in range(3)]}))
    points = data["cards"][0]["points"]
    assert [point["away"] for point in points] == [False, True, True, False]
    around = points[2]["around"]
    assert around["days"] == 90 and [group["title"] for group in around["groups"]] == [
        "Medicines", "Symptoms logged", "From the records", "From the Health Tracker"]
    said = "\n".join(_strings(around["groups"]))
    assert "Metformin changed from 500 mg to 1000 mg" in said and "Bad cold: Jun 18 (moderate). “Fever”" in said
    assert "Blood glucose: 3 readings, 150 to 152 mg/dL" in said and "Rash" not in said
    assert around["question"] == (
        "My HbA1c went from 7.6 to 9 % between Apr 2026 and Jul 2026. In that time: Bronchitis (Jun 2026); Metformin changed "
        "from 500 mg to 1000 mg (May 2026); Prednisone started, 40 mg (Jun 2026); Prednisone stopped (Jun 2026). I logged bad "
        "cold. Could any of this have to do with it?")


@pytest.mark.parametrize("values, words", [
    ((7, 8, 9), "Farther from the range"), ((9, 8, 7), "Closer to the range"), ((5, 5.2, 7), "Moved out of the range"),
    ((7, 6, 5), "Back inside the range"), ((5, 5.1, 5), "Inside the range"), ((4.2, 4.8, 5.4), "Inside the range, rising"),
    ((7, 9, 7), "Outside the range"),
])
def test_the_badge_compares_the_newest_result_with_the_oldest_shown(values, words):
    labs = _lab("HbA1c", *((f"2026-0{i + 1}-10", value) for i, value in enumerate(values)), low=4, high=5.6)
    assert _sheet(labs=labs, medications=DOSES)["cards"][0]["state"]["text"] == words


def test_without_a_range_nothing_is_called_good_or_bad():
    card = _sheet(labs=_lab("HbA1c", ("2026-01-10", 7), ("2026-02-10", 8), ("2026-03-10", 9)))["cards"][0]
    assert card["state"] is card["band"] is None and not any(point["away"] or point["outside"] for point in card["points"])


# How it reads

RECORD = {
    "labs": A1C + _lab("LDL Cholesterol", ("2026-01-10", 150), ("2026-04-10", 160), ("2026-07-10", 171), high=100, unit="mg/dL"),
    "medications": [*DOSES, _med("Atorvastatin", "40 mg", "2026-03-15"), _med("Gabapentin", "300 mg", "2026-02-15"), _med("Sertraline")],
    "symptoms": [_symptom("Nausea", "2026-05-02", "2026-05-25", "2026-06-10", "2026-06-20", medicine="Metformin", strength="high"),
                 _symptom("Muscle aches", "2026-04-25", medicine="Atorvastatin"), _symptom("Fatigue", "2026-06-25")],
}


def test_nothing_reads_as_a_cause_or_a_likelihood():
    doc = Document()
    assert one_axis.add_one_axis(doc, RECORD) == ["HbA1c", "LDL Cholesterol"]
    printed = [p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells]
    said = "\n".join(printed + _strings(one_axis.sheet(RECORD, today=TODAY))).replace("Whether one caused the other, only a doctor can say", "")
    assert not re.search(r"\b(caus\w*|because|due to|likel\w*|probab\w*|confirm\w*|spike|forecast|project\w*)\b", said, re.I)
    assert "Things that happen at the same time don't have to be connected." in said
    assert "Nausea and Metformin" in said and "2 of 5" in said and "? no log from before" in said


def test_the_printout_names_what_it_does_not_draw():
    data = one_axis.sheet(RECORD, today=TODAY)
    assert one_axis.left_out(data) == ["Other medicines at the time: Gabapentin.", "Medicines with no start date in the records: Sertraline."]
    many = {**data, "undated": [f"Medicine {i}" for i in range(9)]}
    assert one_axis.left_out(many)[-1].endswith("Medicine 5 and 3 more.")


def test_a_test_with_a_card_is_not_drawn_a_second_time():
    labs = RECORD["labs"] + _lab("Ferritin", ("2026-01-01", 20), ("2026-02-01", 25), ("2026-03-01", 30), unit="ng/mL")
    doc = Document()
    add_lab_charts(doc, labs, without=["HbA1c", "LDL Cholesterol"])
    said = "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells])
    assert "Ferritin" in said and "HbA1c" not in said and "Every other test" in said


@pytest.mark.parametrize("timeline", [
    {"labs": _lab("HbA1c", ("2026-01-10", 7), ("2026-02-10", 7), ("2026-03-10", 7))},
    {"labs": _lab("Ünit 10³/µL" * 12, ("1998-01-10", -7), ("2012-02-10", 7000000), ("2026-03-10", .0001), unit="10³/µL")},
    {"medications": [_med("Ω-3 fish oil" * 20, "1 capsule", "2026-01-01", "2025-01-01"), _med("Naïve", start="1970-01-01")]},
    {"symptoms": [_symptom("Ache" * 80, *(f"2026-05-{i:02d}" for i in range(1, 29)), medicine="Something never prescribed")]},
    {"notes": [{"note_date": "2026-05-01", "note_type": "er_visit", "summary": "word " * 90}] * 3},
])
def test_any_record_can_be_drawn(timeline):
    data = one_axis.sheet({**RECORD, **timeline}, today=TODAY)
    json.dumps(data)
    assert all(one_axis.draw(data, card).read(4) == b"\x89PNG" for card in data["cards"])
