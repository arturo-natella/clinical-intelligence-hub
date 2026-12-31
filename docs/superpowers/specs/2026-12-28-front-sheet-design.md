# Front sheet: what changed since the last visit

**Date:** 2026-12-28
**Status:** design approved by the owner on 2026-12-28; build plan in `docs/superpowers/plans/2026-12-29-front-sheet.md`; nothing built
**Size:** a small project

## Why

A doctor has about fifteen minutes. The first question is "what is new since I saw you?", and for a
person with several clinics nobody has that answer on one page. The front sheet puts it there: facts
from the records and from the person's own log, side by side, each with its file and page.

The owner's rule holds for every line: the app shows what lines up and what to ask. It names no
cause, makes no diagnosis and prints no rating that nobody made.

## Goals

- One page, the first page of Visit Prep, on screen and in its Word download.
- It starts from a day the app suggests, so the person is asked nothing.
- A doctor can read it in a minute and check any number against its page.

## Not goals

- No new page or menu entry. Visit Prep is where this material already lives.
- Not in the long Word report yet. The same block can open that report later.
- No dose changes. The app stores no dose history (`Medication` has one `dosage`), and the sheet
  says so in one line.
- No "still taking it?" box. That belongs to a medicine sheet, which is a separate idea.

## What would make it a failure

- A word that reads as cause or judgment: "because", "caused", "due to", "suggests", "likely",
  "explains", "worsening", "improving". The sheet says "moved away from its range", "moved toward
  its range", "started", "stopped".
- A forecast, a confidence label, a severity color or a score.
- An empty section that reads as "nothing happened" when the records simply end earlier.
- A "not found" line with no medical source behind it.

## Approaches considered

1. **First page of Visit Prep (chosen).** `VisitPrepGenerator` already gathers conditions, flagged
   labs, questions, medicines and symptoms, shows them in an overlay and writes a Word file. The
   front sheet is one more section, placed first.
2. **A page of its own.** It would gather the same material a second time and give the person two
   places to print from.
3. **The front of the long Word report.** That report is made rarely and runs to ten sections. A
   doctor is more likely to be handed Visit Prep.

## The starting day

- The app suggests the newest day on file that looks like a visit: a note
  (`ClinicalTimeline.notes`, `note_date`) whose `note_type` is `visit_summary` or `provider_note`,
  or a procedure (`procedure_date`). If there is none, it takes the day of the newest lab result
  but one. If there is still none, 90 days before today.
- The sheet's first line names the day and where it came from: "Since December 1, 2025, your last
  visit on file", with the provider when the record gives one.
- "Since" includes the starting day itself. Blood drawn at a visit comes back after it.
- One control changes the day: a short list with the newest such day for each provider in the
  records, and a field for any other day. The choice is sent with the request and is not saved.
- Under the first line the sheet prints "Newest record on file: <day>", the latest date found in
  any lab, note, procedure, imaging study or medicine. This is how an empty section is told apart
  from missing records.

## The sections, in order

Every lab line uses the range printed in the record (`reference_low`, `reference_high`), never a
built-in range. A test with no printed range is not sorted into sections 1 to 3; it is listed
under "No range printed" with its values. The lab day is read as `test_date`, then `date`, then
`collected_date`. Tests are grouped with `lab_test_key` and ordered with `newest_results`
(`src/standardization/record_categories.py`).

"Now" is a test's newest result on or after the starting day. "Before" is the result before it,
whatever its day. A test with no result since the starting day does not appear.

1. **Results that moved away from their range.** Now is outside the range (or flagged in the
   record), and either Before was inside or Now is further from the range than Before. A result
   outside its range with no earlier result is listed here as "first result on file". A result
   that is outside its range and the same distance from it as Before stays on the sheet, under
   "Outside its range, unchanged" (added while planning, 2026-12-29).
2. **Inside the range, moving the same way three times.** The newest three results are all inside
   the range and each is higher than the one before, or each lower. The line prints the three
   values and their days, and one fixed sentence: "No result is flagged on its own. All three
   moved the same way, so it is listed."
3. **Results that moved toward their range.** Before was outside; Now is closer to the range or
   inside it.

   In sections 1 and 3, when three or more results in a row moved the same way, the line adds the
   run in measured terms: "Four results in a row, each lower: 92, 88, 82, 78."
4. **Medicines.** Every medicine whose `start_date` or `end_date` is on or after the starting day,
   as "started" or "stopped", with dose, prescriber and reason as the record gives them. If there
   is none: "No medicine started or stopped since <day> in the records uploaded." Then always: how
   many are active, from how many prescribers, and the newest start or stop on file. Then a
   fixed line about changes of dose (reworded while building, see "As built").
5. **What the person wrote down.** For each symptom with an entry on or after the starting day:
   the number of entries, the strength of the first and the last (low, mid, high print as mild,
   medium, strong), and "new" when its first entry ever is on or after the starting day. Then the
   day of the first entry in the whole log: "The log begins <day>. Nothing earlier was written
   down."
6. **Looked for and not found in the records uploaded.** See the next part. The section ends with:
   "It may have been done somewhere whose records were not uploaded."
7. **The three things to ask.** The first three entries of Visit Prep's own `questions`, unchanged.

The sheet closes with `CONVERSATION_STARTER` from `src/report/lab_charts.py`.

Each lab and medicine line carries its `source_file` and `source_page` when the record has them.

## "Not found" lines need a source

A new, small table. Each entry has: what it applies to (a diagnosis or a medicine), the check, how
the check shows up in the records (lab names, procedure or imaging words), how far back to look,
and a source with title and address that someone opened. An entry without a source is not loaded.

Matching uses `mentions` from `src/analysis/text_match.py`, not substring search.
`src/analysis/missing_negatives.py` stays as it is; its table has no sources and is not used here.

The first four entries, all from the American Diabetes Association's Standards of Care in
Diabetes 2026, read on PubMed Central on 2026-12-28:

| Applies to | Check | Look back | Source |
|---|---|---|---|
| Type 2 diabetes | Urine albumin result | 12 months | Section 11, recommendation 11.1a, PMC12690176 |
| Diabetic retinopathy | Dilated eye exam | 12 months | Section 12, recommendation 12.5, PMC12690177 |
| Diabetes with peripheral neuropathy on file | Nerve or foot check | 12 months | Section 12, recommendation 12.17, PMC12690177 |
| Metformin | Vitamin B12 result | any on file | Section 9, "suggesting periodic testing", PMC12690185 |

A line prints the fact and the source, nothing else (the wording is under "As built"). More
entries are added only with a source someone opened.

## Constraints

- Everything runs on the machine. No cloud call, no model call, no new dependency.
- Leave these files alone; other work is changing them: `src/report/lab_charts.py`,
  `src/ui/static/js/trajectories.js`, `src/analysis/trajectory.py`,
  `src/analysis/med_lab_mapping.py`, `src/analysis/cross_specialty.py`,
  `src/analysis/crossdisc_merge.py`, and the Connection Map scripts.
- `src/ui/app.py` gets the smallest possible change: the two Visit Prep routes pass a `since` day
  through.
- Builds on `12.28.26-ask-your-doctor` (`c0b34ff`).
- Tests use the built-in sample patient only, and run with `pytest -p no_model` before a push.

## Where the work lands

- New: `src/analysis/since_last_visit.py`. The rules above as plain functions that take the
  timeline and a day and return the seven sections as data.
- New: the sourced table, beside it.
- `src/analysis/visit_prep.py`: `generate` adds the section; `generate_docx` prints it first.
- `src/ui/static/app.js`, `_renderVisitPrep`: the sheet at the top of the overlay, with the day
  control.
- Tests: one per rule, one that the banned words appear nowhere in the output, one that an entry
  without a source is refused.

## Left to the builder

- The exact look on screen and in Word, within the app's current style. Outside-range and
  inside-range marks differ by shape (filled, hollow), not only by color.
- How the day control is drawn.
- Whether "No range printed" is a section of its own or a line under section 3.

## As built (2026-12-30)

The sheet was built from this design on 2026-12-30. Where building and its reviews showed the
text above to be wrong or silent, the session that built it decided, and each decision is listed
here. The owner approved the design above and has not reviewed these.

**Starting day and dates**

- Records dated after today are left out everywhere on the sheet.
- The control's first option is "The suggested day", which clears the choice. Then the visits, then
  "Another day…". A typed day is applied with a "Show this day" button, not while typing. The
  chosen day is forgotten when another profile is opened.
- "Newest record on file" reads every dated list in the records, vitals included, not the
  person's own entries. With none it says "No dated medical records on file".

**Which range counts as the record's**

- The app fills in its own range when a result has none, and the stored result does not say
  where its range came from. So the sheet treats a stored range that is identical to the app's
  own table for that test as one it cannot tell apart. A range that differs can only have come
  from the record and is used.
- Results it cannot tell apart are never sorted into sections 1 to 3. They have a section of
  their own after section 3, "Not compared: the range on file may be the app's own", one line
  each with the measured values and the record's flag: "HbA1c: 7.8 → 8.2 %, flagged in the
  record." Under it: "The range stored with each of these is the same as the app's own table, so
  the app cannot tell if the record printed it."
- Eight of the sample patient's eighteen tests were in that section. Since 2026-12-30 a result
  says whose range it carries (`2026-12-30-where-a-range-came-from-design.md`): one the record
  printed is always compared, and one the app filled in has a section of its own. The section
  above is left for records saved before that. The opened sample has none of either.

**Lab lines**

- Results are compared day to day, never within one day, because a record does not say which of
  two same-day values came later. A day is stood for by its result furthest outside its range, and
  the line adds the others: "Also that day: 80."
- The same result stored twice on one day counts once.
- "First result on file" prints only when no other result by that name is on file. Otherwise:
  "Another result that may be the same test is on file. The two are not compared." The sentence
  gives no reason, because the stored results do not always show one.
- When the earlier result has no number or no range, the line says the two are not compared and
  prints no arrow.
- A result that went from below its range to above it, or the other way, is listed in section 1:
  "Was below its range, now above it."
- A flag never makes a number count as outside a range it is inside (this corrects "or flagged in
  the record" above). Such a result is listed without comparison: "Flagged in the record, inside
  the printed range."
- "No range printed" is now "Listed without comparison". It also holds results that are not a
  plain number ("<0.3"), with their range when one is stored.
- A run of results ("Four results in a row") ends at a day measured in another unit.

**Results the records mark as critical (added 2026-12-30, the owner: "Fix it")**

- The sheet opens with "Marked critical in the records" whenever the records mark a result
  critical. A listed test whose newest result is marked critical moves there with its measured
  values, its mark and its day: "Potassium: 7.6 (marked Critical) → 7, range 3.5 to 5.1 mmol/L.
  Marked Critical in the records. Result dated December 1, 2026. Three results in a row, each
  lower: 8, 7.6, 7." It stands in no other section.
- The section also holds every result the rest of Visit Prep gives its "call your doctor today"
  note: the newest result of a test, marked critical, from the last year or with no known day,
  even when it is older than the starting day. One test gives the same records to the sheet and
  to the printout and compares them.
- Under the section stands that note, word for word as on the other pages, and drawn like it:
  bold and red on screen, bold with "⚠" in Word. A section whose critical results are all older
  than a year has no note.
- An earlier value the records mark critical says so beside it ("7.5 (marked Critical) → 5.4")
  and stays in its section. So does a critical value under "Also that day".
- An INR of somebody on warfarin prints in that section without the range for people who do not
  take it. INR lines elsewhere on the sheet are not changed.
- Not marked: the values inside "Three results in a row", and a critical value of an earlier day
  when another value of that day is shown.

**Medicines**

- The fixed line "Changes of dose are not recorded" was no longer true: the records now keep each
  course of a medicine. A course that ended the day another of the same name began, at a different
  dose, prints as one line, "dose changed", with both doses. The fixed line is now: "A change of
  dose is listed only when the records give the day it changed."
- Records often give a medicine's month or year only, and the app stores that as the first of the
  month or January 1. The sheet prints such a day as "October 2025" or "2025", counts it as on or
  after the starting day when its month or year reaches that day, and does not read a dose change
  into two courses that share a January 1.
- A course renewed at the same dose prints nothing, when both doses are on file. With a dose
  missing, the stop and the start both print as recorded.
- An active medicine is never printed as stopped. When its record holds an end day on or after
  the starting day, the line reads: "Metformin 500 mg: listed as active, with an end day of
  October 5, 2025 on file."
- Medicines with no start or stop day are counted and said: "3 medicines have no start or stop
  day on file." So are stopped ones with no stop day. "No medicine started or stopped since
  <day>" prints only when every medicine has its days.
- Those counts go entry by entry. One entry answers for another only when it reads as a copy of
  the same course: the same name and dose, and the same start day or no days at all. An active
  medicine's end day, or a day still to come, never answers as the day another entry stopped.
- The same change stored twice lists once, and the count of active medicines counts each name and
  dose once. The count can differ from the Medications page when a medicine is stored twice.
- When some active medicines name no prescriber: "N active medicines, M of them from P prescribers."

**What the person wrote down**

- A symptom with an entry that has no day is not marked "new", and the closing line becomes "The
  dated entries begin <day>. N entries have no day."

**Not found**

- The lines read: "A vitamin B12 result. No entry by that name was found. The records list
  Metformin since April 2020." and "A dilated eye exam newer than the one on June 20, 2024. The
  records list Non-proliferative Diabetic Retinopathy." The source follows each line. "None on
  file" is not used: a missed spelling would make it false.
- Each check has names that can only mean it, and names that may. A record that may be the check
  is quoted, not counted: 'A dilated eye exam. Not found by that name. On file: "Eye exam",
  October 1, 2025.' Notes are searched too; a note that mentions the check is said as a mention.
- A test on file with no result is said as that: 'On file with no result: "Urine Microalbumin",
  October 1, 2025.' A record with no day: "One is on file with no day given."
- Names match with hyphens and slashes read as spaces. Urine albumin matches when a name has one
  word from each of two lists, in any order.
- A condition does not start a check when a negation word is among the three words before it
  ("without diabetic retinopathy"), or when the entry is about family history, screening or risk.
  Nothing stored is changed.

**Questions, closing and failure**

- "Three things to ask" prints Visit Prep's questions unchanged, so a question Visit Prep already
  words with "caused by" can appear on the sheet. The rule against causal words binds the sheet's
  own wording only.
- The Word file prints the closing sentence once, in its title block, right above the sheet. The
  screen prints it at the end of the sheet.
- If the sheet cannot be put together, Visit Prep still opens. The screen says: "The front sheet
  could not be put together this time. The rest of Visit Prep is below." The Word file leaves the
  sheet out. The log records the kind of error only, never record text.

**Where the chart is (added 2026-12-30, the owner: "Add the line")**

- After the questions the sheet has one line under "Over time", saying where lab values, medicines
  and symptoms are drawn on the same dates. The screen names the tab on the Symptoms page ("With
  Labs and Medicines"); the Word file names its own page ("Lab Values, Medicines and Symptoms
  Together").
- The line is printed only when the chart has a page by the chart's own rule (two of: a test's
  course, medicines, symptoms). The Word file checks this again on the records it is handed, so it
  never names a page it does not hold. If the chart cannot be worked out, the line is left out and
  the sheet stands.
- The line says where the chart is and nothing about what it shows.

**Length**

- "One page" is not met. The sample patient's sheet takes two pages in Word.

**Building**

- Built on `main` at `890442b` (merged into the branch as `ef1db32`), not on `c0b34ff`.
- Tests were run with the project's own Python. The `no_model` plugin is not in the repository.

**Known faults, not fixed**

The reviews found these. Each prints only for a particular shape of record, and none shows on the
sample patient. The four that could print a false sentence about medicines or about an earlier
result were fixed on 2026-12-30, at the owner's word ("Fix the four"), and are described above.

- One result stored twice on a day, once without its unit and marked Critical and once with its
  unit and another mark: as the newest result, its line keeps the mark and the note but loses the
  range and the earlier value; as the earlier value, it loses its mark. No critical result that
  the printout notes is hidden.
- A medicine marked discontinued whose only stop day is still to come (a record that contradicts
  itself) leaves "No medicine started or stopped since <day>" standing. It needs a sentence of
  its own.
- A medicine stored twice, once with its dose as active and once with no dose as discontinued,
  on the same days, shows only the active line. The recorded stop is not shown.
- "Zinc, Serum" then "Zinc, Plasma" still prints "first result on file": neither name holds the
  other, so the sheet does not see that they may be one test.
- A result written as words and a number ("Less than 0.3 mg/dL") loses its unit. An entry with a
  flag and no value reads "The result is not a plain number".
- "Non-dilated eye exam" counts as the dilated exam, so the eye line is left out.
- When every entry the person wrote has no day, the section is left out and nothing says so.
- An as-needed medicine is not in the active count but is in Visit Prep's medication table. An
  earlier day with two values shows one. Two visits on one day name the provider by stored order.
- On screen: focus is not returned to the day control after a redraw, and the tests of the screen
  only read its source.
