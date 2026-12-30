"""The sample patient's findings say what lines up, never that one thing causes another."""

import re

from src.ui import app as ui

A_CAUSE = re.compile(
    r"\bcaus(?:e|es|ed|ing)\b|\bdue to\b|\bbecause of\b|\ble(?:ads?|d) to\b|\bresults? (?:of|from|in)\b"
    r"|accelerat|feeds? into|multipl(?:y|ies) the risk|extra stress|damag|\bspread\b|from diabetes",
    re.I,
)
SAID_ON_PURPOSE = ("doesn\u2019t mean that one led to another", "not proof that one led to another")


def _findings():
    analysis = ui._sample_to_open()["analysis"]
    for flag in analysis["flags"]:
        yield flag["title"], [flag["title"], flag.get("detail", ""), flag.get("question_for_doctor", "")]
    for topic in analysis["cross_disciplinary"]:
        yield topic["title"], [topic["title"], topic["description"],
                               *topic["patient_data_points"], topic["question_for_doctor"]]


def test_no_finding_of_the_sample_claims_a_cause():
    claims = {}
    for title, parts in _findings():
        text = " ".join(parts)
        for words in SAID_ON_PURPOSE:
            text = text.replace(words, "")
        if A_CAUSE.search(text):
            claims[title] = A_CAUSE.findall(text)
    assert claims == {}


def test_every_topic_of_the_sample_is_a_reason_to_ask():
    for topic in ui._sample_to_open()["analysis"]["cross_disciplinary"]:
        assert "reason to ask" in topic["description"], topic["title"]
        assert "?" in topic["question_for_doctor"], topic["title"]


def _said(sample):
    """Every text of the sample's findings, medicine pairs, questions and gene results."""
    def texts(value):
        if isinstance(value, dict):
            return [text for item in value.values() for text in texts(item)]
        if isinstance(value, list):
            return [text for item in value for text in texts(item)]
        return [value] if isinstance(value, str) else []
    return texts(sample["analysis"]) + texts(sample["clinical_timeline"]["genetics"])


def test_the_sample_says_about_the_statin_gene_what_the_guideline_says():
    """CPIC 2022: with one copy up to 40 mg of atorvastatin is allowed, the sample's dose,
    and a statin is neither stopped nor avoided because of the gene."""
    sample = ui._sample_to_open()
    said = " ".join(text for text in _said(sample) if "SLCO1B1" in text or "statin" in text.lower())
    assert "40 mg" in said and "no reason to stop" in said
    for wrong in ("1.7x", "alternative statin", "different statin", "lower atorvastatin dose", "switch from"):
        assert wrong not in said
    pair = next(pair for pair in sample["analysis"]["drug_gene_interactions"] if pair["gene"] == "SLCO1B1")
    assert pair["severity"] == "moderate"


def test_the_sample_names_no_stage_syndrome_or_course_the_records_dont_name():
    """The app's own conclusions, put as if a doctor had written them."""
    for flag in ui._sample_to_open()["analysis"]["flags"]:
        text = f"{flag['title']} {flag['detail']}"
        for word in ("Stage 2", "CKD", "metabolic syndrome", "progression", "systemic inflammation"):
            assert word not in text, flag["title"]


def test_no_lab_value_of_the_sample_is_called_critical_when_the_lab_only_marks_it_high():
    sample = ui._sample_to_open()
    assert {lab.get("flag") for lab in sample["clinical_timeline"]["labs"]} <= {None, "", "H", "L"}
    assert not [flag["title"] for flag in sample["analysis"]["flags"] if flag["severity"] == "critical"]


def test_the_sample_tells_the_whole_course_and_the_circumstances():
    flags = {flag["title"]: flag["detail"] for flag in ui._sample_to_open()["analysis"]["flags"]}
    sugar = next(text for title, text in flags.items() if title.startswith("HbA1c"))
    assert "9.4" in sugar and "7.8" in sugar and "8.2" in sugar, "the last step went up"
    inflammation = next(text for title, text in flags.items() if "hs-CRP" in title)
    assert "bronchitis" in inflammation, "drawn three weeks after an infection"
    assert ">50" not in " ".join(flags.values()), "that is the limit for women; the sample patient is a man"


def test_a_medicine_is_not_suggested_without_its_warning():
    """The label of semaglutide warns people who already have diabetic retinopathy, as the sample patient does."""
    analysis = ui._sample_to_open()["analysis"]
    asked = [entry["question"] for entry in analysis["questions_for_doctor"]]
    asked += [topic["question_for_doctor"] for topic in analysis["cross_disciplinary"]]
    assert all("eye" in text for text in asked if "semaglutide" in text)
