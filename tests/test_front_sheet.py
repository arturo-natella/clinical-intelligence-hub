from datetime import date, timedelta
import io
from pathlib import Path
import pytest
from docx import Document
from docx.oxml.ns import qn
from src.analysis import since_last_visit as slv
from src.ui import app as ui

TODAY = date(2025, 12, 12)

def _timeline():
    return ui._build_demo_profile()["clinical_timeline"]

def test_the_sheet_starts_at_the_newest_visit_on_file():
    start = slv.suggest_start(_timeline(), TODAY)
    physical = [p for p in _timeline()["procedures"] if p["procedure_date"] == "2025-12-01"][0]
    assert start == {"day": "2025-12-01", "from": "visit", "provider": physical["provider"]}

def test_without_a_visit_it_starts_at_the_lab_day_before_the_newest():
    timeline = {"labs": [{"name": "Iron", "value": 50, "test_date": d} for d in ("2025-03-01", "2025-06-01", "2025-09-01")]}
    assert slv.suggest_start(timeline, TODAY) == {"day": "2025-06-01", "from": "lab", "provider": None}

def test_with_nothing_dated_it_starts_90_days_back():
    assert slv.suggest_start({}, TODAY) == {"day": "2025-09-13", "from": "default", "provider": None}

def test_a_chosen_day_is_used_unless_it_is_malformed_or_ahead():
    assert slv.suggest_start(_timeline(), TODAY, "2025-09-01")["from"] == "chosen"
    for bad in ("soon", "2025-13-40", "2026-01-01", ""):
        assert slv.suggest_start(_timeline(), TODAY, bad)["day"] == "2025-12-01"

def test_the_day_list_has_the_newest_visit_of_each_provider():
    days = slv.visit_days(_timeline())
    assert [d["day"] for d in days] == sorted((d["day"] for d in days), reverse=True)
    assert len({d["provider"] for d in days}) == len(days)

def test_the_newest_record_is_the_latest_day_not_after_today():
    assert slv.newest_record_day(_timeline()) == "2025-12-01"

def test_a_visit_after_today_is_ignored_and_the_providers_earlier_one_counts():
    timeline = {"procedures": [{"procedure_date": d, "provider": "Dr. A"} for d in ("2025-10-01", "2026-03-01")]}
    assert slv.suggest_start(timeline, TODAY) == {"day": "2025-10-01", "from": "visit", "provider": "Dr. A"}

def test_only_visit_and_provider_notes_count_as_visits():
    timeline = {"notes": [
        {"note_type": "provider_note", "note_date": date(2025, 8, 1), "provider": "Dr. A"},
        {"note_type": "visit_summary", "note_date": "2025-07-01"},
        {"note_type": "patient_log", "note_date": "2025-11-01"},
    ]}
    assert slv.visit_days(timeline) == [
        {"day": "2025-08-01", "provider": "Dr. A"}, {"day": "2025-07-01", "provider": None}]

def test_the_sheet_can_be_built_for_a_fixed_day():
    day = date(2025, 6, 30)
    assert slv.newest_record_day(_timeline(), day) <= "2025-06-30"
    assert all(d["day"] <= "2025-06-30" for d in slv.visit_days(_timeline(), day))
    assert slv.suggest_start(_timeline(), day)["day"] != "2025-12-01"

def _lab(name, value, day, low=None, high=None, unit="mg/dL", flag=""):
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": day,
            "reference_low": low, "reference_high": high}

def _names(lines):
    return [line["name"] for line in lines]

def test_the_sample_patients_results_sort_into_the_three_lists():
    found = slv.lab_changes(_timeline()["labs"], "2025-09-01")
    assert {"eGFR", "CRP (hs)", "Total Cholesterol"} == set(_names(found["moved_away"]))
    assert {"LDL Cholesterol", "Triglycerides", "HDL Cholesterol", "Blood Pressure (Systolic)"} == set(_names(found["moved_toward"]))
    # The range stored with these is the app's own, so nothing says the record printed it.
    assert {"HbA1c", "Fasting Glucose", "BUN", "TSH", "ALT", "AST", "Platelets", "Vitamin D"} == set(_names(found["app_range"]))
    assert _names(found["inside_moving"]) == ["Creatinine"]
    assert [v["value"] for v in found["inside_moving"][0]["values"]] == ["0.9", "1", "1.1"]

def test_a_run_is_told_in_measured_values():
    lines = {l["name"]: l for l in slv.lab_changes(_timeline()["labs"], "2025-09-01")["moved_away"]}
    assert lines["eGFR"]["run"] == {"direction": "lower", "values": ["92", "88", "82", "78"]}
    assert lines["eGFR"]["before"]["value"] == "82" and lines["eGFR"]["now"]["value"] == "78"
    assert lines["CRP (hs)"]["run"] is None and lines["CRP (hs)"]["first_on_file"] is True

def test_a_test_with_no_result_since_the_day_is_left_out():
    labs = [_lab("Iron", 30, "2025-01-01", 50, 150), _lab("Iron", 20, "2025-02-01", 50, 150)]
    assert not any(slv.lab_changes(labs, "2025-06-01").values())

def test_outside_and_unchanged_stays_on_the_sheet():
    labs = [_lab("Iron", 30, "2025-01-01", 50, 150), _lab("Iron", 30, "2025-07-01", 50, 150)]
    assert _names(slv.lab_changes(labs, "2025-06-01")["unchanged_outside"]) == ["Iron"]

def test_a_result_without_a_number_or_a_range_is_listed_as_written():
    labs = [_lab("Culture", "Positive", "2025-07-01", flag="A"), _lab("Zinc", 80, "2025-07-01")]
    listed = slv.lab_changes(labs, "2025-06-01")["not_sorted"]
    assert _names(listed) == ["Culture", "Zinc"] and listed[0]["flagged"] is True

def test_results_in_different_units_are_never_compared():
    labs = [_lab("Glucose", 5.5, "2025-01-01", 3.9, 5.6, unit="mmol/L"), _lab("Glucose", 156, "2025-07-01", 70, 99)]
    line = slv.lab_changes(labs, "2025-06-01")["moved_away"][0]
    assert line["before"] is None and line["first_on_file"] is False

def test_each_result_is_measured_against_its_own_range():
    labs = [_lab("TSH", 4.2, "2025-01-01", 0.5, 4.0, unit="mIU/L"), _lab("TSH", 4.2, "2025-07-01", 0.4, 4.5, unit="mIU/L")]
    assert _names(slv.lab_changes(labs, "2025-06-01")["moved_toward"]) == ["TSH"]

def test_a_line_carries_the_range_and_page_of_the_newest_result():
    newest = _lab("Iron", 30, "2025-07-01", 50)
    newest["provenance"] = {"source_file": "panel.pdf", "source_page": 2}
    line = slv.lab_changes([newest], "2025-06-01")["moved_away"][0]
    assert line["range"] == "50 mg/dL or more" and line["source"] == {"file": "panel.pdf", "page": 2}

def test_a_result_without_a_plain_date_is_never_now_or_before():
    labs = [_lab("Iron", 10, "March 3, 2025", 50, 150), _lab("Iron", 20, None, 50, 150),
            _lab("Iron", 30, "2025-07-01", 50, 150)]
    line = slv.lab_changes(labs, "2025-06-01")["moved_away"][0]
    assert line["now"]["value"] == "30" and line["before"] is None and line["first_on_file"] is False

@pytest.mark.parametrize("flag", ["", "H"])
def test_a_before_that_cannot_be_measured_is_not_compared(flag):
    labs = [_lab("Glucose", 200, "2025-01-01", flag=flag), _lab("Glucose", 150, "2025-07-01", 70, 99)]
    line = slv.lab_changes(labs, "2025-06-01")["moved_away"][0]
    assert line["compared"] is False and line["first_on_file"] is False
    assert line["before"]["value"] == "200"

def test_a_flagged_before_still_counts_as_outside_for_a_result_now_inside():
    labs = [_lab("Glucose", "Positive", "2025-01-01", flag="A"), _lab("Glucose", 80, "2025-07-01", 70, 99)]
    assert slv.lab_changes(labs, "2025-06-01")["moved_toward"][0]["compared"] is True

def test_the_sample_patients_lines_are_all_compared():
    found = slv.lab_changes(_timeline()["labs"], "2025-09-01")
    lines = found["moved_away"] + found["moved_toward"] + found["unchanged_outside"]
    assert lines and all(line["compared"] is True for line in lines)

def test_a_result_stored_twice_counts_once():
    labs = [_lab("Iron", 30, "2025-01-01", 50, 150)] + [_lab("Iron", 20, "2025-07-01", 50, 150) for _ in range(2)]
    found = slv.lab_changes(labs, "2025-06-01")
    assert not found["unchanged_outside"]
    line = found["moved_away"][0]
    assert line["before"]["value"] == "30" and line["now"]["value"] == "20"

def test_a_run_still_counts_when_its_newest_result_is_stored_twice():
    labs = [_lab("Iron", value, day, 50, 150)
            for value, day in ((40, "2025-01-01"), (30, "2025-04-01"), (20, "2025-07-01"), (20, "2025-07-01"))]
    line = slv.lab_changes(labs, "2025-06-01")["moved_away"][0]
    assert line["run"] == {"direction": "lower", "values": ["40", "30", "20"]}

def test_a_result_dated_after_today_is_not_now():
    labs = [_lab("Iron", 30, "2025-07-01", 50, 150), _lab("Iron", 20, "2026-03-01", 50, 150)]
    assert slv.lab_changes(labs, "2025-06-01", TODAY)["moved_away"][0]["now"]["value"] == "30"

def _both_orders(earlier, same_day):
    return [slv.lab_changes(earlier + pair, "2025-06-01", TODAY) for pair in (same_day, same_day[::-1])]

def test_two_values_on_one_day_are_not_compared_with_each_other():
    first, second = _both_orders([], [_lab("Iron", v, "2025-07-01", 70, 100) for v in (150, 80)])
    assert first == second
    line = first["moved_away"][0]
    assert line["now"]["value"] == "150" and line["first_on_file"] is True
    assert line["also_that_day"] == ["80"]

def test_before_is_from_an_earlier_day_in_either_stored_order():
    for found in _both_orders([_lab("Iron", 90, "2025-01-01", 70, 100)],
                              [_lab("Iron", v, "2025-07-01", 70, 100) for v in (150, 80)]):
        line = found["moved_away"][0]
        assert line["before"]["value"] == "90" and line["now"]["value"] == "150"

def test_a_run_steps_from_day_to_day():
    earlier = [_lab("Iron", 40, "2025-01-01", 50, 150), _lab("Iron", 30, "2025-04-01", 50, 150)]
    for found in _both_orders(earlier, [_lab("Iron", v, "2025-07-01", 50, 150) for v in (20, 25)]):
        assert found["moved_away"][0]["run"] == {"direction": "lower", "values": ["40", "30", "20"]}

@pytest.mark.parametrize("low, high, values", [(50, 150, (40, 30, 20)), (0.7, 1.3, (1.0, 1.1, 1.2))])
def test_nothing_steps_between_two_results_of_one_day(low, high, values):
    first, second, third = (_lab("Iron", v, "2025-07-01", low, high) for v in values)
    first["test_date"] = "2025-01-01"
    for found in _both_orders([first], [second, third]):
        assert not found["inside_moving"]
        assert all(line["run"] is None for line in found["moved_away"])

def test_the_copy_that_can_be_measured_is_kept():
    ranged, bare = _lab("Iron", 150, "2025-07-01", 70, 100), _lab("Iron", 150, "2025-07-01")
    for found in _both_orders([], [ranged, bare]):
        assert _names(found["moved_away"]) == ["Iron"] and not found["not_sorted"]

def test_among_measurable_copies_the_one_with_a_source_is_kept():
    plain, sourced = (_lab("Iron", 150, "2025-07-01", 70, 100) for _ in range(2))
    sourced["provenance"] = {"source_file": "panel.pdf", "source_page": 2}
    for found in _both_orders([], [plain, sourced]):
        assert found["moved_away"][0]["source"] == {"file": "panel.pdf", "page": 2}

def test_a_flag_is_not_dropped_with_the_copy_that_loses():
    ranged, flagged = _lab("Iron", 85, "2025-07-01", 70, 100), _lab("Iron", 85, "2025-07-01", flag="H")
    for found in _both_orders([], [ranged, flagged]):
        assert not found["moved_away"] and _names(found["not_sorted"]) == ["Iron"]
        assert found["not_sorted"][0]["why"] == "flagged_inside"
        assert found["not_sorted"][0]["range"] == "70 to 100 mg/dL"
    assert ranged["flag"] == ""

def test_a_result_that_can_be_measured_stands_for_its_day():
    pair = [_lab("Iron", 80, "2025-07-01", 70, 100), _lab("Iron", 95, "2025-07-01")]
    for found in _both_orders([_lab("Iron", 60, "2025-01-01", 70, 100)], pair):
        line = found["moved_toward"][0]
        assert line["now"]["value"] == "80" and line["also_that_day"] == ["95"]
        assert not found["not_sorted"]

def test_two_results_without_numbers_give_one_line_in_either_order():
    first, second = _both_orders([], [_lab("Culture", v, "2025-07-01") for v in ("Positive", "Negative")])
    assert first == second and _names(first["not_sorted"]) == ["Culture"]

def test_the_sample_patient_has_no_medicine_change_since_september():
    found = slv.medicine_changes(_timeline()["medications"], "2025-09-01")
    assert found["changes"] == [] and found["active"] == 9 and found["prescribers"] == 4
    assert found["newest_on_file"] == {"name": "Vitamin D3", "what": "started", "day": "2024-03-01"}

def test_a_start_and_a_stop_since_the_day_are_both_listed():
    found = slv.medicine_changes(_timeline()["medications"], "2023-05-01")
    assert [(c["name"], c["what"], c["day"]) for c in found["changes"]][-2:] == [
        ("Insulin Glargine", "started", "2023-06-01"), ("Glipizide", "stopped", "2023-05-15")]
    assert found["changes"][-2]["dose"] == "24 units"

def _med(name, **fields):
    return {"name": name, **fields}

def test_one_medicine_started_and_stopped_since_the_day_is_two_changes():
    med = _med("Prednisone", start_date=date(2025, 10, 1), end_date="2025-10-01", dosage="5mg",
               dose="10mg", prescriber="", provenance={"source_file": "rx.pdf", "source_page": 3})
    changes = slv.medicine_changes([med], "2025-09-01", TODAY)["changes"]
    assert [c["what"] for c in changes] == ["started", "stopped"]
    assert changes[0] == {"name": "Prednisone", "what": "started", "day": "2025-10-01", "dose": "5mg",
                          "before_dose": None, "prescriber": None, "reason": None, "source": {"file": "rx.pdf", "page": 3}}

def test_a_medicine_change_after_today_is_not_a_change():
    med = _med("Iron", start_date="2025-10-01", end_date="2026-02-01")
    found = slv.medicine_changes([med], "2025-09-01", TODAY)
    assert [c["what"] for c in found["changes"]] == ["started"]
    assert found["newest_on_file"] == {"name": "Iron", "what": "started", "day": "2025-10-01"}

def test_the_stored_order_of_medicines_does_not_matter():
    meds = [_med("Zinc", start_date="2025-10-01"), _med("iron", end_date="2025-10-01"),
            _med("Iron", start_date="2025-10-01", dose="65mg"), _med("Iron", start_date="2025-10-01", dose="30mg")]
    found = slv.medicine_changes(meds, "2025-09-01", TODAY)
    assert found == slv.medicine_changes(meds[::-1], "2025-09-01", TODAY)
    assert [(c["name"].casefold(), c["what"]) for c in found["changes"]] == [
        ("iron", "started"), ("iron", "started"), ("iron", "stopped"), ("zinc", "started")]

def test_active_medicines_and_their_prescribers_are_counted():
    meds = [_med("A", status="active", prescriber="Dr. A", end_date="2025-01-01"), _med("B", prescriber="Dr. A"),
            _med("C", status="unknown", prescriber="Dr. B"), _med("D", status="unknown", end_date="2025-01-01"),
            _med("E", status="prn", prescriber="Dr. C"), _med("F", status=None)]
    found = slv.medicine_changes(meds, "2025-09-01", TODAY)
    assert found["active"] == 4 and found["prescribers"] == 2
    assert slv.medicine_changes([], "2025-09-01") == {
        "changes": [], "active": 0, "prescribers": 0, "with_prescriber": 0, "newest_on_file": None,
        "undated": 0, "stopped_undated": 0, "any_day_since": False}

def test_symptoms_are_counted_from_the_day_with_their_first_and_last_strength():
    found = slv.symptom_changes(_timeline()["symptoms"], "2025-09-01")
    by_name = {s["name"]: s for s in found["symptoms"]}
    assert by_name["Tingling in feet"] == {"name": "Tingling in feet", "entries": 4, "first": "medium", "last": "strong", "new": False}
    assert by_name["Numbness in hands"]["new"] is True and by_name["Numbness in hands"]["entries"] == 2
    assert found["log_begins"] == "2025-08-05"
    assert found["symptoms"][0]["entries"] >= found["symptoms"][-1]["entries"]

def _symptom(name, *entries):
    return {"symptom_name": name, "episodes": [{"episode_date": d, "intensity": i} for d, i in entries]}

def test_a_symptom_entry_after_today_or_without_a_day_is_ignored():
    symptoms = [_symptom("Cough", ("2025-10-01", "low"), ("2026-03-01", "high"), (None, "high")),
                _symptom("Rash", ("2026-03-01", "high"))]
    assert slv.symptom_changes(symptoms, "2025-09-01", TODAY) == {
        "symptoms": [{"name": "Cough", "entries": 1, "first": "mild", "last": "mild", "new": False}],
        "log_begins": "2025-10-01", "undated": 1}

def test_the_stored_order_of_entries_does_not_matter_and_a_day_counts_its_strongest():
    symptoms = [_symptom("Rash", ("2025-10-01", "low"), ("2025-10-01", "high"), ("2025-11-01", None)),
                _symptom("Cough", ("2025-10-01", "mid"), ("2025-10-02", "mid"), ("2025-10-03", "mid"))]
    reversed_ = [{**s, "episodes": s["episodes"][::-1]} for s in symptoms[::-1]]
    found = slv.symptom_changes(symptoms, "2025-09-01", TODAY)
    assert found == slv.symptom_changes(reversed_, "2025-09-01", TODAY)
    assert [(s["name"], s["first"], s["last"]) for s in found["symptoms"]] == [
        ("Cough", "medium", "medium"), ("Rash", "strong", "not recorded")]

def _both_ways(meds, since="2025-09-01"):
    found = slv.medicine_changes(meds, since, TODAY)
    assert found == slv.medicine_changes(meds[::-1], since, TODAY)
    return found

def _courses(old_dose, new_dose):
    return [_med("Metformin", start_date="2024-01-01", end_date="2025-10-01", dosage=old_dose,
                 status="discontinued", prescriber="Dr. A"),
            _med("metformin ", start_date="2025-10-01", dosage=new_dose, status="active",
                 prescriber="Dr. B", reason="Diabetes")]

def test_an_ended_course_beside_a_running_one_gives_one_started_line():
    running = _med("Iron", start_date="2025-10-01", dose="65mg", prescriber="Dr. A")
    ended = _med(" iron", start_date="2025-10-01", end_date="2025-11-01", dose="65MG ")
    changes = _both_ways([running, ended])["changes"]
    assert [(c["what"], c["day"]) for c in changes] == [("stopped", "2025-11-01"), ("started", "2025-10-01")]
    assert changes[1]["prescriber"] == "Dr. A"

def test_the_same_dose_written_two_ways_is_one_line_and_one_active_medicine():
    meds = [_med("Metformin", start_date="2025-10-01", dosage="500 mg", frequency=f, status="active",
                 prescriber="Dr. A") for f in ("twice daily", "BID")]
    found = _both_ways(meds)
    assert len(found["changes"]) == 1 and found["active"] == 1 and found["prescribers"] == 1

def test_a_dose_that_ended_the_day_the_next_began_is_one_change():
    found = _both_ways(_courses("500 mg", "1000 mg"))
    assert found["changes"] == [{
        "name": "metformin ", "what": "changed", "day": "2025-10-01", "dose": "1000 mg",
        "before_dose": "500 mg", "prescriber": "Dr. B", "reason": "Diabetes", "source": None}]
    assert found["newest_on_file"] == {"name": "metformin ", "what": "changed", "day": "2025-10-01"}

def test_a_dose_change_before_the_day_is_still_the_newest_change_on_file():
    found = _both_ways(_courses("500 mg", "1000 mg"), since="2025-11-01")
    assert found["changes"] == [] and found["newest_on_file"]["what"] == "changed"

def test_a_course_renewed_at_the_same_dose_is_not_a_change():
    found = _both_ways(_courses("500 mg", "500 MG"))
    assert found["changes"] == [] and found["newest_on_file"]["day"] == "2024-01-01"

def test_a_one_day_course_is_not_a_change_of_its_own_dose():
    changes = _both_ways([_med("Prednisone", start_date="2025-10-01", end_date="2025-10-01", dose="5mg")])["changes"]
    assert [c["what"] for c in changes] == ["started", "stopped"]

def test_a_space_in_a_dose_does_not_make_it_another_dose():
    assert _both_ways(_courses("1000mg", "1000 mg"))["changes"] == []
    meds = [_med("Metformin", start_date="2025-10-01", dosage=d, status="active") for d in ("1000mg", "1000 mg")]
    found = _both_ways(meds)
    assert len(found["changes"]) == 1 and found["active"] == 1
    assert found["changes"][0]["dose"] in ("1000mg", "1000 mg")

@pytest.mark.parametrize("old, new", [(None, "1000 mg"), ("500 mg", None), (" ", "1000 mg")])
def test_a_change_needs_both_doses_on_file(old, new):
    changes = _both_ways(_courses(old, new))["changes"]
    assert [c["what"] for c in changes] == ["started", "stopped"]


from src.analysis import checks_with_sources as checks


def test_the_sample_patient_has_four_checks_not_found():
    found = checks.not_found(_timeline(), TODAY)
    assert [f["check"] for f in found] == ["A urine albumin result", "A dilated eye exam", "A nerve or foot check", "A vitamin B12 result"]
    assert [f["last"] for f in found] == [None, "2024-06-20", "2023-11-05", None]
    assert found[3]["applies"] == "Metformin since April 2019"


def test_a_check_on_file_within_its_months_is_not_reported():
    timeline = _timeline()
    timeline["labs"].append({"name": "Vitamin B12", "value": 410, "unit": "pg/mL", "test_date": "2021-02-01"})
    timeline["labs"].append({"name": "Urine Albumin/Creatinine Ratio", "value": 12, "unit": "mg/g", "test_date": "2025-06-01"})
    assert [f["check"] for f in checks.not_found(timeline, TODAY)] == ["A dilated eye exam", "A nerve or foot check"]


def test_a_condition_the_page_does_not_list_asks_for_nothing():
    timeline = {"diagnoses": [{"name": "Type 2 Diabetes Mellitus", "status": "ruled_out"}], "medications": []}
    assert checks.not_found(timeline, TODAY) == []


def test_an_entry_without_a_source_is_refused():
    entry = dict(checks.CHECKS[0], source={"title": "", "url": ""})
    assert checks.usable([entry]) == [] and checks.usable(checks.CHECKS) == checks.CHECKS
    assert checks.not_found(_timeline(), TODAY, [entry]) == []


def test_the_sample_reversed_gives_the_same_checks():
    reversed_timeline = {key: list(reversed(records)) for key, records in _timeline().items()}
    assert checks.not_found(reversed_timeline, TODAY) == checks.not_found(_timeline(), TODAY)


def test_a_timeline_with_no_lists_asks_for_nothing():
    assert checks.not_found({}, TODAY) == []


def _diabetes(*labs):
    return {"diagnoses": [{"name": "Type 2 Diabetes", "status": "active"}], "labs": list(labs)}


def test_a_check_counts_from_the_same_day_a_year_back():
    on_time = {"test_name": "UACR", "value": 12, "collected_date": "2024-12-12"}
    assert checks.not_found(_diabetes(on_time), TODAY) == []
    late = dict(on_time, collected_date="2024-12-11")
    assert checks.not_found(_diabetes(late), TODAY)[0]["last"] == "2024-12-11"


def test_a_leap_day_looks_back_to_the_end_of_february():
    lab = {"name": "UACR", "value": 12, "date": "2027-02-28"}
    assert checks.not_found(_diabetes(lab), date(2028, 2, 29)) == []


def test_a_record_after_today_or_undated_or_without_a_result_does_not_count_for_a_year():
    for lab in ({"name": "UACR", "value": 12, "test_date": "2026-01-01"},
                {"name": "UACR", "value": 12},
                {"name": "UACR", "test_date": "2025-06-01"}):
        found = checks.not_found(_diabetes(lab), TODAY)
        assert [(f["check"], f["last"]) for f in found] == [("A urine albumin result", None)]


def test_an_undated_result_counts_when_any_day_counts():
    timeline = {"medications": [{"name": "Metformin", "status": "active"}],
                "labs": [{"name": "B12", "value": 400}]}
    assert checks.not_found(timeline, TODAY) == []
    timeline["labs"][0]["test_date"] = "2026-01-01"
    assert checks.not_found(timeline, TODAY)[0]["last"] is None


def test_a_procedure_or_imaging_study_counts_by_name_description_or_modality():
    timeline = {"diagnoses": [{"name": "Diabetic Retinopathy"}]}
    for section, record in (("procedures", {"name": "Dilated retinal exam", "procedure_date": "2025-06-01"}),
                            ("procedures", {"description": "Dilated eye exam", "procedure_date": "2025-06-01"}),
                            ("imaging", {"modality": "Dilated fundoscopy", "study_date": "2025-06-01"})):
        assert checks.not_found({**timeline, section: [record]}, TODAY) == []


def _applies(*medications):
    return [f["applies"] for f in checks.not_found({"medications": list(medications)}, TODAY)]


def _course(start=None, end=None, status="active", name="Metformin"):
    return {"name": name, "status": status, "start_date": start, "end_date": end}


def test_a_medicine_is_asked_about_only_while_active():
    assert _applies({"name": "Metformin"}) == ["Metformin"]
    assert _applies(_course(status="unknown")) == ["Metformin"]
    assert _applies(_course(status="unknown", end="2025-01-01")) == []
    assert _applies(_course(status="discontinued")) == []


def test_a_change_of_dose_carries_the_start_back_to_the_first_course():
    courses = (_course("2025-03-01"),
               _course("2024-03-01", "2025-03-01", "discontinued", "metformin "),
               _course("2019-04-01", "2024-03-01", "discontinued"))
    for stored in (courses, courses[::-1]):
        assert _applies(*stored) == ["Metformin since April 2019"]


def test_a_gap_between_courses_is_not_carried_back():
    assert _applies(_course("2025-03-01"), _course("2019-04-01", "2025-02-01", "discontinued")) == [
        "Metformin since March 2025"]


def test_a_course_with_no_start_on_file_leaves_the_name_alone():
    assert _applies(_course("2025-03-01"), _course(end="2025-03-01", status="discontinued")) == ["Metformin"]
    assert _applies(_course("2026-03-01")) == ["Metformin"]


def test_the_earliest_start_of_several_active_records_is_used():
    courses = (_course("2025-03-01"), _course(), _course("2022-05-01"))
    for stored in (courses, courses[::-1]):
        assert _applies(*stored) == ["Metformin since May 2022"]


def test_the_first_listed_condition_is_the_one_it_applies_to():
    timeline = {"diagnoses": [{"name": "Type 2 diabetes with nephropathy"}, {"name": "Type 2 Diabetes"}]}
    assert checks.not_found(timeline, TODAY)[0]["applies"] == "Type 2 diabetes with nephropathy"


@pytest.mark.parametrize("name", ["Albumin-Creatinine Ratio", "Albumin/Creat Ratio, Urine", "Microalb/Creat Ratio"])
def test_other_spellings_of_the_urine_albumin_result_count(name):
    assert checks.not_found(_diabetes({"name": name, "value": 12, "test_date": "2025-06-01"}), TODAY) == []


def test_b_12_written_with_a_hyphen_counts():
    timeline = {"medications": [{"name": "Metformin"}], "labs": [{"name": "Vitamin B-12", "value": 400}]}
    assert checks.not_found(timeline, TODAY) == []


def test_a_dilated_fundus_exam_counts_as_the_eye_check():
    timeline = {"diagnoses": [{"name": "Diabetic Retinopathy"}],
                "procedures": [{"name": "Dilated Fundus Exam", "procedure_date": "2025-06-01"}]}
    assert checks.not_found(timeline, TODAY) == []


def test_a_blood_albumin_or_another_b_vitamin_does_not_count():
    albumin = {"name": "Albumin", "value": 4.1, "test_date": "2025-06-01"}
    assert [f["check"] for f in checks.not_found(_diabetes(albumin), TODAY)] == ["A urine albumin result"]
    timeline = {"medications": [{"name": "Metformin"}], "labs": [{"name": "Vitamin B6", "value": 20}]}
    assert [f["check"] for f in checks.not_found(timeline, TODAY)] == ["A vitamin B12 result"]


@pytest.mark.parametrize("name", [
    "Albumin, Urine", "ALBUMIN, URINE", "Albumin, Random Urine", "Albumin Urine", "Albumin (Urine)",
    "Albumin, Ur", "MALB/CREAT", "Albumin, 24 Hour Urine"])
def test_the_urine_albumin_result_counts_in_either_word_order(name):
    assert checks.not_found(_diabetes({"name": name, "value": 12, "test_date": "2025-06-01"}), TODAY) == []


@pytest.mark.parametrize("name", ["Albumin", "Albumin/Globulin Ratio", "Creatinine, Urine", "Prealbumin"])
def test_half_of_a_urine_albumin_name_does_not_count(name):
    found = checks.not_found(_diabetes({"name": name, "value": 12, "test_date": "2025-06-01"}), TODAY)
    assert [f["check"] for f in found] == ["A urine albumin result"]


def _asked(*names):
    found = checks.not_found({"diagnoses": [{"name": name} for name in names]}, TODAY)
    return [(f["check"], f["applies"]) for f in found]


def test_a_condition_written_as_absent_asks_for_no_eye_check():
    name = "Type 2 diabetes without diabetic retinopathy"
    assert _asked(name) == [("A urine albumin result", name)]


@pytest.mark.parametrize("name", [
    "No diabetic neuropathy", "No evidence of diabetic retinopathy", "Family history of type 2 diabetes",
    "Family-history: type 2 diabetes", "FHx type 2 diabetes", "Family hx of type 2 diabetes",
    "Screening for diabetic retinopathy", "Risk of diabetic neuropathy", "At risk for type 2 diabetes"])
def test_a_negated_family_or_risk_name_asks_for_nothing(name):
    assert _asked(name) == []


def test_a_negation_more_than_three_words_back_does_not_apply():
    name = "Type 2 diabetes not at goal with diabetic neuropathy"
    assert _asked(name) == [("A urine albumin result", name), ("A nerve or foot check", name)]


def test_another_condition_can_still_make_the_check_apply():
    assert _asked("No diabetic neuropathy", "Diabetic neuropathy") == [("A nerve or foot check", "Diabetic neuropathy")]


import re


@pytest.fixture(autouse=True)
def _no_local_model(monkeypatch):
    """Visit Prep's summary asks the local model; nothing here is about the summary."""
    from src.analysis.visit_prep import VisitPrepGenerator
    monkeypatch.setattr(VisitPrepGenerator, "_generate_narrative", lambda self, sections: None)


def _sheet(since=None):
    profile = ui._build_demo_profile()
    return slv.as_text(slv.front_sheet(profile, since, TODAY), ["One?", "Two?", "Three?", "Four?"])


def _all_text(text):
    parts = [text["title"], text["subtitle"]]
    for section in text["sections"]:
        parts += [section["heading"], section["note"] or ""] + [line["text"] for line in section["lines"]]
    return "\n".join(parts)


def _no_banned_words(text):
    from src.analysis.text_match import mentions
    own = re.sub(r'"[^"]*"', "", _all_text(text))
    assert not [word for word in slv.BANNED if mentions(own, word)]


def test_the_sheet_names_its_day_and_where_it_came_from():
    text = _sheet()
    assert text["title"] == "Since December 1, 2025"
    assert text["subtitle"].startswith("Your last visit on file, with ")
    assert text["subtitle"].endswith(" · Newest record on file: December 1, 2025")


def test_the_sections_come_in_the_approved_order():
    assert [s["heading"] for s in _sheet("2025-09-01")["sections"]] == [
        "Results that moved away from their range", "Inside the range, moving the same way three times",
        "Results that moved toward their range", _OWN, "Medicines", "What you wrote down",
        "Looked for and not found in the records uploaded", "Three things to ask"]


def test_the_lines_read_as_approved():
    text = _all_text(_sheet("2025-09-01"))
    assert "eGFR: 82 → 78, range 90 to 120 mL/min. Four results in a row, each lower: 92, 88, 82, 78." in text
    assert "No medicine started or stopped since September 1, 2025 in the records uploaded." in text
    assert "9 active medicines from 4 prescribers. Newest change on file: Vitamin D3 started March 2024." in text
    assert "Numbness in hands: 2 entries, mild → medium (new)" in text
    assert "A vitamin B12 result. No entry by that name was found. The records list Metformin since April 2019." in text
    assert ("A dilated eye exam newer than the one on June 20, 2024. "
            "The records list Non-proliferative Diabetic Retinopathy.") in text
    assert "Four?" not in text and "Three?" in text


def test_the_apps_own_words_name_no_cause_and_no_judgment():
    for since in (None, "2025-09-01", "2019-01-01"):
        _no_banned_words(_sheet(since))


def test_a_profile_with_nothing_in_it_still_prints():
    text = slv.as_text(slv.front_sheet({}, None, TODAY), [])
    assert text["title"] == "Since September 13, 2025" and "No dated medical records on file" in text["subtitle"]
    assert [s["heading"] for s in text["sections"]] == ["Medicines"]


def test_visit_prep_carries_the_sheet():
    from src.analysis.visit_prep import VisitPrepGenerator
    sections = VisitPrepGenerator().generate(ui._build_demo_profile(), since="2025-09-01")
    assert sections["front_sheet"]["start"]["from"] == "chosen" and sections["front_sheet"]["sections"]


def _built(since="2025-09-01", **timeline):
    text = slv.as_text(slv.front_sheet({"clinical_timeline": timeline}, since, TODAY), [])
    _no_banned_words(text)
    return text


def _section(text, heading):
    return next(s for s in text["sections"] if s["heading"] == heading)


def _lines(text, heading):
    return [line["text"] for line in _section(text, heading)["lines"]]


def test_lists_that_are_none_still_print():
    text = _built(labs=None, medications=None, symptoms=None, notes=None, procedures=None,
                  imaging=None, diagnoses=None)
    assert _lines(text, "Medicines") == ["No medicine is on file."]
    assert _section(text, "Medicines")["note"] == (
        "A change of dose is listed only when the records give the day it changed.")


def test_a_result_that_cannot_be_compared_is_not_told_as_a_movement():
    text = _built(labs=[_lab("Iron", "<10", "2025-06-01", 50, 150), _lab("Iron", 40, "2025-10-01", 50, 150)])
    assert _lines(text, "Results that moved away from their range") == [
        "Iron: 40, range 50 to 150 mg/dL. Before it: <10 mg/dL (Jun 2025). "
        "That result has no number or no range on file, so the two are not compared."]


def test_another_value_on_the_same_day_is_told_last():
    text = _built(labs=[_lab("Iron", 40, "2025-10-01", 50, 150), _lab("Iron", 60, "2025-10-01", 50, 150)])
    assert _lines(text, "Results that moved away from their range") == [
        "Iron: 40, range 50 to 150 mg/dL, first result on file. Also that day: 60."]


def test_an_unchanged_outside_result_has_its_own_section():
    text = _built(labs=[_lab("Iron", 40, day, 50, 150) for day in ("2025-06-01", "2025-10-01")])
    assert [s["heading"] for s in text["sections"]][0] == "Outside its range, unchanged"
    section = _section(text, "Outside its range, unchanged")
    assert section["lines"] == [{"text": "Iron: 40 → 40, range 50 to 150 mg/dL.", "mark": "out", "source": None}]


def test_a_line_moving_toward_is_marked_by_where_it_is_now():
    text = _built(labs=[
        _lab("Iron", 20, "2025-06-01", 50, 150), _lab("Iron", 40, "2025-10-01", 50, 150),
        _lab("Zinc", 20, "2025-06-01", 50, 150), _lab("Zinc", 60, "2025-10-01", 50, 150)])
    assert [line["mark"] for line in _section(text, "Results that moved toward their range")["lines"]] == ["out", "in"]


def test_a_result_with_no_range_says_whether_it_was_flagged():
    text = _built(labs=[_lab("Iron", 40, "2025-10-01", flag="low"), _lab("Zinc", 7, "2025-10-01")])
    assert [(l["text"], l["mark"]) for l in _section(text, _LISTED)["lines"]] == [
        ("Iron: 40 mg/dL (Oct 2025). Flagged in the record.", None), ("Zinc: 7 mg/dL (Oct 2025).", None)]


def test_a_source_names_the_page_only_when_the_record_does():
    labs = [{**_lab("Iron", 40, "2025-10-01", 50, 150), "provenance": {"source_file": "a.pdf", "source_page": 3}},
            {**_lab("Zinc", 40, "2025-10-01", 50, 150), "provenance": {"source_file": "b.pdf"}}]
    lines = _section(_built(labs=labs), "Results that moved away from their range")["lines"]
    assert [line["source"] for line in lines] == ["a.pdf, p. 3", "b.pdf"]


def test_a_dose_change_is_one_line_and_can_be_the_newest_change():
    text = _built(medications=[
        _med("Metformin", dosage="500 mg", start_date="2024-01-01", end_date="2025-10-01",
             status="discontinued", prescriber="Dr. A"),
        _med("Metformin", dosage="1000 mg", start_date="2025-10-01", status="active",
             prescriber="Dr. A", reason="worsening sugar")])
    assert _lines(text, "Medicines") == [
        'Metformin: dose changed October 2025, 500 mg → 1000 mg, Dr. A, "worsening sugar"',
        "1 active medicine from 1 prescriber. Newest change on file: Metformin dose changed October 2025."]


def test_a_medicine_with_no_dose_and_no_prescriber():
    text = _built(medications=[_med("Aspirin", start_date="2025-10-01", status="active")])
    assert _lines(text, "Medicines") == [
        "Aspirin: started October 2025",
        "1 active medicine. Newest change on file: Aspirin started October 2025."]


def test_medicines_with_no_dates_are_still_medicines_on_file():
    text = _built(medications=[_med("Aspirin", status="discontinued")])
    assert _lines(text, "Medicines") == [
        "No medicine has a start or stop day on or after September 1, 2025.",
        "1 medicine has no start or stop day on file.",
        "1 stopped medicine has no stop day on file.",
        "0 active medicines."]


def test_one_entry_and_the_day_the_log_begins():
    text = _built(symptoms=[_symptom("Cough", ("2025-10-01", "low"))])
    assert _lines(text, "What you wrote down") == ["Cough: 1 entry, mild (new)"]
    assert _section(text, "What you wrote down")["note"] == (
        "The log begins October 1, 2025. Nothing earlier was written down.")


def test_a_long_run_is_counted_in_words_up_to_ten():
    for count, word in ((3, "Three"), (10, "Ten"), (11, "11")):
        labs = [_lab("Iron", 100 - i, f"2025-01-{i + 1:02d}", 200, 300) for i in range(count)]
        line = _lines(_built("2025-01-01", labs=labs), "Results that moved away from their range")[0]
        assert f" {word} results in a row, each lower: " in line


def test_the_subtitle_says_where_the_day_came_from():
    labs = [_lab("Iron", 50, day) for day in ("2025-03-01", "2025-06-01")]
    assert _built(None, labs=labs)["subtitle"] == (
        "The day of your lab results before the newest · Newest record on file: June 1, 2025")
    assert _built(None)["subtitle"] == (
        "No visit is on file, so this covers the last 90 days · No dated medical records on file")
    assert _built("2025-09-01")["subtitle"] == "The day you picked · No dated medical records on file"
    visit = [{"procedure_date": "2025-10-01"}]
    assert _built(None, procedures=visit)["subtitle"] == (
        "Your last visit on file · Newest record on file: October 1, 2025")


def test_a_question_stored_as_a_record_is_asked_by_its_text():
    from src.analysis.visit_prep import VisitPrepGenerator
    profile = {"analysis": {"questions_for_doctor": [{"question": "Why?", "priority": "high"}, "How?"]}}
    sheet = VisitPrepGenerator().generate(profile)["front_sheet"]
    assert [line["text"] for line in _section(sheet, "Three things to ask")["lines"]] == ["Why?", "How?"]
    assert sheet["closing"].startswith("For a conversation with your doctor.")


_NOT_FOUND = "Looked for and not found in the records uploaded"


@pytest.mark.parametrize("labs", [
    [{"name": "UACR", "value": 12}, {"name": "Iron", "value": 1}],
    [{"name": "Iron", "value": 1}, {"name": "UACR", "value": 12}],
])
def test_an_undated_record_is_not_told_as_none_on_file(labs):
    assert checks.not_found(_diabetes(*labs), TODAY)[0]["undated"] is True
    assert _lines(_built(**_diabetes(*labs)), _NOT_FOUND) == [
        "A urine albumin result with a day. One is on file with no day given. "
        "The records list Type 2 Diabetes."]


@pytest.mark.parametrize("order", [1, -1])
def test_a_dated_record_is_named_over_an_undated_one(order):
    labs = [{"name": "UACR", "value": 12}, {"name": "UACR", "value": 9, "test_date": "2020-03-04"}][::order]
    assert _lines(_built(**_diabetes(*labs)), _NOT_FOUND) == [
        "A urine albumin result newer than the one on March 4, 2020. The records list Type 2 Diabetes."]


def test_a_check_never_on_file_is_not_marked_undated():
    assert checks.not_found(_diabetes(), TODAY)[0]["undated"] is False
    assert _lines(_built(**_diabetes()), _NOT_FOUND) == [
        "A urine albumin result. No entry by that name was found. The records list Type 2 Diabetes."]


@pytest.mark.parametrize("value, unit, told", [
    (40, "ng/mL", "Iron: 40 ng/mL (Oct 2025)."),
    (40, None, "Iron: 40 (Oct 2025)."),
    (40, "", "Iron: 40 (Oct 2025)."),
    ("<10", "ng/mL", "Iron: <10 ng/mL (Oct 2025)."),
])
def test_a_result_with_no_range_shows_its_unit_once(value, unit, told):
    assert _lines(_built(labs=[_lab("Iron", value, "2025-10-01", unit=unit)]), _LISTED) == [told]


@pytest.mark.parametrize("order", [1, -1])
def test_medicines_with_no_prescriber_named_are_not_counted_to_the_prescribers(order):
    meds = [_med("A", status="active", prescriber="Dr. A"), _med("B", status="active"),
            _med("C", status="active", prescriber="Dr. B")][::order]
    assert slv.medicine_changes(meds, "2025-09-01", TODAY)["with_prescriber"] == 2
    assert _lines(_built(medications=meds), "Medicines")[-1] == "3 active medicines, 2 of them from 2 prescribers."


@pytest.mark.parametrize("order", [1, -1])
def test_a_medicine_recorded_twice_names_a_prescriber_if_either_record_does(order):
    meds = [_med("A", status="active", prescriber="Dr. A"), _med("a", status="active")][::order]
    assert slv.medicine_changes(meds, "2025-09-01", TODAY)["with_prescriber"] == 1
    assert _lines(_built(medications=meds), "Medicines")[-1] == "1 active medicine from 1 prescriber."
    meds.append(_med("B", status="active"))
    assert _lines(_built(medications=meds), "Medicines")[-1] == (
        "2 active medicines, 1 of them from 1 prescriber.")


def test_a_sheet_that_fails_leaves_the_rest_of_visit_prep_and_is_logged(monkeypatch, caplog):
    from src.analysis import visit_prep

    profile = ui._build_demo_profile()
    whole = visit_prep.VisitPrepGenerator().generate(profile)
    assert whole["front_sheet_error"] is False

    def fail(*args, **kwargs):
        raise RuntimeError("Jane Sample, HbA1c 8.2")

    monkeypatch.setattr(visit_prep, "front_sheet", fail)
    broken = visit_prep.VisitPrepGenerator().generate(profile)
    assert broken["front_sheet"] is None and broken["front_sheet_error"] is True
    changing = {"generated_at", "front_sheet", "front_sheet_error"}
    assert {k: v for k, v in broken.items() if k not in changing} == {
        k: v for k, v in whole.items() if k not in changing}
    logged = [r for r in caplog.records if r.name == "CIH-VisitPrep" and r.levelname == "ERROR"]
    assert [r.getMessage() for r in logged] == [
        "Front sheet failed; Visit Prep is returned without it (error_type=RuntimeError)"]
    assert not any(r.exc_info for r in logged)
    assert "Jane Sample" not in caplog.text


_AWAY = "Results that moved away from their range"
_TOWARD = "Results that moved toward their range"
_LISTED = "Listed without comparison"
_ANOTHER = "Another result that may be the same test is on file. The two are not compared."


@pytest.mark.parametrize("earlier", [
    _lab("Glucose", 5.0, "2024-01-01", 3.9, 5.6, unit="mmol/L"),
    _lab("Glucose", 90, None, 70, 99),
    _lab("Glucose", 90, "March 3, 2024", 70, 99),
])
@pytest.mark.parametrize("order", [1, -1])
def test_an_earlier_result_that_is_not_compared_stops_first_on_file(earlier, order):
    labs = [earlier, _lab("Glucose", 180, "2025-10-01", 70, 99)][::order]
    assert _lines(_built(labs=labs), _AWAY) == [
        "Glucose: 180, range 70 to 99 mg/dL. " + _ANOTHER]


def test_the_other_values_of_the_day_follow_a_result_that_is_not_compared():
    labs = [_lab("Glucose", 90, None, 70, 99),
            _lab("Glucose", 180, "2025-10-01", 70, 99), _lab("Glucose", 120, "2025-10-01", 70, 99)]
    assert _lines(_built(labs=labs), _AWAY)[0].endswith(_ANOTHER + " Also that day: 120.")


def test_a_later_or_resultless_entry_leaves_a_result_the_first_on_file():
    only = _lab("Glucose", 180, "2025-10-01", 70, 99)
    for other in ([], [_lab("Glucose", 90, "2026-01-01", 70, 99)], [{"name": "Glucose"}]):
        assert _lines(_built(labs=[only, *other]), _AWAY) == [
            "Glucose: 180, range 70 to 99 mg/dL, first result on file."]


def test_the_sample_patients_first_results_still_read_as_first():
    lines = _lines(_sheet("2025-09-01"), _AWAY)
    for line in ("CRP (hs): 3.8, range 0 to 3 mg/L, first result on file.",
                 "Total Cholesterol: 214, range 0 to 200 mg/dL, first result on file."):
        assert line in lines


# What the record printed, and what the sheet will not compare

def _headings(text):
    return [section["heading"] for section in text["sections"]]


_OWN = "Not compared: the range on file may be the app's own"
_APPS = "Not compared: the range on file is the app's own"


def test_a_range_the_app_filled_in_on_opening_is_not_told_as_the_records(monkeypatch, tmp_path):
    monkeypatch.setattr(ui, "DATA_DIR", tmp_path)
    profile = ui._prepare_loaded_profile({"clinical_timeline": {"labs": [
        _lab("Glucose", 105, "2025-10-01"),
        _lab("Potassium", 5.4, "2025-10-01", 3.5, 5.1, unit="mEq/L"),
        _lab("Zonulin", 60, "2025-10-01", 0, 50, unit="ng/mL")]}})
    assert profile["clinical_timeline"]["labs"][0]["reference_high"] == 100, "the load step fills the range in"
    text = _built(labs=profile["clinical_timeline"]["labs"])
    assert _section(text, _APPS) == {
        "heading": _APPS, "lines": [{"text": "Glucose: 105 mg/dL.", "mark": None, "source": None}],
        "note": "The app filled these ranges in from its own table, so nothing is measured against them.",
        "urgent": False}
    assert _LISTED not in _headings(text)
    assert _lines(text, _AWAY) == ["Potassium: 5.4, range 3.5 to 5.1 mEq/L, first result on file.",
                                   "Zonulin: 60, range 0 to 50 ng/mL, first result on file."]


@pytest.mark.parametrize("low, high", [(70, 100), (70.0, 100.0), ("70", "100")])
def test_the_apps_range_is_recognized_however_it_is_stored(low, high):
    lab = _lab("Glucose", 105, "2025-10-01", low, high)
    assert _section(_built(labs=[lab]), _OWN) == {
        "heading": _OWN, "lines": [{"text": "Glucose: 105 mg/dL.", "mark": None, "source": None}],
        "note": "The range stored with each of these is the same as the app's own table, "
                "so the app cannot tell if the record printed it.", "urgent": False}
    # By its code when it has one, whatever its name.
    coded = {**lab, "name": "GLU", "loinc_code": "2345-7"}
    assert _lines(_built(labs=[coded]), _OWN) == ["GLU: 105 mg/dL."]


@pytest.mark.parametrize("unit, code", [("", None), ("mmol/L", None), ("mg/dL", "99999-9")])
def test_a_range_the_app_would_not_have_filled_in_is_the_records(unit, code):
    lab = {**_lab("Glucose", 105, "2025-10-01", 70, 100, unit=unit), "loinc_code": code}
    assert _AWAY in _headings(_built(labs=[lab]))


@pytest.mark.parametrize("flag", ["", "H"])
def test_an_earlier_result_with_the_apps_range_is_not_compared(flag):
    before = _lab("Glucose", 130, "2025-06-01", 70, 100, flag=flag)
    assert _lines(_built(labs=[before, _lab("Glucose", 120, "2025-10-01", 70, 99)]), _AWAY) == [
        "Glucose: 120, range 70 to 99 mg/dL. Before it: 130 (Jun 2025). The range stored with that result is "
        "the same as the app's own, so the two are not compared."]
    assert _headings(_built(labs=[before, _lab("Glucose", 90, "2025-10-01", 70, 99)])) == ["Medicines"]


@pytest.mark.parametrize("values, section", [((130, 120, 110), _TOWARD), ((80, 85, 90), "Inside")])
def test_a_result_with_the_apps_range_never_counts_in_a_run(values, section):
    days = ("2025-01-01", "2025-06-01", "2025-10-01")
    labs = [_lab("Glucose", v, d, 70, 100 if d == days[0] else 99) for v, d in zip(values, days)]
    text = _all_text(_built(labs=labs))
    assert "in a row" not in text and "three times" not in text
    assert ("Glucose: 120 → 110" in text) is (section == _TOWARD)


def test_the_apps_table_is_built_once_a_sheet(monkeypatch):
    built, table = [], slv.LOINCDatabase
    monkeypatch.setattr(slv, "LOINCDatabase", lambda *args, **named: built.append((args, named)) or table())
    slv.lab_changes(_timeline()["labs"], "2025-09-01")
    assert built == [((), {})]


def test_of_two_copies_the_one_with_a_stored_range_is_told_in_either_order():
    bare, filled = _lab("Glucose", 105, "2025-10-01"), _lab("Glucose", 105, "2025-10-01", 70, 100)
    for stored in ([bare, filled], [filled, bare]):
        assert _lines(_built(labs=stored), _OWN) == ["Glucose: 105 mg/dL."]


def test_the_other_values_of_the_day_follow_a_result_with_the_apps_range():
    labs = [_lab("Glucose", v, "2025-10-01", 70, 100) for v in (105, 90)]
    assert _lines(_built(labs=labs), _OWN) == ["Glucose: 105 mg/dL. Also that day: 90."]


def _worded(name, text, low=None, high=None, value=None, **fields):
    return {**_lab(name, value, "2025-10-01", low, high, **fields), "value_text": text}


def test_a_result_that_is_not_a_plain_number_keeps_the_range_its_record_prints():
    text = _built(labs=[_worded("CRP", "<0.3", 0, 3, 0.3, unit="mg/L"), _worded("Glucose", ">200", 70, 99, flag="H")])
    assert [(l["text"], l["mark"]) for l in _section(text, _LISTED)["lines"]] == [
        ("CRP: <0.3, range 0 to 3 mg/L. The result is not a plain number, so it is not compared.", None),
        ("Glucose: >200, range 70 to 99 mg/dL. The result is not a plain number, so it is not compared. "
         "Flagged in the record.", None)]


def test_a_result_made_only_of_words_gets_no_unit():
    assert _lines(_built(labs=[_worded("HIV", "Negative")]), _LISTED) == ["HIV: Negative (Oct 2025)."]
    before = {**_worded("Iron", "Positive", flag="A"), "test_date": "2025-06-01"}
    assert "Before it: Positive (Jun 2025)." in _lines(
        _built(labs=[before, _lab("Iron", 40, "2025-10-01", 50, 150)]), _AWAY)[0]


@pytest.mark.parametrize("low, high", [("<1", "2"), (1, ">2"), ("", ""), (float("nan"), 2)])
def test_a_stored_bound_that_is_not_a_number_counts_as_no_range(low, high):
    assert _lines(_built(labs=[_lab("Iron", 5, "2025-10-01", low, high)]), _LISTED) == ["Iron: 5 mg/dL (Oct 2025)."]


@pytest.mark.parametrize("before, now, told", [
    (40, 160, "Was below its range, now above it."), (40, 170, "Was below its range, now above it."),
    (40, 151, "Was below its range, now above it."), (160, 40, "Was above its range, now below it.")])
def test_a_result_that_crossed_its_range_is_told_as_that(before, now, told):
    labs = [_lab("Iron", (before + now) / 2, "2025-01-01", 0, 10), _lab("Iron", before, "2025-06-01", 50, 150),
            _lab("Iron", now, "2025-10-01", 50, 150)]
    text = _built(labs=labs)
    assert _headings(text) == [_AWAY, "Medicines"]
    assert [(l["text"], l["mark"]) for l in _section(text, _AWAY)["lines"]] == [
        (f"Iron: {before} → {now}, range 50 to 150 mg/dL. {told}", "out")]


def test_a_crossed_range_has_no_run_sentence():
    labs = [_lab("Iron", v, d, 50, 150) for v, d in ((30, "2025-01-01"), (40, "2025-06-01"), (160, "2025-10-01"))]
    assert _lines(_built(labs=labs), _AWAY) == [
        "Iron: 40 → 160, range 50 to 150 mg/dL. Was below its range, now above it."]


def test_float_noise_does_not_decide_a_section():
    labs = [_lab("Iron", 5.3, "2025-06-01", 0, 5.0), _lab("Iron", 100.3, "2025-10-01", 0, 100)]
    for stored in (labs, [{**labs[1], "test_date": "2025-06-01"}, {**labs[0], "test_date": "2025-10-01"}]):
        assert _headings(_built(labs=stored)) == ["Outside its range, unchanged", "Medicines"]


@pytest.mark.parametrize("before, flag", [(72, "A"), (90, ""), (130, "H")])
def test_a_flagged_result_inside_its_range_is_not_told_as_outside(before, flag):
    text = _built(labs=[_lab("Iron", before, "2025-06-01", 70, 100, flag=flag),
                        _lab("Iron", 85, "2025-10-01", 70, 100, flag="A")])
    assert _headings(text) == [_LISTED, "Medicines"]
    assert _section(text, _LISTED)["lines"] == [{
        "text": "Iron: 85, range 70 to 100 mg/dL. Flagged in the record, inside the printed range.",
        "mark": None, "source": None}]


def test_a_flagged_earlier_result_inside_its_range_was_not_outside():
    before = _lab("Iron", 72, "2025-06-01", 70, 100, flag="A")
    assert _headings(_built(labs=[before, _lab("Iron", 90, "2025-10-01", 70, 100)])) == ["Medicines"]
    assert _lines(_built(labs=[before, _lab("Iron", 101, "2025-10-01", 70, 100)]), _AWAY) == [
        "Iron: 72 → 101, range 70 to 100 mg/dL."]


def test_a_flagged_result_breaks_the_inside_section():
    labs = [_lab("Iron", v, d, 70, 100, flag=f) for v, d, f in
            ((80, "2025-01-01", ""), (85, "2025-06-01", "A"), (90, "2025-10-01", ""))]
    assert _headings(_built(labs=labs)) == ["Medicines"]


def test_a_flagged_result_stands_for_its_day_over_an_equal_one():
    pair = [_lab("Iron", 85, "2025-10-01", 70, 100, flag="A"), _lab("Iron", 90, "2025-10-01", 70, 100)]
    for stored in (pair, pair[::-1]):
        assert _lines(_built(labs=stored), _LISTED) == [
            "Iron: 85, range 70 to 100 mg/dL. Flagged in the record, inside the printed range. Also that day: 90."]


@pytest.mark.parametrize("name, code, day", [
    ("Hemoglobin A1c", "17856-6", "2025-01-01"), ("hemoglobin a1c", "17856-6", None), ("HbA1c", None, "2025-01-01")])
def test_a_result_by_the_same_name_under_another_code_stops_first_on_file(name, code, day):
    other = {**_lab(name, 7, day, 4, 5.7, unit="%"), "loinc_code": code}
    now = {**_lab("Hemoglobin A1c", 8, "2025-10-01", 4, 5.7, unit="%"), "loinc_code": "4548-4"}
    for stored in ([other, now], [now, other]):
        assert _lines(_built(labs=stored), _AWAY)[-1] == "Hemoglobin A1c: 8, range 4 to 5.7 %. " + _ANOTHER


def test_another_test_or_a_later_result_does_not_stop_first_on_file():
    now = {**_lab("Hemoglobin A1c", 8, "2025-10-01", 4, 5.7, unit="%"), "loinc_code": "4548-4"}
    for other in (_lab("Hemoglobin", 14, "2025-01-01", 13, 17, unit="g/dL"),
                  {**now, "loinc_code": "17856-6", "test_date": "2026-01-01"},
                  {"name": "Hemoglobin A1c", "loinc_code": "17856-6"}):
        assert _lines(_built(labs=[now, other]), _AWAY) == ["Hemoglobin A1c: 8, range 4 to 5.7 %, first result on file."]


@pytest.mark.parametrize("between", [
    _lab("Iron", 9, "2025-07-01", 3, 5, unit="mmol/L"), _lab("Iron", "Positive", "2025-07-01"),
    _lab("Iron", 115, "2025-07-01")])
def test_a_day_that_cannot_be_measured_in_the_same_unit_ends_a_run(between):
    labs = [_lab("Iron", 130, "2025-01-01", 50, 100), _lab("Iron", 120, "2025-04-01", 50, 100), between,
            _lab("Iron", 110, "2025-10-01", 50, 100)]
    assert "in a row" not in _all_text(_built(labs=labs))
    # Three days in a row after it are a run of their own.
    later = [_lab("Iron", v, d, 50, 100) for v, d in ((108, "2025-10-02"), (106, "2025-10-03"))]
    assert "Three results in a row, each lower: 110, 108, 106." in _all_text(_built(labs=labs + later))


# A medicine's day, no more exact than its record

@pytest.mark.parametrize("day, told", [
    ("2025-10-01", "October 2025"), ("2025-01-01", "2025"), ("2025-10-02", "October 2, 2025")])
def test_a_medicines_day_is_told_no_more_exactly_than_its_record_may_give_it(day, told):
    for field, what in (("start_date", "started"), ("end_date", "stopped")):
        assert _lines(_built("2025-01-01", medications=[_med("Iron", dose="65 mg", **{field: day})]), "Medicines") == [
            f"Iron 65 mg: {what} {told}",
            f"{int(what == 'started')} active medicine{'' if what == 'started' else 's'}. "
            f"Newest change on file: Iron {what} {told}."]


@pytest.mark.parametrize("day, since, listed", [
    ("2025-10-01", "2025-10-15", True), ("2025-10-01", "2025-10-31", True), ("2025-10-01", "2025-11-01", False),
    ("2025-01-01", "2025-12-12", True), ("2024-01-01", "2024-12-31", True), ("2024-01-01", "2025-01-01", False),
    ("2025-10-02", "2025-10-15", False)])
def test_a_month_or_a_year_counts_until_its_last_day(day, since, listed):
    text = _built(since, medications=[_med("Metformin", start_date=day, status="active")])
    first = _lines(text, "Medicines")[0]
    assert first.startswith("Metformin: started" if listed else "No medicine started or stopped since")


def test_a_dose_change_known_only_by_its_year_is_two_lines():
    courses = [_med("Metformin", dosage="500 mg", start_date="2023-01-01", end_date="2025-01-01", status="discontinued"),
               _med("Metformin", dosage="1000 mg", start_date="2025-01-01", status="active")]
    for stored in (courses, courses[::-1]):
        assert sorted(_lines(_built("2025-01-01", medications=stored), "Medicines")[:2]) == [
            "Metformin 1000 mg: started 2025", "Metformin 500 mg: stopped 2025"]


def test_the_newest_record_is_told_as_a_month_when_only_a_medicine_gives_it():
    meds = [_med("Iron", start_date="2025-10-01")]
    assert _built(medications=meds)["subtitle"].endswith("Newest record on file: October 2025")
    labs = [_lab("Iron", 5, "2025-10-01")]
    assert _built(medications=meds, labs=labs)["subtitle"].endswith("Newest record on file: October 1, 2025")


# What may be the check, and what says it is

_EYE, _NERVE, _URINE, _B12 = checks.CHECKS[1], checks.CHECKS[2], checks.CHECKS[0], checks.CHECKS[3]
_APPLIES = {"A urine albumin result": {"diagnoses": [{"name": "Type 2 diabetes"}]},
            "A dilated eye exam": {"diagnoses": [{"name": "Diabetic retinopathy"}]},
            "A nerve or foot check": {"diagnoses": [{"name": "Diabetic neuropathy"}]},
            "A vitamin B12 result": {"medications": [{"name": "Metformin", "status": "active"}]}}
_REASON = {"A urine albumin result": "Type 2 diabetes", "A dilated eye exam": "Diabetic retinopathy",
           "A nerve or foot check": "Diabetic neuropathy", "A vitamin B12 result": "Metformin"}


def _recorded(section, name, day="2025-10-01"):
    fields = {"labs": {"name": name, "value": 12, "test_date": day}, "imaging": {"modality": name, "study_date": day},
              "procedures": {"name": name, "procedure_date": day}}
    return {section: [fields[section]]}


def _told(entry, **timeline):
    """The line for one check, or None when the check is not reported."""
    text = _built(**_APPLIES[entry["check"]], **timeline)
    lines = _lines(text, _NOT_FOUND) if _NOT_FOUND in _headings(text) else []
    return next((line for line in lines if line.startswith(entry["check"])), None)


def _line_for(entry, words):
    return f"{entry['check']}. {words} The records list {_REASON[entry['check']]}."


@pytest.mark.parametrize("entry", checks.CHECKS, ids=lambda entry: entry["check"])
def test_every_listed_name_finds_the_check_or_comes_near_it(entry):
    for section, names in entry["found_in"].items():
        if section != "labs_both":
            for name in names:
                assert _told(entry, **_recorded(section, name)) is None, name
    assert entry["near"]
    for section, names in entry["near"].items():
        for name in names:
            assert _told(entry, **_recorded(section, name)) == _line_for(
                entry, f'Not found by that name. On file: "{name}", October 1, 2025.'), name


@pytest.mark.parametrize("entry, section, name", [
    (_EYE, "procedures", "Dilated eye examination"),
    (_EYE, "procedures", "Comprehensive dilated ophthalmic examination"),
    (_NERVE, "procedures", "Annual diabetic foot check"), (_NERVE, "procedures", "Nerve conduction studies"),
    (_URINE, "labs", "Urine ACR"), (_URINE, "labs", "Alb/Cre Ratio"), (_URINE, "labs", "Albumin/Creatinine (ACR)")])
def test_a_name_that_can_only_be_the_check_is_the_check(entry, section, name):
    assert _told(entry, **_recorded(section, name)) is None


@pytest.mark.parametrize("entry, section, name", [
    (_EYE, "procedures", "Retinal examination"), (_EYE, "procedures", "Comprehensive eye exam"),
    (_EYE, "procedures", "Eye exam"), (_EYE, "procedures", "Ophthalmology exam"), (_EYE, "imaging", "OCT retina"),
    (_EYE, "procedures", "Retinal photography"), (_EYE, "imaging", "Fundoscopy"),
    (_NERVE, "procedures", "NCV study"), (_NERVE, "procedures", "Podiatry visit"),
    (_NERVE, "procedures", "Laceration repair, monofilament suture"), (_URINE, "labs", "ACR")])
def test_a_name_that_may_be_the_check_is_quoted_with_its_day(entry, section, name):
    assert _told(entry, **_recorded(section, name)) == _line_for(
        entry, f'Not found by that name. On file: "{name}", October 1, 2025.')
    assert _told(entry, **_recorded(section, name, None)) == _line_for(
        entry, f'Not found by that name. On file: "{name}", no day given.')


def test_nothing_on_file_is_told_as_no_entry_by_that_name():
    for entry in checks.CHECKS:
        assert _told(entry) == _line_for(entry, "No entry by that name was found.")
        assert _told(entry, **_recorded("procedures", "Colonoscopy")) == _told(entry)


def _note(text, day="2025-10-01", field="summary"):
    return {"note_type": "visit_summary", "note_date": day, field: text}


@pytest.mark.parametrize("entry, text", [
    (_EYE, "Dilated eye exam performed today."), (_EYE, "Due for a dilated eye examination."),
    (_NERVE, "Foot exam normal."), (_URINE, "Urine albumin/creatinine ordered."), (_B12, "Vitamin B12 level was low.")])
def test_a_note_that_mentions_the_check_is_near_and_never_a_finding(entry, text):
    for field in ("summary", "text"):
        assert _told(entry, notes=[_note(text, field=field)]) == _line_for(
            entry, "Not found by that name. A note dated October 1, 2025 mentions it.")
    assert _told(entry, notes=[_note(text, None)]) == _line_for(
        entry, "Not found by that name. A note with no day given mentions it.")
    assert _told(entry, notes=[_note(text, "2026-01-01")]) == _told(entry)


@pytest.mark.parametrize("entry, text", [
    (_B12, "Takes vitamin B12 1000 mcg daily."), (_EYE, "Eye exam next month."),
    (_URINE, "Albumin 4.1, creatinine 0.9."), (_NERVE, None)])
def test_a_note_about_something_else_is_not_near(entry, text):
    assert _told(entry, notes=[_note(text)]) == _told(entry)


def test_the_newest_of_several_near_matches_is_told():
    procedures = [{"name": "Eye exam", "procedure_date": "2025-03-04"}, {"name": "Retinal imaging"},
                  {"name": "Ophthalmology exam", "procedure_date": "2025-06-07"}]
    for stored in (procedures, procedures[::-1]):
        assert '"Ophthalmology exam", June 7, 2025.' in _told(_EYE, procedures=stored)
        assert "A note dated July 8, 2025" in _told(
            _EYE, procedures=stored, notes=[_note("Dilated eye exam", "2025-07-08"), _note("Dilated eye exam", None)])
        assert '"Ophthalmology exam"' in _told(_EYE, procedures=stored, notes=[_note("Dilated eye exam", "2025-06-07")])


@pytest.mark.parametrize("near, told", [
    ({"procedures": [{"name": "Eye exam", "procedure_date": "2025-06-07"}]}, ' Since then on file: "Eye exam", June 7, 2025.'),
    ({"notes": [_note("Dilated eye exam done", "2025-06-08")]}, " A note dated June 8, 2025 mentions it."),
    ({"procedures": [{"name": "Eye exam", "procedure_date": "2020-03-04"}]}, ""),
    ({"procedures": [{"name": "Eye exam", "procedure_date": "2019-06-07"}, {"name": "Eye exam"}]}, ""),
    ({"procedures": [{"name": "Eye exam", "procedure_date": "2026-06-07"}]}, "")])
def test_a_near_match_newer_than_an_old_exact_one_is_added_to_its_line(near, told):
    exact = {"name": "Dilated eye exam", "procedure_date": "2020-03-04"}
    near = {**near, "procedures": [exact, *near.get("procedures", [])]}
    assert _told(_EYE, **near) == (
        f"A dilated eye exam newer than the one on March 4, 2020.{told} The records list Diabetic retinopathy.")


def test_a_newer_test_with_no_result_is_added_as_that():
    labs = [{"name": "UACR", "value": 12, "test_date": "2020-03-04"}, {"name": "UACR", "test_date": "2025-06-07"}]
    assert _told(_URINE, labs=labs) == (
        "A urine albumin result newer than the one on March 4, 2020. "
        'Since then on file with no result: "UACR", June 7, 2025. The records list Type 2 diabetes.')


def test_a_near_imaging_study_with_a_long_description_is_quoted_short():
    study = {"modality": "Photography", "description": "Retinal photography of both eyes. " * 20, "study_date": "2025-10-01"}
    quoted = re.search('"(.*)"', _told(_EYE, imaging=[study]))[1]
    assert quoted.startswith("Retinal photography of both eyes.") and quoted.endswith("\u2026") and len(quoted) <= 80


def test_a_test_on_file_with_no_result_is_not_told_as_no_entry():
    for name in ("Urine Microalbumin", "Albumin, Urine"):
        lab = {"name": name, "test_date": "2025-10-01"}
        assert _told(_URINE, labs=[lab]) == _line_for(_URINE, f'On file with no result: "{name}", October 1, 2025.')
    assert _told(_URINE, labs=[{"name": "UACR"}]) == _line_for(_URINE, 'On file with no result: "UACR", no day given.')


def test_checks_read_lists_stored_as_none():
    empty = dict.fromkeys(("labs", "procedures", "imaging", "notes"))
    found = checks.not_found({**empty, "diagnoses": [{"name": "Type 2 diabetes"}, {"name": "Diabetic retinopathy"}]}, TODAY)
    assert [f["check"] for f in found] == ["A urine albumin result", "A dilated eye exam"]


# Medicines without a day, still active, or carried on

def test_undated_medicines_are_counted_beside_what_is_dated():
    undated = [_med("Aspirin", status="active"), _med("Zinc", status="discontinued"), _med("Ibuprofen", status="prn")]
    assert _lines(_built(medications=undated), "Medicines") == [
        "No medicine has a start or stop day on or after September 1, 2025.",
        "3 medicines have no start or stop day on file.",
        "1 stopped medicine has no stop day on file.", "1 active medicine."]
    dated = _med("Iron", start_date="2025-10-02", status="active")
    assert _lines(_built(medications=[dated, *undated]), "Medicines")[:2] == [
        "Iron: started October 2, 2025", "3 medicines have no start or stop day on file."]
    # Stored twice counts once, and a copy that has a day gives the medicine one.
    assert _lines(_built(medications=undated[:1] * 2), "Medicines")[1].startswith("1 medicine has no")
    assert "no start or stop day" not in _all_text(_built(medications=[dated, _med("iron", status="active")]))


@pytest.mark.parametrize("dated", [
    [_med("Iron", dose="5 mg", start_date="2024-02-03", end_date="2025-10-02", status="discontinued"),
     _med("Iron", dose="5 mg", start_date="2025-10-02", status="active")],
    [_med("Iron", start_date="2026-02-03", status="active")]])
def test_no_day_is_denied_that_a_medicine_has(dated):
    """A day on file that is no change (a renewal, one to come) is still a day on file."""
    lines = _lines(_built(medications=[*dated, _med("Aspirin", status="discontinued")]), "Medicines")
    assert lines[0] == "1 medicine has no start or stop day on file."
    assert not any(line.startswith("No medicine") for line in lines)


def test_an_active_medicine_is_never_told_as_stopped():
    text = _built(medications=[_med("Iron", start_date="2025-09-02", end_date="2025-10-02", status="active")])
    assert _lines(text, "Medicines") == [
        "Iron: listed as active, with an end day of October 2, 2025 on file.",
        "Iron: started September 2, 2025",
        "1 active medicine. Newest change on file: Iron started September 2, 2025."]


def test_an_active_course_that_carried_on_is_not_told_as_started_again():
    courses = _courses("500 mg", "500 mg")
    courses[0]["status"] = "active"
    assert _both_ways(courses)["changes"] == []
    courses[1]["dosage"] = "1000 mg"
    assert [(c["what"], c["before_dose"]) for c in _both_ways(courses)["changes"]] == [("changed", "500 mg")]


def test_a_renewal_known_only_by_its_year_is_told_as_recorded():
    courses = [_med("Iron", dose="5 mg", start_date="2023-02-03", end_date="2025-01-01", status="discontinued"),
               _med("Iron", dose="5 mg", start_date="2025-01-01", status="active")]
    assert [c["what"] for c in _both_ways(courses)["changes"]] == ["started", "stopped"]


def test_a_renewal_that_ends_the_same_day_is_told_as_stopped():
    courses = [_med("Iron", dose="5 mg", start_date="2025-02-03", end_date="2025-10-02"),
               _med("Iron", dose="5 mg", start_date="2025-10-02", end_date="2025-10-02")]
    assert [(c["what"], c["day"]) for c in _both_ways(courses)["changes"]] == [("stopped", "2025-10-02")]


def test_a_copy_with_no_dose_collapses_into_the_dosed_one():
    days = {"start_date": "2025-10-02", "end_date": "2025-11-03", "status": "discontinued"}
    dosed = _med("Iron", dose="5 mg", provenance={"source_file": "rx.pdf", "source_page": 1}, **days)
    bare = _med(" iron", prescriber="Dr. A", reason="Low iron", provenance={"source_file": "note.pdf"}, **days)
    changes = _both_ways([dosed, bare])["changes"]
    assert [(c["what"], c["dose"], c["source"]["file"]) for c in changes] == [
        ("stopped", "5 mg", "rx.pdf"), ("started", "5 mg", "rx.pdf")]
    active = [_med("Iron", dose="5 mg", start_date="2025-10-02", status="active"),
              _med("Iron", start_date="2025-10-02", status="active", prescriber="Dr. A")]
    found = _both_ways(active)
    assert found["active"] == 1 and found["with_prescriber"] == 1
    # On other days, or with no day at all, nothing says it is the same course.
    assert len(_both_ways([dosed, {**bare, "start_date": "2025-10-03"}])["changes"]) == 4
    assert _both_ways([_med("Iron", dose="5 mg", status="active"), _med("Iron", status="active")])["active"] == 2


def test_a_prescriber_written_two_ways_counts_once():
    meds = [_med("A", status="active", prescriber="Dr. A. Lee"), _med("B", status="active", prescriber="dr. a. lee "),
            _med("C", status="active", prescriber=" ")]
    assert _lines(_built(medications=meds), "Medicines")[-1] == "3 active medicines, 2 of them from 1 prescriber."


# The newest record, and entries with no day

def test_the_newest_record_is_read_from_every_dated_list():
    from src.models import ClinicalTimeline
    read = 0
    for section, field in ClinicalTimeline.model_fields.items():
        if section == "symptoms":
            continue
        for name in field.annotation.__args__[0].model_fields:
            if name.endswith("date") or name.startswith("date_"):
                read += 1
                assert slv.newest_record_day({section: [{name: "2025-12-02"}]}, TODAY) == "2025-12-02", (section, name)
    assert read >= 10
    assert slv.newest_record_day({"symptoms": [_symptom("Cough", ("2025-12-02", "low"))]}, TODAY) is None
    text = _built(vitals=[{"name": "Weight", "measurement_date": "2025-12-01"}])
    assert text["subtitle"].endswith(" · Newest record on file: December 1, 2025")


def test_entries_with_no_day_are_counted_and_nothing_is_called_new_over_them():
    cough = _symptom("Cough", ("2025-10-01", "low"), (None, "low"))
    rash = _symptom("Rash", ("2025-10-02", "low"))
    text = _built(symptoms=[cough, rash])
    assert _lines(text, "What you wrote down") == ["Cough: 1 entry, mild", "Rash: 1 entry, mild (new)"]
    assert _section(text, "What you wrote down")["note"] == (
        "The dated entries begin October 1, 2025. 1 entry has no day.")
    more = _built(symptoms=[cough, rash, _symptom("Ache", (None, "low"), ("soon", "low"))])
    assert _section(more, "What you wrote down")["note"] == (
        "The dated entries begin October 1, 2025. 3 entries have no day.")


# The app's own ranges, told short, and stopped medicines with no stop day

@pytest.mark.parametrize("earlier, told", [
    ([_lab("Glucose", 90, "2025-06-01", 70, 100)], "90 → 105 mg/dL"),
    ([_lab("Glucose", 90, "2025-06-01")], "90 → 105 mg/dL"),
    ([_lab("Glucose", 90, "2025-06-01", 70, 99), _lab("Glucose", 80, "2025-01-01", 70, 100)], "90 → 105 mg/dL"),
    ([_lab("Glucose", "Positive", "2025-06-01")], "105 mg/dL"),
    ([_lab("Glucose", 5, "2025-06-01", unit="mmol/L")], "105 mg/dL"), ([_lab("Glucose", 90, None)], "105 mg/dL")])
@pytest.mark.parametrize("flag, said", [("", ""), ("H", ", flagged in the record")])
def test_a_result_with_the_apps_range_states_its_values_and_its_flag(earlier, told, flag, said):
    now = {**_lab("Glucose", 105, "2025-10-01", 70, 100, flag=flag), "provenance": {"source_file": "a.pdf", "source_page": 3}}
    for stored in ([*earlier, now], [now, *earlier]):
        assert _section(_built(labs=stored), _OWN)["lines"] == [
            {"text": f"Glucose: {told}{said}.", "mark": None, "source": "a.pdf, p. 3"}]


def test_a_result_with_the_apps_range_that_is_no_plain_number_has_no_arrow():
    labs = [_lab("Glucose", 90, "2025-06-01", 70, 100), _worded("Glucose", ">200", 70, 100, flag="H")]
    assert _lines(_built(labs=labs), _OWN) == ["Glucose: >200 mg/dL, flagged in the record."]


def test_the_apps_own_ranges_stand_after_what_moved_toward_and_before_the_rest():
    labs = [_lab("Iron", 200, "2025-06-01", 50, 150), _lab("Iron", 160, "2025-10-01", 50, 150),
            _lab("Glucose", 105, "2025-10-01", 70, 100), _lab("Zinc", 7, "2025-10-01")]
    assert _headings(_built(labs=labs)) == [_TOWARD, _OWN, _LISTED, "Medicines"]


def test_a_stopped_medicine_with_no_stop_day_is_said_to_have_none():
    stopped = _med("Iron", start_date="2020-02-03", status="discontinued")
    assert _lines(_built(medications=[stopped]), "Medicines")[:2] == [
        "No medicine has a start or stop day on or after September 1, 2025.",
        "1 stopped medicine has no stop day on file."]
    two = [stopped, _med("Zinc", start_date="2025-10-02", status="Discontinued")]
    assert _lines(_built(medications=two), "Medicines")[:2] == [
        "Zinc: started October 2, 2025", "2 stopped medicines have no stop day on file."]


@pytest.mark.parametrize("meds", [
    [_med("Iron", start_date="2020-02-03", status=status)] for status in ("active", "prn", "unknown", None)] + [
    [_med("Iron", start_date="2020-02-03", end_date="2021-02-03", status="discontinued")],
    [_med("Iron", start_date="2020-02-03", end_date="2021-02-03", status="discontinued"),
     _med("iron", start_date="2020-02-03", status="discontinued")]])
def test_a_medicine_not_stopped_or_with_its_stop_day_leaves_the_sentence(meds):
    lines = _lines(_built(medications=meds), "Medicines")
    assert lines[0] == "No medicine started or stopped since September 1, 2025 in the records uploaded."
    assert "stopped medicine" not in " ".join(lines[1:])


# One course does not answer for another

_DENIED = "No medicine started or stopped since"
_OLD_COURSE = _med("Metformin", dose="500 mg", start_date="2019-01-05", end_date="2020-02-05", status="discontinued")


@pytest.mark.parametrize("newer, told", [
    ({"start_date": "2023-02-05", "status": "discontinued"}, "1 stopped medicine has no stop day on file."),
    ({"status": "active"}, "1 medicine has no start or stop day on file."),
    ({}, "1 medicine has no start or stop day on file."),
    ({"status": "prn"}, "1 medicine has no start or stop day on file.")])
def test_an_older_course_does_not_hide_a_newer_one_without_its_days(newer, told):
    course = _med("metformin", dose="500mg", **newer)
    for stored in ([_OLD_COURSE, course], [course, _OLD_COURSE], [_OLD_COURSE, course, course]):
        lines = _lines(_built(medications=stored), "Medicines")
        assert told in lines and not any(line.startswith(_DENIED) for line in lines)


@pytest.mark.parametrize("copy", [
    {"start_date": "2019-01-05", "status": "discontinued"}, {"status": "discontinued"}])
def test_a_copy_of_a_course_without_its_stop_day_is_not_counted(copy):
    for stored in ([_OLD_COURSE, _med("Metformin", dose="500 mg", **copy)], [_med("Metformin", dose="500 mg", **copy), _OLD_COURSE]):
        lines = _lines(_built(medications=stored), "Medicines")
        assert lines[0].startswith(_DENIED) and " on file." not in " ".join(lines)


def test_an_undated_ended_course_is_not_a_copy_of_one_still_running():
    running = _med("Iron", start_date="2019-01-05", status="active")
    lines = _lines(_built(medications=[running, _med("Iron", status="discontinued")]), "Medicines")
    assert lines[1:3] == ["1 medicine has no start or stop day on file.", "1 stopped medicine has no stop day on file."]


@pytest.mark.parametrize("earlier, newer", [("Zinc, Serum", "Zinc"), ("Zinc", "Zinc, Serum")])
def test_a_test_named_two_ways_is_not_called_first_in_either_order(earlier, newer):
    labs = [_lab(earlier, 130, "2025-01-01", 50, 100), _lab(newer, 140, "2025-10-01", 50, 100)]
    for stored in (labs, labs[::-1]):
        assert _lines(_built(labs=stored), _AWAY) == [f"{newer}: 140, range 50 to 100 mg/dL. " + _ANOTHER]


@pytest.mark.parametrize("old, new", [(None, None), ("", " "), ("500 mg", None), (None, "500 mg")])
def test_courses_with_a_dose_missing_are_told_as_recorded(old, new):
    courses = [_med("Metformin", dose=old, start_date="2019-01-05", end_date="2025-10-05", status="discontinued"),
               _med("Metformin", dose=new, start_date="2025-10-05", status="active")]
    for stored in (courses, courses[::-1]):
        text = "\n".join(_lines(_built(medications=stored), "Medicines"))
        assert "stopped October 5, 2025" in text and "started October 5, 2025" in text and _DENIED not in text


def _active_until(day, **fields):
    return _med("Metformin", dose="500 mg", start_date="2019-01-05", end_date=day, status="active", **fields)


@pytest.mark.parametrize("day, told", [
    ("2025-10-05", "October 5, 2025"), ("2025-09-01", "September 2025"), ("2025-01-01", "2025"), ("2025-12-12", "December 12, 2025")])
def test_an_active_medicine_with_an_end_day_is_told_as_both(day, told):
    med = _active_until(day, prescriber="Dr. A", reason="Sugar", provenance={"source_file": "rx.pdf", "source_page": 2})
    text = _built(medications=[med])
    assert _section(text, "Medicines")["lines"][0] == {
        "text": f"Metformin 500 mg: listed as active, with an end day of {told} on file.", "mark": None, "source": "rx.pdf, p. 2"}
    assert _lines(text, "Medicines")[1:] == [
        "1 active medicine from 1 prescriber. Newest change on file: Metformin started January 5, 2019."]
    assert _lines(_built(medications=[{**med, "dose": None}]), "Medicines")[0].startswith("Metformin: listed as active")


@pytest.mark.parametrize("day", ["2025-08-31", "2025-12-13"])
def test_an_active_end_before_the_day_or_after_today_prints_nothing(day):
    assert _lines(_built(medications=[_active_until(day)]), "Medicines")[0].startswith(_DENIED)


def test_an_active_course_carried_on_by_another_has_no_line_of_its_own():
    for dose, first in (("500 mg", _DENIED), ("1000 mg", "Metformin: dose changed October 5, 2025, 500 mg → 1000 mg")):
        meds = [_active_until("2025-10-05"), _med("Metformin", dose=dose, start_date="2025-10-05", status="active")]
        for stored in (meds, meds[::-1]):
            lines = _lines(_built(medications=stored), "Medicines")
            assert lines[0].startswith(first) and "listed as active" not in " ".join(lines)


@pytest.mark.parametrize("end, before", [
    ("2026-06-01", []),
    ("2020-06-01", ["No medicine has a start or stop day on or after September 1, 2025."]),
    ("2025-10-05", ["Metformin 500 mg: listed as active, with an end day of October 5, 2025 on file."])])
def test_an_active_end_day_is_never_the_stop_day_of_a_stopped_entry(end, before):
    for start in ("2019-01-05", None):
        meds = [_active_until(end), _med("Metformin", dose="500 mg", start_date=start, status="discontinued")]
        for stored in (meds, meds[::-1]):
            lines = _lines(_built(medications=stored), "Medicines")
            told = [line for line in lines[:-1] if "no start or stop day" not in line]
            assert told == before + ["1 stopped medicine has no stop day on file."]


@pytest.mark.parametrize("status", ["prn", None, "discontinued"])
@pytest.mark.parametrize("end, counted", [("2026-06-01", True), ("2025-12-13", True), ("2025-12-12", False)])
def test_a_day_still_to_come_is_never_the_stop_day_of_a_stopped_entry(status, end, counted):
    meds = [_med("Metformin", dose="500 mg", start_date="2019-01-05", end_date=end, status=status),
            _med("Metformin", dose="500 mg", start_date="2019-01-05", status="discontinued")]
    for stored in (meds, meds[::-1]):
        lines = _lines(_built(medications=stored), "Medicines")
        assert not any(line.startswith(_DENIED) for line in lines)
        assert ("1 stopped medicine has no stop day on file." in lines) == counted


def test_a_dose_that_is_only_spaces_is_no_dose():
    for fields in ({"dose": "  "}, {"dosage": " ", "dose": " "}):
        med = _med("Metformin", start_date="2025-10-05", status="active", **fields)
        assert _lines(_built(medications=[med]), "Medicines")[0] == "Metformin: started October 5, 2025"
    med = _med("Metformin", dosage=" ", dose="500 mg", start_date="2025-10-05", status="active")
    assert _lines(_built(medications=[med]), "Medicines")[0] == "Metformin 500 mg: started October 5, 2025"


# Results marked critical. What to do about one goes by the real date, so these are dated from today.

_CRITICAL = "Marked critical in the records"


def _ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def _on(days):
    return slv.day_text(_ago(days))


def _potassium(value, day, flag="", low=3.5, high=5.1, **fields):
    return {**_lab("Potassium", value, day, low, high, "mmol/L", flag), **fields}


def _inr(value, day, flag):
    return _lab("INR", value, day, 0.8, 1.1, None, flag)


_WARFARIN = [_med("Warfarin", dosage="5 mg", status="active", start_date=_ago(400))]
_FALLING = [_potassium(8.0, _ago(60), "Critical"), _potassium(7.6, _ago(30), "Critical"), _potassium(7.0, _ago(5), "Critical")]
_MISREAD = [_potassium(4.3, "2062-11-02"), _potassium(4.4, _ago(200)), _potassium(7.5, _ago(5), "Critical")]
_INRS = [_inr(2.5, _ago(60), "High"), _inr(6.8, _ago(5), "Critical")]
_OVER_8 = [_potassium(4.3, _ago(200)), _potassium(None, _ago(5), "Critical", value_text=">8.0")]


def _now_sheet(since=None, **timeline):
    text = slv.as_text(slv.front_sheet({"clinical_timeline": timeline}, since or _ago(90)), [])
    _no_banned_words(text)
    return text


def _only_critical(text, *lines):
    """The critical section stands first and holds these lines, and no other section but Medicines is there."""
    assert [s["heading"] for s in text["sections"]] == [_CRITICAL, "Medicines"]
    assert _lines(text, _CRITICAL) == list(lines)


@pytest.mark.parametrize("labs, medicines, line", [
    (_FALLING, [], "Potassium: 7.6 (marked Critical) → 7, range 3.5 to 5.1 mmol/L. Marked Critical in the records. "
                   f"Result dated {_on(5)}. Three results in a row, each lower: 8, 7.6, 7."),
    (_MISREAD, [], "Potassium: 4.4 → 7.5, range 3.5 to 5.1 mmol/L. Marked Critical in the records. "
                   f"Result dated {_on(5)}."),
    (_INRS, _WARFARIN, f"INR: 6.8 on {_on(5)}, marked Critical in the records."),
    (_OVER_8, [], "Potassium: >8.0, range 3.5 to 5.1 mmol/L. The result is not a plain number, so it is not compared. "
                  f"Marked Critical in the records. Result dated {_on(5)}.")])
def test_a_result_marked_critical_stands_first_with_its_mark_and_what_to_do(labs, medicines, line):
    from src.analysis.flag_questions import CRITICAL
    for stored in (labs, labs[::-1]):
        text = _now_sheet(labs=stored, medications=medicines)
        _only_critical(text, line)
        assert _section(text, _CRITICAL)["note"] == CRITICAL


@pytest.mark.parametrize("fields, line", [
    ({"low": 3.5, "high": 5.0}, "Potassium: 7 mmol/L. Marked Critical Low in the records."),
    ({"low": None, "high": None}, f"Potassium: 7 mmol/L ({slv._short_day(_ago(5))}). Marked Critical Low in the records."),
    ({"low": 6, "high": 8}, "Potassium: 7, range 6 to 8 mmol/L. Marked Critical Low in the records, inside the printed range.")])
def test_the_mark_takes_the_place_of_flagged_in_the_record(fields, line):
    _only_critical(_now_sheet(labs=[_potassium(7.0, _ago(5), "LL", **fields)]), f"{line} Result dated {_on(5)}.")


def test_one_marked_critical_over_a_year_ago_has_no_note():
    for since in (_ago(500), _ago(10)):  # the printout asks nothing about one this old, so without a visit since it is left out
        text = _now_sheet(since, labs=[_potassium(7.5, _ago(400), "Critical")])
        if since == _ago(10):
            assert _CRITICAL not in [s["heading"] for s in text["sections"]]
            continue
        _only_critical(text, "Potassium: 7.5, range 3.5 to 5.1 mmol/L, first result on file. Marked Critical in the records. "
                             f"Result dated {_on(400)}.")
        assert _section(text, _CRITICAL)["note"] is None


@pytest.mark.parametrize("day, on", [
    (_ago(40), f" on {_on(40)}"), (None, " (no date in the records)"), ("2062-11-02", " (dated November 2, 2062, which can't be right)")])
def test_a_critical_result_the_sheet_does_not_place_is_told_alone(day, on):
    from src.analysis.flag_questions import CRITICAL
    text = _now_sheet(_ago(10), labs=[_potassium(7.5, day, "Critical")])
    _only_critical(text, f"Potassium: 7.5 mmol/L{on}, marked Critical in the records.")
    assert _section(text, _CRITICAL)["note"] == CRITICAL


def test_an_undated_critical_result_does_not_move_the_dated_ones():
    text = _now_sheet(labs=[_potassium(5.5, _ago(60)), _potassium(5.3, _ago(5)), _potassium(8, None, "Critical")])
    assert _lines(text, _CRITICAL) == ["Potassium: 8 mmol/L (no date in the records), marked Critical in the records."]
    assert _lines(text, "Results that moved toward their range") == ["Potassium: 5.5 → 5.3, range 3.5 to 5.1 mmol/L."]


def test_of_one_day_the_result_marked_critical_is_the_one_told():
    unmarked, marked = _potassium(7.9, _ago(5)), _potassium(7.0, _ago(5), "Critical")
    for stored in ([unmarked, marked], [marked, unmarked]):
        _only_critical(_now_sheet(labs=stored), "Potassium: 7, range 3.5 to 5.1 mmol/L, first result on file. "
                                                f"Marked Critical in the records. Result dated {_on(5)}. Also that day: 7.9.")


def test_two_critical_results_of_one_day_are_both_told_without_a_range():
    labs = [_potassium(7.5, _ago(5), "Critical", None, None), _potassium(None, _ago(5), "Critical", None, None, value_text=">8.0")]
    for stored in (labs, labs[::-1]):
        text = "\n".join(_lines(_now_sheet(labs=stored), _CRITICAL))
        assert "7.5 mmol/L" in text and ">8.0 mmol/L" in text


@pytest.mark.parametrize("more, also", [([], "2, marked Critical Low"), ([_potassium(5.4, _ago(5), "High")], "2, marked Critical Low; 5.4")])
def test_another_critical_result_of_that_day_says_its_mark(more, also):
    labs = [_potassium(7.0, _ago(5), "Critical"), _potassium(2.0, _ago(5), "Critical Low"), *more]
    for stored in (labs, labs[::-1]):
        _only_critical(_now_sheet(labs=stored), "Potassium: 7, range 3.5 to 5.1 mmol/L, first result on file. "
                                                f"Marked Critical in the records. Result dated {_on(5)}. Also that day: {also}.")


def test_another_critical_inr_of_that_day_says_its_mark():
    labs = [_inr(6.8, _ago(5), "Critical"), _inr(7.5, _ago(5), "HH"), _inr(2.5, _ago(5), "High")]
    for stored in (labs, labs[::-1]):
        _only_critical(_now_sheet(labs=stored, medications=_WARFARIN),
                       f"INR: 7.5 on {_on(5)}, marked Critical High in the records. Also that day: 6.8, marked Critical; 2.5.")


@pytest.mark.parametrize("before, now, heading, line", [
    (_potassium(7.5, _ago(7), "Critical"), _potassium(5.4, _ago(5), "High"), "Results that moved toward their range",
     "Potassium: 7.5 (marked Critical) → 5.4, range 3.5 to 5.1 mmol/L."),
    (_potassium(None, _ago(7), "Critical", value_text=">8.0"), _potassium(5.4, _ago(5), "High"), _AWAY,
     f"Potassium: 5.4, range 3.5 to 5.1 mmol/L. Before it: >8.0 mmol/L (marked Critical, {slv._short_day(_ago(7))}). "
     "That result has no number or no range on file, so the two are not compared."),
    (_potassium(7.5, _ago(7), "Critical", high=5.0), _potassium(5.4, _ago(5), "High", high=5.0),
     "Not compared: the range on file may be the app's own",
     "Potassium: 7.5 (marked Critical) → 5.4 mmol/L, flagged in the record.")])
def test_a_critical_result_before_the_newest_says_its_mark(before, now, heading, line):
    for stored in ([before, now], [now, before]):
        text = _now_sheet(labs=stored)
        assert [s["heading"] for s in text["sections"]] == [heading, "Medicines"] and _lines(text, heading) == [line]


def test_a_copy_without_its_unit_is_not_told_again():
    bare = _potassium(7.5, _ago(5), "Critical", None, None, unit=None)
    labs = [bare, _potassium(7.5, _ago(5), "Critical"), _potassium(4.4, _ago(200))]
    for stored in (labs, labs[::-1]):
        _only_critical(_now_sheet(labs=stored), "Potassium: 4.4 → 7.5, range 3.5 to 5.1 mmol/L. "
                                                f"Marked Critical in the records. Result dated {_on(5)}.")
    other = _now_sheet(labs=[{**bare, "value": 7.9}, *labs[1:]])
    assert len(_lines(other, _CRITICAL)) == 2  # another number is another result


def test_a_copy_flagged_otherwise_does_not_hide_the_critical_mark():
    copies = [_potassium(7.0, _ago(5), "High", provenance={"source_file": "a.pdf"}), _potassium(7.0, _ago(5), "Critical")]
    for stored in (copies, copies[::-1]):
        assert "Marked Critical in the records." in _lines(_now_sheet(labs=stored), _CRITICAL)[0]


def test_a_bare_c_inside_the_range_on_file_is_not_called_critical():
    text = _now_sheet(labs=[_potassium(4.0, _ago(5), "C", low=3.5, high=5.0)])
    assert _CRITICAL not in [s["heading"] for s in text["sections"]]


def test_the_ones_with_a_note_come_first_then_the_newest_then_by_name():
    labs = [{**_potassium(7, _ago(days), "Critical"), "name": name} for name, days in (
        ("Assay old", 400), ("Assay b", 40), ("Assay a", 40), ("Assay z", 5))]
    lines = _lines(_now_sheet(_ago(500), labs=labs), _CRITICAL)
    assert [line.split(":")[0] for line in lines] == ["Assay z", "Assay a", "Assay b", "Assay old"]


def test_the_sheet_and_the_printout_agree_on_what_is_critical(tmp_path):
    from src.analysis.flag_questions import CRITICAL
    from src.analysis.visit_prep import VisitPrepGenerator
    generator = VisitPrepGenerator()
    generator._generate_narrative = lambda sections: None
    renamed = [{**lab, "name": "Potassium, Plasma"} for lab in _MISREAD], [{**lab, "name": "Potassium, Whole Blood"} for lab in _OVER_8]
    calm = [_potassium(4.4, _ago(5))]
    for labs in (_FALLING + _INRS + renamed[0] + renamed[1], calm):
        prep = generator.generate({"clinical_timeline": {"labs": labs, "medications": _WARFARIN}, "analysis": {}}, _ago(90))
        noted = [row["name"] for row in prep["flagged_labs"] if row["note"]]
        section = next((s for s in prep["front_sheet"]["sections"] if s["heading"] == _CRITICAL), {"lines": [], "note": None})
        assert len(noted) == (4 if labs is not calm else 0)
        assert set(noted) <= {line["text"].split(":")[0] for line in section["lines"]}
        assert section["note"] == (CRITICAL if noted else None)
        path = tmp_path / "v.docx"
        generator.generate_docx(prep, path)
        assert (_CRITICAL in _word_lines(path)) == bool(noted)


def test_only_the_critical_section_with_its_note_is_urgent():
    for days, urgent in ((5, [_CRITICAL]), (400, [])):
        text = _now_sheet(_ago(500), labs=[_potassium(7.5, _ago(days), "Critical"), _lab("Iron", 30, _ago(5), 50, 150)])
        assert text["sections"][0]["heading"] == _CRITICAL and len(text["sections"]) == 3
        assert all(type(s["urgent"]) is bool for s in text["sections"])
        assert [s["heading"] for s in text["sections"] if s["urgent"]] == urgent
    assert not any(s["urgent"] for s in _sheet()["sections"])


def test_the_word_file_prints_the_urgent_note_as_a_warning(tmp_path):
    from src.analysis.flag_questions import CRITICAL
    generator, _ = _sample_prep()
    timeline = {"labs": [_potassium(7.5, _ago(5), "Critical")]}
    path = tmp_path / "v.docx"
    generator.generate_docx(generator.generate({"clinical_timeline": timeline, "analysis": {}}, _ago(90)), path)
    paragraphs = Document(str(path)).paragraphs
    warning = next(p for p in paragraphs if p.text == f"⚠ {CRITICAL}")
    dose = next(p for p in paragraphs if p.text.startswith("A change of dose is listed only"))
    assert all(run.bold and run.font.color.rgb is None for run in warning.runs)
    assert all(not run.bold and str(run.font.color.rgb) == "808080" for run in dose.runs)
    assert warning.paragraph_format.space_after == dose.paragraph_format.space_after
    assert warning.paragraph_format.line_spacing == dose.paragraph_format.line_spacing == 1.0


def test_the_screen_draws_the_urgent_note_as_the_warning_further_down():
    code = _screen_between("_vpFrontSheet: function", "_vpSinceControl: function")
    assert 'add(card, "p", section.urgent ? "critical-note" : "visit-prep-section-desc", section.note)' in code
    assert code.count("critical-note") == 1
    assert ".critical-note {" in Path("src/ui/static/styles.css").read_text()


def test_the_sample_patient_has_no_critical_section():
    sheet = slv.front_sheet(ui._build_demo_profile(), None, TODAY)
    assert sheet["labs"].pop("critical") == []
    headings = [s["heading"] for s in _sheet()["sections"]]
    assert _CRITICAL not in headings and "critical" not in _all_text(_sheet()).lower()


# The Word file and the routes

def _sample_prep(since=None):
    from src.analysis.visit_prep import VisitPrepGenerator
    generator = VisitPrepGenerator()
    generator._generate_narrative = lambda sections: None
    return generator, generator.generate(ui._build_demo_profile(), since=since)

def _word_lines(path):
    return [p.text for p in Document(str(path)).paragraphs if p.text.strip()]

def _before_the_page_break(path):
    """The paragraphs up to the first page break."""
    before = []
    for paragraph in Document(str(path)).paragraphs:
        if any(br.get(qn("w:type")) == "page" for br in paragraph._p.iter(qn("w:br"))):
            return before
        before.append(paragraph)
    raise AssertionError("no page break")

def test_the_word_file_opens_with_the_sheet(tmp_path):
    generator, sections = _sample_prep("2025-09-01")
    lines = _word_lines(generator.generate_docx(sections, tmp_path / "prep.docx"))
    assert lines.index("Since September 1, 2025") < lines.index("Results that moved away from their range") < lines.index("Active Conditions")
    assert any(line.startswith("● eGFR: 82 → 78") for line in lines)
    assert any(line.startswith("○ Creatinine: 0.9") for line in lines)

def test_the_sheet_prints_marks_sources_and_notes_and_ends_with_a_page_break(tmp_path):
    from src.report.lab_charts import CONVERSATION_STARTER
    generator, sections = _sample_prep()
    sections["front_sheet"] = {
        "title": "Since September 1, 2025", "subtitle": "The day you chose",
        "closing": CONVERSATION_STARTER,
        "sections": [
            {"heading": "Lines", "note": "A note under them.", "lines": [
                {"text": "Outside", "mark": "out", "source": "labs.pdf, page 2"},
                {"text": "Inside", "mark": "in", "source": None},
                {"text": "Unmarked", "mark": None, "source": None}]},
            {"heading": "Only a note", "note": "Nothing to list.", "lines": []}]}
    path = generator.generate_docx(sections, tmp_path / "prep.docx")
    sheet = _before_the_page_break(path)
    texts = [p.text for p in sheet if p.text]
    assert texts[texts.index("Since September 1, 2025"):] == [
        "Since September 1, 2025", "The day you chose",
        "Lines", "● Outside  labs.pdf, page 2", "○ Inside", "Unmarked", "A note under them.",
        "Only a note", "Nothing to list."]
    assert texts.count(CONVERSATION_STARTER) == 1
    paragraphs = {p.text: p for p in sheet}
    assert paragraphs["Since September 1, 2025"].style.name == "Heading 1"
    assert paragraphs["Lines"].runs[0].bold
    gray = [paragraphs["The day you chose"].runs[0], paragraphs["A note under them."].runs[0],
            paragraphs["● Outside  labs.pdf, page 2"].runs[-1]]
    assert all(str(run.font.color.rgb) == "808080" for run in gray)

@pytest.mark.parametrize("sheet", ["missing", None])
def test_a_word_file_without_a_sheet_prints_as_before(sheet, tmp_path):
    generator, sections = _sample_prep()
    sections.pop("front_sheet")
    plain = _word_lines(generator.generate_docx(sections, tmp_path / "plain.docx"))
    if sheet is None:
        sections.update(front_sheet=None, front_sheet_error=True)
    path = generator.generate_docx(sections, tmp_path / "prep.docx")
    assert _word_lines(path) == plain
    assert not any(line.startswith("Since ") for line in plain)
    xml = Document(str(path)).element.xml
    assert xml.index("Active Conditions") < (xml.find('w:type="page"') % len(xml))

def _visit_prep_client(monkeypatch, tmp_path):
    from src.analysis.visit_prep import VisitPrepGenerator
    monkeypatch.setattr(ui, "_profile_data", ui._sample_to_open())
    monkeypatch.setattr(ui, "_passphrase", "only for this test")
    monkeypatch.setattr(ui, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(VisitPrepGenerator, "_generate_narrative", lambda self, sections: None)
    monkeypatch.setitem(ui.app.config, "TESTING", True)
    return ui.app.test_client()

def test_the_visit_prep_page_takes_the_day_the_sheet_starts_from(monkeypatch, tmp_path):
    client = _visit_prep_client(monkeypatch, tmp_path)
    title = lambda **post: client.post("/api/visit-prep", **post).get_json()["front_sheet"]["title"]
    suggested = title(json={})
    assert title(json={"since": "2025-09-01"}) == "Since September 1, 2025" != suggested
    for since in ("nonsense", 20250901, ["2025-09-01"], None):
        assert title(json={"since": since}) == suggested
    assert title() == suggested
    assert title(json=["2025-09-01"]) == suggested

def test_the_download_builds_the_sheet_from_the_same_day(monkeypatch, tmp_path):
    client = _visit_prep_client(monkeypatch, tmp_path)
    answer = client.get("/api/visit-prep/download?since=2025-09-01")
    assert answer.status_code == 200, answer.get_data(as_text=True)[:200]
    headings = [p.text for p in Document(io.BytesIO(answer.data)).paragraphs if p.style.name == "Heading 1"]
    assert headings[0] == "Since September 1, 2025"

def _screen_source():
    return Path("src/ui/static/app.js").read_text()

def _screen_between(first, after):
    source = _screen_source()
    start = source.index(first)
    return source[start:source.index(after, start)]

def _screen_sheet_code():
    return _screen_between("_vpDayWords: function", "_vpEvidenceRow: function")

def test_the_screen_draws_the_sheet_and_sends_the_day():
    source = _screen_source()
    assert "data.front_sheet" in source and "visit-prep-since" in source and "_visitPrepSince" in source
    start = source.index("_renderVisitPrep: function")
    assert source.index("data.front_sheet", start) < source.index("data.chart_count", start)
    assert "innerHTML" not in source[start:source.index("data.chart_count", start)]

def test_the_screen_asks_for_the_chosen_day_and_downloads_the_same_one():
    asked = _screen_between("prepareForVisit: async function", "closeVisitPrep: function")
    assert "JSON.stringify(since ? { since: since } : {})" in asked
    download = _screen_between("downloadVisitPrep: function", "_renderVisitPrep: function")
    assert '"?since=" + encodeURIComponent(since)' in download

def test_the_screen_offers_three_kinds_of_day_and_says_when_the_sheet_failed():
    code = _screen_sheet_code()
    for words in ('"The suggested day"', '"Another day\\u2026"', '"Change the day"',
                  '"visit-prep-since"', '"visit-prep-since-day"'):
        assert words in code, words
    assert ('"The front sheet could not be put together this time. The rest of Visit Prep is below."'
            in _screen_source())

def test_the_screen_keeps_the_day_in_memory_and_reads_it_without_a_time_zone():
    code = _screen_sheet_code()
    assert "innerHTML" not in code and "localStorage" not in code and "cookie" not in code
    # Only today's date is read from the clock; a day on file is never parsed.
    assert code.count("new Date(") == code.count("new Date()")

def test_the_date_box_waits_for_the_button_or_enter():
    code = _screen_sheet_code()
    for words in ('"visit-prep-since-go"', '"Show this day"', '"button"', '"visit-prep-since-hint"',
                  '"Choose a day up to today."', '"status"'):
        assert words in code, words
    for event in ('input.addEventListener("change"', 'input.addEventListener("input"',
                  "input.onchange", "input.oninput"):
        assert event not in code, event
    assert 'go.addEventListener("click", apply)' in code
    assert 'input.addEventListener("keydown"' in code and 'event.key !== "Enter"' in code

def test_the_sheets_paragraphs_are_set_tight_in_word_and_the_rest_is_not(tmp_path):
    generator, sections = _sample_prep("2025-09-01")
    path = generator.generate_docx(sections, tmp_path / "prep.docx")
    sheet = _before_the_page_break(path)
    title = next(i for i, p in enumerate(sheet) if p.text.startswith("Since "))
    headings = {section["heading"] for section in sections["front_sheet"]["sections"]}
    body = [p for p in sheet[title + 1:] if p.text]
    assert len(body) > 30 and headings <= {p.text for p in body}
    for paragraph in body:
        space = paragraph.paragraph_format
        assert space.space_before.pt == (6 if paragraph.text in headings else 0), paragraph.text
        assert space.space_after.pt == 2 and space.line_spacing == 1, paragraph.text
    rest = Document(str(path)).paragraphs[len(sheet) + 1:]
    assert rest and all(p.paragraph_format.space_after is None for p in rest)

@pytest.mark.parametrize("function, after", [
    ("unlock: async function", "_showMainUI: function"),
    ("createProfile: async function", "activateProfile: async function"),
    ("activateProfile: async function", "deleteProfile: async function"),
    ("resetVault: async function", "// ── View Navigation"),
    ("loadDemoData: async function", "exitDemoData: async function"),
    ("exitDemoData: async function", "loadPersistenceStatus: async function")])
def test_the_chosen_day_is_forgotten_wherever_the_open_profile_changes(function, after):
    code = _screen_between(function, after)
    assert code.count("App._visitPrepSince = null;") == 1
    # Only once the change went through: after the request, before anything is redrawn.
    assert code.index("await api(") < code.index("App._visitPrepSince = null;") < code.index("} catch (e)")

def test_the_show_button_is_as_large_as_the_date_box():
    styles = Path("src/ui/static/styles.css").read_text()
    rule = re.search(r"\.visit-prep-since-row \.btn \{(.*?)\}", styles, re.S)[1]
    assert "font-size: 16px" in rule and "min-height: 48px" in rule


# Whose range it is, when the stored result says so


def _from(source, *args, **kwargs):
    return {**_lab(*args, **kwargs), "reference_range_source": source}


def test_a_range_the_record_printed_is_compared_even_when_it_equals_the_apps():
    text = _built(labs=[_from("record", "Glucose", 90, "2025-06-01", 70, 100),
                        _from("record", "Glucose", 105, "2025-10-01", 70, 100)])
    assert _lines(text, _AWAY) == ["Glucose: 90 → 105, range 70 to 100 mg/dL."]
    assert _OWN not in _headings(text) and _APPS not in _headings(text)


@pytest.mark.parametrize("low, high", [(70, 100), (60, 110)])  # (60, 110): from an older table
def test_a_range_the_app_filled_in_is_never_told_as_the_records(low, high):
    text = _built(labs=[_from("app", "Glucose", 90, "2025-06-01", low, high),
                        _from("app", "Glucose", 105, "2025-10-01", low, high, flag="H")])
    assert _section(text, _APPS) == {
        "heading": _APPS,
        "lines": [{"text": "Glucose: 90 → 105 mg/dL, flagged in the record.", "mark": None, "source": None}],
        "note": "The app filled these ranges in from its own table, so nothing is measured against them.",
        "urgent": False}
    assert _OWN not in _headings(text) and _AWAY not in _headings(text)
    assert f"{low} to {high}" not in _all_text(text)


def test_what_is_known_and_what_is_not_are_listed_apart():
    text = _built(labs=[_from("app", "Glucose", 105, "2025-10-01", 70, 100),
                        _lab("Potassium", 4.1, "2025-10-01", 3.5, 5.0, unit="mEq/L")])
    assert _lines(text, _APPS) == ["Glucose: 105 mg/dL."]
    assert _lines(text, _OWN) == ["Potassium: 4.1 mEq/L."]


def test_an_earlier_result_with_a_range_the_app_filled_in_is_not_compared():
    before = _from("app", "Glucose", 130, "2025-06-01", 70, 100)
    assert _lines(_built(labs=[before, _from("record", "Glucose", 120, "2025-10-01", 70, 100)]), _AWAY) == [
        "Glucose: 120, range 70 to 100 mg/dL. Before it: 130 (Jun 2025). The range stored with that result is "
        "the app's own, so the two are not compared."]


@pytest.mark.parametrize("order", [1, -1])
def test_of_two_copies_the_one_whose_range_the_record_printed_is_told(order):
    copies = [_from("record", "Glucose", 105, "2025-10-01", 70, 100), _from("app", "Glucose", 105, "2025-10-01", 70, 100),
              _lab("Glucose", 105, "2025-10-01", 70, 100)][::order]
    assert _lines(_built(labs=copies), _AWAY) == ["Glucose: 105, range 70 to 100 mg/dL, first result on file."]
    # Without it, the copy nobody can tell apart may still be the record's.
    rest = [lab for lab in copies if lab.get("reference_range_source") != "record"]
    assert _headings(_built(labs=rest))[0] == _OWN


def test_the_opened_samples_results_are_all_compared():
    today = date(2025, 12, 20)
    labs = ui._sample_to_open(today)["clinical_timeline"]["labs"]
    found = slv.lab_changes(labs, "2025-09-01", today)
    assert found["app_range"] == []
    away = {line["name"]: line for line in found["moved_away"]}
    assert away["HbA1c"]["range"] == "4 to 5.6 %" and away["HbA1c"]["before"]["value"] == "7.8"


# Where the chart of labs, medicines and symptoms is

def _with_the_chart(sections):
    """The printout's sections as the app hands them over: with the records the chart is drawn from."""
    from src.report.one_axis import readings_of
    profile = ui._build_demo_profile()
    return {**sections, "timeline": profile["clinical_timeline"], "readings": readings_of(profile)}

def test_the_sample_patients_sheet_says_where_the_chart_is():
    chart = _sheet()["chart"]
    assert chart == {"heading": "Over time", "screen": slv.CHART["screen"], "print": slv.CHART["print"]}
    assert f'"{slv.CHART_TAB}"' in chart["screen"] and f'"{slv.CHART_PAGE}"' in chart["print"]
    from src.analysis.text_match import mentions
    assert not [word for word in slv.BANNED for words in slv.CHART.values() if mentions(words, word)]

def test_the_chart_is_not_pointed_to_when_there_is_nothing_to_set_side_by_side():
    assert _built(labs=[_lab("Iron", 50, "2025-10-01", 60, 170)])["chart"] is None
    assert _built()["chart"] is None

def test_a_chart_that_fails_leaves_the_sheet_standing_without_the_pointer(monkeypatch):
    from src.report import one_axis
    monkeypatch.setattr(one_axis, "sheet", lambda *a, **k: 1 / 0)
    text = _sheet()
    assert text["chart"] is None and text["sections"]

def test_the_tab_the_screen_names_is_in_the_app():
    page = Path("src/ui/static/index.html").read_text()
    assert f">{slv.CHART_TAB}</button>" in page
    script = Path("src/ui/static/app.js").read_text()
    assert "sheet.chart.heading" in script and "sheet.chart.screen" in script

def test_the_word_file_points_to_the_chart_page_it_holds(tmp_path):
    generator, sections = _sample_prep("2025-09-01")
    path = generator.generate_docx(_with_the_chart(sections), tmp_path / "prep.docx")
    first_page = [p.text for p in _before_the_page_break(path)]
    assert first_page[first_page.index("Over time") + 1] == slv.CHART["print"]
    assert first_page.index("Three things to ask") < first_page.index("Over time")
    headings = [p.text for p in Document(str(path)).paragraphs if p.style.name.startswith("Heading")]
    assert slv.CHART_PAGE in headings

def test_the_word_file_points_to_no_chart_page_it_does_not_hold(tmp_path):
    generator, sections = _sample_prep("2025-09-01")
    lines = _word_lines(generator.generate_docx(sections, tmp_path / "prep.docx"))
    assert slv.CHART_PAGE not in lines
    assert "Over time" not in lines and slv.CHART["print"] not in lines
