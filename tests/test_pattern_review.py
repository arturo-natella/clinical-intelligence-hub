"""
What an independent review found in the pattern rules on December 29, 2026.

Each case here was run against the engine first and did the wrong thing: it raised an alert the
record doesn't call for, hid one it does call for, put something untrue into the question, or
crashed. Every record is invented, and nothing touches the network.
"""
import copy

import pytest

from src.analysis import deep_insights
from src.analysis.diagnostic_engine import cross_specialty as table
from src.analysis.diagnostic_engine.cross_specialty import PATTERN_SOURCE, SYSTEMIC_DISEASE_TRIADS
from src.analysis.diagnostic_engine.evidence_match import build_evidence
from test_pattern_rules import alerts_for, lab, medicines, person
from test_pattern_wording import in_the_report, no_local_model, on_the_map, found_for  # noqa: F401

APS = "Antiphospholipid Syndrome (APS)"
MS = "Multiple Sclerosis (MS)"
ADDISON = "Addison's Disease"
IRON = "Iron Deficiency"
CELIAC = "Celiac Disease"
B12 = "Vitamin B12 Deficiency"
SJOGREN = "Sjögren's Syndrome"
HPT = "Hyperparathyroidism"
UNREAD = "result with no normal range beside it. What does it show?"


def dx(*names, status="Active") -> list:
    return [{"name": name, "status": status} for name in names]


def sy(*names) -> list:
    return [{"symptom_name": name} for name in names]


def scan(text) -> list:
    return [{"modality": "CT", "study_date": "2026-01-01", "description": text}]


def note(text) -> list:
    return [{"symptom_name": "Leg pain", "episodes": [{"description": text}]}]


def positive(name, day="2026-10-01") -> dict:
    return lab(name, value_text="Positive", day=day)


def negative(name, day="2026-10-01") -> dict:
    return lab(name, value_text="Negative", day=day)


LA = positive("Lupus Anticoagulant")


# ── A lab result that says "no" ──────────────────────────────

@pytest.mark.parametrize("profile, alert", [
    (person(labs=[lab("Lupus Anticoagulant", value_text="No lupus anticoagulant was detected")], diagnoses=dx("DVT")), APS),
    (person(labs=[lab("Oligoclonal Bands, CSF", value_text="No oligoclonal bands detected")]), MS),
    (person(labs=[lab("Anti-Hu Antibody", value_text="No antibody detected")]), "Paraneoplastic Syndrome"),
    (person(labs=[lab("Anti-Hu Antibody", value_text="Not positive")]), "Paraneoplastic Syndrome"),
    (person(labs=[lab("Lyme Antibody", value_text="No antibodies detected")], diagnoses=dx("Lumbar radiculopathy")),
     "Lyme Disease"),
], ids=["no ... was detected", "no bands detected", "no antibody detected", "not positive", "no antibodies detected"])
def test_a_result_that_says_nothing_was_found_is_negative(profile, alert):
    assert alert not in alerts_for(profile)


# ── A low or high result the app could not read ──────────────

@pytest.mark.parametrize("row", [
    lab("Ferritin", 6, "Below normal"),
    lab("Ferritin", 6, "Below low normal"),
    lab("Ferritin", 6, "LO"),
    lab("Ferritin", 6, "Deficient"),
    lab("Ferritin", value_text="6 (L)"),
    lab("Ferritin", value_text="6 L"),
    lab("Ferritin", value_text="Low"),
    lab("Ferritin", value_text="<10", reference_low=10, reference_high=300),
], ids=["below normal", "below low normal", "LO", "deficient", "6 (L)", "6 L", "the word alone", "<10, range from 10"])
def test_a_low_result_is_read_as_low_however_the_lab_marks_it(row):
    assert IRON in alerts_for(person(labs=[row]))


def test_a_result_above_the_top_of_its_range_is_high():
    assert "Hypothyroidism" in alerts_for(person(labs=[lab("TSH", value_text=">100", reference_low=0.4, reference_high=100)]))


def test_low_normal_is_still_normal():
    assert IRON not in alerts_for(person(labs=[lab("Ferritin", 31, "Low normal")]))


# ── Which row is the test ───────────────────────────────────

@pytest.mark.parametrize("test, name", [
    ("CORTISOL", "Cortisol (PM)"),
    ("CORTISOL", "Cortisol (Post Dexamethasone)"),
    ("VITAMIN_D", "Vitamin D (1,25-Dihydroxy)"),
    ("SODIUM", "Sodium (Urine)"),
    ("POTASSIUM", "Potassium (Urine)"),
    ("CALCIUM", "Calcium (Urine)"),
    ("HEMOGLOBIN", "Hemoglobin (A1c)"),
    ("ALBUMIN", "Albumin (CSF)"),
    ("SATURATION", "Saturation (O2)"),
    ("TSH", "Free T4 with reflex TSH"),
    ("TSH", "Free T4 w/ Reflex to TSH"),
])
def test_a_word_in_brackets_or_in_front_can_make_it_another_test(test, name):
    assert not getattr(table, test).fits({"name": name})


@pytest.mark.parametrize("test, name", [
    ("CORTISOL", "Cortisol (AM)"),
    ("HEMOGLOBIN", "Hemoglobin (Hgb)"),
    ("B12", "Vitamin B12 (Cobalamin)"),
    ("SODIUM", "Sodium (Na)"),
    ("POTASSIUM", "Potassium (K)"),
    ("CALCIUM", "Calcium (Ca)"),
    ("VITAMIN_D", "Vitamin D (25-OH)"),
    ("FERRITIN", "Ferritin (Serum)"),
    ("CK", "Creatine Kinase (CK)"),
    ("TSH", "TSH with reflex to Free T4"),
    ("TSH", "TSH w/ Reflex to FT4"),
    ("TSH", "Thyroid Stimulating Hormone (TSH)"),
])
def test_the_same_test_under_its_usual_names_still_fits(test, name):
    assert getattr(table, test).fits({"name": name})


@pytest.mark.parametrize("profile, alert", [
    (person(labs=[lab("Cortisol (PM)", 2, "Low"), lab("Cortisol (AM)", 15, "Normal")]), ADDISON),
    (person(labs=[lab("Sodium (Urine)", 10, "Low")], symptoms=sy("Salt craving")), ADDISON),
    (person(labs=[lab("Vitamin D (1,25-Dihydroxy)", 10, "Low")]), "Vitamin D Deficiency"),
    (person(labs=[lab("Hemoglobin (A1c)", 4, "Low"), lab("MCV", 70, "Low")]), IRON),
    (person(labs=[lab("Free T4 with reflex TSH", 3.4, "High")]), "Hypothyroidism"),
], ids=["evening cortisol", "urine sodium", "active vitamin D", "hemoglobin A1c", "free T4"])
def test_another_test_of_a_similar_name_raises_no_alert(profile, alert):
    assert alert not in alerts_for(profile)


# ── Two different tests on two different days ───────────────

@pytest.mark.parametrize("profile, alert", [
    (person(labs=[lab("tTG IgA", 85, "High", day="2026-03-01"), negative("Endomysial Antibody", "2026-04-01")]), CELIAC),
    (person(labs=[positive("Lupus Anticoagulant", "2026-03-01"), negative("Cardiolipin IgG", "2026-04-01")],
            diagnoses=dx("DVT")), APS),
    (person(labs=[lab("tTG IgA", 85, "High", day="2026-03-01"), negative("tTG IgG", "2026-04-01")]), CELIAC),
], ids=["tTG then endomysial", "lupus anticoagulant then cardiolipin", "IgA then IgG"])
def test_a_later_negative_on_another_test_does_not_erase_a_positive(profile, alert):
    assert alert in alerts_for(profile)


def test_a_later_negative_on_the_same_test_does():
    retested = person(labs=[lab("tTG IgA", 85, "High", day="2026-03-01"), negative("tTG IgA", "2026-04-01")])

    assert CELIAC not in alerts_for(retested)


# ── A deciding test that was done ───────────────────────────
# "Has my vitamin B12 been measured?" is untrue when it has. A result the app can read as not
# low answers the question; one it cannot read is the thing to ask about.

@pytest.mark.parametrize("profile, alert", [
    (person(labs=[lab("Vitamin B12", 1500, "High")], medications=medicines("Metformin"), symptoms=sy("Fatigue")), B12),
    (person(labs=[lab("Cortisol, AM", 15, "Normal")], symptoms=sy("Salt craving", "Hypotension")), ADDISON),
    (person(labs=[negative("SSA Antibody")], symptoms=sy("Dry eyes", "Dry mouth", "Parotid swelling")), SJOGREN),
    (person(labs=[lab("Calcium", 9.5, "Normal")], diagnoses=dx("Hypercalcemia")), HPT),
    (person(labs=[lab("Hemoglobin", 14, "Normal"), lab("MCV", 70, "Low")], diagnoses=dx("Anemia")), IRON),
], ids=["B12 high", "cortisol normal", "SSA negative", "calcium normal now", "hemoglobin normal now"])
def test_a_test_that_answered_the_question_stops_the_alert(profile, alert):
    assert alert not in alerts_for(profile)


@pytest.mark.parametrize("profile, alert, named", [
    (person(labs=[lab("Vitamin B12", 350)], medications=medicines("Metformin"), symptoms=sy("Fatigue")), B12, "vitamin B12"),
    (person(labs=[lab("Cortisol, AM", 15)], symptoms=sy("Salt craving", "Hypotension")), ADDISON, "cortisol"),
    (person(labs=[lab("SSA Antibody", 12)], symptoms=sy("Dry eyes", "Dry mouth", "Parotid swelling")), SJOGREN,
     "SSA (Ro) antibody"),
    (person(labs=[lab("tTG IgA", 85)], symptoms=sy("Chronic diarrhea", "Weight loss")), CELIAC, "celiac antibody"),
    (person(labs=[lab("Calcium", 11.5, "High"), lab("PTH", 4)]), HPT, "parathyroid hormone"),
], ids=["B12", "cortisol", "SSA", "celiac", "PTH"])
def test_a_number_with_no_mark_and_no_range_is_asked_about_not_called_normal(profile, alert, named):
    question = alerts_for(profile)[alert]["recommendation"]

    assert question.endswith(f" {named} {UNREAD}") and "My records hold a" in question
    assert "been measured" not in question and "be measured" not in question and "be tested" not in question


def test_a_number_with_no_mark_and_no_range_is_not_read_as_normal():
    unmarked = build_evidence(person(labs=[lab("PTH", 4)]))

    assert unmarked.find_lab(table.PTH, "normal") == ""
    assert unmarked.find_lab(table.PTH, "unread") == "PTH 4, October 1, 2026"


def test_a_negative_celiac_test_is_not_asked_for_again():
    skin = person(labs=[negative("tTG IgA")], diagnoses=dx("Dermatitis herpetiformis"))

    assert alerts_for(skin)[CELIAC]["recommendation"] == (
        "My records name dermatitis herpetiformis, a skin condition that goes with celiac disease, and a "
        "negative celiac antibody test. Is anything more needed to rule celiac disease out?"
    )


def test_a_cortisol_that_was_measured_is_not_asked_for_again():
    measured = person(labs=[lab("ACTH", 90, "High"), lab("Cortisol, AM", 15, "Normal")], symptoms=sy("Salt craving"))

    assert alerts_for(measured)[ADDISON]["recommendation"] == (
        "My ACTH is high and my cortisol is not low, and my records name salt craving. What does the high ACTH mean?"
    )


def test_a_diagnosis_marked_resolved_with_a_year_is_over():
    old = person(diagnoses=dx("Hypercalcemia", status="Resolved 2019"))

    assert HPT not in alerts_for(old)


# ── What a sentence says about a finding ────────────────────

@pytest.mark.parametrize("text, term", [
    ("Pt. has no hx. of DVT.", "dvt"),
    ("Neg. for DVT", "dvt"),
    ("Fam. hx. of DVT", "dvt"),
    ("FH: DVT", "dvt"),
    ("F/H DVT", "dvt"),
    ("Half-brother has DVT", "dvt"),
    ("Great-aunt with DVT", "dvt"),
    ("Nephews with DVT", "dvt"),
    ("Grandson with DVT", "dvt"),
    ("DVT r/o", "dvt"),
    ("DVT (-)", "dvt"),
    ("DVT study negative", "dvt"),
    ("DVT is not currently present", "dvt"),
    ("DVT on ultrasound was ruled out", "dvt"),
    ("No evidence that the patient has DVT", "dvt"),
    ("Probable DVT", "dvt"),
    ("Likely DVT", "dvt"),
    ("CT angiogram for pulmonary embolism", "pulmonary embolism"),
    ("CT chest pulmonary embolism protocol", "pulmonary embolism"),
    ("Reason for exam: pulmonary embolism", "pulmonary embolism"),
    ("MRI brain stroke protocol", "stroke"),
    ("MRI brain. Indication: demyelinating disease. Normal study.", "demyelinating"),
    ("DVT, ruled out", "dvt"),
    ("DVT, negative", "dvt"),
    ("Leg swelling, possible DVT", "dvt"),
    ("Differential: DVT, cellulitis", "dvt"),
    ("Indication: DVT", "dvt"),
    ("Has not been diagnosed with DVT", "dvt"),
    ("No evidence of confirmed DVT", "dvt"),
])
def test_a_sentence_that_does_not_say_the_person_has_it_is_no_finding(text, term):
    assert build_evidence(person(symptoms=note(text))).find_text(term) == ""


@pytest.mark.parametrize("text, term", [
    ("DVT, no longer on warfarin", "dvt"),
    ("DVT, negative for PE", "dvt"),
    ("Hypertension, possible CKD", "hypertension"),
    ("Dry eyes, possible blepharitis", "dry eye"),
    ("Osteoporosis, risk of falls", "osteoporosis"),
    ("MRI brain with and without contrast: demyelinating lesions in the periventricular white matter", "demyelinating"),
    ("CT chest without contrast: bilateral hilar lymphadenopathy", "hilar lymphadenopathy"),
    ("CT chest to evaluate for cough showed bilateral hilar lymphadenopathy", "hilar lymphadenopathy"),
    ("CT angiogram for pulmonary embolism: positive for pulmonary embolism in the right lower lobe", "pulmonary embolism"),
    ("Admitted for pulmonary embolism", "pulmonary embolism"),
    ("Ultrasound for leg swelling: DVT in the left femoral vein", "dvt"),
    ("Rule out DVT: DVT present in the left leg", "dvt"),
    ("Polycystic ovaries on ultrasound", "polycystic ovary"),
    ("The patient has DVT", "dvt"),
])
def test_a_sentence_that_says_the_person_has_it_is_a_finding(text, term):
    assert build_evidence(person(symptoms=note(text))).find_text(term)


def test_an_illness_in_the_record_is_known_whatever_follows_the_comma():
    recorded = person(labs=[lab("TSH", 9, "High")], diagnoses=dx("Hypothyroidism, no longer on levothyroxine"))

    assert "Hypothyroidism" not in alerts_for(recorded)


def test_a_dip_on_a_heart_tracing_is_not_a_low_mood():
    mood = SYSTEMIC_DISEASE_TRIADS["Wilson's Disease"]["findings"]["mood"][1]

    assert mood(build_evidence(person(symptoms=note("ST depression in V4-V6")))) == ""
    assert mood(build_evidence(person(diagnoses=dx("Depression"))))


def test_a_lens_out_of_place_is_not_a_joint_out_of_place():
    eyes = person(diagnoses=dx("Joint hypermobility", "Lens subluxation", "Easy bruising"))

    assert "Ehlers-Danlos Syndrome (EDS)" not in alerts_for(eyes)


def test_one_complaint_fills_one_part_of_a_rule():
    one = person(symptoms=sy("Allodynia", "Swelling", "Tremor"))

    assert "Complex Regional Pain Syndrome (CRPS)" not in alerts_for(one)


# ── The medicines a person takes now ────────────────────────

def five(**fields) -> list:
    return [{"name": name, **fields} for name in ("Aa", "Bb", "Cc", "Dd", "Ee")]


@pytest.mark.parametrize("fields", [
    {"status": "unknown", "end_date": "2019-01-01"},
    {"status": "inactive"},
], ids=["ended in 2019", "inactive"])
def test_a_medicine_that_ended_is_not_counted(fields):
    assert "Medicine review" not in alerts_for(person(medications=five(**fields)))


def test_a_medicine_that_ends_later_is_counted():
    assert "Medicine review" in alerts_for(person(medications=five(status="active", end_date="2099-01-01")))


def test_one_medicine_is_counted_once_however_it_is_written():
    listed = medicines("Metformin 500 mg", "Metformin HCl 500 mg", "Metformin ER 750 mg", "Lisinopril", "Lisinopril tablet")

    assert build_evidence(person(medications=listed)).medicines == ["Metformin 500 mg", "Lisinopril"]


# ── Who the person is ───────────────────────────────────────

@pytest.mark.parametrize("sex", ["F", "female", "Female", "woman"])
def test_a_woman_is_a_woman_however_the_profile_writes_it(sex):
    profile = {
        "demographics": {"biological_sex": sex, "age": 30},
        **person(symptoms=sy("Irregular periods", "Hirsutism")),
    }

    assert "Polycystic Ovary Syndrome (PCOS)" in alerts_for(profile)


# ── A record the app cannot read ────────────────────────────

@pytest.mark.parametrize("profile", [
    {"clinical_timeline": None},
    person(labs=None, diagnoses=None, medications=None, symptoms=None, imaging=None, genetics=None),
    person(labs=[{"name": "Ferritin", "value": 6, "flag": ["Low"], "test_date": "2026-10-01"}]),
    person(diagnoses=[{"name": ["Anemia"], "status": ["Active"]}]),
    person(symptoms=[{"symptom_name": ["Fatigue"], "episodes": [{"description": ["tired"], "triggers": ["work"]}]}]),
    {"clinical_timeline": {}, "demographics": "female, 54"},
    {"clinical_timeline": {}, "demographics": {"age": "inf"}},
], ids=["no timeline", "empty lists", "a list as a mark", "a list as a name", "lists in a symptom", "text as demographics",
        "an endless age"])
def test_an_odd_record_does_not_stop_the_analysis(profile):
    assert isinstance(alerts_for(profile), dict)


# ── A finding the cloud analysis and the table both name ────

HEMOCHROMATOSIS = {
    "title": "Hemochromatosis", "description": "Found by the cloud analysis.", "severity": "moderate",
    "specialties": ["Hepatology"], "patient_data_points": ["Invented data point"], "connection_type": "cloud_analysis",
    "supporting_literature": [{"title": "An invented paper", "journal": "Invented Journal", "year": 2020}],
}
IRON_OVERLOAD = person(labs=[lab("Ferritin", 500, "High"), lab("Transferrin Saturation", 60, "High")])
NOT_REVIEWED = f"Based on: {PATTERN_SOURCE}"


def both_layers() -> dict:
    """One finding, named by the cloud analysis and by the table, and merged into the cloud's entry."""
    return copy.deepcopy({**IRON_OVERLOAD, "analysis": {"cross_disciplinary": [HEMOCHROMATOSIS]}})


def test_the_report_still_says_where_the_tables_part_comes_from(tmp_path):
    finding = [line.strip() for line in in_the_report(both_layers(), "Hemochromatosis", tmp_path)]

    assert NOT_REVIEWED in finding
    assert f"Source: {SYSTEMIC_DISEASE_TRIADS['Hemochromatosis']['diagnostic_source']}" in finding
    assert [line for line in finding if line.startswith("Because of: Invented data point; ") and "Ferritin 500 (high)" in line]
    assert [line for line in finding if line.startswith("Supporting literature: An invented paper")]


def test_the_report_names_the_tables_source_once(tmp_path):
    no_papers = both_layers()
    del no_papers["analysis"]["cross_disciplinary"][0]["supporting_literature"]

    finding = [line.strip() for line in in_the_report(no_papers, "Hemochromatosis", tmp_path)]

    assert [line for line in finding if line.startswith(("Based on: ", "Source: "))] == [
        NOT_REVIEWED, f"Source: {SYSTEMIC_DISEASE_TRIADS['Hemochromatosis']['diagnostic_source']}"]


def test_the_map_says_so_beside_the_clouds_own_basis():
    own = both_layers()
    own["analysis"]["cross_disciplinary"][0]["evidence_source"] = "The cloud analysis's own basis"

    [finding] = found_for(own).values()
    shown = on_the_map([finding])["Hemochromatosis"]

    assert "Based on: The cloud analysis's own basis" in shown and NOT_REVIEWED in shown
    assert f"Source: {SYSTEMIC_DISEASE_TRIADS['Hemochromatosis']['diagnostic_source']}" in shown


def test_results_saved_before_these_fixes_are_computed_again():
    assert deep_insights.INSIGHT_ENGINE_VERSIONS["cross_specialty"] > 4


def test_the_map_still_says_so_too():
    [finding] = found_for(both_layers()).values()

    assert finding["connection_type"] == "cloud_analysis" and finding["also_matched_by"] == ["pattern_database"]
    assert NOT_REVIEWED in on_the_map([finding])["Hemochromatosis"]
