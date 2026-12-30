# Where a lab result's range came from

Design, 2026-12-30. The owner approved approach 1 the same day ("Build with reading"), and it is
built. "What the code does today" below describes the code before it.

## Why

A result is read against a range. That range is either the one the record printed or one from the
app's own table, and nothing stored says which. The app must not present its own number as the
record's.

## What the code does today

- **No range printed in a record reaches the app.** The reading instructions never ask for one, and
  `_merge_results` in `src/extraction/text_extractor.py` drops one if it comes back. The Gemini
  fallback uses the same function. Checked with a made-up result: potassium 5.0 with a printed
  range of 3.4 to 4.8 (above it) is stored with the app's 3.5 to 5.0 (inside it).
- **The FHIR reader keeps a printed range, but the app never calls it.** Only tests do. A FHIR file
  goes through the same reading as a PDF.
- So with the field alone, every range in a new reading would be marked as the app's. The branch
  `claude/cranky-kepler-e70a40` (`cbe4fe7`, 2026-11-04, not merged) reads the printed range. It
  conflicts with this branch in two files, in the instructions' text and beside it.

## Approaches

1. **The field, and reading the printed range (recommended).** Merge `cranky-kepler` in here, then
   add the field. "The record printed this" can then be true for a PDF.
2. **The field only.** Smaller. Every newly read result is marked as the app's range, so the front
   sheet compares none of them until the reading lands separately.
3. **No field; keep comparing with the app's table.** Rejected: a lab that prints the same range as
   the table can never be told apart, and a change to the table would turn old app ranges into
   "the record's".

## The field

`LabResult.reference_range_source`: `"record"`, `"app"`, or empty for "not known". It always speaks
about the numbers stored beside it.

| Where | What it sets |
|---|---|
| `_append_extraction_results` (`pipeline.py`), the one gate every reader passes | `"record"` when the new result arrives with a range, before the app's table is asked |
| `_standardize_lab` (`pipeline.py`), `code_uncoded_labs` and `repair_saved_lab_codes` (`loinc.py`) | `"app"` when the table changed the stored range; empty when the range was removed; otherwise untouched |
| `_fill_from_duplicate` (`pipeline.py`) | `"record"` when a second copy brings a printed range that replaces the app's or equals the stored one. A range already marked `"record"` is never replaced |

One small function in `loinc.py` holds the second row's rule, so the three places cannot drift.
`standardize` keeps its three return values. It also stops clearing a range marked `"record"` when a
later release redoes old codes; today it would clear one that equals the older table.

A FHIR range needs nothing of its own: it passes the same gate once the FHIR reader is connected.

## Reading the printed range (approach 1)

- Taken from `cbe4fe7`: both instructions ask for the range printed beside the result and forbid
  filling one in; anything that is not a number, or a low above the high, drops the whole range.
- Added here: a range is kept only when the text that was read prints it as a range
  (`src/extraction/printed_ranges.py`): "3.5-5.1", "3.5 to 5.1", "<100", "> OR = 60", or a FHIR
  record's low and high. A usual range the model supplies from memory is then mostly caught. It is
  not proof: the text may print that range for another test.

## Records saved before this

Their field stays empty; opening them sets nothing, except `"app"` where the app fills a range at
that moment. An empty field keeps today's rule: a range equal to the app's table cannot be told
apart, and one that differs counts as the record's. Reading the files again is the only way to
learn more.

## The sample patient

- `_build_demo_profile` is not touched; old saved copies are compared with it.
- `_sample_to_open` marks the sample's ranges `"record"`: its invented lab reports print them. All
  18 tests are then compared instead of 10.
- `_matches_builtin_demo_profile` leaves this one field out on both sides. Everything else must
  still match exactly.
- Tests: a copy saved by an older release, a copy opened in an earlier year without the field, and
  one opened today with it are all recognized; a copy with any other change is not.

## The front sheet

| Field | What the sheet does |
|---|---|
| `"record"` | Compares, even when the range equals the app's table |
| `"app"` | Never prints or uses the range. Listed under a new heading, with the values before and now |
| empty | As today: "Not compared: the range on file may be the app's own" |

New heading: "Not compared: the range on file is the app's own". Under it: "The app filled these
ranges in from its own table, so nothing is measured against them." It does not say that the record
printed no range, because the reading can miss one.

When the earlier of two results has the app's range, the line ends: "The range stored with that
result is the app's own, so the two are not compared."

## Not in this change

`lab_charts.py`, `trajectories.js`, `trajectory.py`, `med_lab_mapping.py`, `cross_specialty.py`,
`crossdisc_merge.py` and the Connection Map scripts stay as they are. Follow-ups:

- `12.30.26-chains-without-causes` (not merged) has `is_typical_range` in `loinc.py`, which most
  pages there ask. It should read this field first: `"record"` is never typical, `"app"` always is.
  That one function then corrects the Labs page, the lab charts, the trajectories and the printout.
- On this branch the Labs page, `builder.py`, `flag_questions.py` and `evidence_match.py` still use
  a stored range without saying whose it is.
- Connecting the FHIR reader.

## Cannot be verified here

How well a real model reads printed ranges: the 27B model is not on this Mac, and no real records
are opened. The tests cover what happens to its answer, not the answer itself.

## Decided while building

The session decided these; the owner has not reviewed them.

- The approved text checked only that each number stands somewhere in the text. The review showed
  that an ordinary letter with ages, doses and room numbers let 21 of the table's 76 ranges pass, so
  the check now asks for a printed range.
- "<100" read as 0 to 100 is kept as "up to 100". Half of a two-sided range is dropped.
- A limit that is a result itself ("eGFR >60") is no range, unless the text prints it once more.
- A layout the check does not know, such as low and high in separate columns, loses its range. The
  app then fills in its own and marks it "app", so the error is on the safe side.
- The sentence under the new heading no longer says "No range was read from the record": an entry
  with a range and no result can be folded into its result, and its range goes with it, as before.
- "None" as a microscopy finding ("Hyaline casts: None /lpf, 0-2") stays a result beside a range. A
  printed range would otherwise have turned it into a blank, and the app's own range already did.
  Without a unit, that holds only for what a microscope counts from zero (cells, casts, crystals,
  bacteria). "LDL None <100" is a blank, so it can't stand as the newest result and hide an older one.
- Text for the cloud reader is cut at a line's end or a space when one is near, so numbers are
  rarely cut in two. The longest documents can need one more call.
- The Labs page does not show the field yet.
- A copy of the sample that an older release saved is recognized but does not gain the field.
- The one-time repair of old codes can clear a range and fill in the same numbers again. That range
  stays "not known", because it may have been the record's.
- When a second copy of a result brings the printed range, the result keeps the first copy's file
  and page, as before this change. The range then stands on the second copy's page, and nothing
  stored says so.
