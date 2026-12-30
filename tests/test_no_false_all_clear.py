"""Nothing the app writes may read as an all-clear when it isn't one (December 30, 2026).

An INR of 6.8 was "expected with Warfarin", a glucose that had fallen from 260 to 48 was
"closer to its range", and warfarin with ibuprofen went unnamed because one start was missing.
"""

from datetime import date

import docx
import pytest

from src.analysis.biomarker_cascades import BiomarkerCascadeEngine
from src.analysis.flag_questions import CRITICAL as CALL_TODAY
from src.analysis.interaction_timeline import InteractionTimelineAnalyzer
from src.analysis.visit_prep import VisitPrepGenerator
from src.models import PatientProfile
from src.report.builder import ReportBuilder
from src.report.one_axis import medicines_of, sheet
from src.report.treatment_response import compare

TODAY = date(2026, 12, 20)
pytestmark = pytest.mark.usefixtures("on_december_30")
WARFARIN = {"name": "Warfarin 5mg", "dosage": "5mg", "start_date": "2026-03-01", "status": "active"}


def lab(name, value, day, unit="", low=None, high=None, flag=None):
    return {"name": name, "value": value, "unit": unit, "test_date": day, "reference_low": low, "reference_high": high,
            "flag": flag}


def inr(*values, flag="High"):
    return [lab("INR", value, day, "", 0.8, 1.1, flag) for day, value in values]


def before_and_now(meds, labs):
    return compare({"medications": meds, "labs": labs}, TODAY)["medicines"][0]


def card(labs, *meds):
    return next(card for card in sheet({"medications": list(meds), "labs": labs}, 0, TODAY)["cards"])


# ── A blood thinner and the INR ─────────────────────────────

@pytest.mark.parametrize("before, now, where", [
    (2.6, 1.4, "below both"), (1.0, 2.4, "within the usual goal and below the one for those heart valves"),
    (2.4, 6.8, "above both")])
def test_an_inr_on_warfarin_is_never_judged_by_the_range_of_people_who_dont_take_it(before, now, where):
    row = before_and_now([WARFARIN], inr(("2026-02-20", before), ("2026-11-30", now)))
    (test,) = row["tests"]
    assert test["text"].startswith(f"{before:g} (Feb 20, 2026) before, {now:g} (Nov 30, 2026) now.")
    assert "loser to" not in test["text"] and "side its" not in test["text"] and "side the" not in test["text"]
    assert ("The usual goal with Warfarin is 2 to 3, with some heart valves 2.5 to 3.5. The newest result is "
            f"{where}. Your own goal is the one your doctor set. The range (0.8 to 1.1) is for people who don't "
            "take it.") in test["text"]
    assert row["question"] == f"My INR was {now:g} (Nov 30, 2026). Is that where it should be for me with Warfarin 5mg?"


def test_the_inr_question_comes_before_what_was_logged_with_warfarin():
    symptoms = [{"symptom_name": "Tiredness", "episodes": [
        {"episode_date": "2026-12-01", "intensity": "high", "linked_medication_id": "Warfarin 5mg"}]}]
    rows = compare({"medications": [WARFARIN], "symptoms": symptoms,
                    "labs": inr(("2026-02-20", 1.0), ("2026-11-30", 6.8))}, TODAY)["medicines"]
    assert rows[0]["question"].startswith("My INR was 6.8 (Nov 30, 2026).")


def test_the_chart_draws_no_band_for_an_inr_on_warfarin_and_marks_what_is_beyond_the_usual_goals():
    shown = card(inr(("2026-01-10", 1.0), ("2026-04-10", 2.5), ("2026-07-10", 3.2), ("2026-09-10", 1.4), ("2026-11-30", 6.8)),
                 WARFARIN)
    assert shown["band"] is None and shown["state"] is None and shown["range"] == ""
    assert shown["unfit"] == "The range doesn't fit with Warfarin"
    # The first one is from before Warfarin: there the lab's own mark counts.
    assert [point["outside"] for point in shown["points"]] == [True, False, False, True, True]
    assert any("The newest result is above both." in line for line in shown["summary"]["lab"])


def test_without_warfarin_on_that_day_the_labs_range_counts():
    stopped = {**WARFARIN, "end_date": "2026-05-01", "status": "discontinued"}
    shown = card(inr(("2026-04-10", 2.5), ("2026-07-10", 1.0), ("2026-11-30", 1.6)), stopped)
    assert shown["band"] and shown["range"] == "0.8 to 1.1" and shown["points"][-1]["outside"]


def test_warfarin_without_a_start_date_counts_as_taken():
    shown = card(inr(("2026-04-10", 2.5), ("2026-07-10", 2.2), ("2026-11-30", 1.4)), {"name": "Coumadin", "status": "active"})
    assert shown["band"] is None and "Coumadin" in shown["unfit"]


def test_the_small_charts_and_the_trends_follow_the_same_rule(tmp_path):
    from docx import Document

    from src.analysis.trajectory import TrajectoryForecaster
    from src.report.lab_charts import add_lab_charts

    timeline = {"medications": [WARFARIN], "labs": inr(("2026-04-10", 2.5), ("2026-07-10", 2.2), ("2026-11-30", 1.4))}
    doc = Document()
    add_lab_charts(doc, timeline["labs"], medicines=medicines_of(timeline))
    text = "\n".join(cell.text for row in doc.tables[0].rows for cell in row.cells)
    assert "The range doesn't fit with Warfarin" in text and "Reference range" not in text and "ypical" not in text
    (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": timeline})["trajectories"]
    assert trend["reference_range"] is None and trend["warnings"] == []
    assert "The newest result is below both." in trend["about"]


def test_a_medicine_can_raise_a_value_and_never_explains_it_away():
    result = BiomarkerCascadeEngine().analyze({"clinical_timeline": {
        "labs": [lab("INR", 6.8, "2026-12-01", "", 0.8, 1.1, "High"), lab("Renin", 9, "2026-12-01", "ng/mL/h", None, None, "High"),
                 lab("ALT", 80, "2026-12-01", "U/L", None, 40, "High"), lab("ALT", 82, "2026-11-01", "U/L", None, 40, "High")],
        "medications": [WARFARIN, {"name": "Lisinopril 20mg"}]}})
    step = next(node for node in result["nodes"] if node["label"] == "Elevated INR")
    assert step["measured"] == ("INR 6.8 on Dec 1, 2026, high. Warfarin raises it on purpose, usually to 2 to 3: "
                                "ask whether yours is where it should be")
    assert result["left_out"] == ["Renin 9 ng/mL/h on Dec 1, 2026 (Lisinopril can raise it)"]
    assert "expected" not in str(result)


# ── A newest result that isn't a plain number ───────────────

POTASSIUM = [lab("Potassium", value, day, "mmol/L", 3.5, 5.1, "Normal") for value, day in (
    (4.1, "2026-02-01"), (4.3, "2026-04-01"), (4.2, "2026-06-01"))]
CRITICAL = {**lab("Potassium", None, "2026-12-15", "mmol/L", 3.5, 5.1, "Critical High"), "value_text": ">8.0"}
SAID = "The newest result is >8.0 mmol/L (Dec 15, 2026), marked Critical High in the records. "
SAID += "It isn't an exact number, so it can't be drawn or compared."


def test_the_result_before_it_is_never_called_the_newest():
    """Potassium of ">8.0", marked critical, was left out for its sign: "The newest result is inside the range"."""
    shown = card([*POTASSIUM, CRITICAL])
    assert shown["state"] == {"text": "Newest: >8.0 mmol/L", "kind": "bad"}
    assert shown["summary"]["lab"][0] == SAID and "inside the" not in " ".join(shown["summary"]["lab"])
    plain = card(POTASSIUM)
    assert plain["state"]["kind"] == "good" and "The newest result is inside the range" in " ".join(plain["summary"]["lab"])


def test_the_trend_and_the_small_chart_say_so_too():
    from docx import Document

    from src.analysis.trajectory import TrajectoryForecaster
    from src.report.lab_charts import add_lab_charts, series

    rising = [lab("Potassium", value, day, "mmol/L", 3.5, 5.1, "Normal") for value, day in (
        (3.6, "2025-02-01"), (4.1, "2025-10-01"), (4.6, "2026-06-01"))]
    for labs in ([*POTASSIUM, CRITICAL], [*rising, CRITICAL]):
        (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": labs}})["trajectories"]
        assert trend["about"].startswith(SAID) and not trend["ahead"] and trend["warnings"] == [], trend["about"]
        assert trend["question"] == ("My Potassium was >8.0 mmol/L on December 15, 2026. What does that mean for me, and what should we do about it?")
    doc = Document()
    calm = [lab("Sodium", value, day, "mmol/L", 135, 145) for value, day in ((139, "2026-02-01"), (150, "2026-04-01"), (140, "2026-06-01"))]
    add_lab_charts(doc, [*POTASSIUM, CRITICAL, *calm])
    assert SAID in doc.tables[0].rows[0].cells[0].text
    assert [item["name"] for item in series([*POTASSIUM, CRITICAL, *calm])] == ["Potassium", "Sodium"]


def test_before_and_now_says_so_too():
    lisinopril = {"name": "Lisinopril 10mg", "start_date": "2026-05-01", "status": "active"}
    row = before_and_now([lisinopril], [*POTASSIUM, CRITICAL])
    text = next(test["text"] for test in row["tests"] if test["name"] == "Potassium")
    assert text == f"4.3 mmol/L (Apr 1, 2026) before, in between 4.2. {SAID} {CALL_TODAY}"
    assert row["question"] == ("My Potassium was >8.0 mmol/L (Dec 15, 2026), marked Critical High in the records. "
                               "Is that where we want it with Lisinopril 10mg?")


@pytest.mark.parametrize("name, unit, values, low, high, newest, flag", [
    ("Platelets", "K/uL", (210, 220, 215), 150, 400, "<10", "Critical Low"),
    ("Glucose", "mg/dL", (92, 95, 90), 70, 99, ">600", "Critical High"),
    ("eGFR", "mL/min", (72, 75, 70), 60, None, "<15", "Low")])
def test_no_result_beyond_what_a_lab_can_measure_reads_as_inside_the_range(name, unit, values, low, high, newest, flag):
    labs = [lab(name, value, f"2026-0{month}-01", unit, low, high) for month, value in zip((2, 4, 6), values)]
    shown = card([*labs, {**lab(name, None, "2026-12-01", unit, low, high, flag), "value_text": newest}])
    assert shown["state"]["kind"] == "bad" and f"The newest result is {newest} {unit}" in shown["summary"]["lab"][0]


EGFR = [lab("eGFR", value, day, "mL/min", 60, None) for value, day in (
    (72, "2026-02-01"), (75, "2026-04-01"), (70, "2026-06-01"))]


@pytest.mark.parametrize("value, flag, low, high, kind, where", [
    (">60", "Normal", 60, None, "good", ", inside the typical range (60 mL/min or more)"),
    (">60", None, 90, None, "watch", ""),
    ("<30", None, 60, None, "bad", ", below the typical range (60 mL/min or more)"),
    ("Trace", None, 60, None, "watch", "")])
def test_a_newest_result_with_a_sign_is_judged_only_as_far_as_the_sign_tells(value, flag, low, high, kind, where):
    shown = card([*EGFR, {**lab("eGFR", None, "2026-12-01", "mL/min", low, high, flag), "value_text": value}])
    assert shown["state"]["kind"] == kind and shown["state"]["text"].startswith(f"Newest: {value}")
    assert shown["summary"]["lab"][0].endswith(f" (Dec 1, 2026){where}. It isn't an exact number, so it can't be drawn or compared.")


def test_an_older_result_in_words_is_no_news():
    older = card([{**lab("eGFR", None, "2026-01-01", "mL/min", 60, None, "Normal"), "value_text": ">60"}, *EGFR])
    assert older["state"]["text"] == "Inside the range"


def test_a_marked_result_without_its_value_is_named_too():
    shown = card([*POTASSIUM, lab("Potassium", None, "2026-12-15", "mmol/L", 3.5, 5.1, "High")])
    assert shown["state"] == {"text": "Newest: value not recorded", "kind": "bad"}
    assert shown["summary"]["lab"][0] == ("The newest result (Dec 15, 2026) has no value in the records, only the mark High.")


def test_a_test_with_only_words_in_this_time_is_not_called_unmeasured():
    """An eGFR in numbers in 2018 and ">60" ever since: "Tests not measured in this time: eGFR"."""
    from src.report.one_axis import left_out, sheet

    old = [{**entry, "test_date": entry["test_date"].replace("2026", "2018")} for entry in EGFR]
    labs = [*old, {**lab("eGFR", None, "2026-12-01", "mL/min", 60, None, "Normal"), "value_text": ">60"}, *POTASSIUM]
    said = left_out(sheet({"labs": labs, "medications": [WARFARIN]}, 2, TODAY))
    assert "Tests with no exact number in this time: eGFR (newest >60 mL/min, Dec 1, 2026)." in said
    assert not any("not measured" in line for line in said)


def test_the_dashboard_line_names_the_newest_result_too():
    from src.ui.app import _get_lab_trends

    (points,) = _get_lab_trends([*POTASSIUM, CRITICAL]).values()
    assert [point["value"] for point in points] == [4.1, 4.3, 4.2]
    assert points[-1]["newer"] == {"text": ">8.0 mmol/L", "date": "2026-12-15"}
    (points,) = _get_lab_trends(POTASSIUM).values()
    assert not any("newer" in point for point in points)


def test_the_newest_inr_with_a_sign_counts_on_the_chart_and_in_the_trend():
    from src.analysis.trajectory import TrajectoryForecaster

    labs = [*inr(("2026-04-10", 2.5), ("2026-07-10", 2.2), ("2026-11-30", 2.4)),
            {**lab("INR", None, "2026-12-10", "", 0.8, 1.1, "Critical High"), "value_text": ">8.0"}]
    shown = card(labs, WARFARIN)
    assert shown["state"] == {"text": "Newest: >8.0", "kind": "bad"}
    assert "The newest result is above both." in " ".join(shown["summary"]["lab"])
    (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": labs, "medications": [WARFARIN]}})["trajectories"]
    assert trend["question"].startswith("My INR was >8.0 on December 10, 2026.") and trend["newest"] == ">8.0"


def test_a_clotting_time_on_warfarin_is_never_inside_a_range_for_people_who_dont_take_it():
    """12.4 sec is normal for somebody without warfarin and no protection at all for somebody with it."""
    from src.analysis.flag_questions import lab_flags
    from src.analysis.trajectory import TrajectoryForecaster

    labs = [lab("PT/INR", value, day, "sec", 11, 13.5, flag) for value, day, flag in (
        (24.4, "2026-04-10", "High"), (18.0, "2026-07-10", "High"), (12.4, "2026-11-30", "Normal"))]
    shown = card(labs, WARFARIN)
    assert shown["unfit"] and shown["state"] is None and not any(point["outside"] for point in shown["points"])
    said = ("Warfarin raises this on purpose. The range (11 to 13.5 sec) is for people who don't take it. "
            "The INR says whether the dose is right, and your goal is the one your doctor set.")
    assert said in shown["summary"]["lab"]
    (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": labs, "medications": [WARFARIN]}})["trajectories"]
    assert not trend["ahead"] and trend["warnings"] == [] and trend["question"].endswith("Is that where it should be for me?")
    (found,) = lab_flags({"labs": labs[:1], "medications": [WARFARIN]}, [])
    assert found["title"] == "PT/INR 24.4 sec with Warfarin" and found["severity_label"] == "Has its own goal"
    assert found["description"].endswith(said)
    # Without warfarin it is a test like any other
    assert card(labs)["state"]["text"] == "Back inside the range"


@pytest.mark.parametrize("low, high, medicine", [
    (0.8, 1.1, {**WARFARIN, "end_date": "2026-06-01", "status": "discontinued"}),  # falls because it was stopped
    (2.0, 3.0, WARFARIN)])                                                         # the lab prints the goal
def test_no_line_foretells_what_a_dose_decides(low, high, medicine):
    from src.analysis.trajectory import TrajectoryForecaster

    labs = [lab("INR", value, day, "", low, high) for value, day in ((3.0, "2025-04-10"), (2.4, "2026-03-10"), (1.0, "2026-11-30"))]
    (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": labs, "medications": [medicine]}})["trajectories"]
    assert trend["trend"]["direction"] == "falling" and not trend["ahead"] and trend["warnings"] == []


def test_a_blood_ph_that_fell_has_not_hardly_changed():
    """From 7.41 to 7.18 is little on paper and an emergency in the body: "Hardly changed"."""
    from src.analysis.trajectory import TrajectoryForecaster

    labs = [lab("pH, arterial", value, day) for value, day in ((7.41, "2026-10-01"), (7.32, "2026-11-01"), (7.18, "2026-12-01"))]
    (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": labs}})["trajectories"]
    assert trend["trend"]["direction"] == "falling" and trend["about"].startswith("Falling from 7.41 to 7.18")


# ── Names and denials ───────────────────────────────────────

@pytest.mark.parametrize("name", ["eGFR Non-African American", "eGFR If NonAfricn Am", "Glomerular Filtration Rate, Estimated"])
def test_the_older_names_of_the_egfr_are_kidney_values_too(name):
    """"The records hold no eGFR or creatinine", beside an eGFR of 28."""
    row = before_and_now([METFORMIN], [lab(name, 28, "2026-12-01", "mL/min", 60, None, "Low")])
    assert f"{name}: 28 mL/min (Dec 1, 2026)" in row["kidneys"] and "still the right dose" in row["question"]


@pytest.mark.parametrize("name, value", [("eGFR", "<15"), ("Creatinine", ">4.0")])
def test_a_kidney_value_beyond_measure_is_a_reason_to_ask_without_a_mark_too(name, value):
    row = before_and_now([METFORMIN], [lab(name, value, "2026-12-01")])
    assert f"My {name} was {value}" in row["question"] and "still the right dose" in row["question"]


def test_a_blood_thinner_and_a_pain_reliever_by_their_brand_names():
    from src.analysis.interaction_timeline import medicine_pairs

    pairs = medicine_pairs({"medications": [{"name": "Jantoven", "status": "active"}, {"name": "Motrin IB", "status": "active"}]}, {})
    assert [pair["interaction"]["severity"] for pair in pairs] == ["critical"]


@pytest.mark.parametrize("brand, substance", [
    ("Toprol XL 50 mg", "metoprolol"), ("Glucophage XR", "metformin"), ("Toprol-XL", "metoprolol")])
def test_a_brand_that_works_longer_is_the_same_medicine(brand, substance):
    (medicine,) = medicines_of({"medications": [{"name": brand, "status": "active"}]})
    assert substance in medicine["known_as"]


def test_a_brand_with_a_second_medicine_in_it_stays_apart():
    from src.standardization.rxnorm_db import generic_name

    assert generic_name("Tylenol PM") == generic_name("Claritin-D") == generic_name("Calcium") == ""


def test_no_hospital_stay_is_no_hospital_stay():
    from src.report.one_axis import is_hospital

    assert not is_hospital({"summary": "Patient has no recent hospitalizations or emergency visits."})
    assert not is_hospital({"summary": "Father was hospitalized for a stroke."})
    for told in ({"summary": "Hospitalized for pneumonia, discharged after three days."}, {"summary": "Seen in the emergency room."},
                 {"note_type": "discharge_summary", "summary": "Stable."}, {"summary": "Admitted for observation."}):
        assert is_hospital(told), told


# ── The newest kidney value counts ──────────────────────────

METFORMIN = {"name": "Metformin", "dosage": "1000mg", "start_date": "2018-01-01", "status": "active"}


def test_an_old_egfr_does_not_hide_a_new_creatinine():
    row = before_and_now([METFORMIN], [lab("eGFR", 72, "2019-03-01", "mL/min", 60, None),
                                       lab("Creatinine", 2.6, "2026-12-01", "mg/dL", 0.6, 1.3, "High")])
    assert "Creatinine: 2.6 mg/dL (Dec 1, 2026)" in row["kidneys"] and "2019" not in row["kidneys"]
    assert row["question"] == "My Creatinine was 2.6 mg/dL (Dec 1, 2026), above its range. Is Metformin 1000mg still the right dose for me?"


def test_of_one_day_the_egfr_counts():
    row = before_and_now([METFORMIN], [lab("eGFR", 72, "2026-12-01", "mL/min", 60, None),
                                       lab("Creatinine", 1.1, "2026-12-01", "mg/dL", 0.6, 1.3)])
    assert "eGFR: 72 mL/min (Dec 1, 2026)" in row["kidneys"] and "Creatinine" not in row["kidneys"]


def test_a_new_creatinine_beyond_measure_counts_before_an_older_number():
    row = before_and_now([METFORMIN], [lab("Creatinine", 1.1, "2019-03-01", "mg/dL", 0.6, 1.3),
                                       {**lab("Creatinine", None, "2026-12-01", "mg/dL", 0.6, 1.3, "Critical High"), "value_text": ">15.0"}])
    assert "Creatinine: >15.0 mg/dL (Dec 1, 2026), marked Critical High in the records." in row["kidneys"]
    assert "in the records" in row["question"] and "still the right dose" in row["question"]


# ── Past the other end of the range ─────────────────────────

@pytest.mark.parametrize("name, before, now, low, high, said, state", [
    ("Glucose", 260, 48, 70, 99, "Was above its range (70 to 99), is now below it.", "From above to below the range"),
    ("TSH", 9.8, 0.01, 0.4, 4.0, "Was above its range (0.4 to 4), is now below it.", "From above to below the range"),
    ("Potassium", 3.0, 5.6, 3.5, 5.1, "Was below its range (3.5 to 5.1), is now above it.", "From below to above the range"),
])
def test_a_result_that_shot_past_its_range_is_not_closer_to_it(name, before, now, low, high, said, state):
    medicine = {"Glucose": "Glipizide", "TSH": "Levothyroxine", "Potassium": "Lisinopril"}[name]
    labs = [lab(name, before, "2026-02-20", "", low, high), lab(name, now, "2026-11-30", "", low, high)]
    med = {"name": medicine, "start_date": "2026-03-01", "status": "active"}
    assert before_and_now([med], labs)["tests"][0]["text"].endswith(said)
    between = lab(name, (low + high) / 2, "2026-06-01", "", low, high)
    assert card([*labs, between], med)["state"] == {"text": state, "kind": "bad"}


def test_a_treated_value_out_of_range_is_asked_about_as_a_goal():
    labs = [lab("HbA1c", 9.1, "2026-02-20", "%", 4, 5.6), lab("HbA1c", 7.0, "2026-11-30", "%", 4, 5.6)]
    metformin = {"name": "Metformin", "dosage": "1000mg", "start_date": "2026-03-01", "status": "active"}
    assert before_and_now([metformin], labs)["question"] == (
        "My HbA1c was 7 % (Nov 30, 2026), above the typical range. Is that where we want it with Metformin 1000mg?")


# ── Two medicines that shouldn't meet ───────────────────────

def pairs(*meds, saved=(), genes=()):
    return InteractionTimelineAnalyzer().analyze(list(meds), list(saved), [], list(genes))["overlap_zones"]


def med(name, start=None, end=None, status="active", **more):
    return {"name": name, "start_date": start, "end_date": end, "status": status, **more}


@pytest.mark.parametrize("first, other", [
    (med("Warfarin", "2025-01-01"), med("Ibuprofen")), (med("Warfarin"), med("Ibuprofen")),
    (med("Warfarin"), med("Ibuprofen", status="prn")), (med("Warfarin", "2027-01-01"), med("Ibuprofen", "2026-01-01")),
    (med("Coumadin 5 mg"), med("Advil 200 mg tablets", "2026-01-01")),
    (med("Blood thinner", generic_name="warfarin"), med("Ibuprofen")),
])
def test_two_medicines_on_the_list_are_named_together_without_their_dates(first, other):
    (pair,) = pairs(first, other)
    assert (pair["med_a"], pair["med_b"]) == (first["name"], other["name"])
    assert pair["is_active"] and pair["overlap_start"] is None and "bleeding" in pair["interaction"]["description"]


def test_a_medicine_stopped_on_an_unknown_day_isnt_said_to_be_taken_with_another():
    assert pairs(med("Warfarin", status="discontinued"), med("Ibuprofen", "2026-01-01")) == []
    assert pairs(med("Warfarin", None, "2025-01-01", "discontinued"), med("Ibuprofen")) == []


def test_a_pair_is_named_once_however_often_the_records_list_it():
    assert len(pairs(med("Warfarin"), med("Warfarin", "2025-01-01"), med("Ibuprofen"), med("Ibuprofen"))) == 1


def test_iron_is_no_spironolactone():
    """"iron" stands inside "spironolactone": a warning about potassium for everybody who takes iron with lisinopril."""
    assert pairs(med("Lisinopril", "2025-01-01"), med("Iron", "2025-01-01")) == []
    assert len(pairs(med("Lisinopril", "2025-01-01"), med("Spironolactone 25 mg", "2025-01-01"))) == 1


@pytest.mark.parametrize("label", ["info", "unknown", "N/A", "", None, "see pharmacist"])
def test_a_pair_nobody_rated_gets_no_rating(label):
    (pair,) = pairs(med("Omeprazole", "2025-01-01"), med("Vitamin B12", "2025-01-01"), saved=[
        {"drug_a": "Omeprazole", "drug_b": "Vitamin B12", "severity": label, "description": "Long use can lower B12."}])
    assert pair["interaction"]["severity"] == "unrated"


# ── What the printout says when there is little to say ──────

PAGE = {"source_file": "list.pdf", "source_page": 1}


@pytest.fixture
def printed(tmp_path):
    def lines(analysis=None, **timeline):
        for field in ("medications", "labs", "diagnoses", "imaging", "genetics"):
            timeline[field] = [{"provenance": PAGE, **entry} for entry in timeline.get(field, [])]
        path = tmp_path / "report.docx"
        ReportBuilder().generate(PatientProfile.model_validate(
            {"clinical_timeline": timeline, "analysis": analysis or {}}), path)
        return [paragraph.text for paragraph in docx.Document(path).paragraphs]
    return lines


BOTH = [med("Warfarin 5 mg", "2025-01-01"), med("Ibuprofen 400 mg")]


def test_the_printout_names_a_pair_whose_dates_are_missing(printed):
    said = printed(medications=BOTH)
    at = said.index("Warfarin 5 mg + Ibuprofen 400 mg (critical severity)")
    assert "Both are on your list of medicines. The records don't say since when you take them together." in said[at:at + 5]
    assert ("Ask your doctor: Warfarin 5 mg and Ibuprofen 400 mg are both on my list of medicines. Should I take them "
            "together, and is there anything we should watch for?") in said[at:at + 6]
    assert "Ask your doctor or pharmacist about this pair soon. Don't stop a medicine on your own." in said[at:at + 6]


def test_a_list_without_flags_is_no_all_clear(printed):
    for medicines, more in ((BOTH, True), ([], False)):
        said = printed(medications=medicines)
        assert not [line for line in said if "No significant patterns or flags" in line]
        (line,) = [line for line in said if line.startswith("The app's analysis has put nothing in this section.")]
        assert "That is no all-clear: it may not have run, and it can miss things." in line
        assert ("Section 7c names pairs of your medicines to ask about." in line) is more


def test_a_report_with_questions_doesnt_say_it_has_none(printed):
    said = printed(medications=BOTH)
    last = said[said.index("9. Questions for Your Doctor") + 1]
    assert last == "The questions stand with the findings above, each after “Ask your doctor”."
    said = printed()
    last = said[said.index("9. Questions for Your Doctor") + 1]
    assert last == "The app has no question from these records. That doesn't mean there is nothing to ask."


def test_the_methods_dont_claim_that_every_step_ran(printed):
    said = "\n".join(printed())
    assert "was generated using a 6-pass analysis pipeline" not in said
    assert "Which of them ran depends on the computer, the internet connection and the settings." in said


def test_a_symptom_nobody_rated_isnt_moderate(printed):
    said = printed(symptoms=[{"symptom_name": "Cough", "episodes": [{"episode_date": "2026-12-01"}]}])
    assert "Cough (Other): once, Dec 1, 2026" in said


def test_visit_prep_asks_about_a_pair_taken_now_and_not_about_one_from_the_past(monkeypatch):
    prep = VisitPrepGenerator()
    timeline = {"medications": BOTH}
    (asked,) = [row["question"] for row in prep._questions_to_ask({}, timeline) if row["source"] == "interaction"]
    assert asked.startswith("Warfarin 5 mg and Ibuprofen 400 mg are both on my list of medicines.")
    listed = prep._medication_review(timeline, {})
    assert [row["interactions"][0]["drugs"] for row in listed] == ["Warfarin 5 mg + Ibuprofen 400 mg"] * 2
    past = {"medications": [med("Warfarin", "2015-01-01", "2016-01-01", "discontinued"), med("Ibuprofen", "2015-02-01")]}
    saved = {"drug_interactions": [{"drug_a": "Warfarin", "drug_b": "Ibuprofen", "severity": "high", "description": "x"}]}
    assert not [row for row in prep._questions_to_ask(saved, past) if row["source"] == "interaction"]
    gene = {"drug_interactions": [{"drug_a": "Warfarin", "gene": "CYP2C9", "severity": "high", "description": "Lower dose"}]}
    (asked,) = [row["question"] for row in prep._questions_to_ask(gene, {"medications": BOTH[:1]}) if row["source"] == "interaction"]
    assert asked == "I take Warfarin, and my records hold a CYP2C9 gene result. Is it still the right medicine and dose for me?"
