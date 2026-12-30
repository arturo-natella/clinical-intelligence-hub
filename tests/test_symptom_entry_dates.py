"""The day of an entry in the symptom log: one that is still to come isn't saved."""

from datetime import date, timedelta
from pathlib import Path

import pytest

from src.analysis.symptom_analytics import symptoms_together
from src.ui import app as ui

TODAY = date.today()
SYMPTOMS_JS = (Path(ui.__file__).parent / "static" / "js" / "symptoms.js").read_text()


@pytest.fixture
def log(tmp_path, monkeypatch):
    """Log an entry for an invented symptom: (status, answer, how many entries are saved)."""
    symptom = {"symptom_id": "s1", "symptom_name": "Headache", "episodes": []}
    monkeypatch.setattr(ui, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ui, "_passphrase", "invented")
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"symptoms": [symptom]}})
    monkeypatch.setattr(ui, "_save_profile_to_vault", lambda: None)

    def log(**entry):
        answer = ui.app.test_client().post("/api/symptoms/s1/episodes", json=entry)
        return answer.status_code, answer.get_json(), len(symptom["episodes"])

    return log


def _on(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


@pytest.mark.parametrize("entry, said", [
    ({"episode_date": _on(1)}, "That day is still to come. Please check the date."),
    ({"episode_date": "2036-03-03"}, "That day is still to come. Please check the date."),
    ({"episode_date": _on(-3), "end_date": _on(2)}, "The end is still to come. Please check the date, or choose \u201cStill ongoing\u201d."),
    ({"episode_date": _on(-3), "end_date": _on(-5)}, "The end comes before the start. Please check the two dates."),
    ({"episode_date": "tomorrow"}, "The app can't read that date. Please choose it again."),
])
def test_an_entry_with_an_impossible_day_is_not_saved(log, entry, said):
    status, answer, saved = log(**entry)
    assert (status, answer["error"], saved) == (400, said, 0)


@pytest.mark.parametrize("entry", [
    {"episode_date": _on(0)}, {"episode_date": _on(-400), "end_date": _on(-398)}, {"episode_date": _on(-2), "end_date": _on(0)},
    {"episode_date": _on(-2), "end_date": None}, {"description": "Without a day"}, {"episode_date": ""},
])
def test_every_other_entry_is(log, entry):
    status, _, saved = log(**entry)
    assert (status, saved) == (201, 1)


def test_the_form_offers_no_day_still_to_come():
    assert SYMPTOMS_JS.count(".max = localDateText()") == 2


def _logged(name, *days):
    return {"symptom_name": name, "episodes": [{"episode_date": day} for day in days]}


def test_one_symptom_under_two_spellings_is_no_pair():
    found = symptoms_together([_logged("Headache", "2026-12-05", "2026-12-15"), _logged(" headache", "2026-12-05", "2026-12-15"),
                               _logged("Nausea", "2026-12-06", "2026-12-15")])
    assert [pair["text"] for pair in found["pairs"]] == ["Headache and Nausea: twice, around Dec 5, 2026 and Dec 15, 2026."]


def test_a_symptom_without_a_name_and_a_day_to_come_make_no_pair():
    found = symptoms_together([_logged("", "2026-12-05", "2026-12-15"), _logged("Nausea", "2026-12-06", "2026-12-15", "2036-01-01"),
                               _logged("Cough", "2036-01-01", "2036-02-01", "2026-12-15")])
    assert found["pairs"] == [] and found["notes"] == ["1 pair came that close once."]
