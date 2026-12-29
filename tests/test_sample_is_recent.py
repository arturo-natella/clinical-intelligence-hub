"""The sample patient's last entries are recent on the day it is opened.

Its records ended in December 2025. A year later "recent symptoms" was empty and
the app warned that tests from the sample's last visit were long overdue.
"""

import json
import re
from datetime import date

from src.ui import app as ui


def _last_entry(sample):
    return max(e["episode_date"] for s in sample["clinical_timeline"]["symptoms"] for e in s["episodes"])


def test_the_last_entry_is_the_newest_that_is_not_in_the_future():
    for today, last in [(date(2025, 12, 20), "2025-12-12"), (date(2026, 12, 11), "2025-12-12"),
                        (date(2026, 12, 12), "2026-12-12"), (date(2026, 12, 28), "2026-12-12"),
                        (date(2029, 3, 1), "2028-12-12"), (date(2025, 6, 1), "2025-12-12")]:
        assert _last_entry(ui._sample_to_open(today)) == last, today


def test_sentences_move_with_the_days_and_papers_and_guidelines_do_not():
    before, after = ui._sample_to_open(date(2025, 12, 20)), ui._sample_to_open(date(2026, 12, 28))
    assert "was 92 in Jun 2025" in json.dumps(after) and "Jun 2024" not in json.dumps(after)
    assert after["analysis"]["literature"] == before["analysis"]["literature"]
    assert "ADA Standards of Care 2025" in json.dumps(after)
    # Nothing but years differs.
    assert re.sub(r"20\d\d", "", json.dumps(after)) == re.sub(r"20\d\d", "", json.dumps(before))


def test_a_sample_saved_by_mistake_is_recognized_in_later_years():
    for opened in (date(2025, 12, 20), date(2026, 12, 28)):
        assert ui._matches_builtin_demo_profile(ui._sample_to_open(opened))
