"""The list of conditions worth asking about rests on what the records say (December 30, 2026).

The printout listed "Lung Cancer — 29% pattern match" for records that say "No pleural effusion"
and describe one bad cough with a flu. The matcher didn't know the word "no", its word list made
a chronic cough of any cough, one entry counted several times, and nobody had checked the formula
behind the percentage. A condition is now named only when three separate entries of the records
fit it, in the person's own words, and only when the records don't name it already.
"""
import re
from pathlib import Path

import pytest

import src.analysis.ai_matcher as ai_matcher
from src.analysis import deep_insights
from src.analysis.ai_matcher import AIMatcher
from src.analysis.snowball_engine import CONDITION_DB, SnowballEngine
from src.analysis.text_match import stated

ROOT = Path(__file__).parents[1]


@pytest.fixture(autouse=True)
def _no_local_model(monkeypatch):
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: None)
    monkeypatch.setattr(SnowballEngine, "_discover_conditions", lambda self, corpus, scored: {})


def ranked(**timeline):
    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": timeline}, "snowball", force=True)
    return {condition["id"]: condition for condition in data["ranked_conditions"]}


def worth_asking(**timeline):
    return [cond_id for cond_id, condition in ranked(**timeline).items() if condition["worth_asking"]]


def symptom(name, *descriptions):
    return {"symptom_name": name, "episodes": [{"episode_date": "2026-11-02", "description": text}
                                               for text in descriptions]}


SLEEP = {
    "diagnoses": [{"name": "Obesity, Class I"}, {"name": "Essential Hypertension"}],
    "symptoms": [symptom("Fatigue"), symptom("Frequent Urination", "Nocturia x3")],
}


# ── What a sentence says ────────────────────────────────────

@pytest.mark.parametrize("text, finding, said", [
    ("Mild hepatic steatosis (fatty liver). No gallstones. Kidneys normal.", "gallstones", ""),
    ("Fatty liver. Two gallstones. Kidneys normal.", "gallstones", "Two gallstones"),
    ("Heart size normal. No pleural effusion.", "pleural effusion", ""),
    ("Bad headache, no fever", "fever", ""),
    ("Denies chest pain, fever or cough", "cough", ""),
    ("Rule out pneumonia", "pneumonia", ""),
    ("Mother had lupus", "lupus", ""),
    ("No change in the chest pain", "chest pain", "No change in the chest pain"),
    ("H. pylori positive", "H. pylori positive", "H. pylori positive"),
    ("Essential Hypertension", "hypertension", "Essential Hypertension"),
])
def test_a_finding_the_sentence_denies_is_not_stated(text, finding, said):
    assert stated(text, finding).rstrip(".") == said


def test_every_finding_on_the_list_is_found_in_its_own_words():
    for condition in CONDITION_DB.values():
        for finding in condition["expected"]:
            assert stated(finding, finding), finding


@pytest.mark.parametrize("denied", ["No gallstones.", "No pleural effusion.", "Fever: denied"])
def test_a_denied_finding_fits_no_condition(denied):
    assert not [c for c in ranked(imaging=[{"modality": "Ultrasound", "findings": denied}]).values() if c["matched"]]


# ── The word list ───────────────────────────────────────────

@pytest.mark.parametrize("record, finding", [
    ("terrible cough", "chronic cough"), ("dry cough", "productive cough"), ("headache", "migraine"),
    ("tension headache", "migraine"), ("diastolic murmur", "systolic murmur"), ("tia 2019", "stroke"),
    ("crohns disease", "ulcerative colitis"), ("fatty liver disease", "cirrhosis"), ("overweight", "obesity"),
    ("inflammatory arthritis", "rheumatoid arthritis"), ("high blood sugar", "diabetes"),
    ("hyperuricemia", "gout"), ("one seizure in 2010", "epilepsy"), ("facial rash", "malar rash"),
    ("osteopenia", "osteoporosis"), ("bacteremia", "sepsis"), ("gluten sensitivity", "celiac"),
])
def test_a_word_that_says_less_or_something_else_never_counts(record, finding):
    assert AIMatcher()._synonym_match(record, finding) is False


@pytest.mark.parametrize("record, finding", [
    ("productive cough", "cough"), ("migraine", "headache"), ("diastolic murmur", "murmur"),
    ("ischemic stroke", "stroke"), ("cva", "stroke"), ("emphysema", "copd"), ("graves disease", "hyperthyroidism"),
    ("type 2 diabetes", "diabetes"), ("t2dm", "hyperglycemia"), ("ckd stage 3", "kidney disease"),
    ("afib", "irregular rhythm"), ("ankle swelling", "peripheral edema"), ("jaundice", "elevated bilirubin"),
])
def test_the_same_thing_in_other_words_or_a_kind_of_it_counts(record, finding):
    assert AIMatcher()._synonym_match(record, finding) is True


# ── The evidence ────────────────────────────────────────────

def test_the_evidence_is_the_persons_own_words_and_each_entry_counts_once():
    hypertension = ranked(diagnoses=[{"name": "Essential Hypertension"}])["hypertension"]
    assert [entry["text"] for entry in hypertension["evidence"]] == ["Essential Hypertension"]
    apnea = ranked(**SLEEP)["sleep_apnea"]
    assert [entry["text"] for entry in apnea["evidence"]] == [
        "Obesity, Class I", "Essential Hypertension", "Fatigue", "Frequent Urination: Nocturia x3"]


def test_the_episodes_of_one_symptom_are_one_entry():
    sclerosis = ranked(symptoms=[symptom("Tingling in feet", "Numbness and tingling, had to walk it off"),
                                 symptom("Fatigue")])["multiple_sclerosis"]
    assert len(sclerosis["evidence"]) == 2 and not sclerosis["worth_asking"]


def test_a_lab_shows_its_newest_result_and_an_old_one_never_counts():
    labs = [{"name": "Ferritin", "value": 900, "unit": "ng/mL", "flag": "High", "test_date": "2026-10-01"},
            {"name": "Ferritin", "value": 700, "unit": "ng/mL", "flag": "High", "test_date": "2025-10-01"},
            {"name": "TSH", "value": 9.0, "unit": "mIU/L", "flag": "High", "test_date": "2024-01-01"},
            {"name": "TSH", "value": 2.0, "unit": "mIU/L", "flag": "Normal", "test_date": "2026-10-01"}]
    conditions = ranked(labs=labs)
    assert [entry["text"] for entry in conditions["hemochromatosis"]["evidence"]] == ["Ferritin 900 ng/mL (high), October 1, 2026"]
    assert "TSH elevated" not in conditions.get("hypothyroidism", {"matched": []})["matched"]


def result(name, value, flag="", unit="", **more):
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": "2026-10-01", **more}


@pytest.mark.parametrize("lab, cond_id, finding", [
    (result("Thyroid Stimulating Hormone", 11.2, "High"), "hypothyroidism", "TSH elevated"),
    (result("Hemoglobin", 9.1, "L"), "multiple_myeloma", "anemia"),
    (result("Platelet Count", 88, "Low"), "cirrhosis", "thrombocytopenia"),
    (result("White Blood Cell Count", 14.8, "High"), "pneumonia", "leukocytosis"),
    (result("CCP Antibodies IgG/IgA", 90, "High"), "rheumatoid_arthritis", "anti-CCP positive"),
    (result("Calcium", 11.4, "", "mg/dL", reference_low=8.6, reference_high=10.2), "hyperparathyroidism", "calcium elevated"),
])
def test_a_lab_result_is_known_by_the_name_the_lab_prints(lab, cond_id, finding):
    found = ranked(labs=[lab])
    assert finding in found[cond_id]["matched"], [c["matched"] for c in found.values()]


@pytest.mark.parametrize("lab", [
    result("Hemoglobin A1c", 4.1, "Low"), result("Glucose, Urine", 500, "High"), result("Hemoglobin", 13.9, "Normal"),
    result("ANA", None, "Negative"),
])
def test_another_test_or_a_normal_result_is_no_finding(lab):
    assert not [(c["label"], c["matched"]) for c in ranked(labs=[lab]).values() if c["matched"]]


WARFARIN = {"name": "Warfarin", "dosage": "5 mg", "status": "active"}


@pytest.mark.parametrize("medicines, counts", [
    ([], True),
    ([WARFARIN], False),
    ([{**WARFARIN, "name": "Coumadin", "start_date": "2026-01-10"}], False),
    ([{**WARFARIN, "start_date": "2026-11-01"}], True),
    ([{**WARFARIN, "status": "discontinued", "start_date": "2025-01-01", "end_date": "2026-03-01"}], True),
], ids=["without it", "taken", "by its brand name", "started after the test", "stopped before the test"])
def test_an_inr_that_warfarin_raises_is_no_sign_of_a_liver_disease(medicines, counts):
    inr = result("INR", 2.6, "High", reference_low=0.8, reference_high=1.1)
    signs = [sign for condition in ranked(labs=[inr], medications=medicines).values() for sign in condition["matched"]]
    assert ("INR elevated" in signs) is counts


def test_what_the_app_concluded_itself_is_no_evidence():
    data, _ = deep_insights.compute_deep_insight(
        {"clinical_timeline": {}, "analysis": {"flags": [{"title": "Snoring and daytime sleepiness"}]}},
        "snowball", force=True)
    assert not [condition for condition in data["ranked_conditions"] if condition["matched"]]


# ── Which conditions are named ──────────────────────────────

def test_a_condition_needs_three_separate_entries():
    assert worth_asking(**SLEEP) == ["sleep_apnea"]
    assert worth_asking(diagnoses=SLEEP["diagnoses"]) == []


def test_everyday_complaints_alone_name_no_condition():
    """Three of ten findings of Cushing's syndrome and three of twelve of multiple sclerosis are
    in the records of many people of sixty, so by themselves they are no reason to name either."""
    everyday = {"diagnoses": [{"name": name} for name in ("Hypertension", "Type 2 Diabetes", "Obesity", "Migraine")],
                "symptoms": [symptom(name) for name in (
                    "Fatigue", "Muscle weakness", "Numbness", "Headache", "Weight gain", "Dizziness", "Insomnia",
                    "Constipation", "Joint pain", "Palpitations", "Anxiety", "Brain fog")]}
    assert worth_asking(**everyday) == []
    assert worth_asking(**{**everyday, "symptoms": everyday["symptoms"] + [symptom("Moon face")]}) == ["cushing_syndrome"]


def test_a_normal_result_stands_beside_a_condition_and_never_takes_it_off_the_list(tmp_path):
    """"Conditions left out: 1 that a result speaks against (Stroke / CVA)" stood in the printout for
    a drooping face and lost speech, because of a head scan from eleven years before."""
    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": {
        "symptoms": [symptom(name) for name in ("Fatigue", "Cold intolerance", "Constipation")],
        "labs": [{**result("TSH", 2.0, "Normal"), "test_date": "2015-03-02"}]}}, "snowball", force=True)
    thyroid = data["ranked_conditions"][0]
    assert thyroid["id"] == "hypothyroidism" and thyroid["worth_asking"]
    assert thyroid["against"] == ["TSH 2, March 2, 2015 (normal)"]
    assert data["left_out"] == {"mentioned": 0, "few": len(CONDITION_DB) - 1}
    assert "against" not in data["left_out_text"]
    text = _printed(data, tmp_path)
    assert "Points the other way: TSH 2, March 2, 2015 (normal). How much that says, your doctor can tell." in text


@pytest.mark.parametrize("cond_id, symptoms, labs, scans", [
    ("stroke", ["Facial droop", "Aphasia", "Hemiparesis", "Dysarthria"], [], ["Normal CT head"]),
    ("giant_cell_arteritis", ["Temporal headache", "Jaw claudication", "Scalp tenderness"], [("ESR", 18, "Normal")], []),
    ("pulmonary_embolism", ["Pleuritic chest pain", "Hemoptysis", "Tachycardia"], [("D-dimer", 0.2, "Normal")], []),
    ("colorectal_cancer", ["Rectal bleeding", "Weight loss", "Change in bowel habits"], [("CEA", 1.8, "Normal")], []),
])
def test_no_serious_condition_disappears_because_of_one_normal_test(cond_id, symptoms, labs, scans):
    timeline = {"symptoms": [symptom(name) for name in symptoms],
                "labs": [result(*lab) for lab in labs],
                "imaging": [{"modality": "CT", "body_region": "Head", "findings": [{"description": text}]} for text in scans]}
    assert cond_id in worth_asking(**timeline)


def test_an_age_that_makes_a_condition_unlikely_is_named_too():
    data, _ = deep_insights.compute_deep_insight({"demographics": {"birth_year": 1990}, "clinical_timeline": {
        "symptoms": [symptom("Shoulder girdle pain"), symptom("Hip girdle pain")], "labs": [result("CRP", 30, "High")]}},
        "snowball", force=True)
    found = {condition["id"]: condition for condition in data["ranked_conditions"]}["polymyalgia_rheumatica"]
    assert found["worth_asking"] and found["against"][0].startswith("your age (")


def test_the_question_names_each_result_once():
    """"My records show vitamin D low, 25-OH vitamin D low, muscle weakness and fatigue": one test, two names."""
    found = ranked(symptoms=[symptom("Fatigue"), symptom("Muscle weakness")], labs=[result("Vitamin D", 22, "Low")])
    assert found["vitamin_d_deficiency"]["question"].count("itamin D low") == 1


def test_a_condition_the_records_name_already_is_not_worth_asking_about():
    for named in ("Obstructive sleep apnea", "OSA", "Sleep apnea"):
        conditions = ranked(**{**SLEEP, "diagnoses": SLEEP["diagnoses"] + [{"name": named}]})
        assert conditions["sleep_apnea"]["named"] and not conditions["sleep_apnea"]["worth_asking"], named


def test_its_own_name_is_not_a_missing_finding():
    apnea = ranked(**SLEEP)["sleep_apnea"]
    assert apnea["missing"] == ["snoring", "daytime sleepiness", "witnessed apneas", "AHI elevated", "morning headache"]
    assert (apnea["found_count"], apnea["signs_count"]) == (4, 9)


def test_no_condition_is_listed_without_a_finding():
    """The engine used to pass a condition's score on to the ones related to it."""
    assert all(condition["matched"] for condition in ranked(**SLEEP).values())
    assert not hasattr(SnowballEngine, "_expand_graph")


# ── The sample patient, on paper and on the page ────────────

def _printed(data, tmp_path):
    from docx import Document

    from src.models import AnalysisResults, DeepInsightSnapshot, PatientProfile
    from src.report.builder import ReportBuilder

    snapshot = DeepInsightSnapshot(insight_type="snowball", generated_at="2026-12-30T00:00:00",
                                   input_fingerprint="x", provenance=[], data=data)
    output = tmp_path / "report.docx"
    ReportBuilder().generate(PatientProfile(analysis=AnalysisResults(snowball_differential=snapshot)), output)
    text = [paragraph.text for paragraph in Document(str(output)).paragraphs]
    start = next(i for i, line in enumerate(text) if line.startswith("Snowball Differential"))
    return "\n".join(text[start:text.index("Biomarker Cascades")])


def test_the_samples_printout_names_sleep_apnea_and_no_cancer(tmp_path):
    from src.ui import app

    data, _ = deep_insights.compute_deep_insight(app._sample_to_open(), "snowball", force=True)
    text = _printed(data, tmp_path)
    assert "Obstructive Sleep Apnea — 4 of 9 typical findings are in your records" in text
    assert "In your records: Essential Hypertension; Obesity, Class I; Fatigue: Extreme fatigue, " in text
    assert "Ask your doctor: " in text and "not a diagnosis" in text
    for absent in ("%", "Cancer", "Pneumonia", "Pancreatitis", "Cholecystitis", "chronic cough", "Hypertension —"):
        assert absent not in text, absent
    assert "The app didn't find: snoring, daytime sleepiness, witnessed apneas, AHI elevated, morning headache" in text
    assert re.search(r"Conditions left out: \d+ that your records already mention; .*\d+ that fewer than three of "
                     r"your findings go along with, or only everyday ones", text)


def test_the_printout_says_when_nothing_is_worth_asking(tmp_path):
    data, _ = deep_insights.compute_deep_insight(
        {"clinical_timeline": {"symptoms": [symptom("Fatigue")]}}, "snowball", force=True)
    text = _printed(data, tmp_path)
    assert "no further condition that enough of your findings go along with. That is no all-clear." in text
    assert "Ask your doctor: " not in text


def test_a_result_saved_in_the_old_form_is_not_printed(tmp_path):
    old = {"ranked_conditions": [{"label": "Lung Cancer", "confidence": 0.29, "matched": ["pleural effusion"]}]}
    text = _printed(old, tmp_path)
    assert "Lung Cancer" not in text and "This analysis was not available." in text


def test_the_page_follows_the_same_rule_and_rates_nothing():
    page = (ROOT / "src/ui/static/js/snowball.js").read_text()
    for part in ("worth_asking", "data.about", "data.left_out_text", "c.question", "Ask your doctor: ", "not a diagnosis"):
        assert part in page, part
    assert not re.search(r"confidence|matchTier|Strong match|Moderate match|might be going on", page)


def test_the_printout_names_ten_conditions_and_counts_the_rest(tmp_path):
    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": SLEEP}, "snowball", force=True)
    apnea = next(condition for condition in data["ranked_conditions"] if condition["worth_asking"])
    data["ranked_conditions"] = [{**apnea, "label": f"Condition {number}"} for number in range(12)]
    text = _printed(data, tmp_path)
    assert "Condition 9 —" in text and "Condition 10 —" not in text
    assert "2 more are in the app, under Differential Dx." in text


# ── What can't wait for an appointment ──────────────────────

STROKE = [symptom("Facial droop"), symptom("Slurred speech"), symptom("Weakness on one side")]
CLOT = {"symptoms": [symptom("Leg swelling"), symptom("Calf pain")],
        "labs": [{"name": "D-dimer", "value": 1900, "unit": "ng/mL", "flag": "High", "test_date": "2026-12-01"}]}


@pytest.mark.parametrize("timeline, cond_id, words", [
    ({"symptoms": STROKE}, "stroke", "Call 911"),
    (CLOT, "deep_vein_thrombosis", "the same day"),
    ({"symptoms": [symptom("Depressed mood"), symptom("Insomnia"), symptom("Loss of pleasure"),
                   symptom("Suicidal thoughts")]}, "depression", "call or text 988"),
])
def test_an_emergency_is_no_question_for_the_next_visit(timeline, cond_id, words, tmp_path):
    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": timeline}, "snowball", force=True)
    condition = next(condition for condition in data["ranked_conditions"] if condition["id"] == cond_id)
    assert condition["worth_asking"] and words in condition["right_away"]
    assert condition["right_away"] in _printed(data, tmp_path)


def test_what_can_wait_says_nothing_about_911():
    assert ranked(**SLEEP)["sleep_apnea"]["right_away"] == ""


def test_every_sudden_illness_of_the_list_says_so():
    from src.analysis.snowball_engine import RIGHT_AWAY
    assert set(RIGHT_AWAY) <= set(CONDITION_DB)
    now = {cond_id for cond_id, words in RIGHT_AWAY.items() if "Call 911." in words}
    assert now == {"stroke", "coronary_artery_disease", "pulmonary_embolism", "aortic_dissection", "sepsis", "meningitis",
                   "epilepsy", "guillain_barre", "ttp", "hemolytic_uremic_syndrome", "mast_cell_activation"}


def test_what_cant_wait_stands_first():
    """The printout names ten conditions: a stroke behind ten others would lose its line on paper."""
    timeline = {**SLEEP, "symptoms": [*SLEEP["symptoms"], *STROKE]}
    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": timeline}, "snowball", force=True)
    first, second = data["ranked_conditions"][:2]
    assert (first["id"], second["id"]) == ("stroke", "sleep_apnea")
    assert first["found_count"] < second["found_count"]


def test_no_line_about_911_is_no_all_clear(tmp_path):
    """Known depression and suicidal thoughts: a known condition isn't listed, so 988 stood nowhere."""
    from src.analysis.snowball_engine import NO_WATCH

    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": {
        "diagnoses": [{"name": "Major depressive disorder", "status": "Active"}],
        "symptoms": [symptom("Suicidal thoughts"), symptom("Insomnia"), symptom("Depressed mood")]}}, "snowball", force=True)
    assert not [condition for condition in data["ranked_conditions"] if condition["worth_asking"]]
    assert data["emergencies"] == NO_WATCH and NO_WATCH in _printed(data, tmp_path)
    assert "data.emergencies" in (ROOT / "src/ui/static/js/snowball.js").read_text()
    # Where symptoms are written down: the form for a new one and the one for each entry
    forms = (ROOT / "src/ui/static/js/symptoms.js").read_text()
    assert NO_WATCH in forms and forms.count("appendChild(this._emergencyNote())") == 2


def on(name, *days):
    return {"symptom_name": name, "episodes": [{"episode_date": day} for day in days]}


CLOTTED_LUNG = [symptom("Chest pain when breathing in"), symptom("Coughing up blood"), symptom("Fast heartbeat")]


@pytest.mark.parametrize("cond_id, symptoms, scan", [
    ("stroke", STROKE, "No evidence of acute stroke."),
    ("pulmonary_embolism", CLOTTED_LUNG, "No pulmonary embolism."),
    ("pulmonary_embolism", CLOTTED_LUNG, "Indication: rule out pulmonary embolism."),
    ("stroke", STROKE, "Stroke volume 72 mL."),
])
def test_a_scan_that_denies_an_illness_doesnt_make_it_known(cond_id, symptoms, scan):
    """A head scan of 2019 without a stroke took the stroke off the list, and with it "Call 911"."""
    condition = ranked(symptoms=symptoms, imaging=[
        {"modality": "MRI", "body_region": "Brain", "study_date": "2019-05-02", "findings": [{"description": scan}]}])[cond_id]
    assert condition["worth_asking"] and not condition["named"] and "Call 911" in condition["right_away"]


def test_a_scan_that_names_an_old_stroke_makes_it_known():
    condition = ranked(symptoms=STROKE, imaging=[{"modality": "MRI", "findings": [{"description": "Old stroke in the left MCA territory."}]}])
    assert condition["stroke"]["named"] and not condition["stroke"]["worth_asking"]


def test_signs_that_are_years_apart_are_no_sudden_illness():
    """A drooping face in 2016, slurred speech after the dentist in 2020 and a weak leg in 2024 were a stroke: "Call 911"."""
    apart = [on("Drooping face", "2016-04-01"), on("Slurred speech", "2020-02-01"), on("Weakness on one side", "2024-09-01")]
    assert "stroke" not in worth_asking(symptoms=apart)
    together = [on("Drooping face", "2016-04-01", "2024-08-20"), on("Slurred speech", "2024-08-28"), on("Weakness on one side", "2024-09-01")]
    assert "stroke" in worth_asking(symptoms=together)
    old_flu = [on("Fever", "2019-01-10"), on("Bad headache", "2022-05-01"), on("Stiff neck", "2023-01-05"), on("Sensitivity to light", "2024-03-01")]
    assert "meningitis" not in worth_asking(symptoms=old_flu)


def test_a_lasting_illness_may_show_its_signs_over_the_years_but_the_log_counts_one_year():
    lupus = {"labs": [{"name": "ANA", "flag": "Positive", "test_date": "2019-03-01"}],
             "symptoms": [on("Butterfly rash", "2026-05-01"), on("Joint pain", "2025-09-01")]}
    assert "lupus" in worth_asking(**lupus)
    lymphoma = [on("Night sweats", "2026-06-01"), on("Lost weight", "2026-05-01"), on("Fever", "2019-01-10")]
    assert "lymphoma" not in worth_asking(symptoms=lymphoma)
    lymphoma[2] = on("Fever", "2026-05-20")
    assert "lymphoma" in worth_asking(symptoms=lymphoma)


def test_the_best_known_signs_of_a_stroke_and_a_heart_attack_are_enough():
    """The three signs the CDC teaches, and four from its page about heart attacks, listed nothing."""
    for cond_id, names in (("stroke", ("Face drooping", "Arm weakness", "Slurred speech")),
                           ("coronary_artery_disease", ("Chest pain", "Shortness of breath", "Nausea", "Cold sweat")),
                           ("mast_cell_activation", ("Hives", "Throat swelling", "Trouble breathing"))):
        condition = ranked(symptoms=[symptom(name) for name in names])[cond_id]
        assert condition["worth_asking"] and "Call 911" in condition["right_away"], cond_id


def test_a_scan_that_points_the_other_way_says_when_it_was():
    """"Points the other way: Colonoscopy: Normal colonoscopy" was one from 2009."""
    timeline = {"symptoms": [symptom("Blood in stool"), symptom("Losing weight"), symptom("Change in bowel habits")],
                "imaging": [{"modality": "Colonoscopy", "study_date": "2009-03-02", "findings": [{"description": "Normal colonoscopy"}]}]}
    assert ranked(**timeline)["colorectal_cancer"]["against"] == ["Colonoscopy, March 2, 2009: Normal colonoscopy"]


def test_the_page_shows_it_in_the_list_and_beside_the_question():
    page = (ROOT / "src/ui/static/js/snowball.js").read_text()
    assert page.count("right_away") >= 2
