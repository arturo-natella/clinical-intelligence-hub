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


def chains(*labs):
    return BiomarkerCascadeEngine().analyze({"clinical_timeline": {"labs": list(labs)}})


def titles(result):
    return [chain["title"] for chain in result["active_cascades"]]


def step(result, label):
    return next(node for node in result["nodes"] if node["label"] == label)


def test_diabetes_is_never_shown_as_caused_by_iron():
    result = chains(*DIABETES)
    assert titles(result) == ["Elevated Glucose"]
    assert [node["label"] for node in result["nodes"]] == [
        "Elevated Glucose", "Diabetic Nephropathy", "Elevated Creatinine"]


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
    assert sorted(titles(result)) == ["Elevated CRP", "Elevated Glucose", "Elevated LDL Cholesterol",
                                      "Low Vitamin D", "Low eGFR"]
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
    starts = [lab(n["tests"][0], 1, "", n["flag"].title()) for n in chain["nodes"] if n.get("start")]
    result = chains(*starts, lab(test, 77, "units", "Low" if node["flag"] == "low" else "High"))
    shown = step(result, node["label"])
    assert not shown["patient_has"] and shown["patient_value"] is None
    assert (shown["related_test"], shown["related_value"]) == (test, "77 units")


@pytest.mark.parametrize("labs, never", [
    # A high TIBC goes with too little iron, not too much.
    ([lab("TIBC", 480, "mcg/dL", "High")], "High Transferrin Sat."),
    # Anemia is a low hemoglobin.
    ([lab("Vitamin B12", 150, "pg/mL", "Low"), lab("Hemoglobin", 18, "g/dL", "High")], "Megaloblastic Anemia"),
    # A low ferritin is iron deficiency, not the anemia of chronic disease.
    ([lab("CRP", 12, "mg/L", "High"), lab("IL-6", 9, "pg/mL", "High"),
      lab("Ferritin", 8, "ng/mL", "Low")], "Anemia of Chronic Disease"),
])
def test_no_test_points_the_wrong_way(labs, never):
    for node in chains(*labs)["nodes"]:
        if node["label"] == never:
            assert not node["patient_has"] and not node["related_test"]


def test_every_chain_can_start_and_only_from_a_measured_value():
    for chain in CASCADE_CHAINS:
        starts = [node for node in chain["nodes"] if node.get("start")]
        assert starts and all(node["type"] == "biomarker" for node in starts)
        # Something must follow, or there is no chain.
        assert all(any(edge["source"] == node["id"] for edge in chain["edges"]) for node in starts)


def test_every_chain_asks_the_doctor_about_the_persons_own_result():
    questions = {chain["title"]: chain["question"] for chain in chains(*SAMPLE, KIDNEYS)["active_cascades"]}
    assert questions["Low eGFR"] == (
        "My eGFR of 45 mL/min is below its range. What else should we check with that in mind, and how often?")
    assert questions["Elevated Glucose"].startswith("My Fasting Glucose of 156 mg/dL is above its range. ")
    both = chains(lab("ALT", 80, "U/L", "High"), lab("AST", 75, "U/L", "High"))["active_cascades"][0]
    assert both["title"] == "Elevated ALT and Elevated AST"
    assert both["question"].startswith("My ALT of 80 U/L and AST of 75 U/L are outside their ranges. ")


def test_results_inside_their_range_start_nothing():
    result = chains(lab("Fasting Glucose", 90, "mg/dL"), lab("eGFR", 98, "mL/min"))
    assert result == {"nodes": [], "edges": [], "active_cascades": []}


def test_the_page_claims_no_cause():
    page = (ROOT / "src/ui/static/js/cascades.js").read_text()
    shown = re.findall(r'"((?:[^"\\]|\\.)*)"', re.sub(r"/\*.*?\*/|(?m:^\s*//.*$)", "", page, flags=re.S))
    assert [text for text in shown if CLAIMS_A_CAUSE.search(text)] == []
    assert "not a diagnosis" in page and "in general, mostly when a result is far outside its range" in page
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
    text = _printed(chains(*SAMPLE, KIDNEYS), tmp_path)
    assert "Elevated Glucose — Fasting Glucose: 156 mg/dL" in text
    assert "Can go along with it, in general: Diabetic Nephropathy, Elevated Creatinine" in text
    assert "Also outside its range in your records: Low Vitamin D — Vitamin D: 28 ng/mL" in text
    assert "Ask your doctor: My eGFR of 45 mL/min is below its range." in text
    assert "mostly when a result is far outside its range" in text
    assert "Iron" not in text and "Urate" not in text and not CLAIMS_A_CAUSE.search(text)


def test_chains_saved_by_the_earlier_rules_are_not_printed(tmp_path):
    earlier = {"active_cascades": [{"name": "Iron Overload Cascade", "active_nodes": 1, "total_nodes": 6}],
               "nodes": [{"cascade": "Iron Overload Cascade", "label": "Iron-Induced Diabetes",
                          "patient_has": True, "patient_value": "8.2 %"}]}
    text = _printed(earlier, tmp_path)
    assert "Iron" not in text and "not available" in text
