"""The pattern rules: one rule per condition, tried on invented records.

Every record in tests/fixtures/pattern_records.json is made up. "expected" is what the rules
give for it: the condition, and the parts of its rule that were found.
"""

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from src.analysis import deep_insights
from src.analysis.diagnostic_engine import cross_specialty
from src.analysis.diagnostic_engine.cross_specialty import SYSTEMIC_DISEASE_TRIADS, CrossSpecialtyEngine
from src.ui import app as app_module

RECORDS = json.loads((Path(__file__).parent / "fixtures" / "pattern_records.json").read_text())
RATINGS = ("severity", "confidence", "total_hits", "total_possible", "threshold")


@pytest.fixture(autouse=True)
def no_local_model(monkeypatch):
    monkeypatch.setattr(cross_specialty, "call_local_text_model", lambda *args, **kwargs: None)


def alerts_for(profile) -> dict:
    """The pattern alerts for a profile, by condition."""
    found = CrossSpecialtyEngine().analyze(profile)
    return {alert["disease"]: alert for alert in found if alert["connection_type"] == "pattern_database"}


def record(label) -> dict:
    """A copy of the invented record whose label starts this way."""
    return copy.deepcopy(next(entry["profile"] for entry in RECORDS if entry["label"].startswith(label)))


def textbook(condition) -> dict:
    """A copy of the first invented record that shows a condition."""
    return copy.deepcopy(next(
        entry["profile"] for entry in RECORDS
        if any(found["condition"] == condition for found in entry["expected"])
    ))


def person(**timeline) -> dict:
    return {"clinical_timeline": timeline}


def lab(name, value=None, flag=None, day="2026-10-01", **more) -> dict:
    return {"name": name, "value": value, "flag": flag, "test_date": day, **more}


def medicines(*names) -> list:
    return [{"name": name, "status": "active"} for name in names]


# ── The 134 invented records ────────────────────────────────

@pytest.mark.parametrize("entry", RECORDS, ids=lambda entry: entry["label"])
def test_an_invented_record_gives_the_alerts_its_findings_call_for(entry):
    found = {condition: sorted(alert["found"]) for condition, alert in alerts_for(entry["profile"]).items()}

    assert found == {expected["condition"]: expected["because"] for expected in entry["expected"]}


def test_every_condition_is_shown_by_an_invented_record():
    shown = {expected["condition"] for entry in RECORDS for expected in entry["expected"]}

    assert shown == set(SYSTEMIC_DISEASE_TRIADS)


@pytest.mark.parametrize("entry", RECORDS, ids=lambda entry: entry["label"])
def test_no_alert_carries_a_rating_or_a_count(entry):
    for alert in alerts_for(entry["profile"]).values():
        assert not set(RATINGS) & set(alert)
        assert alert["matched_labs"] == []
        assert alert["matched_symptoms"], "an alert shows the lines it rests on"


# ── What an alert shows ─────────────────────────────────────

def test_an_alert_shows_the_persons_own_lines():
    alert = alerts_for(person(labs=[lab("Ferritin", 6, "Low", unit="ng/mL")]))["Iron Deficiency"]

    assert alert["matched_symptoms"] == ["Ferritin 6 ng/mL (low), October 1, 2026"]


def test_a_test_that_was_never_done_is_named_as_missing():
    alert = alerts_for(person(diagnoses=[{"name": "Hypercalcemia", "status": "Active"}]))["Hyperparathyroidism"]

    assert alert["matched_symptoms"] == ["Diagnosis: Hypercalcemia", "No parathyroid hormone result in these records"]
    assert alert["recommendation"] == "My calcium is high. Has my parathyroid hormone been measured?"


def test_the_deciding_test_changes_the_question():
    labs = [lab("Calcium", 11.4, "High", unit="mg/dL"), lab("PTH, Intact", 120, "High", unit="pg/mL")]

    alert = alerts_for(person(labs=labs))["Hyperparathyroidism"]

    assert alert["matched_symptoms"] == [
        "Calcium 11.4 mg/dL (high), October 1, 2026", "PTH, Intact 120 pg/mL (high), October 1, 2026",
    ]
    assert alert["recommendation"] == (
        "My calcium is high and my parathyroid hormone is not low. Could my parathyroid glands be overactive?"
    )


def test_a_normal_parathyroid_hormone_beside_a_high_calcium_still_asks():
    labs = [lab("Calcium", 11.4, "High"), lab("PTH", 48, "Normal")]

    assert "Hyperparathyroidism" in alerts_for(person(labs=labs))


def test_a_low_parathyroid_hormone_stops_the_alert():
    labs = [lab("Calcium", 11.4, "High"), lab("PTH", 4, "Low")]

    assert "Hyperparathyroidism" not in alerts_for(person(labs=labs))


def test_the_newest_result_decides():
    labs = [lab("Ferritin", 6, "Low", day="2024-03-01"), lab("Ferritin", 60, "Normal", day="2026-10-01")]

    assert alerts_for(person(labs=labs)) == {}


@pytest.mark.parametrize("label, condition, question", [
    ("One lab result: ferritin high", "Hemochromatosis",
     "My ferritin is high. Has my transferrin saturation been measured?"),
    ("Textbook case: Hemochromatosis", "Hemochromatosis",
     "My transferrin saturation is high. Should I be tested for hemochromatosis (iron overload)?"),
    ("One diagnosis: iron deficiency anemia", "Iron Deficiency",
     "My records name iron deficiency. Has the cause been found?"),
    ("Ferritin low (iron deficiency)", "Iron Deficiency",
     "My ferritin is low, which means too little iron. Has the cause been looked for?"),
    ("Textbook case: Hypothyroidism", "Hypothyroidism", "My TSH is high. Could my thyroid be underactive?"),
    ("Textbook case: Vitamin D Deficiency", "Vitamin D Deficiency",
     "My vitamin D is low. Do I need treatment, and when should it be measured again?"),
    ("Textbook case: Lupus", "Lupus (SLE)",
     "My ANA test is positive, and my records name a butterfly rash on the face, swollen joints and a low "
     "complement level. Should I be checked for lupus?"),
    ("Textbook case: Cushing", "Cushing's Syndrome",
     "My records name a high cortisol in urine, easy bruising and wide purple stretch marks. Could a steroid "
     "medicine (tablets, inhalers, creams or injections) explain this, and if not, what is the next step?"),
    ("A positive celiac test + iron deficiency anemia", "Celiac Disease",
     "My celiac antibody test is positive. What is the next step to confirm or rule out celiac disease?"),
], ids=lambda value: value if len(value) < 50 else None)
def test_the_question_is_about_the_finding(label, condition, question):
    assert alerts_for(record(label))[condition]["recommendation"] == question


def test_every_question_can_be_read_to_a_doctor():
    for entry in RECORDS:
        for alert in alerts_for(entry["profile"]).values():
            question = alert["recommendation"]
            assert question.endswith("?") and question.startswith(("My ", "I ", "A ", "One ")), question
            assert "{" not in question and "  " not in question, question


def test_a_part_of_the_rule_that_is_no_finding_is_not_shown_as_one():
    woman = alerts_for(record("Textbook case: Polycystic"))["Polycystic Ovary Syndrome (PCOS)"]
    assert woman["matched_symptoms"] == [
        "Symptom: Irregular periods", "Symptom: Hirsutism",
    ]

    skin = person(
        diagnoses=[{"name": "Dermatitis herpetiformis", "status": "Active"}],
        labs=[lab("Tissue transglutaminase IgA", value_text="Negative")],
    )
    assert alerts_for(skin)["Celiac Disease"]["matched_symptoms"] == ["Diagnosis: Dermatitis herpetiformis"]


def test_one_line_is_shown_once():
    alert = alerts_for(record("Textbook case: Complex Regional"))["Complex Regional Pain Syndrome (CRPS)"]

    assert alert["matched_symptoms"].count("Symptom: Allodynia") == 1


def test_a_negative_test_stops_the_question_whether_to_test():
    gut = person(symptoms=[{"symptom_name": "Chronic diarrhea"}, {"symptom_name": "Weight loss"}])
    assert "Celiac Disease" in alerts_for(gut)

    gut["clinical_timeline"]["labs"] = [lab("Tissue transglutaminase IgA", value_text="Negative")]
    assert "Celiac Disease" not in alerts_for(gut)


def test_a_drop_in_blood_pressure_on_standing_is_not_pots():
    name = "POTS (Postural Orthostatic Tachycardia Syndrome)"
    profile = textbook(name)
    assert name in alerts_for(profile)

    profile["clinical_timeline"].setdefault("diagnoses", []).append(
        {"name": "Orthostatic hypotension", "status": "Active"})

    assert name not in alerts_for(profile)


# ── An illness the record already names ─────────────────────

NAMED = [(condition, name) for condition, entry in SYSTEMIC_DISEASE_TRIADS.items() for name in entry.get("known_as", ())]


@pytest.mark.parametrize("condition, name", NAMED, ids=lambda value: value)
def test_an_illness_already_in_the_record_is_not_suggested(condition, name):
    profile = textbook(condition)
    assert condition in alerts_for(profile)

    profile["clinical_timeline"].setdefault("diagnoses", []).append({"name": name.title(), "status": "Active"})

    assert condition not in alerts_for(profile)


def test_most_conditions_name_what_the_record_would_call_them():
    without = {condition for condition, entry in SYSTEMIC_DISEASE_TRIADS.items() if not entry.get("known_as")}

    # A recorded iron deficiency is itself the finding: the question is whether its cause was found.
    assert without == {"Iron Deficiency", "Medicine review"}


@pytest.mark.parametrize("status", ["Resolved", "In remission", "Historical"])
def test_an_illness_of_the_past_is_not_suggested_as_new(status):
    profile = textbook("Lupus (SLE)")
    profile["clinical_timeline"]["diagnoses"].append({"name": "Systemic lupus erythematosus", "status": status})

    assert "Lupus (SLE)" not in alerts_for(profile)


@pytest.mark.parametrize("entry", [
    {"name": "Family history of lupus", "status": "Active"},
    {"name": "Lupus", "status": "Ruled out"},
    {"name": "Possible lupus", "status": "Active"},
    {"name": "Lupus anticoagulant positive", "status": "Active"},
], ids=lambda entry: f"{entry['name']} ({entry['status']})")
def test_an_illness_the_person_does_not_have_does_not_hide_the_alert(entry):
    profile = textbook("Lupus (SLE)")
    profile["clinical_timeline"]["diagnoses"].append(entry)

    assert "Lupus (SLE)" in alerts_for(profile)


# ── The medicine review ─────────────────────────────────────

def test_five_medicines_bring_the_question_of_a_review():
    names = ["Metformin 500 mg", "Lisinopril", "Atorvastatin", "Omeprazole", "Aspirin"]

    alert = alerts_for(person(medications=medicines(*names)))["Medicine review"]

    assert alert["matched_symptoms"] == [
        "Medicines you take now (5): Metformin 500 mg, Lisinopril, Atorvastatin, Omeprazole, Aspirin",
    ]
    assert alert["recommendation"] == "I take 5 medicines. Could you or a pharmacist go through the whole list with me?"
    assert "Don't stop any medicine on your own." in alert["description"]


def test_four_medicines_do_not():
    assert alerts_for(person(medications=medicines("Metformin", "Lisinopril", "Atorvastatin", "Omeprazole"))) == {}


def test_a_stopped_medicine_and_a_second_strength_are_not_counted():
    listed = medicines("Metformin", "Metformin 1000 mg", "Lisinopril", "Atorvastatin", "Omeprazole")
    listed.append({"name": "Glipizide", "status": "discontinued"})

    assert alerts_for(person(medications=listed)) == {}


def test_no_syndrome_is_made_of_taking_many_medicines():
    assert "Polypharmacy Syndrome" not in SYSTEMIC_DISEASE_TRIADS
    assert "syndrome" not in SYSTEMIC_DISEASE_TRIADS["Medicine review"]["description"].lower()


def test_complaints_without_medicines_bring_no_review():
    assert alerts_for(record("Dizziness, falls, constipation")) == {}


# ── Sex and age ─────────────────────────────────────────────

def test_the_ovary_question_is_for_a_woman_before_menopause():
    profile = record("Textbook case: Polycystic")
    name = "Polycystic Ovary Syndrome (PCOS)"
    assert name in alerts_for(profile)

    for demographics in (
        {"biological_sex": "female", "age": 58},
        {"biological_sex": "female", "birth_year": date.today().year - 58},
        {"biological_sex": "male", "age": 28},
        {},
    ):
        assert name not in alerts_for({**profile, "demographics": demographics}), demographics

    for demographics in ({"biological_sex": "Female"}, {"biological_sex": "female", "birth_year": date.today().year - 30}):
        assert name in alerts_for({**profile, "demographics": demographics}), demographics


# ── Where a rule comes from ─────────────────────────────────

def test_an_alert_names_its_source_and_a_newer_edition():
    alert = alerts_for(record("Textbook case: Multiple Sclerosis"))["Multiple Sclerosis (MS)"]
    entry = SYSTEMIC_DISEASE_TRIADS["Multiple Sclerosis (MS)"]

    assert alert["diagnostic_source"] == entry["diagnostic_source"]
    assert alert["diagnostic_source"].startswith("2017 Revised McDonald Criteria for Diagnosis of MS")
    assert alert["newer_edition"] == (
        "Diagnosis of Multiple Sclerosis: 2024 Revisions of the McDonald Criteria (Lancet Neurol 2025)"
    )


def test_an_alert_without_a_newer_edition_names_none():
    assert alerts_for(record("Textbook case: Lupus"))["Lupus (SLE)"]["newer_edition"] == ""


def test_an_alert_says_who_wrote_its_rule():
    told = alerts_for(record("Textbook case: Lupus"))["Lupus (SLE)"]["evidence_source"]

    assert "pattern database" in told
    assert "No doctor has reviewed" in told
    assert "clinically documented" not in told and "validated" not in told.lower()


def test_every_condition_has_what_an_alert_needs():
    for condition, entry in SYSTEMIC_DISEASE_TRIADS.items():
        assert entry["specialties"] and entry["description"] and entry["diagnostic_source"], condition
        assert entry["findings"] and callable(entry["rule"]) and entry["question"], condition
        assert set(entry.get("not_shown", ())) <= set(entry["findings"]), condition
        assert "symptoms" not in entry and "lab_markers" not in entry, condition


# ── The descriptions, corrected ─────────────────────────────

@pytest.mark.parametrize("condition, gone", [
    ("POTS (Postural Orthostatic Tachycardia Syndrome)", "EDS and MCAS"),
    ("Ehlers-Danlos Syndrome (EDS)", "disorders affecting collagen"),
    ("Fibromyalgia", "Labs are typically normal"),
    ("Vitamin B12 Deficiency", "often gets missed"),
    ("Vitamin B12 Deficiency", "psychiatrist"),
    ("Vitamin D Deficiency", "mood and immune"),
    ("Vitamin D Deficiency", "autoimmune"),
    ("Obstructive Sleep Apnea", "drives"),
    ("Obstructive Sleep Apnea", "the root cause is disrupted sleep"),
    ("Paraneoplastic Syndrome", "immune system's response to a hidden cancer causes"),
    ("Marfan Syndrome", "flexibility"),
    ("Lead Toxicity", "treated separately"),
    ("Hypothyroidism", "psychiatrist"),
    ("Pheochromocytoma", "misdiagnosed"),
    ("Granulomatosis with Polyangiitis (Wegener's)", "starts with"),
    ("Complex Regional Pain Syndrome (CRPS)", "dismissed"),
])
def test_a_description_no_longer_says_what_no_source_backs(condition, gone):
    assert gone not in SYSTEMIC_DISEASE_TRIADS[condition]["description"]


@pytest.mark.parametrize("condition, said", [
    ("Ehlers-Danlos Syndrome (EDS)", "many of which affect collagen"),
    ("Cushing's Syndrome", "steroid medicine"),
    ("Fibromyalgia", "No test shows it"),
    ("Antiphospholipid Syndrome (APS)", "pregnancy losses"),
    ("Hyperparathyroidism", "a routine calcium test finds it"),
    ("Obstructive Sleep Apnea", "is linked with"),
    ("Obstructive Sleep Apnea", "low oxygen"),
    ("Paraneoplastic Syndrome", "hormones the tumor itself makes"),
    ("Granulomatosis with Polyangiitis (Wegener's)", "often affects"),
    ("Polycystic Ovary Syndrome (PCOS)", "polyendocrine metabolic ovarian syndrome"),
])
def test_a_description_says_what_its_source_says(condition, said):
    assert said in SYSTEMIC_DISEASE_TRIADS[condition]["description"]


# ── Alerts saved earlier ────────────────────────────────────

# As the rule that counted a third of a list saved it.
COUNTED = {
    "type": "systemic_correlation", "connection_type": "pattern_database", "disease": "Hemochromatosis",
    "specialties": ["Hepatology", "Endocrinology"], "severity": "high", "description": "Iron overload.",
    "matched_symptoms": ["fatigue", "joint pain"], "matched_labs": ["ferritin"],
    "total_hits": 3, "total_possible": 19, "threshold": 2,
}


def saved_patterns(patient) -> list:
    found, _ = deep_insights.compute_deep_insight(patient, "cross_specialty")
    return [alert["disease"] for alert in found["connections"]]


def test_alerts_the_counting_rule_saved_are_computed_again():
    patient = person(labs=[lab("Ferritin", 6, "Low")])
    inputs = deep_insights._relevant_inputs(patient, "cross_specialty")
    patient["analysis"] = {"cross_specialty_patterns": {
        "insight_type": "cross_specialty", "generated_at": "2026-12-01T00:00:00", "provenance": [],
        "input_fingerprint": deep_insights._fingerprint({"engine": 3, **inputs}),
        "data": {"connections": [COUNTED]},
    }}

    assert saved_patterns(patient) == ["Iron Deficiency"]


def test_a_change_of_age_or_sex_computes_the_alerts_again():
    name = "Polycystic Ovary Syndrome (PCOS)"
    patient = record("Textbook case: Polycystic")
    assert name in saved_patterns(patient)

    patient["demographics"] = {**patient["demographics"], "age": 58}
    assert name not in saved_patterns(patient)

    patient["demographics"] = {"biological_sex": "female", "birth_year": date.today().year - 30}
    assert name in saved_patterns(patient)

    patient["demographics"] = {"biological_sex": "male", "birth_year": date.today().year - 30}
    assert name not in saved_patterns(patient)


def test_an_unchanged_record_keeps_its_saved_alerts():
    patient = record("Textbook case: Polycystic")
    deep_insights.compute_deep_insight(patient, "cross_specialty")

    _, changed = deep_insights.compute_deep_insight(patient, "cross_specialty")

    assert not changed


# ── The sample patient ──────────────────────────────────────

def test_the_sample_patient_gets_two_questions():
    found = alerts_for(app_module._build_demo_profile())

    assert {condition: sorted(alert["found"]) for condition, alert in found.items()} == {
        "Vitamin B12 Deficiency": ["feeling", "risk", "tired"],
        "Medicine review": ["five_or_more_medicines"],
    }
    assert found["Vitamin B12 Deficiency"]["recommendation"] == (
        "My records name numbness or tingling and tiredness, together with a medicine or condition that can "
        "lower vitamin B12. Has my vitamin B12 been measured?"
    )
    assert found["Vitamin B12 Deficiency"]["matched_symptoms"][-1].startswith("Medicine: Metformin")
