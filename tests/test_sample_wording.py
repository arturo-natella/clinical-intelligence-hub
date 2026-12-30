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
