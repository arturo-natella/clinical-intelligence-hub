"""A day stays the day it is on the calendar, wherever the person lives.

JavaScript reads "2025-12-01" as midnight in London and writes today as London's
day. In America that showed December 1 as November 30, and in the evening the form
for a symptom suggested tomorrow. The page's own functions are run here in node.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src/ui/static"


def _run(zone: str, clock: str, expression: str):
    """What the page's date functions answer in a time zone, with the clock standing at a moment."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    format_date = re.search(r"^function formatDate\(.*?^}", app, re.S | re.M).group(0)
    symptoms = (STATIC / "js/symptoms.js").read_text(encoding="utf-8")
    bump_back = re.search(r"_bumpDateBack: (function\(.*?^    }),", symptoms, re.S | re.M).group(1)
    script = f"""
        const RealDate = Date, now = RealDate.parse({json.dumps(clock)});
        Date = class extends RealDate {{ constructor(...a) {{ a.length ? super(...a) : super(now); }} }};
        const escapeHtml = String;
        {(STATIC / "js/dates.js").read_text(encoding="utf-8")}
        {format_date}
        const dayBefore = {bump_back};
        console.log(JSON.stringify({expression}));
    """
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True,
                            env={**os.environ, "TZ": zone})
    return json.loads(answer.stdout)


# Eight in the evening in New York is already the 29th in London, and
# eight in the morning in Auckland is still the 28th there.
EVENING = ("America/New_York", "2026-12-28T20:00:00-05:00", "2026-12-28")
MORNING = ("Pacific/Auckland", "2026-12-29T08:00:00+13:00", "2026-12-29")


@pytest.mark.parametrize("zone, clock, today", [EVENING, MORNING])
def test_a_new_entry_starts_with_todays_date(zone, clock, today):
    assert _run(zone, clock, "localDateText()") == today
    assert _run(zone, clock, "dayBefore('')") == today


@pytest.mark.parametrize("zone, clock, today", [EVENING, MORNING])
def test_a_day_is_shown_as_the_day_it_is(zone, clock, today):
    days = ["2025-12-01", "2024-02-29", "2025-03-09", "2025-11-02", "2025-01-01"]
    assert _run(zone, clock, f"{days}.map(formatDate)") == [
        "Dec 1, 2025", "Feb 29, 2024", "Mar 9, 2025", "Nov 2, 2025", "Jan 1, 2025"]
    assert _run(zone, clock, f"{days}.map(d => localDateText(parseLocalDate(d)))") == days


def test_one_day_back_crosses_months_and_clock_changes():
    assert _run(*EVENING[:2], "['2026-03-01', '2026-01-01', '2026-03-09', '2026-11-02'].map(dayBefore)") == [
        "2026-02-28", "2025-12-31", "2026-03-08", "2026-11-01"]


def test_what_is_no_whole_date_is_not_made_into_one():
    assert _run(*EVENING[:2], "['2025-02-30', '2025', '2025-06', 'last spring', null].map(formatDate)") == [
        "2025-02-30", "2025", "Jun 2025", "last spring", "\u2014"]


def test_no_page_code_goes_round_the_shared_date_functions():
    """toISOString() writes London's day. Only js/dates.js may turn a day into text or back."""
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="/([\w/]+\.js)"', index)
    assert scripts[0] == "js/dates.js", "the date functions must be there before the others need them"
    for script in scripts[1:]:
        code = (STATIC / script).read_text(encoding="utf-8")
        assert "toISOString" not in code, script
        assert not re.search(r"new Date\((?:\w+\.)*\w*(?:date|Date|Str|_start|_end)\)", code), script
