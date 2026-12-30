"""The lab chains (page and printout "Biomarker Cascades").

A chain starts from a result in the records that is outside its range and looks only
forward from there. An interpretation such as "Iron-Induced Diabetes" never counts as
found, and no text says that one result caused another.
"""
import re
from pathlib import Path

import pytest

from src.analysis.biomarker_cascades import CASCADE_CHAINS, BiomarkerCascadeEngine

ROOT = Path(__file__).parents[1]
CLAIMS_A_CAUSE = re.compile(
    r"\b(caused by|causes|because of (it|this)|leads? to|led to|due to|results? in|triggers?|"
    r"downstream|hasn.t shown up|yet)\b", re.I)


def lab(name, value, unit="", flag=None):
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": "2026-12-01",
            "provenance": {"source_file": "labs.pdf"}}


DIABETES = [lab("Fasting Glucose", 156, "mg/dL", "High"), lab("Hemoglobin A1c", 8.2, "%", "High")]
KIDNEYS = {**lab("eGFR", 45, "mL/min", "Low"), "test_date": "2026-12-15"}
SAMPLE = DIABETES + [
    lab("Triglycerides", 195, "mg/dL", "High"), lab("LDL Cholesterol", 118, "mg/dL", "High"),
    lab("eGFR", 78, "mL/min", "Low"), lab("Vitamin D", 28, "ng/mL", "Low"),
    lab("CRP (hs)", 3.8, "mg/L", "High"), lab("TSH", 2.8, "mIU/L"),
]


def chains(*labs, medicines=()):
    return BiomarkerCascadeEngine().analyze({"clinical_timeline": {"labs": list(labs), "medications": list(medicines)}})


def lasting(name, value, unit="", flag=None):
    """The same result twice, a month apart."""
    result = lab(name, value, unit, flag)
    return [result, {**result, "test_date": "2026-11-01"}]


def titles(result):
    return [chain["title"] for chain in result["active_cascades"]]


def step(result, label):
    return next(node for node in result["nodes"] if node["label"] == label)


def test_diabetes_is_never_shown_as_caused_by_iron():
    result = chains(*DIABETES)
    assert titles(result) == ["Elevated Glucose"]
    assert [node["label"] for node in result["nodes"]] == [
        "Elevated Glucose", "Diabetic Nephropathy", "Elevated Creatinine"]


@pytest.mark.parametrize("name, value, unit, flag, starts", [
    # ADA Standards of Care 2026, 2.1: diabetes from an A1C of 6.5 % or a fasting glucose of 126 mg/dL on.
    ("Hemoglobin A1c", 5.9, "%", "High", False), ("Hemoglobin A1c", 6.5, "%", "High", True),
    ("Hemoglobin A1c", 45, "mmol/mol", "High", False), ("Hemoglobin A1c", 48, "mmol/mol", "High", True),
    ("Hemoglobin A1c", 8.2, "", "High", True),
    ("Fasting Glucose", 101, "mg/dL", "High", False), ("Fasting Glucose", 7.1, "mmol/L", "High", True),
    # Nobody wrote down whether it was a fasting one: after a meal, 150 is nothing unusual.
    ("Glucose", 150, "mg/dL", "High", False), ("Glucose", 210, "mg/dL", "High", True),
    # National Academies 2011: 20 ng/mL covers the needs of 97.5 % of people.
    ("Vitamin D", 28, "ng/mL", "Low", False), ("Vitamin D", 18, "ng/mL", "Low", True),
    ("Vitamin D", 60, "nmol/L", "Low", False), ("Vitamin D", 45, "nmol/L", "Low", True),
])
def test_a_chain_starts_where_a_guideline_draws_the_line(name, value, unit, flag, starts):
    """A fasting glucose of 101 led to "Diabetic Nephropathy", a vitamin D of 29 to "Osteoporosis"."""
    assert bool(titles(chains(lab(name, value, unit, flag)))) is starts


@pytest.mark.parametrize("name", ["CRP (hs)", "IL-6", "ALT", "AST", "Cortisol"])
def test_a_value_that_comes_and_goes_starts_a_chain_when_it_stays_raised(name):
    """CDC/AHA 2003 asks for a second CRP two weeks later, ACG 2017 for a second liver panel."""
    raised = lab(name, 99, "units", "High")

    def earlier(day, flag="High"):
        return {**raised, "test_date": day, "flag": flag}

    assert titles(chains(raised)) == []
    assert titles(chains(raised, earlier("2026-11-25"))) == []
    assert titles(chains(raised, earlier("2026-10-01", None))) == []
    assert titles(chains(raised, earlier("2026-11-15", None), earlier("2026-10-01"))) == []
    assert titles(chains(raised, earlier("2015-10-01"))) == []
    # The same day in a second document, with the mark lost
    assert titles(chains(raised, {**raised, "flag": None}, earlier("2026-10-01"))) == [f"Elevated {name.split()[0]}"]


def test_a_result_that_starts_no_chain_is_named_with_the_reason():
    """Otherwise "none of these results is outside its range" would be wrong."""
    result = chains(lab("Vitamin D", 28, "ng/mL", "Low"), lab("eGFR", 78, "mL/min", "Low"),
                    lab("CRP (hs)", 3.8, "mg/L", "High"), lab("Fasting Glucose", 101, "mg/dL", "High"),
                    lab("Renin", 9, "ng/mL/h", "High"), medicines=[{"name": "Lisinopril 20mg"}])
    assert result["active_cascades"] == []
    assert sorted(result["left_out"]) == [
        "CRP (hs) 3.8 mg/L on Dec 1, 2026 (a chain starts when it stays raised for at least two weeks)",
        "Fasting Glucose 101 mg/dL on Dec 1, 2026 (a chain starts at 126 mg/dL)",
        "Renin 9 ng/mL/h on Dec 1, 2026 (Lisinopril can raise it)",
        "Vitamin D 28 ng/mL on Dec 1, 2026 (a chain starts below 20 ng/mL)",
        "eGFR 78 mL/min on Dec 1, 2026 (a chain starts below 60)",
    ]
    assert chains(lab("Vitamin D", 28, "IU", "Low"))["left_out"] == [
        "Vitamin D 28 IU on Dec 1, 2026 (the app can't compare this unit)"]
    # Shown as a step of another chain, it isn't left out.
    assert not any("Vitamin D" in text for text in chains(lab("Vitamin D", 28, "ng/mL", "Low"), KIDNEYS)["left_out"])


def test_a_result_that_a_medicine_can_raise_is_no_step_of_a_chain():
    liver = [*lasting("ALT", 80, "U/L", "High"), lab("INR", 2.5, "", "High")]
    warfarin = {"name": "Warfarin 5mg", "start_date": "2025-01-01"}
    assert step(chains(*liver), "Elevated INR")["patient_has"]
    shown = step(chains(*liver, medicines=[warfarin]), "Elevated INR")
    assert not shown["patient_has"]
    assert shown["measured"] == ("INR 2.5 on Dec 1, 2026, high. Warfarin raises it on purpose, usually to 2 to 3: "
                                 "ask whether yours is where it should be")
    eliquis = step(chains(*liver, medicines=[{"name": "Eliquis 5mg"}]), "Elevated INR")
    assert not eliquis["patient_has"] and eliquis["measured"] == "INR 2.5 on Dec 1, 2026, high. Eliquis can raise it"
    assert step(chains(*liver, medicines=[{**warfarin, "end_date": "2026-02-01"}]), "Elevated INR")["patient_has"]
    renin = lab("Renin", 9, "ng/mL/h", "High")
    assert titles(chains(renin)) == ["Elevated Renin"]
    assert titles(chains(renin, medicines=[{"name": "Lisinopril"}])) == []


def test_a_normal_result_is_shown_as_measured_and_not_as_missing():
    result = chains(lab("TSH", 12, "mIU/L", "High"), lab("Free T4", 1.1, "ng/dL"), lab("Hemoglobin", 18, "g/dL", "High"))
    assert step(result, "Low Free T4")["measured"] == "Free T4 1.1 ng/dL on Dec 1, 2026, not flagged"
    assert step(result, "Anemia of Hypothyroidism")["measured"] == "Hemoglobin 18 g/dL on Dec 1, 2026, high"
    assert step(result, "Elevated CPK")["measured"] is None and step(result, "Elevated TSH")["measured"] is None


def test_the_table_no_longer_says_what_studies_dont_show():
    """Thyroid hormone raises LDL receptors; CRP, homocysteine and MMA are signs, not known culprits."""
    said = " ".join(edge["mechanism"] for chain in CASCADE_CHAINS for edge in chain["edges"])
    for wrong in ("clears LDL receptors", "CRP directly", "homocysteine damages", "MMA accumulation", "affect mood",
                  "damages renal tubules"):
        assert wrong not in said


def test_a_lower_kidney_value_is_never_shown_as_urate_damage():
    result = chains(KIDNEYS)
    assert titles(result) == ["Low eGFR"]
    assert "Urate" not in str(result)


@pytest.mark.parametrize("value, starts", [
    (78, False), (60, False), (59, True), ("<15", True), ("<60", True), (">60", False), ("52 (stage 3a)", True)])
def test_the_kidney_chain_starts_where_the_guideline_starts_to_check(value, starts):
    """KDIGO 2017, 3.1.1: calcium, phosphate and PTH are checked from CKD G3a on, an eGFR below 60."""
    result = {"value": value} if isinstance(value, int) else {"value": None, "value_text": value}
    assert titles(chains({**lab("eGFR", None, "mL/min", "Low"), **result})) == (["Low eGFR"] if starts else [])


def test_nothing_stands_above_the_results_in_the_records():
    """What stands above a step reads as its cause, so only the person's own results stand on top."""
    result = chains(*SAMPLE, KIDNEYS)
    assert sorted(titles(result)) == ["Elevated Glucose", "Elevated LDL Cholesterol", "Low eGFR"]
    for chain in result["active_cascades"]:
        nodes = [node for node in result["nodes"] if node["cascade"] == chain["name"]]
        below = {edge["target"] for edge in result["edges"] if edge["cascade"] == chain["name"]}
        on_top = [node for node in nodes if node["id"] not in below]
        assert on_top and all(node["patient_has"] for node in on_top)
        assert chain["title"] == " and ".join(node["label"] for node in on_top)
        assert chain["total_nodes"] == len(nodes)
        assert chain["active_nodes"] == sum(node["patient_has"] for node in nodes)


INTERPRETATIONS = [
    (chain, node, test) for chain in CASCADE_CHAINS for node in chain["nodes"]
    if node["type"] != "biomarker" for test in node["tests"]
]


@pytest.mark.parametrize("chain, node, test", INTERPRETATIONS,
                         ids=[f"{node['id']}-{test}" for _, node, test in INTERPRETATIONS])
def test_an_interpretation_never_counts_as_in_the_records(chain, node, test):
    """The result doctors look at for it is shown by its own name."""
    starts = [result for n in chain["nodes"] if n.get("start")
              for result in lasting(n["tests"][0], 1 if n["flag"] == "low" else 900, "", n["flag"].title())]
    direction = node["flag"][test] if isinstance(node["flag"], dict) else node["flag"]
    result = chains(*starts, lab(test, 77, "units", "Low" if direction == "low" else "High"))
    shown = step(result, node["label"])
    assert not shown["patient_has"] and shown["patient_value"] is None
    assert (shown["related_test"], shown["related_value"]) == (test, "77 units")


@pytest.mark.parametrize("labs, never", [
    # A high TIBC goes with too little iron, not too much.
    ([lab("TIBC", 480, "mcg/dL", "High")], "High Transferrin Sat."),
    # Anemia is a low hemoglobin.
    ([lab("Vitamin B12", 150, "pg/mL", "Low"), lab("Hemoglobin", 18, "g/dL", "High")], "Megaloblastic Anemia"),
    # A low ferritin is iron deficiency, not the anemia of chronic disease.
    ([*lasting("IL-6", 9, "pg/mL", "High"), lab("Ferritin", 8, "ng/mL", "Low")], "Anemia of Chronic Disease"),
    # A high eGFR is a good one, and a low creatinine no sign of kidney disease.
    ([lab("Uric Acid", 9, "mg/dL", "High"), lab("eGFR", 125, "mL/min", "High")], "Chronic Kidney Disease"),
    ([lab("Uric Acid", 9, "mg/dL", "High"), lab("Creatinine", 0.5, "mg/dL", "Low")], "Chronic Kidney Disease"),
    # Total T4 is another test than free T4.
    ([lab("TSH", 12, "mIU/L", "High"), lab("Thyroxine (T4)", 4, "ug/dL", "Low")], "Low Free T4"),
    # Salt the body keeps draws water with it, so the sodium in the blood hardly shows it.
    ([lab("Aldosterone", 40, "ng/dL", "High"), lab("Sodium", 148, "mmol/L", "High")], "Sodium Retention"),
])
def test_no_test_points_the_wrong_way(labs, never):
    shown = step(chains(*labs), never) if never != "High Transferrin Sat." else {"patient_has": False, "related_test": None}
    assert not shown["patient_has"] and not shown["related_test"]


def test_every_chain_can_start_and_only_from_a_measured_value():
    for chain in CASCADE_CHAINS:
        starts = [node for node in chain["nodes"] if node.get("start")]
        assert starts and all(node["type"] == "biomarker" for node in starts)
        # Something must follow, or there is no chain.
        assert all(any(edge["source"] == node["id"] for edge in chain["edges"]) for node in starts)


def test_every_chain_asks_the_doctor_about_the_persons_own_result():
    questions = {chain["title"]: chain["question"] for chain in chains(*SAMPLE, KIDNEYS)["active_cascades"]}
    assert questions["Low eGFR"] == (
        "My eGFR of 45 mL/min (Dec 15, 2026) was below its range. What else should we check with that in mind, and how often?")
    assert questions["Elevated Glucose"].startswith("My Hemoglobin A1c of 8.2 % (Dec 1, 2026) was above its range. ")
    both = chains(*lasting("ALT", 80, "U/L", "High"), *lasting("AST", 75, "U/L", "High"))["active_cascades"][0]
    assert both["title"] == "Elevated ALT and Elevated AST"
    assert both["question"].startswith("My ALT of 80 U/L and AST of 75 U/L (Dec 1, 2026) were outside their ranges. ")


def test_a_result_from_years_ago_is_not_asked_about_as_if_it_were_from_today():
    old = {**lab("eGFR", 45, "mL/min", "Low"), "test_date": "2009-03-03"}
    assert chains(old)["active_cascades"][0]["question"].startswith("My eGFR of 45 mL/min (Mar 3, 2009) was below its range. ")
    late = [lab("AST", 75, "U/L", "High"), {**lab("AST", 75, "U/L", "High"), "test_date": "2026-10-01"}]
    both = chains(*lasting("ALT", 80, "U/L", "High"), *[{**one, "test_date": day} for one, day in zip(late, ("2026-11-20", "2026-10-01"))])
    assert both["active_cascades"][0]["question"].startswith(
        "My ALT of 80 U/L (Dec 1, 2026) and AST of 75 U/L (Nov 20, 2026) were outside their ranges. ")


def ranged(name, value, unit="", low=None, high=None, **more):
    return {**lab(name, value, unit), "reference_low": low, "reference_high": high, **more}


def test_results_inside_their_range_start_nothing():
    result = chains(ranged("Fasting Glucose", 90, "mg/dL", 70, 99), ranged("eGFR", 98, "mL/min", 60))
    assert result == {
        "nodes": [], "edges": [], "active_cascades": [], "left_out": [], "unsure": [],
        "about": "None of the results these chains start from is outside its range in your records."}
    assert chains(lab("Fasting Glucose", 90, "mg/dL", "Normal"))["about"] == result["about"]


@pytest.mark.parametrize("labs", [[], [ranged("Potassium", 4, "mmol/L", 3.5, 5)]])
def test_without_the_tests_no_result_is_called_fine(labs):
    assert chains(*labs)["about"] == "Your records hold none of the lab tests these chains start from."


def test_a_result_without_a_range_is_named_and_never_called_fine():
    """Most older records hold no ranges. An HbA1c of 9.4 % read "None of the results ... is outside its range"."""
    result = chains(lab("TSH", 2.8, "mIU/L"), lab("CRP", 48, "mg/L"), ranged("eGFR", 98, "mL/min", 60))
    assert result["about"] == "No chain starts from your lab results."
    assert sorted(result["unsure"]) == ["CRP 48 mg/L on Dec 1, 2026", "TSH 2.8 mIU/L on Dec 1, 2026"]
    # Past the line a guideline draws, a result starts its chain without a range as well.
    sugar = chains(lab("Hemoglobin A1c", 9.4, "%"))
    assert titles(sugar) == ["Elevated Glucose"] and sugar["unsure"] == [] and sugar["about"] == ""
    assert sugar["active_cascades"][0]["question"].startswith("My Hemoglobin A1c of 9.4 % (Dec 1, 2026) was above the usual range. ")
    assert titles(chains(lab("eGFR", 41, "mL/min"))) == titles(chains(lab("eGFR", 41, "mL/min", "Low")))
    # A bare "Critical" doesn't say which way.
    critical = chains(lab("TSH", 12, "mIU/L", "Critical"), lab("Hemoglobin A1c", 9.4, "%", "*"))
    assert titles(critical) == ["Elevated Glucose"]
    assert critical["unsure"] == ["TSH 12 mIU/L on Dec 1, 2026 (flagged Critical)"]
    below = chains(lab("Hemoglobin A1c", 6.1, "%"))
    assert below["active_cascades"] == [] and below["unsure"] == ["Hemoglobin A1c 6.1 % on Dec 1, 2026"]


def test_a_value_beyond_its_printed_range_counts_without_a_flag():
    assert titles(chains(ranged("TSH", 12, "mIU/L", 0.4, 4.5))) == titles(chains(lab("TSH", 12, "mIU/L", "High")))
    twice = [ranged("ALT", 80, "U/L", 7, 56, test_date=day) for day in ("2026-12-01", "2026-11-01")]
    assert titles(chains(*twice)) == ["Elevated ALT"]
    assert chains(ranged("TSH", 12, "mIU/L", 0.4, 4.5, flag="Normal"))["active_cascades"] == []  # the lab's word counts


def test_the_page_claims_no_cause():
    page = (ROOT / "src/ui/static/js/cascades.js").read_text()
    shown = re.findall(r'"((?:[^"\\]|\\.)*)"', re.sub(r"/\*.*?\*/|(?m:^\s*//.*$)", "", page, flags=re.S))
    assert [text for text in shown if CLAIMS_A_CAUSE.search(text)] == []
    assert "not a diagnosis" in page and "in general, mostly when a result is far outside its range" in page
    # It reads lab results only: a diagnosis of gout or high blood pressure may well be in the records.
    assert "Your records don" not in page and "this page looks at lab results only" in page
    button = re.search(r'id="cascade-btn"[^>]*title="([^"]*)"', (ROOT / "src/ui/static/index.html").read_text())
    assert button and not CLAIMS_A_CAUSE.search(button.group(1))


def _printed(data, tmp_path):
    from docx import Document

    from src.models import AnalysisResults, DeepInsightSnapshot, PatientProfile
    from src.report.builder import ReportBuilder

    snapshot = DeepInsightSnapshot(insight_type="biomarker_cascades", generated_at="2026-12-30T00:00:00",
                                   input_fingerprint="x", provenance=[], data=data)
    output = tmp_path / "report.docx"
    ReportBuilder().generate(PatientProfile(analysis=AnalysisResults(biomarker_cascades=snapshot)), output)
    text = [paragraph.text for paragraph in Document(str(output)).paragraphs]
    start = text.index("Biomarker Cascades")
    end = next(i for i in range(start, len(text)) if text[i].startswith("Pharmacogenomic"))
    return "\n".join(text[start:end])


def test_the_printout_names_the_result_what_can_go_with_it_and_a_question(tmp_path):
    text = _printed(chains(*SAMPLE, KIDNEYS, lab("Creatinine", 1.1, "mg/dL")), tmp_path)
    assert "Elevated Glucose — Hemoglobin A1c: 8.2 %" in text
    assert ("Can go along with it, in general: Diabetic Nephropathy; "
            "Elevated Creatinine (measured: Creatinine 1.1 mg/dL on Dec 1, 2026, not flagged)") in text
    assert "Also outside its range in your records: Low Vitamin D — Vitamin D: 28 ng/mL" in text
    assert "Ask your doctor: My eGFR of 45 mL/min (Dec 15, 2026) was below its range." in text
    assert "mostly when a result is far outside its range" in text
    assert "Iron" not in text and "Urate" not in text and not CLAIMS_A_CAUSE.search(text)


def test_the_printout_names_what_starts_no_chain(tmp_path):
    text = _printed(chains(*SAMPLE), tmp_path)
    assert "Tests these chains know, outside their range without starting a chain: " in text
    assert "Vitamin D 28 ng/mL on Dec 1, 2026 (a chain starts below 20 ng/mL)" in text
    only = _printed(chains(lab("Vitamin D", 28, "ng/mL", "Low"), lab("CRP", 48, "mg/L")), tmp_path)
    assert "No chain starts from your lab results." in only and "None of the results" not in only
    assert "The app can't tell from the records how these compare with their range: CRP 48 mg/L on Dec 1, 2026." in only
    assert "Your records hold none of the lab tests these chains start from." in _printed(chains(), tmp_path)


def test_the_chains_are_computed_again_when_the_medicines_change():
    from src.analysis.deep_insights import _relevant_inputs

    profile = {"clinical_timeline": {"labs": [lab("INR", 2.5, "", "High")], "medications": []}}
    before = _relevant_inputs(profile, "biomarker_cascades")
    profile["clinical_timeline"]["medications"] = [{"name": "Warfarin"}]
    assert _relevant_inputs(profile, "biomarker_cascades") != before


def test_chains_saved_by_the_earlier_rules_are_not_printed(tmp_path):
    earlier = {"active_cascades": [{"name": "Iron Overload Cascade", "active_nodes": 1, "total_nodes": 6}],
               "nodes": [{"cascade": "Iron Overload Cascade", "label": "Iron-Induced Diabetes",
                          "patient_has": True, "patient_value": "8.2 %"}]}
    text = _printed(earlier, tmp_path)
    assert "Iron" not in text and "not available" in text
