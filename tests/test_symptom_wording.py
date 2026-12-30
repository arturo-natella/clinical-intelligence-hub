"""Symptoms that come up together are a reason to ask the doctor, never a claim about the cause."""
import re

from src.analysis.symptom_analytics import SymptomAnalytics

CLAIMS_A_CAUSE = re.compile(r"\b(cause[sd]?|caused by|triggers?|shared|systemic|contradicts|supports your)\b", re.I)


def symptom(name, days, **extra):
    episodes = [{"episode_id": f"{name}{i}", "episode_date": f"2026-11-{day:02d}", "intensity": "mid",
                 "counter_values": extra.get("values", {})} for i, day in enumerate(days)]
    return {"symptom_id": name, "symptom_name": name, "episodes": episodes,
            "counter_definitions": extra.get("counters", [])}


def messages(*symptoms):
    found = SymptomAnalytics()._rule_based_insights(list(symptoms))
    return [item["message"] for kind in ("connections", "counter_narratives") for item in found[kind]]


def test_symptoms_that_come_up_together_are_worth_telling_the_doctor():
    said = messages(symptom("Headache", [1, 5, 9, 14]), symptom("Fatigue", [1, 5, 9, 14]))
    assert len(said) == 1 and said[0].startswith("Headache and Fatigue often come up together (usually on the same day).")
    assert "doctor" in said[0] and "doesn't show why" in said[0] and not CLAIMS_A_CAUSE.search(said[0])


def test_a_noted_circumstance_is_counted_and_unknown_is_none():
    noted = symptom("Headache", [1, 5, 9])
    for episode, circumstance in zip(noted["episodes"], ("Coffee", "coffee, unknown", "unknown")):
        episode["triggers"] = circumstance
    said = [item["message"] for item in SymptomAnalytics()._rule_based_insights([noted])["suggestions"]]
    assert said == ["You noted 'coffee' in 2 of your 3 headache episodes. You can track it to see how often it's there."]


def test_the_model_behind_these_cards_gets_the_same_rule(monkeypatch):
    from src.analysis import symptom_analytics

    asked = {}
    monkeypatch.setattr(symptom_analytics, "call_local_text_model",
                        lambda prompt, system_prompt="", **settings: asked.update(system=system_prompt))
    noted = symptom("Headache", [1, 5])
    noted["episodes"][0]["description"] = "after lunch"
    SymptomAnalytics()._local_llm_insights([noted], {})
    assert "Never say or suggest that one thing causes another." in asked["system"]


def test_notes_about_the_doctors_explanation_are_numbers_to_show_not_a_verdict():
    low = {"counters": [{"counter_id": "c", "doctor_claim": "stress", "measure_type": "scale", "archived": False}],
           "values": {"c": 1}}
    high = {**low, "values": {"c": 4}}
    never = {"counters": [{"counter_id": "c", "doctor_claim": "coffee", "measure_type": "yes_no", "archived": False}],
             "values": {"c": False}}
    for extra, number in ((low, "1.0 out of 5"), (high, "4.0 out of 5"), (never, "100%")):
        said = messages(symptom("Headache", [1, 5, 9, 14], **extra))
        assert len(said) == 1 and number in said[0], said
        assert "doctor" in said[0] and not CLAIMS_A_CAUSE.search(said[0])


def test_the_printout_says_that_symptoms_came_up_together_and_not_why(tmp_path):
    from docx import Document

    from src.models import PatientProfile
    from src.report.builder import ReportBuilder

    profile = {"clinical_timeline": {"symptoms": [symptom("Headache", [1, 5]), symptom("Nausea", [2, 6])]}}
    output = tmp_path / "report.docx"
    ReportBuilder().generate(PatientProfile.model_validate(profile), output)
    text = [paragraph.text for paragraph in Document(str(output)).paragraphs]
    part = text[text.index("Temporal Clusters"):]
    part = "\n".join(part[:next((i for i, line in enumerate(part) if line.startswith("Unattributed")), None)])
    assert "came up together doesn't show why" in part
    assert "a specialist may see only their own part" in part
    assert not CLAIMS_A_CAUSE.search(part)
