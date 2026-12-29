"""Every finding comes with a question for the doctor, made only from what the record says."""

from datetime import date, timedelta

import pytest

from src.analysis.flag_questions import gaps_by_test, lab_flags, question_for_flag, question_for_gap
from src.analysis.missing_negatives import MissingNegativeDetector
from src.analysis.visit_prep import VisitPrepGenerator
from src.ui import app as ui


def _day(days_ago):
    return (date.today() - timedelta(days=days_ago)).isoformat()


def _lab(name, value, unit="mg/dL", flag="", days_ago=30, **more):
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": _day(days_ago), **more}


@pytest.fixture
def sample(monkeypatch):
    profile = ui._sample_to_open()
    monkeypatch.setattr(ui, "_profile_data", profile)
    monkeypatch.setattr(ui, "_save_profile_to_vault", lambda *a, **k: None)
    ui.app.config["TESTING"] = True
    monkeypatch.setattr(ui, "_passphrase", "only for this test")
    monkeypatch.setattr(VisitPrepGenerator, "_generate_narrative", lambda self, sections: None)
    return ui.app.test_client(), profile


# ── The question ──────────────────────────────────────────

def test_a_lab_finding_asks_with_the_value_and_day_from_the_record():
    timeline = {"labs": [_lab("Triglycerides", 195, flag="H", test_date="2025-12-01")]}
    flag = {"title": "Elevated triglycerides", "category": "Lab Finding", "severity": "moderate"}
    question = question_for_flag(flag, timeline)
    assert "Triglycerides" in question and "195 mg/dL" in question and "December 1, 2025" in question
    assert "above" in question and question.endswith("?")


def test_the_question_the_analysis_wrote_wins():
    assert question_for_flag({"title": "LDL", "question_for_doctor": " Change my dose? "}, {}) == "Change my dose?"


@pytest.mark.parametrize("flag, words", [
    ({"title": "Metformin: Top FAERS adverse event", "category": "adverse_event",
      "description": "Most reported adverse event for Metformin is 'NAUSEA' with 9,000 reports in FDA FAERS."},
     ["Metformin", "nausea", "watch"]),
    ({"title": "Warfarin: FDA boxed warning", "category": "adverse_event"}, ["Warfarin", "boxed warning", "me"]),
    ({"title": "Losartan: FDA recall", "category": "adverse_event"}, ["Losartan", "recall", "affected"]),
    ({"title": "Urine ACR not tested", "category": "Monitoring Gap", "missing_test": "Urine ACR"}, ["Urine ACR"]),
    ({"title": "Fatty liver", "category": "Imaging Finding"}, ["Fatty liver", "mean for me"]),
    ({"title": "Skin and gut findings", "category": "cross_disciplinary"}, ["connected"]),
    ({"title": "Something new", "category": "made up later"}, ["Something new"]),
])
def test_every_kind_of_finding_gets_a_question(flag, words):
    question = question_for_flag(flag, {})
    assert question.endswith("?") and all(word in question for word in words)
    assert "caused" not in question


def test_another_labs_value_is_never_used():
    timeline = {"labs": [_lab("ALT", 99, unit="U/L", flag="H")]}
    question = question_for_flag({"title": "Fatty liver", "description": "Watch ALT/AST.",
                                  "category": "Imaging Finding"}, timeline)
    assert "99" not in question


# ── Lab results outside their range ───────────────────────

def test_a_result_outside_its_range_becomes_a_finding_with_its_history():
    timeline = {"labs": [_lab("Vitamin D", 28, "ng/mL", "L", 10, reference_low=30, reference_high=100),
                         _lab("Vitamin D", 22, "ng/mL", "L", 200)]}
    (flag,) = lab_flags(timeline, [])
    assert "Vitamin D" in flag["title"] and "below" in flag["title"]
    assert "30 to 100 ng/mL" in flag["description"]
    assert len(flag["evidence"]) == 2 and "28 ng/mL" in flag["evidence"][0]
    assert flag["severity_label"] == "Outside range"


def test_hs_crp_is_the_crp_hs_of_the_record():
    known = [{"title": "Elevated hs-CRP", "category": "Lab Finding"}]
    assert lab_flags({"labs": [_lab("CRP (hs)", 3.8, "mg/L", "H")]}, known) == []


def test_only_the_newest_result_counts_and_nothing_is_listed_twice():
    back_to_normal = [_lab("BUN", 15, flag="", days_ago=5), _lab("BUN", 30, flag="H", days_ago=90)]
    assert lab_flags({"labs": back_to_normal}, []) == []
    ldl = [_lab("LDL Cholesterol", 118, flag="H")]
    known = [{"title": "LDL above target", "description": "LDL 118 mg/dL.", "category": "Lab Finding"}]
    assert lab_flags({"labs": ldl}, known) == []
    assert len(lab_flags({"labs": ldl}, [{"title": "Watch LDL 118", "category": "Monitoring Gap"}])) == 1


# ── Missing tests ─────────────────────────────────────────

def _gaps(labs, *conditions):
    return MissingNegativeDetector().analyze({"clinical_timeline": {
        "diagnoses": [{"name": c, "status": "active"} for c in conditions], "labs": labs}})


def test_a_panel_is_there_when_its_values_are():
    lipids = [_lab("LDL Cholesterol", 118), _lab("HDL Cholesterol", 42), _lab("Triglycerides", 195)]
    assert "Lipid Panel" not in {g["missing_test"] for g in _gaps(lipids, "Hyperlipidemia")}
    assert "Lipid Panel" in {g["missing_test"] for g in _gaps(lipids[:1], "Hyperlipidemia")}
    scattered = [dict(lab, test_date=_day(30 + 60 * i)) for i, lab in enumerate(lipids)]
    assert "Lipid Panel" in {g["missing_test"] for g in _gaps(scattered, "Hyperlipidemia")}


def test_an_old_panel_is_overdue_not_missing():
    old = [_lab("LDL", 118, days_ago=800), _lab("HDL", 42, days_ago=800), _lab("Triglycerides", 195, days_ago=800)]
    gap = next(g for g in _gaps(old, "Hyperlipidemia") if g["missing_test"] == "Lipid Panel")
    assert gap["status"] == "overdue"


def test_one_missing_test_is_asked_for_once():
    gaps = _gaps([], "Type 2 diabetes", "Hypertension")
    merged = gaps_by_test(gaps)
    assert len({g["missing_test"] for g in merged}) == len(merged) < len(gaps)
    lipid = next(g for g in merged if g["missing_test"] == "Lipid Panel")
    assert "diabetes" in question_for_gap(lipid) and "hypertension" in question_for_gap(lipid)


# ── In the app ────────────────────────────────────────────

def test_every_flag_on_the_page_has_a_question_and_says_whether_it_is_in_visit_prep(sample):
    client, _ = sample
    flags = client.get("/api/flags").get_json()
    assert flags and all(f["question_for_doctor"].endswith("?") for f in flags)
    triglycerides = next(f for f in flags if "triglycerides" in f["title"].lower())
    assert triglycerides["in_visit_prep"] is False
    added = client.post("/api/questions", json={"question": triglycerides["question_for_doctor"]})
    assert added.get_json()["ok"]
    again = next(f for f in client.get("/api/flags").get_json() if "triglycerides" in f["title"].lower())
    assert again["in_visit_prep"] is True


def test_visit_prep_holds_what_the_page_says_it_holds(sample):
    client, _ = sample
    asked = {q["question"] for q in client.post("/api/visit-prep", json={}).get_json()["questions"]}
    for flag in client.get("/api/flags").get_json():
        assert (flag["question_for_doctor"] in asked) == flag["in_visit_prep"], flag["title"]


def test_opening_the_page_changes_no_record(sample):
    import copy
    client, profile = sample
    before = copy.deepcopy(profile)
    client.get("/api/flags")
    assert profile == before


def test_the_dashboard_counts_what_the_flags_page_lists(monkeypatch):
    """A lab result outside its range is counted, but as unrated, and adds nothing to the score."""
    monkeypatch.setattr(ui, "_profile_data", {
        "analysis": {"flags": [{"title": "Something serious", "severity": "high"}]},
        "clinical_timeline": {"labs": [
            {"name": "Glucose", "value": 180, "unit": "mg/dL", "flag": "High", "test_date": "2026-01-02",
             "reference_low": 70, "reference_high": 100}]}})
    client = ui.app.test_client()
    listed, board = client.get("/api/flags").get_json(), client.get("/api/dashboard").get_json()
    assert len(listed) == board["flags_count"] >= 2
    assert board["flags_outside_range"] == 1
    assert sum(board["flags_by_severity"].values()) == board["flags_count"] - 1
    assert board["risk_score"] == 15
