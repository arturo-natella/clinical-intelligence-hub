"""
How the pattern rules read a record.

A lab result counts only under its own test's name and in the direction asked for. Text counts
in whole words, and not when the sentence denies the finding, gives it as the reason for a test,
names it as one possibility or speaks of a relative. A medicine is never a lab result. Every
match comes back as the person's own line. Every record here is invented.
"""

import pytest

from src.analysis.diagnostic_engine.evidence_match import Evidence, LabNames, build_evidence


def record(**timeline):
    return build_evidence({"clinical_timeline": timeline})


def lab(name, value=None, flag=None, day="2026-10-01", **more):
    return {"name": name, "value": value, "flag": flag, "test_date": day, **more}


def diagnosed(*names, status="Active"):
    return record(diagnoses=[{"name": name, "status": status} for name in names])


def noted(text):
    """A symptom the person logged, with one note under it."""
    return record(symptoms=[{"symptom_name": "Note", "episodes": [{"description": text}]}])


# ── Labs: only the test's own name ──────────────────────────

EVERYDAY_MEDICINES = [
    "Warfarin sodium 5 mg", "Losartan potassium 50 mg", "Calcium citrate with vitamin D",
    "Vitamin B12 1000 mcg", "Levothyroxine sodium 75 mcg", "Ferrous sulfate 325 mg",
]


@pytest.mark.parametrize("test, direction", [
    (("sodium",), "low"),
    (("potassium",), "high"),
    (("calcium",), "high"),
    (("vitamin b12", "b12"), "low"),
    (("vitamin d",), "low"),
    (("rf", "rheumatoid factor"), "positive"),
])
def test_a_medicine_is_never_a_lab_result(test, direction):
    taking = record(medications=[{"name": name, "status": "active"} for name in EVERYDAY_MEDICINES])

    assert taking.find_lab(test, direction) == ""
    assert taking.find_lab(test, "any") == ""


def test_a_medicine_is_not_read_as_a_complaint_or_a_diagnosis_either():
    taking = record(medications=[{"name": name, "status": "active"} for name in EVERYDAY_MEDICINES])

    assert taking.find_text("calcium", "potassium", "sodium", "vitamin b12", "warfarin") == ""


@pytest.mark.parametrize("written, test", [
    ("Coronary calcium score", ("calcium",)),
    ("Calcium, urine", ("calcium",)),
    ("TSH receptor antibody", ("tsh", "thyroid stimulating hormone")),
    ("Hemoglobin A1c", ("hemoglobin",)),
    ("pH", ("lead", "blood lead")),
    ("Protein", ("serum protein electrophoresis", "spep")),
    ("Vitamin D, 1,25-Dihydroxy", ("vitamin d", "25-hydroxyvitamin d")),
    ("Cortisol, 24-hour urine", ("cortisol",)),
])
def test_another_test_with_a_similar_name_does_not_count(written, test):
    assert record(labs=[lab(written, 9, "High")]).find_lab(test, "high") == ""


@pytest.mark.parametrize("written, test", [
    ("Calcium, Total", ("calcium",)),
    ("Ferritin, Serum", ("ferritin",)),
    ("PTH, Intact", ("pth", "parathyroid hormone")),
    ("TSH, 3rd generation", ("tsh",)),
    ("CK (creatine kinase)", ("creatine kinase",)),
    ("Lead, Blood", ("lead",)),
    ("Lead, Venous", ("lead",)),
    ("Potassium, Venous", ("potassium",)),
])
def test_the_same_test_under_another_spelling_counts(written, test):
    assert record(labs=[lab(written, 9, "High")]).find_lab(test, "high")


def test_words_a_rule_calls_harmless_leave_it_the_same_test():
    hu = LabNames("anti-hu", also=("antibody", "antibodies", "igg"))

    def positive(written, test):
        return record(labs=[lab(written, flag="Positive")]).find_lab(test, "positive")

    assert positive("Anti-Hu antibody", hu)
    assert positive("Anti-Hu antibodies, IgG", hu)
    assert positive("Anti-Hu receptor antibody", hu) == ""
    assert positive("Anti-Hu antibody", ("anti-hu",)) == ""


# ── Labs: only the direction asked for ──────────────────────

def test_a_result_counts_only_in_the_direction_asked_for():
    low = record(labs=[lab("Ferritin", 6, "Low")])

    assert low.find_lab(("ferritin",), "low")
    assert low.find_lab(("ferritin",), "high") == ""
    assert low.find_lab(("ferritin",), "normal") == ""


def test_a_normal_result_is_normal_and_nothing_else():
    normal = record(labs=[lab("Ferritin", 120, "Normal", reference_low=30, reference_high=400)])

    assert normal.find_lab(("ferritin",), "normal")
    assert normal.find_lab(("ferritin",), "high") == ""
    assert normal.find_lab(("ferritin",), "low") == ""
    assert normal.find_lab(("ferritin",), "abnormal") == ""


def test_without_a_mark_the_printed_range_decides():
    b12 = record(labs=[lab("Vitamin B12", 140, reference_low=200, reference_high=900)])

    assert b12.find_lab(("vitamin b12",), "low")
    assert b12.find_lab(("vitamin b12",), "normal") == ""


def test_short_marks_and_numbers_written_as_text_are_read():
    glucose = record(labs=[
        {"test_name": "Fasting Glucose", "value": "156", "flag": "H", "reference_low": 70, "reference_high": 100},
    ])

    assert glucose.find_lab(("glucose",), "high")
    assert glucose.find_lab(("glucose",), "low") == ""


def test_an_unmarked_result_without_a_range_is_not_counted_as_abnormal():
    """The lab's own mark decides, as on the Labs page. Without one nothing says the result is off,
    and nothing says it is normal either: a rule asks what such a result shows."""
    unmarked = record(labs=[lab("Vitamin B12", 350)])

    assert unmarked.find_lab(("vitamin b12",), "normal") == ""
    assert unmarked.find_lab(("vitamin b12",), "unread")
    assert unmarked.find_lab(("vitamin b12",), "low") == ""
    assert unmarked.find_lab(("vitamin b12",), "abnormal") == ""


def test_abnormal_means_either_direction():
    ratio = ("free light chain ratio",)

    assert record(labs=[lab("Free light chain ratio", 0.1, "Low")]).find_lab(ratio, "abnormal")
    assert record(labs=[lab("Free light chain ratio", 9, "High")]).find_lab(ratio, "abnormal")


def test_the_newest_result_of_a_test_decides_whatever_it_is_called():
    names = ("pth", "parathyroid hormone")
    pth = record(labs=[
        lab("PTH, Intact", 95, "High", day="2024-03-01"),
        lab("Parathyroid hormone", 40, "Normal", day="2026-10-01"),
    ])

    assert pth.find_lab(names, "high") == ""
    assert pth.find_lab(names, "normal")


def test_rows_of_one_day_are_read_together():
    """A lab prints one test as several rows: the screen, the titer, the pattern."""
    names = LabNames("ana", also=("titer", "screen"))
    ana = record(labs=[
        {"name": "ANA titer", "value_text": "1:320", "test_date": "2026-10-01"},
        {"name": "ANA screen", "value_text": "Positive", "test_date": "2026-10-01"},
    ])

    assert ana.find_lab(names, "positive") == "ANA screen Positive, October 1, 2026"
    assert ana.find_lab(names, "normal") == ""


def test_a_normal_row_beside_an_abnormal_one_of_the_same_day_is_not_normal():
    calcium = record(labs=[lab("Calcium", 9.8, "Normal"), lab("Calcium, Total", 11.4, "High")])

    assert calcium.find_lab(("calcium",), "high")
    assert calcium.find_lab(("calcium",), "normal") == ""


def test_a_test_listed_without_a_result_is_no_result():
    listed = record(labs=[{"name": "Ferritin", "test_date": "2026-10-01"}])

    assert listed.find_lab(("ferritin",), "any") == ""
    assert listed.find_lab(("ferritin",), "normal") == ""


# ── Labs: positive and negative ─────────────────────────────

@pytest.mark.parametrize("result", [
    {"value_text": "Positive"},
    {"flag": "Positive"},
    {"value": "Positive"},
    {"value_text": "Reactive"},
    {"value_text": "Detected"},
    {"value": 45, "flag": "Abnormal"},
    {"value": 45, "flag": "High"},
    {"value_text": "1:320", "flag": "Abnormal"},
], ids=str)
def test_a_positive_result_is_read_from_the_value_the_text_or_the_mark(result):
    ana = record(labs=[{"name": "ANA", "test_date": "2026-10-01", **result}])

    assert ana.find_lab(("ana",), "positive")
    assert ana.find_lab(("ana",), "normal") == ""


@pytest.mark.parametrize("result", [
    {"value_text": "Negative"},
    {"flag": "Negative"},
    {"value": "Negative"},
    {"value_text": "Non-reactive"},
    {"value_text": "Not detected"},
    {"value_text": "None detected"},
    {"value_text": "Negative", "flag": "Normal"},
], ids=str)
def test_a_negative_result_is_not_positive(result):
    ana = record(labs=[{"name": "ANA", "test_date": "2026-10-01", **result}])

    assert ana.find_lab(("ana",), "positive") == ""
    assert ana.find_lab(("ana",), "normal")


@pytest.mark.parametrize("word", ["Equivocal", "Indeterminate", "Borderline"])
def test_an_unclear_result_is_neither_positive_nor_normal(word):
    ana = record(labs=[{"name": "ANA", "test_date": "2026-10-01", "value_text": word}])

    assert ana.find_lab(("ana",), "positive") == ""
    assert ana.find_lab(("ana",), "normal") == ""
    assert ana.find_lab(("ana",), "any")


@pytest.mark.parametrize("result", [
    {"value_text": "1:320"},
    {"value_text": "Speckled"},
    {"value": 12, "flag": "See note"},
], ids=str)
def test_a_result_the_app_cannot_read_is_neither_positive_nor_normal(result):
    ana = record(labs=[{"name": "ANA", "test_date": "2026-10-01", **result}])

    assert ana.find_lab(("ana",), "positive") == ""
    assert ana.find_lab(("ana",), "normal") == ""
    assert ana.find_lab(("ana",), "any")


# ── Labs: the person's own line ─────────────────────────────

@pytest.mark.parametrize("entry, want, line", [
    (lab("Ferritin", 6, "Low", unit="ng/mL"), "low", "Ferritin 6 ng/mL (low), October 1, 2026"),
    (lab("Calcium", 11.2, "High", unit="mg/dL", day="2026-03-09"), "high", "Calcium 11.2 mg/dL (high), March 9, 2026"),
    ({"name": "ANA", "value_text": "Positive", "test_date": "2026-10-01"}, "positive", "ANA Positive, October 1, 2026"),
    (lab("Anti-dsDNA", 45, "Abnormal", unit="IU/mL"), "positive",
     "Anti-dsDNA 45 IU/mL (marked abnormal), October 1, 2026"),
    ({"name": "Ferritin", "flag": "High"}, "high", "Ferritin, marked High"),
    (lab("TSH", 2.1, "Normal", unit="mIU/L"), "normal", "TSH 2.1 mIU/L, October 1, 2026"),
], ids=["low", "high", "positive", "abnormal mark", "mark only, no date", "normal"])
def test_a_lab_finding_is_given_as_the_persons_own_line(entry, want, line):
    name = entry["name"].lower()

    assert record(labs=[entry]).find_lab((name,), want) == line


def test_a_direction_read_from_the_printed_range_says_so():
    b12 = record(labs=[lab("Vitamin B12", 140, unit="pg/mL", reference_low=200, reference_high=900)])
    ferritin = record(labs=[lab("Ferritin", 950, unit="ng/mL", reference_low=30, reference_high=400)])

    assert b12.find_lab(("vitamin b12",), "low") == (
        "Vitamin B12 140 pg/mL (below the lab's range), October 1, 2026"
    )
    assert ferritin.find_lab(("ferritin",), "high") == (
        "Ferritin 950 ng/mL (above the lab's range), October 1, 2026"
    )


# ── Text: whole words ───────────────────────────────────────

@pytest.mark.parametrize("written, term", [
    ("Osteoarthritis of the knee", "arthritis"),
    ("Essential hypertension", "tia"),
    ("Dementia", "tia"),
    ("Moderate spinal canal stenosis at L4-L5", "ana"),
    ("Prediabetes", "diabetes"),
    ("Pre-diabetes", "diabetes"),
    ("Non-alcoholic fatty liver disease", "alcoholic"),
    ("Lupus-like syndrome", "lupus"),
    ("Sarcoid-like reaction", "sarcoid"),
    # A short form that stands alone only ever means itself.
    ("Complex regional pain syndrome (CRPS)", "crp"),
    ("ACEs questionnaire", "ace"),
])
def test_a_word_inside_another_word_does_not_count(written, term):
    assert diagnosed(written).find_text(term) == ""


@pytest.mark.parametrize("written, term", [
    ("Genital ulcers", "genital ulcer"),
    ("Kidney stones", "kidney stone"),
    ("Peripheral neuropathies", "neuropathy"),
    ("Sjögren's syndrome", "sjogren"),
    ("Raynaud's phenomenon", "raynaud"),
    ("Behçet disease", "behcet"),
    ("Kayser–Fleischer rings", "kayser-fleischer"),
    ("Kayser Fleischer rings", "kayser-fleischer"),
    ("Iron-deficiency anemia", "iron deficiency"),
    ("Non-caseating granulomas", "granuloma"),
    ("POST-EXERTIONAL MALAISE", "post-exertional malaise"),
    # Inside a phrase a short word is a plain noun, and takes its plural.
    ("Dry eyes", "dry eye"),
    ("Bulging eyes", "bulging eye"),
    ("Pulmonary AVMs", "pulmonary avm"),
])
def test_plurals_and_other_spellings_of_the_same_words_count(written, term):
    assert diagnosed(written).find_text(term)


def test_a_longer_name_that_means_something_else_can_be_set_aside():
    aside = ("lupus anticoagulant", "lupus pernio")
    nerves = ("demyelinating polyneuropathy",)

    assert not diagnosed("Lupus anticoagulant positive").known("lupus", but_not=aside)
    assert diagnosed("Lupus anticoagulant positive", "Lupus").known("lupus", but_not=aside)
    assert diagnosed("Chronic inflammatory demyelinating polyneuropathy").find_text(
        "demyelinating", but_not=nerves) == ""
    assert diagnosed("Periventricular demyelinating lesions").find_text("demyelinating", but_not=nerves)


def test_one_finding_under_several_names_is_one_line():
    numb = record(symptoms=[
        {"symptom_name": "Numbness and tingling in both feet (paresthesia)"},
        {"symptom_name": "Tingling in the hands"},
    ])

    assert numb.find_text("numbness", "tingling", "paresthesia") == (
        "Symptom: Numbness and tingling in both feet (paresthesia)"
    )


# ── Text: what does not count ───────────────────────────────

@pytest.mark.parametrize("sentence", [
    "No chest pain",
    "Denies chest pain",
    "Negative for chest pain",
    "Patient without chest pain",
    "Ruled out chest pain",
    "Denies fever, chills or chest pain",
    "No shortness of breath, palpitations, or chest pain on exertion",
    "Chest pain is not present",
    "Chest pain was ruled out",
    "Chest pain: no",
    "Chest pain - denies",
], ids=str)
def test_a_denied_finding_does_not_count(sentence):
    assert noted(sentence).find_text("chest pain") == ""


@pytest.mark.parametrize("sentence", [
    "Family history of chest pain",
    "Mother had chest pain",
    "Her sister and an aunt have chest pain",
    "Chest pain in her father",
    "Chest pain runs in the family",
], ids=str)
def test_a_relatives_finding_does_not_count(sentence):
    assert noted(sentence).find_text("chest pain") == ""


@pytest.mark.parametrize("sentence", [
    "Stress test to evaluate for chest pain",
    "Rule out chest pain",
    "R/o chest pain",
    "Screening for chest pain",
    "Possible chest pain",
    "Return if chest pain develops",
    "This may represent chest pain versus reflux",
    "Cannot exclude chest pain",
    "Chest pain cannot be excluded",
    "Chest pain is suspected",
    "Chest pain versus reflux",
    "?chest pain",
    "Fatigue, ? chest pain",
    "Chest pain?",
    "Could this be chest pain?",
    "Worried about chest pain",
    "Call the office if fever, chills or chest pain",
    "Chest pain screening",
    "Chest pain evaluation",
    "Chest pain risk: high",
], ids=str)
def test_a_reason_for_a_test_or_a_mere_possibility_does_not_count(sentence):
    assert noted(sentence).find_text("chest pain") == ""


@pytest.mark.parametrize("sentence", [
    "Chest pain after climbing stairs",
    "No fever, but chest pain since Monday",
    "Denies fever. Chest pain on exertion.",
    "No change in chest pain",
    "No improvement of the chest pain",
    "Chest pain, not improving",
    "History of chest pain",
    "Findings consistent with chest pain",
    "Chest pain, no fever",
    "Denies fever, reports chest pain",
    "Wife reports chest pain at night",
    "Dizzy if I get up fast, then chest pain",
    "Is it the new pill? Chest pain again today.",
], ids=str)
def test_a_finding_the_person_has_still_counts(sentence):
    assert noted(sentence).find_text("chest pain")


@pytest.mark.parametrize("sentence, term", [
    ("Demyelinating disease is unlikely", "demyelinating"),
    ("Demyelinating lesions are not seen", "demyelinating"),
    ("Demyelinating process less likely", "demyelinating"),
    ("Kayser-Fleischer rings absent", "kayser-fleischer"),
    ("Kayser-Fleischer rings: no", "kayser-fleischer"),
    ("Heliotrope rash not present", "heliotrope"),
    ("Gottron's papules are absent", "gottron"),
    ("Raynaud's phenomenon has resolved", "raynaud"),
    ("Raynaud's phenomenon in her mother", "raynaud"),
    ("Demyelinating disease?", "demyelinating"),
], ids=str)
def test_what_is_said_after_the_rest_of_a_findings_name_is_read_too(sentence, term):
    assert noted(sentence).find_text(term) == ""


@pytest.mark.parametrize("sentence, term", [
    ("Periventricular demyelinating lesions", "demyelinating"),
    ("Demyelinating lesions in the periventricular white matter", "demyelinating"),
    ("Kayser-Fleischer rings on slit-lamp examination", "kayser-fleischer"),
    ("Heliotrope rash and Gottron's papules", "gottron"),
    ("Tremor of both hands, cause not found", "tremor"),
], ids=str)
def test_the_rest_of_a_findings_name_takes_nothing_away(sentence, term):
    assert noted(sentence).find_text(term)


def test_a_normal_scan_report_names_nothing():
    """One clear finding now opens an alert, so a list after "no" must be read to its end."""
    chest = record(imaging=[{
        "modality": "Chest X-Ray", "study_date": "2025-01-15", "description": "PA and lateral chest radiograph",
        "findings": [{"description": "No pleural effusion, pneumothorax or hilar lymphadenopathy. Heart size normal."}],
    }])

    assert chest.find_text("hilar lymphadenopathy", "pleural effusion") == ""


def test_a_denial_in_one_entry_does_not_hide_a_finding_in_another():
    both = record(
        symptoms=[{"symptom_name": "Note", "episodes": [{"description": "Denies palpitations"}]}],
        diagnoses=[{"name": "Palpitations"}],
    )

    assert both.find_text("palpitations") == "Diagnosis: Palpitations"


@pytest.mark.parametrize("status", [
    "Ruled out", "Resolved", "Inactive", "Historical", "Pertinent negative", "Suspected", "Possible",
    "Differential", "Family history",
])
def test_a_diagnosis_the_record_rules_out_doubts_or_calls_over_does_not_count(status):
    assert diagnosed("Optic neuritis", status=status).find_text("optic neuritis") == ""


def test_what_sets_a_symptom_off_is_not_a_finding():
    logged = record(symptoms=[{"symptom_name": "Headache", "episodes": [
        {"description": "Dull pressure", "triggers": "Weight loss diet, bright light"},
    ]}])

    assert logged.find_text("weight loss") == ""


# ── Text: the person's own line ─────────────────────────────

def test_a_diagnosis_is_shown_with_its_date_when_it_has_one():
    dated = record(diagnoses=[{"name": "Hypercalcemia", "status": "Active", "date_diagnosed": "2025-03-03"}])

    assert dated.find_text("hypercalcemia") == "Diagnosis, March 3, 2025: Hypercalcemia"
    assert diagnosed("Hypercalcemia").find_text("hypercalcemia") == "Diagnosis: Hypercalcemia"


def test_a_scan_finding_is_shown_as_the_sentence_that_names_it():
    chest = record(imaging=[{
        "modality": "Chest CT", "study_date": "2025-01-15", "description": "CT of the chest with contrast",
        "findings": [{"description": "Heart size normal. Bilateral hilar lymphadenopathy, up to 2 cm. No effusion."}],
    }])

    assert chest.find_text("hilar lymphadenopathy") == (
        "Chest CT, January 15, 2025: Bilateral hilar lymphadenopathy, up to 2 cm."
    )


def test_a_note_under_a_symptom_is_shown_with_its_day():
    logged = record(symptoms=[{"symptom_name": "Dizzy spells", "episodes": [
        {"episode_date": "2026-11-14", "description": "Racing heart on standing, had to sit down"},
    ]}])

    assert logged.find_text("racing heart on standing") == (
        "Symptom note, November 14, 2026: Racing heart on standing, had to sit down"
    )


def test_a_long_note_is_cut_around_the_finding():
    line = noted("word " * 60 + "optic neuritis in the left eye " + "word " * 60).find_text("optic neuritis")

    assert "optic neuritis in the left eye" in line
    assert line.startswith("Symptom note: …") and line.endswith("…")
    assert len(line) < 260


def test_a_gene_result_counts_unless_it_is_benign_or_negative():
    def tested(**result):
        return record(genetics=[{"gene": "FBN1", **result}])

    assert tested(variant="c.1585C>T", clinical_significance="Pathogenic").find_text("fbn1") == (
        "Gene result: FBN1 c.1585C>T (Pathogenic)"
    )
    for harmless in ("Benign", "Likely benign", "VUS", "Uncertain significance", "Negative"):
        assert tested(variant="c.1585C>T", clinical_significance=harmless).find_text("fbn1") == ""
    assert tested(variant="No pathogenic variant detected").find_text("fbn1") == ""


# ── Medicines ───────────────────────────────────────────────

def test_a_medicine_is_found_by_its_own_name_only():
    taking = record(medications=[
        {"name": "Metformin HCl 500 mg", "status": "active"},
        {"name": "Esomeprazole 20 mg", "status": "active"},
        {"name": "Pantoprazole", "status": "discontinued"},
    ])

    assert taking.find_medicine("metformin") == "Medicine: Metformin HCl 500 mg"
    assert taking.find_medicine("omeprazole") == ""
    assert taking.find_medicine("pantoprazole") == ""


def test_current_medicines_are_counted_once_each():
    taking = record(medications=[
        {"name": "Atorvastatin", "status": "active"},
        {"name": "Atorvastatin 20 mg", "status": "active"},
        {"name": "Lisinopril 10 mg", "status": "prn"},
        {"name": "Glipizide", "status": "discontinued"},
        {"name": "Ibuprofen", "status": "Stopped"},
        {"name": "", "status": "active"},
    ])

    assert taking.medicines == ["Atorvastatin", "Lisinopril 10 mg"]


# ── An illness already in the record ────────────────────────

def test_an_illness_is_known_when_a_diagnosis_names_it():
    assert diagnosed("Systemic lupus erythematosus (SLE)").known("lupus", "sle")
    assert diagnosed("Sjögren's syndrome").known("sjogren")


@pytest.mark.parametrize("name, status", [
    ("Family history of lupus", "Active"),
    ("Lupus", "Ruled out"),
    ("Lupus", "Suspected"),
    ("Lupus", "Family history"),
    ("Possible lupus", "Active"),
    ("Rule out lupus", "Active"),
    ("Lupus-like syndrome", "Active"),
])
def test_an_illness_is_not_known_from_a_relative_a_denial_or_a_guess(name, status):
    assert not diagnosed(name, status=status).known("lupus")


@pytest.mark.parametrize("status", ["Resolved", "Inactive", "Historical", "In remission", None])
def test_an_illness_the_record_calls_over_is_still_known(status):
    assert diagnosed("Lupus", status=status).known("lupus")


def test_an_illness_named_in_a_note_or_a_scan_is_known_too():
    assert record(symptoms=[{"symptom_name": "Lupus flare"}]).known("lupus")
    assert record(imaging=[{"description": "Findings consistent with sarcoidosis"}]).known("sarcoidosis")


def test_an_illness_somebody_only_wonders_about_is_not_known():
    wondering = record(
        symptoms=[{"symptom_name": "Worried about lupus"}],
        imaging=[{"description": "Findings can be seen in lupus"}],
    )

    assert not wondering.known("lupus")


# ── A relative's illness ────────────────────────────────────

@pytest.mark.parametrize("written", [
    "Family history of HHT",
    "Mother has HHT",
    "HHT in her father",
    "Family history: HHT (mother and aunt)",
])
def test_a_relatives_illness_can_be_asked_for(written):
    assert diagnosed(written).find_family("hht") == f"Diagnosis: {written}"


@pytest.mark.parametrize("written", [
    "HHT",
    "No family history of HHT",
    "Family history negative for HHT",
    "Mother does not have HHT",
    "Possible family history of HHT",
])
def test_a_relatives_illness_is_not_found_in_these(written):
    assert diagnosed(written).find_family("hht") == ""


# ── Plain lines ─────────────────────────────────────────────

def test_plain_lines_can_be_searched_too():
    """What the local model lists as found is checked against the lines it was sent."""
    lines = Evidence(labs=[], text_entries=[
        "joint pain", "pins and needles in both feet, denies chest pain", "low examplin",
    ])

    assert lines.match_symptom("Pins and needles")
    assert lines.match_symptom("low Examplin")
    assert lines.match_symptom("arthralgia")
    assert not lines.match_symptom("chest pain")
    assert not lines.match_symptom("high Examplin")
    assert not lines.match_symptom("")


# ── Sex and age ─────────────────────────────────────────────

def test_sex_and_age_come_from_the_persons_details():
    from datetime import date

    born = build_evidence({"demographics": {"biological_sex": "Female", "birth_year": date.today().year - 28}})
    stated = build_evidence({"demographics": {"biological_sex": "male", "age": 60}})

    assert (born.sex, born.age) == ("female", 28)
    assert (stated.sex, stated.age) == ("male", 60)
    assert (record().sex, record().age) == ("", None)
