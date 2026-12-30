# Front Sheet Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Visit Prep opens with one page that says what changed since the last visit: results that moved, medicines started or stopped, what the person wrote down, checks not found, three questions.

**Architecture:** Plain functions in one new module turn the stored timeline and a starting day into data, and one function turns that data into the printed wording. Visit Prep's screen and Word file both print that wording, so it exists once. A second small module holds the checks that may be reported as "not found", each with its medical source.

**Tech Stack:** Python 3, Flask, python-docx, plain JavaScript in `src/ui/static/app.js`, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-28-front-sheet-design.md`

> **Built 2026-12-30.** Building changed some of what follows: signatures gained an optional
> `today`, lab and medicine lines gained keys, several printed sentences were reworded, and the
> day control gained two parts. The design's "As built" section lists every change. Where this
> plan and that section differ, that section and the code are right.

## Global Constraints

- Everything runs on the machine: no cloud call, no model call, no new dependency.
- Never touch: `src/report/lab_charts.py`, `src/ui/static/js/trajectories.js`, `src/analysis/trajectory.py`, `src/analysis/med_lab_mapping.py`, `src/analysis/cross_specialty.py`, `src/analysis/crossdisc_merge.py`, `src/analysis/missing_negatives.py`, the Connection Map scripts.
- Start from `12.28.26-ask-your-doctor` (`c0b34ff`). Push nothing and merge nothing without the owner's word. The repository is public: no real person's name in any file.
- Tests use the built-in sample patient (`ui._build_demo_profile()`, with `from src.ui import app as ui`) or small hand-made records. Never open the main checkout's `data/`. Run new tests with `python -m pytest -p no_model tests/test_front_sheet.py -v`.
- Ranges come from the record (`reference_low`, `reference_high`), never from a built-in table.
- A lab's day is `test_date`, then `date`, then `collected_date`. A lab's name is `name`, then `test_name` (use `lab_name` from `src/analysis/flag_questions.py`). A medicine's dose is `dosage`, then `dose`. Stored records use both spellings.
- The app's own wording never contains: because, caused, due to, suggests, likely, explains, worsening, improving. It says "moved away from its range", "moved toward its range", "started", "stopped". Words quoted from a record are exempt and print inside quotation marks.
- No forecast, no confidence label, no score. Outside-range and inside-range marks differ by shape: `●` outside, `○` inside.
- If a test in this plan fails because an existing helper behaves differently from what the plan assumes, stop and report it. Do not bend a rule or a helper to make the test pass.
- Days print as `day_text` from `src/analysis/flag_questions.py` gives them ("December 1, 2025"). Numbers print through `number_text` from `src/standardization/record_categories.py`.

## Review Focus

1. A result outside its range that did not change since the result before (8.2 then 8.2): it stays on the sheet, under "Outside its range, unchanged". (Task 2)
2. A result that is no plain number ("Positive", "<5") or has no printed range: it is listed with its own text under "No range printed", never dropped. (Task 2)
3. Two results of one test in different units, or with different printed ranges: each is measured against its own range, and results in different units are never compared. (Task 2)
4. A diagnosis the Conditions list does not show (ruled out, a relative's): it produces no "not found" line. (Task 4)
5. A chosen day that is malformed or in the future, and a profile with nothing dated: the sheet falls back to its own suggestion and still prints. (Tasks 1 and 5)

---

## File map

| File | Responsibility |
|---|---|
| `src/analysis/since_last_visit.py` (new) | The starting day, the lab, medicine and symptom rules, the assembled sheet, its printed wording |
| `src/analysis/checks_with_sources.py` (new) | The sourced table of checks and the "not found" rule |
| `src/analysis/visit_prep.py` | `generate` adds the sheet; `generate_docx` prints it first |
| `src/ui/app.py` | The two Visit Prep routes pass a `since` day through |
| `src/ui/static/app.js` | `_renderVisitPrep` shows the sheet and the day control |
| `tests/test_front_sheet.py` (new) | Every test below |

Shared shapes, used by every task. All days are `"YYYY-MM-DD"` strings.

```python
Start   = {"day": str, "from": "visit" | "lab" | "default" | "chosen", "provider": str | None}
Value   = {"value": str, "day": str}            # value already through number_text
Source  = {"file": str, "page": int | None} | None
LabLine = {"name": str, "unit": str, "range": str, "before": Value | None, "now": Value,
           "run": {"direction": "lower" | "higher", "values": list[str]} | None,   # oldest first
           "first_on_file": bool, "source": Source}
Line    = {"text": str, "mark": "out" | "in" | None, "source": str | None}        # printed form
```

---

### Task 1: The starting day

**Files:**
- Create: `src/analysis/since_last_visit.py`
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Produces:
  - `visit_days(timeline: dict) -> list[dict]`: `{"day", "provider"}`, newest first, one entry per provider (records without a provider share one entry with `provider=None`). A visit is a note in `timeline["notes"]` whose `note_type` is `visit_summary` or `provider_note` (`note_date`), or any entry of `timeline["procedures"]` (`procedure_date`).
  - `suggest_start(timeline: dict, today: date, chosen: str | None = None) -> Start`
  - `newest_record_day(timeline: dict) -> str | None`: the latest day in labs, notes, procedures, imaging (`study_date`), medicines (`start_date`, `end_date`), not after today.

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run them and see them fail**

Run: `python -m pytest -p no_model tests/test_front_sheet.py -v`
Expected: FAIL, `No module named 'src.analysis.since_last_visit'`

- [ ] **Step 3: Implement the three functions**

A visit after `today` is ignored. With one lab day or none, the lab rule does not apply and the default does. A chosen day that names a visit in `visit_days` keeps that visit's provider.

- [ ] **Step 4: Run the tests and see them pass**

- [ ] **Step 5: Commit**

```bash
git add src/analysis/since_last_visit.py tests/test_front_sheet.py
git commit -m "feat: the front sheet suggests its starting day from the records"
```

---

### Task 2: Results that moved

**Files:**
- Modify: `src/analysis/since_last_visit.py`
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Consumes: `lab_test_key`, `newest_results`, `plain_number`, `unit_key`, `number_text`, `lab_result_text`, `lab_flag`, `is_flagged` from `src/standardization/record_categories.py`; `lab_name`, `range_text` from `src/analysis/flag_questions.py`.
- Produces: `lab_changes(labs: list, since: str) -> dict` with keys
  - `"moved_away"`, `"moved_toward"`, `"unchanged_outside"`: `list[LabLine]`
  - `"inside_moving"`: `list[{"name", "unit", "range", "values": list[Value], "direction", "source"}]`, three values, oldest first
  - `"no_range"`: `list[{"name", "now": Value, "flagged": bool, "source": Source}]`
  - Every list is ordered by test name.

Rules, each result measured against its own printed range:
- distance is 0 inside the range, else how far past the nearer bound; a one-sided range uses the bound it has.
- outside means distance above 0 or flagged in the record.
- "Now" is the newest result on or after `since`; "Before" is the one before it in the same unit. A test with no result on or after `since` is absent from every list.
- moved away: Now outside, and Before missing (`first_on_file` true), or Before not outside, or Now's distance greater.
- moved toward: Before outside, and Now not outside or Now's distance smaller.
- unchanged outside: both outside, same distance.
- inside moving: the newest three results, all inside their ranges, same unit, each higher than the one before or each lower.
- run: the longest stretch of results ending at Now in which each is lower than the one before, or each higher; reported only at three or more.
- no range: Now is no plain number, or has neither bound. `value` is `lab_result_text(lab)`.

- [ ] **Step 1: Write the failing tests**

```python
def _lab(name, value, day, low=None, high=None, unit="mg/dL", flag=""):
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": day,
            "reference_low": low, "reference_high": high}

def _names(lines):
    return [line["name"] for line in lines]

def test_the_sample_patients_results_sort_into_the_three_lists():
    found = slv.lab_changes(_timeline()["labs"], "2025-09-01")
    assert {"HbA1c", "Fasting Glucose", "eGFR", "BUN", "CRP (hs)", "Total Cholesterol"} == set(_names(found["moved_away"]))
    assert {"LDL Cholesterol", "Triglycerides", "HDL Cholesterol", "Vitamin D", "Blood Pressure (Systolic)"} == set(_names(found["moved_toward"]))
    assert _names(found["inside_moving"]) == ["Creatinine"]
    assert [v["value"] for v in found["inside_moving"][0]["values"]] == ["0.9", "1", "1.1"]

def test_a_run_is_told_in_measured_values():
    lines = {l["name"]: l for l in slv.lab_changes(_timeline()["labs"], "2025-09-01")["moved_away"]}
    assert lines["eGFR"]["run"] == {"direction": "lower", "values": ["92", "88", "82", "78"]}
    assert lines["HbA1c"]["run"] is None
    assert lines["HbA1c"]["before"]["value"] == "7.8" and lines["HbA1c"]["now"]["value"] == "8.2"
    assert lines["BUN"]["first_on_file"] is True

def test_a_test_with_no_result_since_the_day_is_left_out():
    labs = [_lab("Iron", 30, "2025-01-01", 50, 150), _lab("Iron", 20, "2025-02-01", 50, 150)]
    assert not any(slv.lab_changes(labs, "2025-06-01").values())

def test_outside_and_unchanged_stays_on_the_sheet():
    labs = [_lab("Iron", 30, "2025-01-01", 50, 150), _lab("Iron", 30, "2025-07-01", 50, 150)]
    assert _names(slv.lab_changes(labs, "2025-06-01")["unchanged_outside"]) == ["Iron"]

def test_a_result_without_a_number_or_a_range_is_listed_as_written():
    labs = [_lab("Culture", "Positive", "2025-07-01", flag="A"), _lab("Zinc", 80, "2025-07-01")]
    listed = slv.lab_changes(labs, "2025-06-01")["no_range"]
    assert _names(listed) == ["Culture", "Zinc"] and listed[0]["flagged"] is True

def test_results_in_different_units_are_never_compared():
    labs = [_lab("Glucose", 5.5, "2025-01-01", 3.9, 5.6, unit="mmol/L"), _lab("Glucose", 156, "2025-07-01", 70, 100)]
    line = slv.lab_changes(labs, "2025-06-01")["moved_away"][0]
    assert line["before"] is None and line["first_on_file"] is True

def test_each_result_is_measured_against_its_own_range():
    labs = [_lab("TSH", 4.2, "2025-01-01", 0.4, 4.0, unit="mIU/L"), _lab("TSH", 4.2, "2025-07-01", 0.4, 4.5, unit="mIU/L")]
    assert _names(slv.lab_changes(labs, "2025-06-01")["moved_toward"]) == ["TSH"]
```

- [ ] **Step 2: Run them and see them fail** (`AttributeError: ... has no attribute 'lab_changes'`)

- [ ] **Step 3: Implement `lab_changes`**

Group with `lab_test_key`, order each group with `newest_results`. `"source"` is `{"file", "page"}` from the Now result's `provenance` when it has a `source_file`, else `None`. `"range"` is `range_text` of the Now result.

- [ ] **Step 4: Run the tests and see them pass**

- [ ] **Step 5: Commit** (`feat: the front sheet sorts results by how they moved against their own range`)

---

### Task 3: Medicines and the person's own entries

**Files:**
- Modify: `src/analysis/since_last_visit.py`
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Produces:
  - `medicine_changes(medications: list, since: str) -> {"changes": list[{"name", "what": "started" | "stopped", "day", "dose", "prescriber", "reason", "source"}], "active": int, "prescribers": int, "newest_on_file": {"name", "what", "day"} | None}`. Changes newest first. A medicine is active when its status is `active`, or its status is missing or `unknown` and it has no `end_date`. `prescribers` counts the distinct prescribers of active medicines.
  - `symptom_changes(symptoms: list, since: str) -> {"symptoms": list[{"name", "entries": int, "first": str, "last": str, "new": bool}], "log_begins": str | None}`. Strength words: `low` mild, `mid` medium, `high` strong. Ordered by entries, most first, then name. Entries without a day are ignored. `new` means the symptom's first dated entry ever is on or after `since`. `log_begins` is the earliest dated entry of any symptom.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_sample_patient_has_no_medicine_change_since_september():
    found = slv.medicine_changes(_timeline()["medications"], "2025-09-01")
    assert found["changes"] == [] and found["active"] == 9 and found["prescribers"] == 4
    assert found["newest_on_file"] == {"name": "Vitamin D3", "what": "started", "day": "2024-03-01"}

def test_a_start_and_a_stop_since_the_day_are_both_listed():
    found = slv.medicine_changes(_timeline()["medications"], "2023-05-01")
    assert [(c["name"], c["what"], c["day"]) for c in found["changes"]][-2:] == [
        ("Insulin Glargine", "started", "2023-06-01"), ("Glipizide", "stopped", "2023-05-15")]
    assert found["changes"][-2]["dose"] == "24 units"

def test_symptoms_are_counted_from_the_day_with_their_first_and_last_strength():
    found = slv.symptom_changes(_timeline()["symptoms"], "2025-09-01")
    by_name = {s["name"]: s for s in found["symptoms"]}
    assert by_name["Tingling in feet"] == {"name": "Tingling in feet", "entries": 4, "first": "medium", "last": "strong", "new": False}
    assert by_name["Numbness in hands"]["new"] is True and by_name["Numbness in hands"]["entries"] == 2
    assert found["log_begins"] == "2025-08-05"
    assert found["symptoms"][0]["entries"] >= found["symptoms"][-1]["entries"]
```

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement both functions**
- [ ] **Step 4: Run the tests and see them pass**
- [ ] **Step 5: Commit** (`feat: the front sheet lists medicine starts and stops and the person's entries`)

---

### Task 4: Checks that may be reported as not found

**Files:**
- Create: `src/analysis/checks_with_sources.py`
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Consumes: `mentions(text, phrase)` from `src/analysis/text_match.py`; `VisitPrepGenerator()._active_conditions(timeline)` from `src/analysis/visit_prep.py` for the conditions that count.
- Produces:
  - `CHECKS: list[dict]`, the four entries below.
  - `usable(entries: list) -> list`: only entries whose `source` has a non-empty `title` and a `url` that starts with `https://`.
  - `not_found(timeline: dict, today: date, entries: list = CHECKS) -> list[{"check": str, "last": str | None, "applies": str, "source": {"title", "url"}}]`, in table order.

An entry:

```python
{"when": {"kind": "diagnosis", "phrases": ["type 2 diabetes"]},
 "check": "A urine albumin result",
 "found_in": {"labs": ["urine albumin", "microalbumin", "albumin creatinine ratio", "uacr"]},
 "months": 12,
 "source": {"title": "American Diabetes Association, Standards of Care in Diabetes 2026, section 11, recommendation 11.1a",
            "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12690176/"}}
```

The other three, same shape:

| when | check | found_in | months | source |
|---|---|---|---|---|
| diagnosis: "diabetic retinopathy" | "A dilated eye exam" | procedures and imaging: "dilated eye exam", "dilated retinal", "fundoscopy", "retinal exam" | 12 | section 12, recommendation 12.5, `PMC12690177` |
| diagnosis: "diabetic peripheral neuropathy", "diabetic neuropathy" | "A nerve or foot check" | procedures and imaging: "foot exam", "monofilament", "nerve conduction" | 12 | section 12, recommendation 12.17, `PMC12690177` |
| medicine: "metformin" | "A vitamin B12 result" | labs: "vitamin b12", "b12", "cobalamin" | `None` (any on file) | section 9, `PMC12690185` |

Rules: an entry applies when a phrase is mentioned in the name of a condition Visit Prep lists, or of an active medicine. The check counts as found when a lab with a result (`lab_has_result`), a procedure or an imaging study mentions one of its words (name, description or modality) within `months` before `today`; with `months` `None`, any day counts. `last` is the newest matching day at all, or `None`. `applies` is the condition's name as the record writes it, or "<medicine> since <day_text of its start>".

- [ ] **Step 1: Write the failing tests**

```python
from src.analysis import checks_with_sources as checks

def test_the_sample_patient_has_four_checks_not_found():
    found = checks.not_found(_timeline(), TODAY)
    assert [f["check"] for f in found] == ["A urine albumin result", "A dilated eye exam", "A nerve or foot check", "A vitamin B12 result"]
    assert [f["last"] for f in found] == [None, "2024-06-20", "2023-11-05", None]
    assert found[3]["applies"] == "Metformin since April 1, 2019"

def test_a_check_on_file_within_its_months_is_not_reported():
    timeline = _timeline()
    timeline["labs"].append({"name": "Vitamin B12", "value": 410, "unit": "pg/mL", "test_date": "2021-02-01"})
    timeline["labs"].append({"name": "Urine Albumin/Creatinine Ratio", "value": 12, "unit": "mg/g", "test_date": "2025-06-01"})
    assert [f["check"] for f in checks.not_found(timeline, TODAY)] == ["A dilated eye exam", "A nerve or foot check"]

def test_a_condition_the_page_does_not_list_asks_for_nothing():
    timeline = {"diagnoses": [{"name": "Type 2 Diabetes Mellitus", "status": "ruled_out"}], "medications": []}
    assert checks.not_found(timeline, TODAY) == []

def test_an_entry_without_a_source_is_refused():
    entry = dict(checks.CHECKS[0], source={"title": "", "url": ""})
    assert checks.usable([entry]) == [] and checks.usable(checks.CHECKS) == checks.CHECKS
    assert checks.not_found(_timeline(), TODAY, [entry]) == []
```

- [ ] **Step 2: Run them and see them fail**

- [ ] **Step 3: Implement the module**

`_active_conditions` already keeps only diagnoses whose status is active, current, ongoing, chronic or missing (checked 2026-12-29), so a ruled-out diagnosis asks for nothing. Import `VisitPrepGenerator` inside the function: `visit_prep.py` will import this package's sibling in Task 5.

- [ ] **Step 4: Run the tests and see them pass**

- [ ] **Step 5: Commit** (`feat: checks not found in the records, each with a source someone opened`)

---

### Task 5: The sheet and its wording

**Files:**
- Modify: `src/analysis/since_last_visit.py`, `src/analysis/visit_prep.py` (`generate`, line 48)
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Consumes: Tasks 1 to 4.
- Produces:
  - `front_sheet(profile_data: dict, since: str | None = None, today: date | None = None) -> {"start": Start, "choices": list, "newest_record": str | None, "labs": dict, "medicines": dict, "symptoms": dict, "not_found": list}`
  - `as_text(sheet: dict, questions: list[str]) -> {"title": str, "subtitle": str, "sections": list[{"heading": str, "lines": list[Line], "note": str | None}], "closing": str}`
  - `BANNED = ("because", "caused", "due to", "suggests", "likely", "explains", "worsening", "improving")`
  - `VisitPrepGenerator.generate(self, profile_data: dict, since: str | None = None)` returns its sections plus `"front_sheet": {**as_text(...), "start": ..., "choices": ...}`.

Exact wording:

| Part | Text |
|---|---|
| title | `Since {day_text(day)}` |
| subtitle, from `visit` | `Your last visit on file` plus `, with {provider}` when there is one |
| subtitle, from `lab` | `The day of your lab results before the newest` |
| subtitle, from `default` | `No visit is on file, so this covers the last 90 days` |
| subtitle, from `chosen` | `The day you picked` |
| subtitle, always appended | ` · Newest record on file: {day_text}` or ` · No dated records on file` |
| heading 1 | `Results that moved away from their range` |
| line | `{name}: {before} → {now}, range {range}.`; first on file: `{name}: {now}, range {range}, first result on file.` (`range` is `range_text`, which carries the unit) |
| run, appended | ` {Three/Four/…/N} results in a row, each {lower/higher}: {v, v, v}.` |
| sub-heading inside 1 | `Outside its range, unchanged` |
| heading 2 | `Inside the range, moving the same way three times` |
| line | `{name}: {v} ({short day}), {v} ({short day}), {v} ({short day}), range {range}.` A short day is `Jan 2025`. |
| note 2 | `No result is flagged on its own. All three moved the same way, so it is listed.` |
| heading 3 | `Results that moved toward their range` |
| heading | `No range printed` (only when the list is not empty) |
| heading 4 | `Medicines` |
| line | `{name} {dose}: {started/stopped} {day_text}` plus `, {prescriber}` plus `, "{reason}"` |
| none | `No medicine started or stopped since {day_text} in the records uploaded.` |
| always | `{active} active medicines from {prescribers} prescribers. Newest change on file: {name} {what} {day_text}.` |
| no medicine on file | `No medicine is on file.` replaces both lines above |
| one | `1 active medicine from 1 prescriber.` (singular when the count is 1) |
| note 4 | `Changes of dose are not recorded, so they would not show here.` |
| heading 5 | `What you wrote down` |
| line | `{name}: {entries} entries, {first} → {last}` plus ` (new)`; one entry: `{name}: 1 entry, {first}` |
| note 5 | `The log begins {day_text}. Nothing earlier was written down.` |
| heading 6 | `Looked for and not found in the records uploaded` |
| line, never on file | `{check}. None on file. {applies}.` with `source` set to the entry's source title |
| line, older | `{check} after {day_text(last)}. {applies}.` |
| note 6 | `It may have been done somewhere whose records were not uploaded.` |
| heading 7 | `Three things to ask` (the first three of `questions`) |
| closing | `CONVERSATION_STARTER` from `src/report/lab_charts.py` |

A section with no lines is left out, except Medicines, which always prints. `mark` is `"out"` for lines of heading 1, `"in"` for heading 2, `"in"` or `"out"` under heading 3 by whether Now is outside, else `None`. A lab or medicine line's `source` is `"{file}, p. {page}"` when the record has one.

- [ ] **Step 1: Write the failing tests**

```python
import re

def _sheet(since=None):
    profile = ui._build_demo_profile()
    return slv.as_text(slv.front_sheet(profile, since, TODAY), ["One?", "Two?", "Three?", "Four?"])

def _all_text(text):
    parts = [text["title"], text["subtitle"]]
    for section in text["sections"]:
        parts += [section["heading"], section["note"] or ""] + [line["text"] for line in section["lines"]]
    return "\n".join(parts)

def test_the_sheet_names_its_day_and_where_it_came_from():
    text = _sheet()
    assert text["title"] == "Since December 1, 2025"
    assert text["subtitle"].startswith("Your last visit on file, with ")
    assert text["subtitle"].endswith(" · Newest record on file: December 1, 2025")

def test_the_sections_come_in_the_approved_order():
    assert [s["heading"] for s in _sheet("2025-09-01")["sections"]] == [
        "Results that moved away from their range", "Inside the range, moving the same way three times",
        "Results that moved toward their range", "Medicines", "What you wrote down",
        "Looked for and not found in the records uploaded", "Three things to ask"]

def test_the_lines_read_as_approved():
    text = _all_text(_sheet("2025-09-01"))
    assert "eGFR: 82 → 78, range 90 to 120 mL/min. Four results in a row, each lower: 92, 88, 82, 78." in text
    assert "No medicine started or stopped since September 1, 2025 in the records uploaded." in text
    assert "9 active medicines from 4 prescribers. Newest change on file: Vitamin D3 started March 1, 2024." in text
    assert "Numbness in hands: 2 entries, mild → medium (new)" in text
    assert "A vitamin B12 result. None on file. Metformin since April 1, 2019." in text
    assert "A dilated eye exam after June 20, 2024." in text
    assert "Four?" not in text and "Three?" in text

def test_the_apps_own_words_name_no_cause_and_no_judgment():
    from src.analysis.text_match import mentions
    for since in (None, "2025-09-01", "2019-01-01"):
        own = re.sub(r'"[^"]*"', "", _all_text(_sheet(since)))
        assert not [word for word in slv.BANNED if mentions(own, word)]

def test_a_profile_with_nothing_in_it_still_prints():
    text = slv.as_text(slv.front_sheet({}, None, TODAY), [])
    assert text["title"] == "Since September 13, 2025" and "No dated records on file" in text["subtitle"]
    assert [s["heading"] for s in text["sections"]] == ["Medicines"]

def test_visit_prep_carries_the_sheet():
    from src.analysis.visit_prep import VisitPrepGenerator
    sections = VisitPrepGenerator().generate(ui._build_demo_profile(), since="2025-09-01")
    assert sections["front_sheet"]["start"]["from"] == "chosen" and sections["front_sheet"]["sections"]
```

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement `front_sheet`, `as_text`, and the two lines in `generate`**

`generate` builds the sheet after `questions`, passing the question texts (an entry's `question` is a text, or a record holding the text under `question`). `today` defaults to `date.today()`.

- [ ] **Step 4: Run the tests, then the whole suite**

Run: `python -m pytest -p no_model tests/ -q`
Expected: every test passes; none of the existing Visit Prep tests changes its result.

- [ ] **Step 5: Commit** (`feat: Visit Prep carries a front sheet of what changed since the last visit`)

---

### Task 6: The Word file and the routes

**Files:**
- Modify: `src/analysis/visit_prep.py` (`generate_docx`, from line 494), `src/ui/app.py` (`_visit_prep_sections` line 4149, `visit_prep` line 4161, `visit_prep_download` line 4181)
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Consumes: `sections["front_sheet"]` from Task 5.
- Produces: `_visit_prep_sections(generator, since=None)`; `POST /api/visit-prep` reads `since` from its JSON body; `GET /api/visit-prep/download` reads `?since=`. Both pass it on unchanged; Task 1 already refuses a bad day.

In the Word file the sheet comes right after the title block and before "Summary": the title as a level-1 heading, the subtitle as a gray line, each section's heading in bold, each line as a paragraph that begins with `● ` or `○ ` when it has a mark and ends with its source in gray, notes in gray, then the closing line and a page break. Nothing else in the file moves.

- [ ] **Step 1: Write the failing tests**

```python
from docx import Document

def test_the_word_file_opens_with_the_sheet(tmp_path):
    from src.analysis.visit_prep import VisitPrepGenerator
    generator = VisitPrepGenerator()
    sections = generator.generate(ui._build_demo_profile(), since="2025-09-01")
    path = generator.generate_docx(sections, tmp_path / "prep.docx")
    lines = [p.text for p in Document(str(path)).paragraphs if p.text.strip()]
    assert lines.index("Since September 1, 2025") < lines.index("Results that moved away from their range") < lines.index("Active Conditions")
    assert any(line.startswith("● HbA1c: 7.8 → 8.2") for line in lines)
    assert any(line.startswith("○ Creatinine: 0.9") for line in lines)

def test_a_word_file_without_a_sheet_still_prints(tmp_path):
    from src.analysis.visit_prep import VisitPrepGenerator
    generator = VisitPrepGenerator()
    sections = generator.generate(ui._build_demo_profile())
    sections.pop("front_sheet")
    assert generator.generate_docx(sections, tmp_path / "prep.docx").exists()
```

Add one route test beside them, set up the way the Visit Prep route test in `tests/test_lab_charts.py` sets up its client and profile: `POST /api/visit-prep` with `{"since": "2025-09-01"}` answers with `front_sheet.title == "Since September 1, 2025"`, and with `{"since": "nonsense"}` answers with the suggested day.

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement the Word block and the three route changes**
- [ ] **Step 4: Run the whole suite** (`python -m pytest -p no_model tests/ -q`, all pass)
- [ ] **Step 5: Commit** (`feat: the Visit Prep Word file opens with the front sheet`)

---

### Task 7: The screen

**Files:**
- Modify: `src/ui/static/app.js` (`prepareForVisit` line 3441, `downloadVisitPrep` line 3475, `_renderVisitPrep` line 3479)
- Test: `tests/test_front_sheet.py`

**Interfaces:**
- Consumes: `data.front_sheet` (`title`, `subtitle`, `sections`, `closing`, `start`, `choices`).
- Produces: `App._visitPrepSince` (a day string or `null`), sent as `since` by `prepareForVisit` and appended as `?since=` by `downloadVisitPrep`.

The sheet is the first thing in the overlay, above the charts line, as one `visit-prep-section` card: title, subtitle, then a "Change the day" control, then the sections. The control is a `<select id="visit-prep-since">` with one option per entry of `choices` ("{day in words}, {provider}"), the current day selected, and a last option "Another day…" that reveals `<input type="date" id="visit-prep-since-day">`. Picking either sets `App._visitPrepSince` and calls `prepareForVisit()` again. Marks print as `●` and `○`. Build every node with `createElement` and `textContent`, as the rest of the function does; no `innerHTML`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path

def test_the_screen_draws_the_sheet_and_sends_the_day():
    source = Path("src/ui/static/app.js").read_text()
    assert "data.front_sheet" in source and "visit-prep-since" in source and "_visitPrepSince" in source
    start = source.index("_renderVisitPrep: function")
    assert source.index("data.front_sheet", start) < source.index("data.chart_count", start)
    assert "innerHTML" not in source[start:source.index("data.chart_count", start)]
```

- [ ] **Step 2: Run it and see it fail**
- [ ] **Step 3: Implement the card and the control**
- [ ] **Step 4: Look at it with the sample patient**

Start a copy of the app from this worktree on a free port with an empty scratch data folder. Never use the launch entry `hub`: it serves the main folder with real records. Load the sample patient, open Visit Prep, and check: the sheet is first; "Since December 1, 2025"; changing the day to another provider's visit redraws it; "Another day…" with September 1, 2025 shows the Creatinine line with `○`; the downloaded Word file starts with the same day. At a narrow window no line is cut off.

- [ ] **Step 5: Run the whole suite and commit** (`feat: Visit Prep shows the front sheet first, with a way to change its day`)

---

## After the last task

- Add one line to `CHANGELOG.md` in the words the file already uses.
- Report to the owner what was not verified on a real printer, and ask before any push or merge.
