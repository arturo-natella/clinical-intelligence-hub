from datetime import date
from src.analysis import since_last_visit as slv
from src.ui import app as ui

TODAY = date(2025, 12, 12)

def _timeline():
    return ui._build_demo_profile()["clinical_timeline"]

def test_the_sheet_starts_at_the_newest_visit_on_file():
    start = slv.suggest_start(_timeline(), TODAY)
    physical = [p for p in _timeline()["procedures"] if p["procedure_date"] == "2025-12-01"][0]
    assert start == {"day": "2025-12-01", "from": "visit", "provider": physical["provider"]}

def test_without_a_visit_it_starts_at_the_lab_day_before_the_newest():
    timeline = {"labs": [{"name": "Iron", "value": 50, "test_date": d} for d in ("2025-03-01", "2025-06-01", "2025-09-01")]}
    assert slv.suggest_start(timeline, TODAY) == {"day": "2025-06-01", "from": "lab", "provider": None}

def test_with_nothing_dated_it_starts_90_days_back():
    assert slv.suggest_start({}, TODAY) == {"day": "2025-09-13", "from": "default", "provider": None}

def test_a_chosen_day_is_used_unless_it_is_malformed_or_ahead():
    assert slv.suggest_start(_timeline(), TODAY, "2025-09-01")["from"] == "chosen"
    for bad in ("soon", "2025-13-40", "2026-01-01", ""):
        assert slv.suggest_start(_timeline(), TODAY, bad)["day"] == "2025-12-01"

def test_the_day_list_has_the_newest_visit_of_each_provider():
    days = slv.visit_days(_timeline())
    assert [d["day"] for d in days] == sorted((d["day"] for d in days), reverse=True)
    assert len({d["provider"] for d in days}) == len(days)

def test_the_newest_record_is_the_latest_day_not_after_today():
    assert slv.newest_record_day(_timeline()) == "2025-12-01"

def test_a_visit_after_today_is_ignored_and_the_providers_earlier_one_counts():
    timeline = {"procedures": [{"procedure_date": d, "provider": "Dr. A"} for d in ("2025-10-01", "2026-03-01")]}
    assert slv.suggest_start(timeline, TODAY) == {"day": "2025-10-01", "from": "visit", "provider": "Dr. A"}

def test_only_visit_and_provider_notes_count_as_visits():
    timeline = {"notes": [
        {"note_type": "provider_note", "note_date": date(2025, 8, 1), "provider": "Dr. A"},
        {"note_type": "visit_summary", "note_date": "2025-07-01"},
        {"note_type": "patient_log", "note_date": "2025-11-01"},
    ]}
    assert slv.visit_days(timeline) == [
        {"day": "2025-08-01", "provider": "Dr. A"}, {"day": "2025-07-01", "provider": None}]

def test_the_sheet_can_be_built_for_a_fixed_day():
    day = date(2025, 6, 30)
    assert slv.newest_record_day(_timeline(), day) <= "2025-06-30"
    assert all(d["day"] <= "2025-06-30" for d in slv.visit_days(_timeline(), day))
    assert slv.suggest_start(_timeline(), day)["day"] != "2025-12-01"
