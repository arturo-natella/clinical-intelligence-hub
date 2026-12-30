"""
Clinical Intelligence Hub — Doctor Visit Prep Generator

Generates a structured visit preparation sheet with:
  1. Active Conditions Summary
  2. Recent Symptoms (with counter-evidence)
  3. Flagged Labs (abnormal with trends)
  4. Questions to Ask
  5. Medication Review (with flagged interactions)
  6. What the doctor said about a symptom, and what was rated when it was logged
  7. Symptom Patterns (frequency/severity trends)

Can produce on-screen JSON or a formatted Word doc for printing.
"""

import logging
import json
from collections import Counter
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Optional

from src.analysis.flag_questions import (
    asks_about, critical_note, gaps_by_test, in_order, lab_flags, lab_name, question_for_flag, question_for_gap,
    unmarked_outside, with_critical_notes,
)
from src.analysis.interaction_timeline import medicine_pairs, question_for_pair
from src.analysis.since_last_visit import as_text, front_sheet
from src.analysis.symptom_analytics import STRENGTHS, claim_ratings, part_of_day, standout, strength_over_time
from src.local_llm import call_local_text_model
from src.standardization.record_categories import (
    is_flagged,
    lab_flag,
    lab_result_text,
    mark_text,
    misdated,
    plain_number,
    result_day,
    unit_key,
)

logger = logging.getLogger("CIH-VisitPrep")


def _episodes(count: int) -> str:
    return f"{count} episode" if count == 1 else f"{count} episodes"


class VisitPrepGenerator:
    """Builds a structured visit prep from profile data."""

    def __init__(self, api_key: str = None):
        self._api_key = api_key

    def generate(self, profile_data: dict, since: Optional[str] = None) -> dict:
        """Return structured visit prep with all sections as JSON.

        `since` is the day the front sheet starts from; without it one is suggested.
        """
        timeline = profile_data.get("clinical_timeline", {})
        analysis = profile_data.get("analysis", {})
        demographics = profile_data.get("demographics", {})

        sections = {
            "generated_at": datetime.now().isoformat(),
            "conditions": self._active_conditions(timeline),
            "recent_symptoms": self._recent_symptoms(timeline),
            "flagged_labs": self._flagged_labs(timeline),
            "questions": self._questions_to_ask(analysis, timeline, profile_data),
            "medications": self._medication_review(timeline, analysis),
            "counter_evidence": self._counter_evidence_summary(timeline),
            "patterns": self._symptom_patterns(timeline),
        }

        # Local narrative summary (optional)
        sections["narrative"] = self._generate_narrative(sections)

        # After the narrative, so what the local model is given stays as it was.
        # A sheet that fails is reported as failed, and the rest of the page stands.
        try:
            sheet = front_sheet(profile_data, since)
            asked = [self._question_text(q) for q in sections["questions"]]
            sections["front_sheet"] = {**as_text(sheet, [text for text in asked if text]),
                                       "start": sheet["start"], "choices": sheet["choices"]}
            sections["front_sheet_error"] = False
        except Exception as e:
            # The type only: a message or traceback can carry text from a record.
            logger.error(
                "Front sheet failed; Visit Prep is returned without it (error_type=%s)",
                type(e).__name__,
            )
            sections["front_sheet"] = None
            sections["front_sheet_error"] = True

        return sections

    # ── Section 1: Active Conditions ─────────────────────

    def _active_conditions(self, timeline: dict) -> list:
        """Current diagnoses with status."""
        diagnoses = timeline.get("diagnoses", [])
        active = []
        for dx in diagnoses:
            status = (dx.get("status") or "").lower()
            if status in ("active", "current", "ongoing", "chronic", ""):
                active.append({
                    "name": dx.get("name", "Unknown"),
                    "status": dx.get("status") or "active",
                    "date_diagnosed": dx.get("date_diagnosed"),
                    "icd10": dx.get("icd10_code"),
                })
        return active

    # ── Section 2: Recent Symptoms ───────────────────────

    @staticmethod
    def _of_the_last_four_weeks(episode: dict) -> bool:
        """The same four weeks as on the symptoms page (symptom_monitor)."""
        today, day = date.today(), str(episode.get("episode_date") or episode.get("date_logged") or "")[:10]
        return (today - timedelta(days=28)).isoformat() < day <= today.isoformat()

    def _recent_symptoms(self, timeline: dict) -> list:
        """Symptoms of the last four weeks with the strength of their entries, the strongest first."""
        symptoms = timeline.get("symptoms", [])
        result = []

        strengths = ("high", "strong"), ("mid", "moderate"), ("low", "mild"), (None, "without a rating")

        for sym in symptoms:
            recent_episodes = [ep for ep in sym.get("episodes", []) if self._of_the_last_four_weeks(ep)]

            if recent_episodes:
                rated = Counter(ep.get("intensity") if ep.get("intensity") in STRENGTHS else None
                                for ep in recent_episodes)
                said = [(rated[level], word) for level, word in strengths if rated[level]]
                entries = (f"1 entry, {said[0][1]}" if len(recent_episodes) == 1 else
                           f"{len(recent_episodes)} entries: " + ", ".join(f"{count} {word}" for count, word in said))

                # Collect counter stats
                counter_stats = [row for row in self._rated(sym) if not row["archived"]]

                result.append({
                    "name": sym.get("symptom_name", "Unknown"),
                    "episode_count": len(recent_episodes),
                    "total_episodes": len(sym.get("episodes", [])),
                    "entries": entries,
                    "strongest": max((STRENGTHS.get(level, 0) for level in rated), default=0),
                    "counter_stats": counter_stats,
                    "latest_episode": recent_episodes[-1] if recent_episodes else None,
                })

        result.sort(key=lambda symptom: -symptom["strongest"])
        return result

    # ── Section 3: Flagged Labs ──────────────────────────

    def _flagged_labs(self, timeline: dict) -> list:
        """Results marked in the records, or outside their range without a mark, and whether they rose or fell."""
        flagged, order = [], in_order(timeline)
        unmarked = {id(entry["results"][0]): entry for entry in unmarked_outside(order)}

        # One row per test, however its name is written, and one for each result that no day puts in order.
        for entries in order.to_judge():
            latest = entries[0]
            outside = unmarked.get(id(latest))
            if outside or is_flagged(lab_flag(latest)):
                # Unknown unless two plain numbers in one unit, from two known days, compare.
                trend = "—"
                previous = entries[1] if len(entries) >= 2 else {}
                v1, v2 = plain_number(latest), plain_number(previous)
                if (v1 is not None and v2 is not None and unit_key(latest) == unit_key(previous)
                        and result_day(latest) != result_day(previous) != ""):
                    trend = "↑" if v1 > v2 * 1.05 else "↓" if v1 < v2 * 0.95 else "→"

                flagged.append({
                    "name": latest.get("name") or latest.get("test_name") or "Unknown",
                    "value": latest.get("value"),
                    "unit": latest.get("unit") or "",
                    "result": lab_result_text(latest),
                    "flag": (f"{outside['side']} {outside['of']}, {'marked ' + outside['mark'] if outside['mark'] else 'not marked'}"
                             if outside else mark_text(latest)) + ", its date can't be right" * misdated(latest),
                    "note": critical_note(latest),
                    "reference_range": latest.get("reference_range", ""),
                    "test_date": latest.get("test_date"),
                    "trend": trend,
                    "history_count": len(entries),
                })

        return sorted(flagged, key=lambda row: not row["note"])

    # ── Section 4: Questions to Ask ──────────────────────

    def _questions_to_ask(
        self, analysis: dict, timeline: dict, profile_data: dict = None,
    ) -> list:
        """Auto-generated questions from flags, interactions, symptoms,
        and missing negative monitoring gaps."""
        # What can't wait stands first
        order, saved = in_order(timeline), analysis.get("questions_for_doctor", [])
        known = with_critical_notes(analysis.get("flags"), order)
        own = lab_flags(order, known)
        questions = [{"source": "flag", "question": flag.get("question_for_doctor") or question_for_flag(flag, order)}
                     for flag in known + own if flag.get("severity") == "critical" and flag.get("severity_label")]

        # From existing questions_for_doctor
        for q in saved:
            questions.append({"source": "analysis", "question": q})

        # From pairs of medicines taken now, and from a gene result that matters for one
        for pair in medicine_pairs(timeline, analysis):
            if pair["is_active"] and pair["interaction"]["severity"] in ("critical", "high"):
                questions.append({"source": "interaction", "question": question_for_pair(pair)})
        for ix in self._gene_interactions(analysis):
            if str(ix.get("severity") or "").lower() in ("high", "critical", "serious"):
                questions.append({
                    "source": "interaction",
                    "question": (
                        f"I take {ix.get('drug_a') or 'a medicine'}, and my records hold a {ix['gene']} gene result. "
                        f"Is it still the right medicine and dose for me?"
                    ),
                })

        # From clinical flags — prefer the tailored per-flag question when the
        # analysis wrote one; high and critical flags without one get a question
        # made from the record. The others are added from the Flags page.
        for flag in known:
            if flag.get("severity_label"):
                continue
            tailored = str(flag.get("question_for_doctor") or "").strip()
            if tailored:
                questions.append({"source": "flag", "question": tailored})
                continue
            sev = flag.get("severity", "").lower()
            if sev in ("high", "critical"):
                questions.append({"source": "flag", "question": question_for_flag(flag, order)})

        # One question for the results nothing above asks about. Each has its own on the Flags page
        above, names, newest = {q.get("question") if isinstance(q, dict) else q for q in saved}, [], {}
        for results in order.to_judge():
            newest.setdefault(lab_name(results[0]), []).append(results[0])
        asking = [flag for flag in known if flag.get("question_for_doctor") or str(flag.get("severity")).lower() in ("high", "critical")]
        for flag in own:
            if flag["severity"] == "critical" or flag["question_for_doctor"] in above:
                continue
            if flag.get("own_goal"):  # an INR on warfarin: the question is whether it is where it should be
                questions.append({"source": "flag", "question": flag["question_for_doctor"]})
            else:
                names += [name for name in dict.fromkeys(flag["tests"]) if name not in names and not all(
                    any(asks_about(found, lab) for found in asking) for lab in newest[name])]
        if names:
            listed = names[:5] + [f"{len(names) - 5} more"] * (len(names) > 5)
            questions.append({"source": "flag", "question": (
                f"One of my lab results is marked or outside a usual range: {names[0]}. "
                "Does it need a closer look, and what could be behind it?" if len(names) == 1 else
                f"Some of my lab results are marked or outside a usual range: {', '.join(listed[:-1])} and {listed[-1]}. "
                "Which of them need a closer look, and what could be behind them?")})

        # From what the doctor said about a symptom, and what was rated when it was logged
        for sym in timeline.get("symptoms", []):
            for row in self._rated(sym):
                if row["question"]:
                    questions.append({"source": "counter_evidence", "question": row["question"]})

        # From missing negative monitoring gaps
        if profile_data:
            try:
                from src.analysis.missing_negatives import MissingNegativeDetector

                detector = MissingNegativeDetector()
                gaps = detector.analyze(profile_data)

                for gap in gaps_by_test(gaps):
                    questions.append({"source": "monitoring_gap", "question": question_for_gap(gap)})
            except Exception as e:
                logger.debug(
                    "Missing-negative analysis failed in visit prep "
                    "(error_type=%s)",
                    type(e).__name__,
                )

        once = {}  # a finding without its value and the result itself lead to the same question
        for question in questions:
            once.setdefault(str(question["question"]), question)
        return list(once.values())

    @staticmethod
    def _question_text(entry: dict) -> str:
        """An entry's question is a text, or a record holding the text under `question`."""
        question = entry["question"]
        return str(question.get("question") or "") if isinstance(question, dict) else question

    def asked(self, profile_data: dict) -> set:
        """The text of every question the visit prep holds."""
        questions = self._questions_to_ask(
            profile_data.get("analysis") or {}, profile_data.get("clinical_timeline") or {}, profile_data)
        return {self._question_text(q) for q in questions}

    # ── Section 5: Medication Review ─────────────────────

    @staticmethod
    def _gene_interactions(analysis: dict) -> list:
        """Saved entries about a gene result and a medicine, and not about two medicines."""
        return [ix for ix in analysis.get("drug_interactions") or [] if ix.get("gene") and not ix.get("drug_b")]

    def _medication_review(self, timeline: dict, analysis: dict) -> list:
        """Current meds with any flagged interactions."""
        meds = timeline.get("medications", [])

        # Build interaction lookup
        ix_map = {}
        for ix in self._gene_interactions(analysis):
            ix_map.setdefault(str(ix.get("drug_a") or "").lower(), []).append({
                "drugs": " + ".join(d for d in (ix.get("drug_a"), ix["gene"]) if d),
                "severity": ix.get("severity"),
                "description": ix.get("description"),
            })
        for pair in medicine_pairs(timeline, analysis):
            if pair["is_active"]:
                for drug in (pair["med_a"], pair["med_b"]):
                    ix_map.setdefault(drug.lower(), []).append({
                        "drugs": f"{pair['med_a']} + {pair['med_b']}",
                        "severity": pair["interaction"]["severity"],
                        "description": pair["interaction"]["description"],
                    })

        result = []
        for med in meds:
            status = med.get("status", "").lower()
            if status not in ("discontinued", "stopped", "completed"):
                name = med.get("name", "Unknown")
                result.append({
                    "name": name,
                    "dosage": med.get("dosage", ""),
                    "frequency": med.get("frequency", ""),
                    "reason": med.get("reason", ""),
                    "interactions": ix_map.get(name.lower(), []),
                })

        return result

    # ── Section 6: What the Doctor Said ──────────────────

    @staticmethod
    def _rated(symptom: dict) -> list:
        """What the doctor said about a symptom, with what was rated when it was logged. Nothing without a rating."""
        rows = (claim_ratings(symptom, counter) for counter in symptom.get("counter_definitions") or [])
        return [row for row in rows if row["summary"]]

    def _counter_evidence_summary(self, timeline: dict) -> list:
        """Everything a doctor said that was rated at least once, the archived ones too."""
        return [{"symptom": row["symptom_name"], **row}
                for sym in timeline.get("symptoms", []) for row in self._rated(sym)]

    # ── Section 7: Symptom Patterns ──────────────────────

    def _symptom_patterns(self, timeline: dict) -> list:
        """Basic frequency and severity trends per symptom."""
        symptoms = timeline.get("symptoms", [])
        patterns = []

        for sym in symptoms:
            episodes = sym.get("episodes", [])
            if not episodes:
                continue

            # Counted, not turned into a rate: one entry is no "0.2 a week"
            recent = sum(map(self._of_the_last_four_weeks, episodes))

            # Time-of-day clustering
            tod_counts = {}
            for ep in episodes:
                tod = part_of_day(ep.get("time_of_day"))
                if tod:
                    tod_counts[tod] = tod_counts.get(tod, 0) + 1
            peak_time = standout(tod_counts)

            patterns.append({
                "name": sym.get("symptom_name", ""),
                "total_episodes": len(episodes),
                "last_four_weeks": f"{recent} entr{'y' if recent == 1 else 'ies'}" if recent else "none logged",
                "strength": {"stronger": "Later entries stronger", "milder": "Later entries milder",
                             "same": "About the same"}.get(strength_over_time(episodes), "Too few entries"),
                "peak_time_of_day": peak_time,
            })

        return patterns

    # ── Local Narrative ──────────────────────────────────

    def _generate_narrative(self, sections: dict) -> Optional[str]:
        """Use the local assistant model to write a plain-English visit summary."""
        data_text = json.dumps(sections, default=str)[:6000]
        prompt = (
            "Visit prep data:\n"
            f"{data_text}\n\n"
            "Write a concise, empathetic 3-4 paragraph summary the patient can "
            "read before their appointment. Use plain language at about a 6th grade "
            "reading level. Focus on key concerns, counter-evidence that may challenge "
            "assumptions, and questions to ask. Do not diagnose or prescribe."
        )
        system_prompt = (
            "You are a patient visit-prep writer inside a local-first medical records tool. "
            "Use only the structured data provided. Do not claim to have searched the web."
        )

        text = call_local_text_model(
            prompt,
            system_prompt=system_prompt,
            num_predict=700,
            temperature=0.2,
        )
        return text or None

    # ── Word Document Export ─────────────────────────────

    def generate_docx(self, sections: dict, output_path: Path) -> Path:
        """Generate a printable Word doc from visit prep sections."""
        try:
            from docx import Document
            from docx.shared import Pt, RGBColor, Inches
            from docx.enum.text import WD_ALIGN_PARAGRAPH
        except ImportError:
            logger.error("python-docx not installed")
            raise
        from src.report.lab_charts import CONVERSATION_STARTER, add_lab_charts
        from src.report.one_axis import add_one_axis, has_page, medicines_of
        from src.report.one_axis import sheet as chart_sheet

        doc = Document()

        # Style setup
        style = doc.styles["Normal"]
        font = style.font
        font.name = "Calibri"
        font.size = Pt(11)

        # Title
        title = doc.add_heading("Doctor Visit Preparation", level=0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        generated = sections.get("generated_at", "")
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(f"Generated: {generated[:10]}")
        run.font.size = Pt(10)
        run.font.color.rgb = RGBColor(128, 128, 128)
        doc.add_paragraph(CONVERSATION_STARTER).alignment = WD_ALIGN_PARAGRAPH.CENTER

        # The front sheet, on its own page(s). Its closing line is the sentence just above,
        # so it is not printed again.
        sheet = sections.get("front_sheet")
        if sheet:
            gray = RGBColor(128, 128, 128)

            def tight(text="", before=0):
                """A paragraph set close to the next, so a short sheet keeps to one page."""
                p = doc.add_paragraph(text)
                p.paragraph_format.space_before = Pt(before)
                p.paragraph_format.space_after = Pt(2)
                p.paragraph_format.line_spacing = 1.0
                return p

            doc.add_heading(sheet["title"], level=1)
            tight().add_run(sheet["subtitle"]).font.color.rgb = gray
            for section in sheet["sections"]:
                tight(before=6).add_run(section["heading"]).bold = True
                for line in section["lines"]:
                    mark = {"out": "● ", "in": "○ "}.get(line["mark"], "")
                    p = tight(mark + line["text"])
                    if line["source"]:
                        p.add_run(f"  {line['source']}").font.color.rgb = gray
                if section.get("urgent"):
                    tight().add_run(f"⚠ {section['note']}").bold = True
                elif section["note"]:
                    tight().add_run(section["note"]).font.color.rgb = gray
            # The chart's page is named only when this file holds it (see Section 3b).
            chart, records = sheet.get("chart"), sections.get("timeline") or {}
            if chart and has_page(chart_sheet(records, readings=sections.get("readings") or ())):
                tight(before=6).add_run(chart["heading"]).bold = True
                tight(chart["print"])
            doc.add_page_break()

        # Narrative (if available)
        narrative = sections.get("narrative")
        if narrative:
            doc.add_heading("Summary", level=1)
            doc.add_paragraph(narrative)

        # Section 1: Active Conditions
        conditions = sections.get("conditions", [])
        if conditions:
            doc.add_heading("Active Conditions", level=1)
            table = doc.add_table(rows=1, cols=3)
            table.style = "Light Grid Accent 1"
            hdr = table.rows[0].cells
            hdr[0].text = "Condition"
            hdr[1].text = "Status"
            hdr[2].text = "Since"
            for c in conditions:
                row = table.add_row().cells
                row[0].text = c.get("name", "")
                row[1].text = c.get("status", "")
                row[2].text = c.get("date_diagnosed", "") or "—"

        # Section 2: Recent Symptoms
        symptoms = sections.get("recent_symptoms", [])
        if symptoms:
            doc.add_heading("Recent Symptoms (Last 4 Weeks)", level=1)
            for sym in symptoms:
                p = doc.add_paragraph()
                run = p.add_run(
                    f"{sym['name']} — {sym['entries']}"
                )
                run.bold = True

                # Counter stats
                for cs in sym.get("counter_stats", []):
                    p2 = doc.add_paragraph(style="List Bullet")
                    p2.add_run(f"Your doctor said: “{cs['doctor_claim']}”. {cs['summary']}")

        # Section 3: Flagged Labs
        flagged = sections.get("flagged_labs", [])
        if flagged:
            doc.add_heading("Flagged Lab Results", level=1)
            table = doc.add_table(rows=1, cols=5)
            table.style = "Light Grid Accent 1"
            hdr = table.rows[0].cells
            hdr[0].text = "Test"
            hdr[1].text = "Value"
            hdr[2].text = "Flag"
            hdr[3].text = "Since last time"
            hdr[4].text = "Date"
            for lab in flagged:
                row = table.add_row().cells
                row[0].text = lab.get("name", "")
                row[1].text = lab.get("result") or lab_result_text(lab)
                row[2].text = lab.get("flag", "")
                row[3].text = lab.get("trend") or "—"
                row[4].text = lab.get("test_date", "") or "—"
            for note in dict.fromkeys(lab["note"] for lab in flagged if lab.get("note")):
                about = ", ".join(lab["name"] for lab in flagged if lab.get("note") == note)
                doc.add_paragraph().add_run(f"⚠ {about}: {note}").bold = True

        # Section 3b: labs, medicines and symptoms on one page, then every test's course on the next
        timeline = sections.get("timeline") or {}
        shown = add_one_axis(doc, timeline, readings=sections.get("readings") or ())
        add_lab_charts(doc, timeline.get("labs"), without=shown, medicines=medicines_of(timeline))

        # Section 4: Medication Review
        meds = sections.get("medications", [])
        if meds:
            doc.add_heading("Current Medications", level=1)
            table = doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            hdr = table.rows[0].cells
            hdr[0].text = "Medication"
            hdr[1].text = "Dosage"
            hdr[2].text = "Frequency"
            hdr[3].text = "For"
            warnings = {}  # each once, though both medicines carry it
            for med in meds:
                row = table.add_row().cells
                row[0].text = med.get("name", "")
                row[1].text = med.get("dosage", "")
                row[2].text = med.get("frequency", "")
                row[3].text = med.get("reason", "")

                for ix in med.get("interactions", []):
                    warnings[ix.get("drugs", ""), ix.get("description") or ""] = True
            for drugs, description in warnings:
                p = doc.add_paragraph(style="List Bullet")
                run = p.add_run(f"⚠ {drugs}: ")
                run.bold = True
                run.font.color.rgb = RGBColor(200, 80, 60)
                p.add_run(description)

        # Section 5: What the Doctor Said
        evidence = sections.get("counter_evidence", [])
        if evidence:
            doc.add_heading("What Your Doctor Said, and What You Rated", level=1)
            p = doc.add_paragraph(
                "What your doctor said about a symptom, and what you rated each time you logged it. "
                "What the two mean together is a question for your doctor."
            )
            p.runs[0].font.italic = True
            p.runs[0].font.size = Pt(10)

            for ev in evidence:
                status = " (archived)" if ev.get("archived") else ""
                p = doc.add_paragraph()
                run = p.add_run(f"{ev['symptom']}: your doctor said “{ev['doctor_claim']}”{status}")
                run.bold = True
                doc.add_paragraph(ev["summary"], style="List Bullet")

        # Section 6: Questions to Ask
        questions = sections.get("questions", [])
        if questions:
            doc.add_heading("Questions to Ask Your Doctor", level=1)
            for i, q in enumerate(questions, 1):
                source_label = {
                    "counter_evidence": "Based on your tracked data",
                    "interaction": "Drug interaction concern",
                    "flag": "Flagged finding",
                    "analysis": "From your analysis",
                }.get(q.get("source", ""), "")

                p = doc.add_paragraph(style="List Number")
                p.add_run(q.get("question", ""))
                if source_label:
                    run = p.add_run(f"\n  ({source_label})")
                    run.font.size = Pt(9)
                    run.font.color.rgb = RGBColor(128, 128, 128)

        # Section 7: Symptom Patterns
        patterns = sections.get("patterns", [])
        if patterns:
            doc.add_heading("Symptom Patterns", level=1)
            table = doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            hdr = table.rows[0].cells
            hdr[0].text = "Symptom"
            hdr[1].text = "Last 4 weeks"
            hdr[2].text = "Strength"
            hdr[3].text = "Most often at"
            for pat in patterns:
                row = table.add_row().cells
                row[0].text = pat.get("name", "")
                row[1].text = pat.get("last_four_weeks", "")
                row[2].text = pat.get("strength", "")
                row[3].text = (pat.get("peak_time_of_day") or "—").capitalize()

        # Disclaimer
        doc.add_paragraph("")
        p = doc.add_paragraph(
            "This document was generated by Clinical Intelligence Hub "
            "for personal use. It is not a medical diagnosis. Always discuss "
            "findings with your healthcare provider."
        )
        p.runs[0].font.size = Pt(9)
        p.runs[0].font.italic = True
        p.runs[0].font.color.rgb = RGBColor(128, 128, 128)

        doc.save(str(output_path))
        logger.info("Visit prep saved locally")
        return output_path
