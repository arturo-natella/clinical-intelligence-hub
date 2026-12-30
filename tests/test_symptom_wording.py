"""Symptoms that come up together are a reason to ask the doctor, never a claim about the cause."""
import re

from src.analysis.symptom_analytics import SymptomAnalytics

CLAIMS_A_CAUSE = re.compile(r"\b(cause[sd]?|caused by|triggers?|shared|systemic|contradicts|supports your)\b", re.I)


def symptom(name, days, **extra):
    strengths = extra.get("strengths") or ["mid"] * len(days)
    episodes = [{"episode_id": f"{name}{i}", "episode_date": f"2026-11-{day:02d}", "intensity": strengths[i],
                 "counter_values": extra.get("values", {})} for i, day in enumerate(days)]
    return {"symptom_id": name, "symptom_name": name, "episodes": episodes,
            "counter_definitions": extra.get("counters", [])}


def messages(*symptoms):
    found = SymptomAnalytics()._rule_based_insights(list(symptoms))
    return [item["message"] for kind in ("connections", "counter_narratives") for item in found[kind]]


def test_symptoms_that_come_up_together_are_worth_telling_the_doctor():
    said = messages(symptom("Headache", [1, 5, 9, 14]), symptom("Fatigue", [1, 5, 9, 14]))
    assert len(said) == 1 and said[0].startswith("Headache and Fatigue were logged within two days of each other 4 times.")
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
    for extra, number in ((low, "mostly low, 1 of 5"), (high, "mostly high, 4 of 5"), (never, "no each time")):
        said = messages(symptom("Headache", [1, 5, 9, 14], **extra))
        assert len(said) == 1 and number in said[0], said
        assert "doctor" in said[0] and not CLAIMS_A_CAUSE.search(said[0])


def printed(tmp_path, *symptoms):
    from docx import Document

    from src.models import PatientProfile
    from src.report.builder import ReportBuilder

    output = tmp_path / "report.docx"
    ReportBuilder().generate(PatientProfile.model_validate({"clinical_timeline": {"symptoms": list(symptoms)}}), output)
    lines = [paragraph.text for paragraph in Document(str(output)).paragraphs]
    lines = lines[lines.index("Symptom Landscape"):]
    return lines[:next((i for i, line in enumerate(lines) if re.match(r"\d", line)), None)]


def test_the_printout_says_that_symptoms_came_up_together_and_not_why(tmp_path):
    said = printed(tmp_path, symptom("Headache", [1, 5], strengths=["mid", "high"]), symptom("Nausea", [2]))
    at = said.index("Several Symptoms at About the Same Time")
    assert said[at + 1] == ("In each group, every entry was logged within 14 days of another one. "
                            "That they came up together doesn't show why. Some come from different parts of the body, "
                            "and a specialist may see only their own part.")
    assert said[at + 2] == "Nov 1 to Nov 5, 2026: Headache (twice, up to strong), Nausea (moderate)"
    assert said[at + 3] == ("Ask your doctor: Headache and Nausea came up around the same time (Nov 1 to Nov 5, 2026). "
                            "Could they belong together?")
    assert not CLAIMS_A_CAUSE.search("\n".join(said))


def test_a_long_chain_of_entries_is_not_said_to_be_close_together(tmp_path):
    """Each entry has a neighbor within 14 days; the first and the last lie almost four weeks apart."""
    said = "\n".join(printed(tmp_path, symptom("Headache", [1, 25]), symptom("Migraine", [13])))
    assert "Nov 1 to Nov 25, 2026: Headache (twice, moderate), Migraine (moderate)" in said
    assert "within 14 days of each other" not in said and "different parts of the body" not in said


def test_a_group_that_holds_nearly_everything_is_a_time_to_ask_about(tmp_path):
    names = ("Headache", "Nausea", "Fatigue", "Rash", "Heartburn", "Muscle aches", "Insomnia")
    said = "\n".join(printed(tmp_path, *(symptom(name, [i + 1]) for i, name in enumerate(names))))
    assert "Nov 1 to Nov 7, 2026: all 7 symptoms came up in this time, so no single group stands out." in said
    assert "Ask your doctor: Most of my symptoms came up between Nov 1 and Nov 7, 2026. What could have changed around then?" in said


def test_symptoms_nobody_linked_are_a_question_and_not_a_guess(tmp_path):
    linked = symptom("Nausea", [20])
    linked["episodes"][0]["linked_medication_id"] = "Metformin"
    said = printed(tmp_path, symptom("Headache", [1, 5], strengths=["low", "high"]), linked)
    at = said.index("Not Linked to a Medicine")
    assert said[at + 1] == "You haven't linked these to a medicine. That doesn't say whether one has to do with them."
    assert said[at + 2] == "Headache (Neurological): twice, the newest Nov 5, 2026, strong"
    assert said[at + 3] == ("Ask your doctor: Could any of these come from something I already have, from a medicine, "
                            "or from something we haven't looked at yet?")


def test_what_wakes_somebody_up_is_not_a_sleep_problem():
    from src.analysis.symptom_classifier import SymptomClassifier

    assert SymptomClassifier().classify("Frequent urination", "Up 4 times, wakes me every night") == "other"
    assert SymptomClassifier().classify("Trouble at night", "I wake up at 3") == "sleep"
