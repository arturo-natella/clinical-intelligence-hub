"""
Clinical Intelligence Hub — Report Builder (Pass 6)

Generates a 10-section Word document with complete clinical provenance.
Every finding is footnoted with source file, page number, and date.

Sections:
  1. Patient Summary
  2. Health Timeline
  3. Active Conditions & Medications
  4. Lab Trends & Threshold Analysis
  5. Imaging Analysis
  6. Genetic Profile & Pharmacogenomics
  7. Patterns, Flags & Drug Interactions
  8. Cross-Disciplinary Insights
  8b. Deep Clinical Insight Maps
  9. Questions for Your Doctor
  10. Disclaimer, Sources & Methods
"""

import logging
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from src.analysis.flag_questions import question_for_flag
from src.models import (
    AlertSeverity,
    AnalysisResults,
    ClinicalTimeline,
    Demographics,
    DoctorQuestion,
    FindingCategory,
    PatientProfile,
)
from src.report.lab_charts import CONVERSATION_STARTER, add_lab_charts
from src.report.one_axis import add_one_axis, readings_of
from src.standardization.record_categories import (
    is_flagged,
    lab_flag,
    lab_has_result,
    lab_result_text,
    lab_result_token,
    lab_test_key,
    newest_results,
    number_text,
    plain_number,
    procedure_outcome,
    unit_key,
)

logger = logging.getLogger("CIH-Report")


class ReportBuilder:
    """
    Generates a 10-section clinical report as a Word document.

    Every clinical finding includes provenance: which file it came from,
    which page, and which model extracted it.
    """

    def __init__(self):
        self._doc = None
        self._tracked = []

    def generate(self, profile: PatientProfile,
                 output_path: Path,
                 redaction_summary: list = None,
                 file_count: int = 0) -> Path:
        """
        Generate the full clinical report.

        Args:
            profile: Complete patient profile with analysis results
            output_path: Where to save the .docx file
            redaction_summary: PII redaction counts for Section 10
            file_count: Number of source files processed

        Returns:
            Path to the generated report
        """
        try:
            from docx import Document
            from docx.shared import Inches, Pt, RGBColor
            from docx.enum.text import WD_ALIGN_PARAGRAPH
        except ImportError:
            logger.error("python-docx not installed. Run: pip install python-docx")
            raise

        self._doc = Document()
        self._tracked = [entry.model_dump() for entry in profile.vitals_log]
        self._setup_styles()

        timeline = profile.clinical_timeline
        analysis = profile.analysis

        # ── Title Page ──
        self._add_title_page(profile)

        # ── Section 1: Patient Summary ──
        self._section_1_patient_summary(profile.demographics, timeline)

        # ── Section 2: Health Timeline ──
        self._section_2_health_timeline(timeline)

        # ── Section 3: Active Conditions & Medications ──
        self._section_3_conditions_medications(timeline)

        # ── Section 4: Lab Trends ──
        self._section_4_lab_trends(timeline)

        # ── Section 4b: Treatment Response ──
        self._section_4b_treatment_response(timeline)

        # ── Section 5: Imaging Analysis ──
        self._section_5_imaging(timeline)

        # ── Section 6: Genetic Profile ──
        self._section_6_genetics(timeline)

        # ── Section 7: Patterns & Flags ──
        self._section_7_patterns_flags(analysis, timeline)

        # ── Section 7b: Symptom Landscape ──
        self._section_7b_symptom_landscape(timeline)

        # ── Section 7c: Drug-Drug Interaction Review ──
        self._section_7c_interaction_review(timeline, analysis)

        # ── Section 8: Cross-Disciplinary Insights ──
        self._section_8_cross_disciplinary(analysis)

        # ── Section 8b: Persisted Deep Insights ──
        self._section_8b_deep_insights(analysis)

        # ── Section 9: Questions for Your Doctor ──
        self._section_9_questions(analysis)

        # ── Section 10: Disclaimer, Sources & Methods ──
        self._section_10_disclaimer(
            profile, redaction_summary, file_count
        )

        # Save
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._doc.save(str(output_path))
        logger.info("Clinical report saved locally")
        return output_path

    # ── Style Setup ───────────────────────────────────────────

    def _setup_styles(self):
        """Configure document styles for a clean medical report."""
        from docx.shared import Pt, RGBColor

        style = self._doc.styles["Normal"]
        font = style.font
        font.name = "Calibri"
        font.size = Pt(11)
        font.color.rgb = RGBColor(0x33, 0x33, 0x33)

        # Heading styles
        for level in range(1, 4):
            heading_style = self._doc.styles[f"Heading {level}"]
            heading_style.font.color.rgb = RGBColor(0x1A, 0x47, 0x7A)

    # ── Title Page ────────────────────────────────────────────

    def _add_title_page(self, profile: PatientProfile):
        """Add title page with report metadata."""
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        title = self._doc.add_paragraph()
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = title.add_run("Clinical Intelligence Report")
        run.bold = True
        run.font.size = Pt(24)

        subtitle = self._doc.add_paragraph()
        subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = subtitle.add_run("Comprehensive Medical Records Analysis")
        run.font.size = Pt(14)

        self._doc.add_paragraph()  # Spacer

        meta = self._doc.add_paragraph()
        meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
        meta.add_run(f"Generated: {datetime.now().strftime('%B %d, %Y at %I:%M %p')}\n")
        meta.add_run(f"Pipeline Version: {profile.pipeline_version}\n")
        meta.add_run(f"Documents Processed: {len(profile.processed_files)}")

        note = self._doc.add_paragraph(CONVERSATION_STARTER)
        note.alignment = meta.alignment

        self._doc.add_page_break()

    # ── Section 1: Patient Summary ────────────────────────────

    def _section_1_patient_summary(self, demographics: Demographics,
                                    timeline: ClinicalTimeline):
        """Overview card: demographics + active counts."""
        self._doc.add_heading("1. Patient Summary", level=1)

        # Demographics
        table = self._doc.add_table(rows=0, cols=2)
        table.style = "Light Grid Accent 1"

        demo_items = []
        if demographics.biological_sex:
            demo_items.append(("Biological Sex", demographics.biological_sex))
        if demographics.birth_year:
            age = datetime.now().year - demographics.birth_year
            demo_items.append(("Approximate Age", f"{age} years"))
        if demographics.blood_type:
            demo_items.append(("Blood Type", demographics.blood_type))
        if demographics.ethnicity:
            demo_items.append(("Ethnicity", demographics.ethnicity))

        for label, value in demo_items:
            row = table.add_row()
            row.cells[0].text = label
            row.cells[1].text = str(value)

        self._doc.add_paragraph()

        # Active counts
        active_meds = [m for m in timeline.medications
                       if m.status.value in ("active", "prn")]
        active_dx = [d for d in timeline.diagnoses
                     if d.status and d.status.lower() in ("active", "chronic")]

        summary = self._doc.add_paragraph()
        summary.add_run(f"Active Medications: {len(active_meds)}\n").bold = True
        summary.add_run(f"Active Conditions: {len(active_dx)}\n")
        summary.add_run(f"Lab Results on File: {self._lab_count_text(timeline.labs)}\n")
        summary.add_run(f"Imaging Studies: {len(timeline.imaging)}\n")
        summary.add_run(f"Genetic Variants: {len(timeline.genetics)}\n")
        named = [allergy.allergen + (f" ({allergy.reaction})" if allergy.reaction else "") for allergy in timeline.allergies]
        summary.add_run("Allergies: " + (", ".join(named) or "nothing about allergies was found in these records. "
                                                             "That doesn't mean there are none."))

    # ── Section 2: Health Timeline ────────────────────────────

    def _section_2_health_timeline(self, timeline: ClinicalTimeline):
        """Chronological view of all medical events."""
        self._doc.add_heading("2. Health Timeline", level=1)

        # Collect all dated events
        events = []

        # A dose that ended the day the next began: one change, not a new medicine
        ended = {((med.name or "").lower(), med.end_date): med for med in timeline.medications if med.end_date}
        for med in timeline.medications:
            if med.start_date:
                before = ended.get(((med.name or "").lower(), med.start_date))
                before = None if before is med else before
                events.append((med.start_date, "Medication",
                               f"{'Changed' if before else 'Started'} {med.name} {med.dosage or ''} {med.frequency or ''}".strip()
                               + (f", before that {before.dosage}" if before and before.dosage else ""),
                               med.provenance))

        for lab in timeline.labs:
            if lab.test_date:
                flag = f" [{lab_flag(lab)}]" if lab_flag(lab) else ""
                events.append((lab.test_date, "Lab",
                               f"{lab.name}: {lab_result_text(lab)}{flag}",
                               lab.provenance))

        for dx in timeline.diagnoses:
            if dx.date_diagnosed:
                events.append((dx.date_diagnosed, "Diagnosis",
                               f"{dx.name} ({dx.status or 'Unknown status'})",
                               dx.provenance))

        for proc in timeline.procedures:
            if proc.procedure_date:
                # The outcome may be a result: a test left under procedures keeps it.
                text = f"{proc.name}: {proc.outcome}" if proc.outcome else proc.name
                events.append((proc.procedure_date, "Procedure", text, proc.provenance))

        for img in timeline.imaging:
            if img.study_date:
                events.append((img.study_date, "Imaging",
                               f"{img.modality or 'Study'}: {img.body_region or 'Unknown region'}",
                               img.provenance))

        # Sort by date (most recent first)
        events.sort(key=lambda e: e[0], reverse=True)

        if not events:
            self._doc.add_paragraph(
                "No dated medical events found in the processed records."
            )
            return

        # Table format
        table = self._doc.add_table(rows=1, cols=4)
        table.style = "Light Grid Accent 1"
        headers = table.rows[0].cells
        headers[0].text = "Date"
        headers[1].text = "Type"
        headers[2].text = "Event"
        headers[3].text = "Source"

        for event_date, event_type, description, provenance in events[:50]:
            row = table.add_row()
            row.cells[0].text = str(event_date)
            row.cells[1].text = event_type
            row.cells[2].text = description
            row.cells[3].text = self._format_provenance(provenance)

        if len(events) > 50:
            self._doc.add_paragraph(
                f"(Showing 50 of {len(events)} events. Full timeline available in the Hub.)"
            )

    # ── Section 3: Active Conditions & Medications ────────────

    def _section_3_conditions_medications(self, timeline: ClinicalTimeline):
        """Active conditions and current medications."""
        self._doc.add_heading("3. Active Conditions & Medications", level=1)

        # Active conditions
        self._doc.add_heading("Active Conditions", level=2)
        active_dx = [d for d in timeline.diagnoses
                     if d.status and d.status.lower() in ("active", "chronic")]

        if active_dx:
            table = self._doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            headers = table.rows[0].cells
            headers[0].text = "Condition"
            headers[1].text = "Date Diagnosed"
            headers[2].text = "Status"
            headers[3].text = "Source"

            for dx in active_dx:
                row = table.add_row()
                row.cells[0].text = dx.name
                row.cells[1].text = str(dx.date_diagnosed or "Unknown")
                row.cells[2].text = dx.status or "Active"
                row.cells[3].text = self._format_provenance(dx.provenance)
        else:
            self._doc.add_paragraph("No active conditions found in records.")

        # Active medications
        self._doc.add_heading("Current Medications", level=2)
        active_meds = [m for m in timeline.medications
                       if m.status.value in ("active", "prn")]

        if active_meds:
            table = self._doc.add_table(rows=1, cols=5)
            table.style = "Light Grid Accent 1"
            headers = table.rows[0].cells
            headers[0].text = "Medication"
            headers[1].text = "Dosage"
            headers[2].text = "Frequency"
            headers[3].text = "Reason"
            headers[4].text = "Source"

            for med in active_meds:
                row = table.add_row()
                row.cells[0].text = med.name
                row.cells[1].text = med.dosage or "—"
                row.cells[2].text = med.frequency or "—"
                row.cells[3].text = med.reason or "—"
                row.cells[4].text = self._format_provenance(med.provenance)
        else:
            self._doc.add_paragraph("No active medications found in records.")

        # Allergies
        if timeline.allergies:
            self._doc.add_heading("Allergies", level=2)
            for allergy in timeline.allergies:
                p = self._doc.add_paragraph(style="List Bullet")
                p.add_run(f"{allergy.allergen}").bold = True
                if allergy.reaction:
                    p.add_run(f" — {allergy.reaction}")
                if allergy.severity:
                    p.add_run(f" (Severity: {allergy.severity})")

    # ── Section 4: Lab Trends ─────────────────────────────────

    def _section_4_lab_trends(self, timeline: ClinicalTimeline):
        """Lab values with threshold analysis."""
        self._doc.add_heading("4. Lab Trends & Threshold Analysis", level=1)

        if not timeline.labs:
            self._doc.add_paragraph("No lab results found in processed records.")
            return

        # Newest first, as on the Labs page: on one day an entry's own result
        # comes before one listed with procedures, and undated entries come last.
        newest_first = sorted(timeline.labs, key=lambda l: l.test_date or date.min, reverse=True)
        lab_groups: dict[str, list] = {lab_test_key(lab): [] for lab in timeline.labs}
        for lab in newest_first:
            lab_groups[lab_test_key(lab)].append(lab)

        # A test is flagged by an entry with a result: one listed without a
        # result never stands in for it.
        flagged_labs = []
        for group in lab_groups.values():
            resulted = newest_results(group)
            marked = [l for l in resulted if self._is_flagged(l)]
            if marked:
                flagged_labs.append((marked[0], resulted))

        if flagged_labs:
            self._doc.add_heading("Flagged Results", level=2)
            for flagged, resulted in flagged_labs:
                p = self._doc.add_paragraph()
                p.add_run(f"{flagged.name}: ").bold = True
                p.add_run(f"{lab_result_text(flagged)} [{lab_flag(flagged)}] on {self._lab_date(flagged)}")
                reference = self._reference_range(flagged)
                if reference:
                    p.add_run(f" (Reference: {reference})")
                p.add_run(f"  [{self._format_provenance(flagged.provenance)}]")

                latest = resulted[0]
                if latest is not flagged:
                    label = self._flag_label(latest)
                    self._doc.add_paragraph(
                        f"    {self._other_result_label(latest, flagged)}: {lab_result_text(latest)}"
                        f"{f' [{label}]' if label else ''} on {self._lab_date(latest)}"
                    )
                trend = self._lab_trend(resulted)
                if trend:
                    self._doc.add_paragraph(f"    Trend: {trend}")

        entries = timeline.model_dump(mode="json")
        readings = readings_of({"vitals_log": self._tracked, "clinical_timeline": entries})
        shown = add_one_axis(self._doc, entries, level=2, readings=readings)
        add_lab_charts(self._doc, entries["labs"], level=2, without=shown)

        resulted = [lab for lab in newest_first if lab_has_result(lab)]
        listed = [lab for lab in newest_first if not lab_has_result(lab)]

        # All labs table: results only, so listings never push them out.
        self._doc.add_heading("All Lab Results", level=2)
        table = self._doc.add_table(rows=1, cols=6)
        table.style = "Light Grid Accent 1"
        headers = table.rows[0].cells
        headers[0].text = "Test"
        headers[1].text = "Value"
        headers[2].text = "Unit"
        headers[3].text = "Flag"
        headers[4].text = "Date"
        headers[5].text = "Source"

        for lab in resulted[:100]:
            row = table.add_row()
            row.cells[0].text = lab.name
            row.cells[1].text = lab_result_text(lab, include_unit=False)
            row.cells[2].text = lab.unit or "—"
            row.cells[3].text = self._flag_label(lab) or "—"
            row.cells[4].text = str(lab.test_date or "Unknown")
            row.cells[5].text = self._format_provenance(lab.provenance)
        if len(resulted) > 100:
            self._doc.add_paragraph(
                f"(Showing 100 of {len(resulted)} lab results. The full list is in the Hub.)"
            )

        if listed:
            self._doc.add_heading("Tests Listed Without a Result", level=2)
            self._doc.add_paragraph(
                "These tests appear in your records without a result, for example "
                "as an order or a visit item marked completed."
            )
            table = self._doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            headers = table.rows[0].cells
            headers[0].text = "Test"
            headers[1].text = "As Listed"
            headers[2].text = "Date"
            headers[3].text = "Source"
            for lab in listed[:50]:
                row = table.add_row()
                row.cells[0].text = lab.name
                # The entry's own words first: a lab's "Cancelled" outranks the
                # visit list's "Completed".
                row.cells[1].text = (lab.value_text or "").strip() or procedure_outcome(lab) or "—"
                row.cells[2].text = str(lab.test_date or "Unknown")
                row.cells[3].text = self._format_provenance(lab.provenance)
            if len(listed) > 50:
                self._doc.add_paragraph(
                    f"(Showing 50 of {len(listed)} tests listed without a result. "
                    "The full list is in the Hub.)"
                )

    @staticmethod
    def _lab_count_text(labs) -> str:
        """Lab results counted apart from tests listed without one."""
        listed = sum(not lab_has_result(lab) for lab in labs)
        text = str(len(labs) - listed)
        if listed:
            text += f" (plus {listed} test{'s' if listed != 1 else ''} listed without a result)"
        return text

    @staticmethod
    def _is_flagged(lab) -> bool:
        return is_flagged(lab_flag(lab))

    @staticmethod
    def _flag_label(lab) -> str:
        """The flag as recorded; 'Not flagged' only for the entry's own result.

        An outcome copied from a procedure list never carried a flag, so no
        claim is made about one.
        """
        return lab_flag(lab) or ("Not flagged" if lab_has_result(lab, include_outcome=False) else "")

    @staticmethod
    def _other_result_label(latest, flagged) -> str:
        """'Most recent result' only when both dates show the other entry is newer."""
        if latest.test_date and flagged.test_date:
            if latest.test_date > flagged.test_date:
                return "Most recent result"
            if latest.test_date == flagged.test_date:
                return "Another result the same day"
        return "Another result"

    @staticmethod
    def _lab_date(lab) -> str:
        return str(lab.test_date) if lab.test_date else "date not recorded"

    @staticmethod
    def _reference_range(lab) -> str:
        """The range as the Labs page writes it: '0 to 65 U/L', '>= 40', '<= 200'."""
        low, high = lab.reference_low, lab.reference_high
        if low is None and high is None:
            return ""
        if low is not None and high is not None:
            text = f"{number_text(low)} to {number_text(high)}"
        elif low is not None:
            text = f">= {number_text(low)}"
        else:
            text = f"<= {number_text(high)}"
        return f"{text} {lab.unit}" if lab.unit else text

    @staticmethod
    def _lab_trend(resulted) -> str:
        """The newest result against the earliest dated one.

        A direction is stated only when both ends are plain numbers in one
        unit, and neither end's day holds another value that could be that end.
        """
        dated = [lab for lab in resulted if lab.test_date]
        if len(dated) < 2 or dated[0] is not resulted[0]:
            return ""
        latest, first = dated[0], dated[-1]
        if latest.test_date == first.test_date or unit_key(latest) != unit_key(first):
            return ""
        a, b = plain_number(first), plain_number(latest)
        if a is None or b is None:
            return ""
        for end in (first, latest):
            if len({lab_result_token(lab) for lab in dated if lab.test_date == end.test_date}) > 1:
                return ""
        direction = "↗ Higher than" if b > a else "↘ Lower than" if b < a else "→ Same as"
        return (
            f"{direction} the earliest dated result: {lab_result_text(first)} on {first.test_date}"
            f" → {lab_result_text(latest)} on {latest.test_date}"
        )

    # ── Section 4b: Treatment Response ──────────────────────────

    def _section_4b_treatment_response(self, timeline):
        """Per-medication scorecard: lab effectiveness + tolerability + conversation guide."""
        if not timeline.medications:
            return

        try:
            from src.analysis.treatment_response import TreatmentResponseAnalyzer

            meds_data = [{"name": m.name, "dosage": m.dosage or "",
                          "start_date": str(m.start_date) if m.start_date else None,
                          "end_date": str(m.end_date) if m.end_date else None,
                          "status": m.status.value if m.status else "unknown"}
                         for m in timeline.medications]

            labs_data = [{"name": lab.name, "value": lab.value, "value_text": lab.value_text,
                          "unit": lab.unit or "",
                          "test_date": str(lab.test_date) if lab.test_date else None,
                          "provenance": {"source_file": lab.provenance.source_file if lab.provenance else "",
                                         "source_page": lab.provenance.source_page if lab.provenance else None}}
                         for lab in timeline.labs]

            symptoms_data = [{"symptom_name": s.symptom_name,
                              "episodes": [{"episode_date": str(ep.episode_date) if ep.episode_date else None,
                                             "intensity": ep.intensity.value if ep.intensity else "mid",
                                             "description": ep.description or s.symptom_name,
                                             "linked_medication_id": ep.linked_medication_id}
                                            for ep in s.episodes]}
                             for s in timeline.symptoms]

            genetics_data = [{"gene": g.gene, "variant": g.variant, "phenotype": g.phenotype}
                             for g in timeline.genetics]

            analyzer = TreatmentResponseAnalyzer()
            result = analyzer.analyze(meds_data, labs_data, symptoms_data, genetics_data)
        except Exception as e:
            logger.warning(
                "Treatment response analysis failed for report (error_type=%s)",
                type(e).__name__,
            )
            return

        responses = result.get("medication_responses", [])
        if not responses:
            return

        self._doc.add_heading("4b. Treatment Response", level=1)
        self._doc.add_paragraph(
            "For each medication you take: the lab values before you started it, "
            "or before its last change of dose, and now, and the symptoms you "
            "linked to it. That things happen at the same time doesn't mean one "
            "led to the other. Discuss these findings with your doctor at your "
            "next visit."
        )

        for resp in responses:
            med_name = resp.get("medication_name", "Unknown")
            dosage = resp.get("dosage", "")
            heading = med_name + (f" {dosage}" if dosage else "")
            self._doc.add_heading(heading, level=2)

            # Lab effectiveness
            for lr in resp.get("lab_effectiveness", []):
                lab_name = lr.get("lab_name", lr.get("lab_key", ""))
                assessment = lr.get("assessment", "")
                baseline = lr.get("baseline")
                current = lr.get("current", {})
                unit = lr.get("unit", "")
                lab_p = self._doc.add_paragraph(style="List Bullet")
                lab_p.add_run(f"{lab_name}: ").bold = True
                if assessment == "improved" and baseline:
                    lab_p.add_run(f"Improved from {baseline['value']} to {current.get('value', '—')} {unit}")
                elif assessment == "worsened" and baseline:
                    lab_p.add_run(f"Changed from {baseline['value']} to {current.get('value', '—')} {unit} (worth discussing)")
                elif assessment == "stable":
                    lab_p.add_run(f"Stable at {current.get('value', '—')} {unit}")
                else:
                    lab_p.add_run(f"Currently at {current.get('value', '—')} {unit} (no pre-medication baseline)")

            # Tolerability
            tol = resp.get("tolerability", {})
            total_eps = tol.get("total_episodes", 0)
            p = self._doc.add_paragraph()
            p.add_run("What you reported: ").bold = True
            if total_eps == 0:
                p.add_run(f"No symptoms linked to {med_name}.")
            else:
                p.add_run(f"{total_eps} symptom {'entry' if total_eps == 1 else 'entries'} linked to {med_name}.")

            # Conversation guide
            guide = resp.get("conversation_guide", {})
            if guide.get("discuss_because"):
                p = self._doc.add_paragraph()
                p.add_run("\u2192 ").bold = True
                p.add_run(guide["discuss_because"])

            self._doc.add_paragraph()

    # ── Section 5: Imaging Analysis ───────────────────────────

    def _section_5_imaging(self, timeline: ClinicalTimeline):
        """Imaging studies and AI-detected findings."""
        self._doc.add_heading("5. Imaging Analysis", level=1)

        if not timeline.imaging:
            self._doc.add_paragraph("No imaging studies found in processed records.")
            return

        for study in timeline.imaging:
            heading = f"{study.modality or 'Study'}"
            if study.body_region:
                heading += f" — {study.body_region}"
            if study.study_date:
                heading += f" ({study.study_date})"
            self._doc.add_heading(heading, level=2)

            if study.description:
                self._doc.add_paragraph(study.description)

            self._doc.add_paragraph(
                f"Source: {self._format_provenance(study.provenance)}"
            )

            # Findings
            if study.findings:
                self._doc.add_heading("Findings", level=3)
                for finding in study.findings:
                    p = self._doc.add_paragraph(style="List Bullet")
                    p.add_run(finding.description).bold = True

                    details = []
                    if finding.monai_model:
                        details.append(f"Detected by: {finding.monai_model}")
                    if finding.confidence is not None:
                        details.append(f"Confidence: {finding.confidence:.0%}")
                    if finding.measurements:
                        for k, v in finding.measurements.items():
                            details.append(f"{k}: {v}")
                    if finding.comparison_to_prior:
                        details.append(f"Compared to prior: {finding.comparison_to_prior}")

                    if details:
                        self._doc.add_paragraph("    " + " | ".join(details))

    # ── Section 6: Genetic Profile ────────────────────────────

    def _section_6_genetics(self, timeline: ClinicalTimeline):
        """Genetic variants and pharmacogenomic implications."""
        self._doc.add_heading("6. Genetic Profile & Pharmacogenomics", level=1)

        if not timeline.genetics:
            self._doc.add_paragraph(
                "No genetic test results found in processed records."
            )
            return

        columns = [("Gene", "gene"), ("Variant", "variant"), ("Phenotype", "phenotype"),
                   ("Clinical Significance", "clinical_significance"), ("Implications", "implications")]
        # A column no result fills says nothing.
        columns = [(title, field) for title, field in columns
                   if any(getattr(variant, field) for variant in timeline.genetics)]
        table = self._doc.add_table(rows=1, cols=len(columns))
        table.style = "Light Grid Accent 1"
        for cell, (title, _) in zip(table.rows[0].cells, columns):
            cell.text = title
        for variant in timeline.genetics:
            for cell, (_, field) in zip(table.add_row().cells, columns):
                cell.text = getattr(variant, field) or "—"

        self._doc.add_paragraph()
        self._doc.add_paragraph(
            "Note: Genetic results should be reviewed by a genetic counselor "
            "or pharmacogenomics-trained provider for clinical decision-making."
        )

    # ── Section 7: Patterns & Flags ───────────────────────────

    def _section_7_patterns_flags(self, analysis: AnalysisResults, timeline: ClinicalTimeline):
        """Clinical flags, drug interactions, and patterns."""
        labs = [lab.model_dump(mode="json") for lab in timeline.labs]
        self._doc.add_heading("7. Patterns, Flags & Drug Interactions", level=1)

        # Drug interactions
        if analysis.drug_interactions:
            self._doc.add_heading("Drug Interactions", level=2)
            for interaction in analysis.drug_interactions:
                p = self._doc.add_paragraph()
                severity_icon = self._severity_icon(interaction.severity)
                p.add_run(f"{severity_icon} ").bold = True

                if interaction.drug_b:
                    p.add_run(f"{interaction.drug_a} ↔ {interaction.drug_b}").bold = True
                elif interaction.gene:
                    p.add_run(f"{interaction.drug_a} ↔ {interaction.gene}").bold = True
                else:
                    p.add_run(interaction.drug_a).bold = True

                self._doc.add_paragraph(f"    {interaction.description}")
                self._doc.add_paragraph(f"    Source: {interaction.source}")

        # Clinical flags
        if analysis.flags:
            self._doc.add_heading("Clinical Flags", level=2)

            # Sort by severity
            sorted_flags = sorted(
                analysis.flags,
                key=lambda f: ["critical", "high", "moderate", "low", "info"].index(
                    f.severity.value
                ),
            )

            for flag in sorted_flags:
                severity_icon = self._severity_icon(flag.severity)
                p = self._doc.add_paragraph()
                p.add_run(f"{severity_icon} {flag.title}").bold = True
                if flag.description != flag.title:
                    self._doc.add_paragraph(f"    {flag.description}")

                if flag.evidence:
                    self._doc.add_paragraph(
                        f"    Evidence: {'; '.join(flag.evidence)}"
                    )
                ask = self._doc.add_paragraph("    ")
                ask.add_run("Ask your doctor: ").bold = True
                ask.add_run(question_for_flag(flag.model_dump(mode="json"), {"labs": labs}))

        if not analysis.drug_interactions and not analysis.flags:
            self._doc.add_paragraph(
                "No significant patterns or flags were identified."
            )

    # ── Section 7b: Symptom Landscape ──────────────────────────

    def _section_7b_symptom_landscape(self, timeline: ClinicalTimeline):
        """Symptoms organized by body system with temporal clusters and unattributed list."""
        symptoms = timeline.symptoms
        if not symptoms:
            return  # Skip section entirely if no symptoms tracked

        try:
            from src.analysis.symptom_classifier import SymptomClassifier, BODY_SYSTEM_LABELS
            from src.analysis.symptom_analytics import SymptomAnalytics
        except ImportError:
            logger.warning("Symptom classifier/analytics not available, skipping Symptom Landscape report section")
            return

        self._doc.add_heading("Symptom Landscape", level=1)
        self._doc.add_paragraph(
            "This section organizes all tracked symptoms by body system, "
            "identifies temporal clusters (symptoms co-occurring within a "
            "time window), and highlights symptoms not yet linked to any medication."
        )

        # Convert symptoms to dicts for the classifier
        symptom_dicts = []
        for s in symptoms:
            if hasattr(s, "model_dump"):
                symptom_dicts.append(s.model_dump())
            elif isinstance(s, dict):
                symptom_dicts.append(s)
            else:
                symptom_dicts.append({"symptom_name": str(s), "episodes": []})

        # Classify into body systems
        classifier = SymptomClassifier()
        by_system = classifier.classify_all(symptom_dicts)

        # Summary table: symptom count per body system
        self._doc.add_heading("Symptoms by Body System", level=2)

        if by_system:
            table = self._doc.add_table(rows=1, cols=3)
            table.style = "Light Grid Accent 1"
            headers = table.rows[0].cells
            headers[0].text = "Body System"
            headers[1].text = "Symptoms"
            headers[2].text = "Total Episodes"

            for system_key in sorted(by_system.keys()):
                symptom_list = by_system[system_key]
                total_eps = sum(len(s.get("episodes", [])) for s in symptom_list)
                names = ", ".join(s.get("symptom_name", "?") for s in symptom_list)

                row = table.add_row()
                row.cells[0].text = BODY_SYSTEM_LABELS.get(system_key, system_key)
                row.cells[1].text = names
                row.cells[2].text = str(total_eps)

        # Temporal clusters
        enriched_symptoms = []
        for system_key, symptom_list in by_system.items():
            for s in symptom_list:
                enriched = dict(s)
                enriched["body_system"] = system_key
                enriched_symptoms.append(enriched)

        analytics = SymptomAnalytics()
        clusters = analytics.detect_temporal_clusters(enriched_symptoms, window_days=14)

        if clusters:
            self._doc.add_heading("Temporal Clusters", level=2)
            self._doc.add_paragraph(
                "These symptoms were logged within 14 days of each other. "
                "That they came up together doesn't show why."
            )

            for i, cluster in enumerate(clusters, 1):
                p = self._doc.add_paragraph()
                window = f"{cluster.get('window_start', '?')} to {cluster.get('window_end', '?')}"
                p.add_run(f"Cluster {i} ({window})").bold = True

                cluster_symptoms = cluster.get("symptoms", [])
                seen_names = set()
                for cs in cluster_symptoms:
                    name = cs.get("symptom_name", "?")
                    if name not in seen_names:
                        seen_names.add(name)
                        body_sys = BODY_SYSTEM_LABELS.get(
                            cs.get("body_system", "other"), "Other"
                        )
                        severity = cs.get("severity", "mid")
                        bp = self._doc.add_paragraph(style="List Bullet")
                        bp.add_run(f"{name} ({body_sys}, severity: {severity})")

                if cluster.get("cross_system"):
                    systems_involved = [
                        BODY_SYSTEM_LABELS.get(bs, bs)
                        for bs in cluster.get("body_systems_involved", [])
                    ]
                    self._doc.add_paragraph(
                        f"    Cross-system cluster involving: {', '.join(systems_involved)}"
                    )

                attr_status = cluster.get("attribution_status", "all_unattributed")
                if attr_status == "all_unattributed":
                    self._doc.add_paragraph(
                        "    Note: None of these symptoms are linked to a medication."
                    )
                elif attr_status == "mixed":
                    self._doc.add_paragraph(
                        "    Note: Some symptoms in this cluster are linked to medications, others are not."
                    )

                p_discuss = self._doc.add_paragraph()
                p_discuss.add_run("    Discuss with your doctor because ").bold = True
                p_discuss.add_run(
                    "symptoms from different parts of the body came up around the same time, "
                    "and a specialist may see only their own part."
                )

        # Unattributed symptoms
        unattributed = []
        for system_key, symptom_list in by_system.items():
            for s in symptom_list:
                has_attribution = False
                for ep in s.get("episodes", []):
                    if ep.get("linked_medication_id"):
                        has_attribution = True
                        break
                if not has_attribution and len(s.get("episodes", [])) > 0:
                    unattributed.append({
                        "symptom_name": s.get("symptom_name", "?"),
                        "body_system": system_key,
                        "episode_count": len(s.get("episodes", [])),
                    })

        if unattributed:
            self._doc.add_heading("Unattributed Symptoms", level=2)
            self._doc.add_paragraph(
                "The following symptoms have not been linked to any medication. "
                "This does not mean they are unrelated to your treatment — "
                "discuss these with your doctor to explore possible connections."
            )

            for ua in unattributed:
                body_sys = BODY_SYSTEM_LABELS.get(ua["body_system"], "Other")
                p = self._doc.add_paragraph(style="List Bullet")
                p.add_run(f"{ua['symptom_name']}").bold = True
                count = ua["episode_count"]
                p.add_run(f" ({body_sys}) — {count} {'episode' if count == 1 else 'episodes'} recorded")

            p_discuss = self._doc.add_paragraph()
            p_discuss.add_run("Discuss with your doctor because ").bold = True
            p_discuss.add_run(
                "unattributed symptoms may be side effects of current medications, "
                "symptoms of an undiagnosed condition, or related to lifestyle factors."
            )

    # ── Section 7c: Drug Interaction Review ─────────────────────

    def _section_7c_interaction_review(self, timeline, analysis):
        """Drug-drug interaction overlap zones with symptoms and PGx context."""
        try:
            from src.analysis.interaction_timeline import InteractionTimelineAnalyzer

            medications = [{"name": m.name, "dosage": m.dosage or "",
                            "start_date": str(m.start_date) if m.start_date else None,
                            "end_date": str(m.end_date) if m.end_date else None,
                            "status": m.status.value if m.status else "unknown"}
                           for m in timeline.medications]

            interactions = []
            if hasattr(analysis, "drug_interactions") and analysis.drug_interactions:
                for di in analysis.drug_interactions:
                    interactions.append({
                        "drug_a": di.drug_a if hasattr(di, "drug_a") else "",
                        "drug_b": di.drug_b if hasattr(di, "drug_b") else "",
                        "severity": di.severity if hasattr(di, "severity") else "moderate",
                        "description": di.description if hasattr(di, "description") else "",
                    })

            symptoms_data = [{"symptom_name": s.symptom_name,
                              "episodes": [{"episode_date": str(ep.episode_date) if ep.episode_date else None,
                                             "intensity": ep.intensity.value if ep.intensity else "mid",
                                             "linked_medication_id": getattr(ep, "linked_medication_id", None)}
                                            for ep in s.episodes]}
                             for s in timeline.symptoms]

            genetics_data = [{"gene": g.gene, "variant": g.variant, "phenotype": g.phenotype}
                             for g in timeline.genetics]

            analyzer = InteractionTimelineAnalyzer()
            result = analyzer.analyze(medications, interactions, symptoms_data, genetics_data)
        except Exception as e:
            logger.warning(
                "Interaction timeline analysis failed for report (error_type=%s)",
                type(e).__name__,
            )
            return

        zones = result.get("overlap_zones", [])
        if not zones:
            return

        self._doc.add_heading("7c. Drug Interaction Review", level=1)
        self._doc.add_paragraph(
            "This section identifies medications you are taking simultaneously that "
            "have known interactions. Discuss these overlaps with your doctor."
        )

        for zone in zones:
            med_a = zone.get("med_a", "Unknown")
            med_b = zone.get("med_b", "Unknown")
            sev = zone.get("interaction", {}).get("severity", "moderate")
            desc = zone.get("interaction", {}).get("description", "")
            duration = zone.get("duration_days", 0)
            is_active = zone.get("is_active", False)

            heading = f"{med_a} + {med_b} ({sev} severity)"
            self._doc.add_heading(heading, level=2)

            if desc:
                self._doc.add_paragraph(desc)

            status = "Currently active" if is_active else "Past overlap"
            self._doc.add_paragraph(
                f"    Overlap: {zone.get('overlap_start', '?')} to "
                f"{zone.get('overlap_end', '?')} ({duration} days) — {status}"
            )

            symptoms_during = zone.get("symptoms_during", [])
            if symptoms_during:
                self._doc.add_paragraph(f"    Symptoms during overlap: {len(symptoms_during)}")
                for symp in symptoms_during[:5]:
                    strength = {"high": "strong", "mid": "moderate", "low": "mild"}.get(symp.get("intensity"))
                    said = [symp.get("symptom_name"), strength, symp.get("episode_date")]
                    self._doc.add_paragraph(
                        "      • " + " — ".join(str(part) for part in said if part), style="List Bullet"
                    )

            pgx = zone.get("pgx_flags", [])
            if pgx:
                for flag in pgx:
                    self._doc.add_paragraph(
                        f"    Genetic context: {flag.get('gene', '?')} "
                        f"{flag.get('variant', '')} — {flag.get('phenotype', '')}"
                    )

            if is_active:
                p = self._doc.add_paragraph()
                p.add_run("\u2192 Discuss with your doctor because ").bold = True
                p.add_run(
                    f"you are currently taking {med_a} and {med_b} together. "
                    "Your doctor should review whether this combination is appropriate."
                )

            self._doc.add_paragraph()

    # ── Section 8: Cross-Disciplinary ─────────────────────────

    def _merged_cross_disciplinary(self, analysis: AnalysisResults) -> list[dict]:
        """Stored cloud connections + snapshot-cached engine results, deduped.

        The same merge the UI endpoint serves, so the report and the app
        never disagree about what was found.
        """
        from src.analysis.crossdisc_merge import merge_connections

        stored = [c.model_dump(mode="json") for c in analysis.cross_disciplinary]
        engine: list = []
        snapshot = analysis.cross_specialty_patterns
        data = getattr(snapshot, "data", None)
        if isinstance(data, dict):
            engine = data.get("connections", []) or []
        dismissed = {
            item.key for item in analysis.dismissed_findings
            if item.kind == "cross_disciplinary" and item.key
        }
        return merge_connections(stored, engine, dismissed_keys=dismissed)

    def _section_8_cross_disciplinary(self, analysis: AnalysisResults):
        """Cross-specialty connections that individual doctors might miss."""
        origin_labels = {
            "pattern_database": "Pattern database",
            "local_ai": "Local AI suggestion (not verified)",
            "cloud_analysis": "Cloud cross-disciplinary analysis",
        }
        severity_icons = {
            "critical": "🔴", "high": "🟠", "moderate": "🟡",
            "low": "🟢", "info": "ℹ️",
        }

        self._doc.add_heading("8. Cross-Disciplinary Insights", level=1)

        self._doc.add_paragraph(
            "These connections come from up to three layers of analysis: a "
            "multi-specialty disease pattern database, suggestions "
            "from a local AI model (not verified), and — when cloud "
            "analysis is enabled — a cross-disciplinary review spanning 29 "
            "medical specialties and 7 adjacent health domains. Individual "
            "specialists may not see these patterns because they only review "
            "data within their specialty. Nothing in this section is a "
            "diagnosis. Each entry lists things in your records that line up "
            "with a topic, and a question to start a conversation with your "
            "doctor."
        )

        connections = self._merged_cross_disciplinary(analysis)

        if connections:
            for connection in connections:
                # An alert of the pattern table carries no severity and gets a plain bullet.
                sev = str(connection.get("severity") or "").lower()
                icon = severity_icons.get(sev, "•")
                from_the_table = connection.get("connection_type") == "pattern_database"
                p = self._doc.add_paragraph()
                p.add_run(f"{icon} {connection.get('title', '')}").bold = True

                origin = origin_labels.get(
                    connection.get("connection_type", ""), "Analysis"
                )
                also = [
                    origin_labels.get(x, x)
                    for x in connection.get("also_matched_by", [])
                ]
                origin_line = f"    Identified by: {origin}"
                if also:
                    origin_line += " — independently matched by " + ", ".join(also)
                self._doc.add_paragraph(origin_line)

                self._doc.add_paragraph(f"    {connection.get('description', '')}")
                self._doc.add_paragraph(
                    f"    Who to ask: {', '.join(connection.get('specialties', []))}"
                )

                # The person's own lines, so the reader and the doctor can check the alert.
                shared = bool(connection.get("pattern_basis"))  # the table found it too
                if (from_the_table or shared) and connection.get("patient_data_points"):
                    self._doc.add_paragraph(
                        "    Because of: " + "; ".join(connection["patient_data_points"])
                    )
                if connection.get("matched_labs"):
                    self._doc.add_paragraph(
                        "    Lab findings involved: "
                        + ", ".join(connection["matched_labs"][:6])
                    )

                lit = [
                    item for item in connection.get("supporting_literature", [])
                    if isinstance(item, dict)
                ]
                pick = (lambda own, shared_key: connection.get(own) if from_the_table
                        else connection.get(shared_key) if shared else "")
                table_basis = pick("evidence_source", "pattern_basis")
                table_source = pick("diagnostic_source", "pattern_source")
                table_newer = pick("newer_edition", "pattern_newer_edition")
                own_source = connection.get("diagnostic_source") or ""
                if own_source == table_source:
                    own_source = ""
                if lit:
                    # The local AI's articles come from a search for the
                    # condition's name: nobody checked that they support this.
                    layers = [connection.get("connection_type"), *connection.get("also_matched_by", [])]
                    lit_label = (
                        "Related articles, not checked against your records"
                        if "local_ai" in layers else "Supporting literature"
                    )
                    lit_refs = []
                    for item in lit[:3]:
                        ref = str(item.get("title", ""))
                        if item.get("journal") and item.get("year"):
                            ref += f" ({item['journal']}, {item['year']})"
                        if item.get("doi"):
                            ref += f" DOI: {item['doi']}"
                        lit_refs.append(ref)
                    self._doc.add_paragraph(
                        f"    {lit_label}: " + "; ".join(lit_refs)
                    )
                elif own_source:
                    # Most of these are guidelines or reviews, few are criteria for a diagnosis.
                    self._doc.add_paragraph(f"    Source: {own_source}")
                elif connection.get("evidence_source") and not table_source:
                    self._doc.add_paragraph(
                        f"    Evidence basis: {connection['evidence_source']}"
                    )
                # What the pattern table's part rests on, also where the cloud analysis named the finding too.
                if table_source:
                    if table_basis:
                        self._doc.add_paragraph(f"    Based on: {table_basis}")
                    self._doc.add_paragraph(f"    Source: {table_source}")
                    if table_newer:
                        self._doc.add_paragraph(
                            f"    Newer edition, not yet compared: {table_newer}"
                        )

                if connection.get("question_for_doctor"):
                    p = self._doc.add_paragraph()
                    p.add_run("    → Ask your doctor: ").bold = True
                    p.add_run(connection["question_for_doctor"])

                self._doc.add_paragraph()  # Spacer
        else:
            self._doc.add_paragraph(
                "Cloud pattern analysis did not run for this report (the app "
                "was offline or no cloud API key is configured), and the local "
                "pattern engines found no matches to show. This is a technical "
                "status, not a clinical finding — it does not mean your "
                "records were checked and cleared."
            )

        # Community insights (clearly labeled)
        if analysis.community_insights:
            self._doc.add_heading("Community Reports (Unverified)", level=2)
            self._doc.add_paragraph(
                "⚠️ The following patterns were reported by patients on Reddit. "
                "These are NOT clinical data and have NOT been verified by medical "
                "professionals. They are included as discussion points only."
            )

            for insight in analysis.community_insights:
                p = self._doc.add_paragraph(style="List Bullet")
                p.add_run(f"r/{insight.subreddit}: ").bold = True
                p.add_run(insight.description[:200])
                if insight.upvote_count:
                    p.add_run(f" ({insight.upvote_count:,} upvotes)")

                if insight.cross_disciplinary_context:
                    self._doc.add_paragraph(
                        f"    Possible mechanism: {insight.cross_disciplinary_context}"
                    )

    # ── Section 8b: Persisted Deep Insights ──────────────────

    def _section_8b_deep_insights(self, analysis: AnalysisResults):
        """Render the four local deep-insight engines with source citations."""
        self._doc.add_heading("8b. Deep Clinical Insight Maps", level=1)
        self._doc.add_paragraph(
            "These locally generated views connect information across your records. "
            "They are discussion aids, not diagnoses or treatment instructions. "
            "Forecasts are mathematical projections and may not reflect future results."
        )

        snapshots = (
            analysis.snowball_differential,
            analysis.biomarker_cascades,
            analysis.pgx_collision_map,
            analysis.lab_trajectories,
        )
        if not any(snapshots):
            self._doc.add_paragraph(
                "Deep insight analyses have not yet been calculated for this profile."
            )
            return

        self._add_snowball_insight(analysis.snowball_differential)
        self._add_biomarker_insight(analysis.biomarker_cascades)
        self._add_pgx_insight(analysis.pgx_collision_map)
        self._add_trajectory_insight(analysis.lab_trajectories)

    def _add_snowball_insight(self, snapshot):
        self._doc.add_heading("Snowball Differential (Discussion Aid)", level=2)
        if snapshot is None:
            self._doc.add_paragraph("This analysis was not available.")
            return

        data = snapshot.data
        if "about" not in data:
            # Saved by the rules before December 30, 2026, which took "no pleural effusion" for a finding.
            self._doc.add_paragraph("This analysis was not available.")
            return

        self._doc.add_paragraph(data["about"])
        worth_asking = [condition for condition in data["ranked_conditions"] if condition["worth_asking"]]
        for condition in worth_asking[:10]:
            p = self._doc.add_paragraph(style="List Bullet")
            p.add_run(f"{condition['label']} — {condition['found_count']} of {condition['signs_count']} "
                      "typical findings are in your records").bold = True
            if condition.get("is_discovered"):
                self._doc.add_paragraph("    Suggested by the AI model on this computer, not from the app's list.")
            self._doc.add_paragraph(
                "    In your records: " + "; ".join(entry["text"] for entry in condition["evidence"]))
            if condition["missing"]:
                self._doc.add_paragraph("    The app didn't find: " + ", ".join(condition["missing"]))
            ask = self._doc.add_paragraph("    ")
            ask.add_run("Ask your doctor: ").bold = True
            ask.add_run(condition["question"])
        if len(worth_asking) > 10:
            self._doc.add_paragraph(f"{len(worth_asking) - 10} more are in the app, under Differential Dx.")
        self._doc.add_paragraph(data["left_out_text"])
        self._add_deep_insight_sources(snapshot)

    @staticmethod
    def _chain_result(node: dict) -> str:
        """The patient's result for a step of a chain, by the test's own name."""
        return (f"{node['patient_test'] or node['related_test']}: "
                f"{node['patient_value'] or node['related_value']}")

    def _add_biomarker_insight(self, snapshot):
        self._doc.add_heading("Biomarker Cascades", level=2)
        if snapshot is None:
            self._doc.add_paragraph("This analysis was not available.")
            return

        cascades = snapshot.data.get("active_cascades", [])
        nodes = snapshot.data.get("nodes", [])
        if any("title" not in cascade for cascade in cascades):
            # Saved by the rules before December 30, 2026, which could read a cause into a result.
            self._doc.add_paragraph("This analysis was not available.")
            return

        if not cascades:
            self._doc.add_paragraph(
                "None of the results these chains start from is outside its range in your records."
            )
        else:
            self._doc.add_paragraph(
                "Each chain starts from a result outside its range in your records and names what "
                "can go along with it, in general, mostly when a result is far outside its range. "
                "It doesn't say that you have any of it, or that one result is the reason for another."
            )
            below = {(edge["cascade"], edge["target"]) for edge in snapshot.data.get("edges", [])}
            for cascade in cascades:
                steps = [node for node in nodes if node["cascade"] == cascade["name"]]
                own = [node for node in steps if node["patient_has"]]
                starts = [node for node in own if (cascade["name"], node["id"]) not in below]
                p = self._doc.add_paragraph(style="List Bullet")
                p.add_run(f"{cascade['title']} — " + "; ".join(map(self._chain_result, starts))).bold = True

                also = [f"{node['label']} — {self._chain_result(node)}" for node in own if node not in starts]
                if also:
                    self._doc.add_paragraph("    Also outside its range in your records: " + "; ".join(also))
                general = [node["label"] for node in steps if not node["patient_has"]]
                if general:
                    self._doc.add_paragraph("    Can go along with it, in general: " + ", ".join(general))
                for node in steps:
                    if node["related_test"]:
                        self._doc.add_paragraph(
                            f"    Doctors look at this result for {node['label']}: {self._chain_result(node)}. "
                            "That alone doesn't mean that you have it."
                        )
                ask = self._doc.add_paragraph("    ")
                ask.add_run("Ask your doctor: ").bold = True
                ask.add_run(cascade["question"])
        self._add_deep_insight_sources(snapshot)

    def _add_pgx_insight(self, snapshot):
        self._doc.add_heading("Pharmacogenomic Interaction Map", level=2)
        if snapshot is None:
            self._doc.add_paragraph("This analysis was not available.")
            return

        collisions = snapshot.data.get("collisions", [])
        if not collisions:
            self._doc.add_paragraph(
                "No gene-medication interactions were found in the available genetic "
                "results and active medication list."
            )
        else:
            for collision in collisions[:15]:
                severity = str(collision.get("severity", "info")).upper()
                gene = collision.get("gene", "Unknown gene")
                drug = collision.get("drug", "Unknown medication")
                phenotype = collision.get("phenotype", "Phenotype not recorded")
                p = self._doc.add_paragraph(style="List Bullet")
                p.add_run(f"[{severity}] {gene} + {drug} — {phenotype}").bold = True
                if collision.get("risk"):
                    self._doc.add_paragraph(f"    Risk: {collision['risk']}")
                if collision.get("impact"):
                    self._doc.add_paragraph(f"    Possible impact: {collision['impact']}")
                if collision.get("action"):
                    self._doc.add_paragraph(
                        f"    Guideline discussion point: {collision['action']}"
                    )
                if collision.get("question"):
                    ask = self._doc.add_paragraph("    ")
                    ask.add_run("Ask your doctor: ").bold = True
                    ask.add_run(collision["question"])
        self._add_deep_insight_sources(snapshot)

    def _add_trajectory_insight(self, snapshot):
        self._doc.add_heading("Lab Trajectories", level=2)
        if snapshot is None:
            self._doc.add_paragraph("This analysis was not available.")
            return

        trajectories = snapshot.data.get("trajectories", [])
        if not trajectories:
            self._doc.add_paragraph(
                "No lab test had at least three dated numeric results for projection."
            )
        else:
            for trajectory in trajectories[:15]:
                name = trajectory.get("test_name", "Lab test")
                unit = trajectory.get("unit") or ""
                trend = trajectory.get("trend", {})
                direction = trend.get("direction", "unknown")
                confidence = trend.get("confidence", "unknown")
                p = self._doc.add_paragraph(style="List Bullet")
                p.add_run(
                    f"{name} — {direction} trend ({confidence} confidence)"
                ).bold = True

                projections = []
                for label, key in (("6 months", "projection_6mo"), ("12 months", "projection_12mo")):
                    projection = trajectory.get(key) or {}
                    if projection.get("value") is not None:
                        projections.append(
                            f"{label}: {projection['value']} {unit}".strip()
                        )
                if projections:
                    self._doc.add_paragraph(
                        "    Mathematical projection: " + "; ".join(projections)
                    )

                for warning in trajectory.get("warnings", [])[:3]:
                    message = warning.get("message") if isinstance(warning, dict) else str(warning)
                    if message:
                        self._doc.add_paragraph(f"    Watch point: {message}")
        self._add_deep_insight_sources(snapshot)

    def _add_deep_insight_sources(self, snapshot):
        """Add compact record-level provenance for an insight snapshot."""
        if not snapshot.provenance:
            self._doc.add_paragraph("Sources: No record-level provenance available.")
            return

        citations = [
            self._format_provenance(provenance)
            for provenance in snapshot.provenance[:8]
        ]
        suffix = "" if len(snapshot.provenance) <= 8 else (
            f"; plus {len(snapshot.provenance) - 8} additional source locations"
        )
        self._doc.add_paragraph("Sources: " + "; ".join(citations) + suffix)

    # ── Section 9: Questions for Doctor ───────────────────────

    def _section_9_questions(self, analysis: AnalysisResults):
        """Generated questions to discuss with providers."""
        self._doc.add_heading("9. Questions for Your Doctor", level=1)

        self._doc.add_paragraph(
            "Based on the analysis of your medical records, these questions "
            "may be worth discussing at your next appointment:"
        )

        questions = [
            q.question if isinstance(q, DoctorQuestion) else q
            for q in analysis.questions_for_doctor
        ]

        # Add questions from cross-disciplinary connections
        for conn in analysis.cross_disciplinary:
            if conn.question_for_doctor and conn.question_for_doctor not in questions:
                questions.append(conn.question_for_doctor)

        # Add questions from flags
        for flag in analysis.flags:
            if flag.question_for_doctor and flag.question_for_doctor not in questions:
                questions.append(flag.question_for_doctor)

        if questions:
            for i, question in enumerate(questions, 1):
                p = self._doc.add_paragraph()
                p.add_run(f"{i}. ").bold = True
                p.add_run(question)
        else:
            self._doc.add_paragraph(
                "No specific questions were generated. Your records appear "
                "well-documented and consistent."
            )

    # ── Section 10: Disclaimer & Sources ──────────────────────

    def _section_10_disclaimer(self, profile: PatientProfile,
                                redaction_summary: list = None,
                                file_count: int = 0):
        """Disclaimer, methodology, PII audit, and citations."""
        self._doc.add_heading("10. Disclaimer, Sources & Methods", level=1)

        # Disclaimer
        self._doc.add_heading("Disclaimer", level=2)
        self._doc.add_paragraph(
            "This report was generated by an AI-powered analysis system. "
            "It is NOT a medical diagnosis, medical advice, or a substitute "
            "for professional medical care. All findings should be reviewed "
            "and validated by a qualified healthcare provider before any "
            "clinical decisions are made."
        )
        self._doc.add_paragraph(
            "The AI models used in this analysis may produce inaccurate or "
            "incomplete results. Drug interactions, adverse events, and "
            "cross-disciplinary connections are flagged for discussion — "
            "they are not confirmed diagnoses or contraindications."
        )

        # Methodology
        self._doc.add_heading("Methodology", level=2)
        self._doc.add_paragraph(
            "This report was generated using a 6-pass analysis pipeline:"
        )
        methods = [
            "Pass 0: File classification, OCR (Apple Vision/Tesseract), deduplication",
            "Pass 1a: MedGemma 27B text extraction (local, on-device)",
            "Pass 1b: MedGemma 4B medical image analysis (local, on-device)",
            "Pass 1c: MONAI clinical detection models (local, on-device)",
            "Pass 1.5: PII redaction (Microsoft Presidio)",
            "Pass 2: Gemini 3 Flash gap-filling (cloud, PII-redacted)",
            "Pass 3: Gemini 3 Flash pattern detection and cross-disciplinary analysis (cloud, PII-redacted)",
            "Pass 4: Gemini 3 Flash literature synthesis (cloud, PII-redacted)",
            "Pass 5: Clinical validation (OpenFDA, RxNorm, PubMed, and the app's own list of genes and medicines)",
            "Pass 6: Report generation",
        ]
        for method in methods:
            self._doc.add_paragraph(method, style="List Bullet")

        # Processing stats
        self._doc.add_heading("Processing Summary", level=2)
        table = self._doc.add_table(rows=0, cols=2)
        table.style = "Light Grid Accent 1"

        listed_count = sum(not lab_has_result(lab) for lab in profile.clinical_timeline.labs)
        stats = [
            ("Documents Processed", str(file_count or len(profile.processed_files))),
            ("Report Generated", datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("Pipeline Version", profile.pipeline_version),
            ("Medications Found", str(len(profile.clinical_timeline.medications))),
            ("Lab Results Found", str(sum(map(lab_has_result, profile.clinical_timeline.labs)))),
            *([("Tests Listed Without a Result", str(listed_count))] if listed_count else []),
            ("Diagnoses Found", str(len(profile.clinical_timeline.diagnoses))),
            ("Imaging Studies", str(len(profile.clinical_timeline.imaging))),
            ("Genetic Variants", str(len(profile.clinical_timeline.genetics))),
            ("Drug Interactions Flagged", str(len(profile.analysis.drug_interactions))),
            ("Clinical Flags", str(len(profile.analysis.flags))),
            ("Cross-Disciplinary Connections", str(len(profile.analysis.cross_disciplinary))),
            ("Literature Citations", str(len(profile.analysis.literature))),
        ]

        for label, value in stats:
            row = table.add_row()
            row.cells[0].text = label
            row.cells[1].text = value

        # PII Redaction audit
        if redaction_summary:
            self._doc.add_heading("Privacy Protection (PII Redaction)", level=2)
            self._doc.add_paragraph(
                "All patient-identifying information was removed before any "
                "data was sent to cloud services. The following PII types were detected "
                "and redacted:"
            )
            table = self._doc.add_table(rows=1, cols=2)
            table.style = "Light Grid Accent 1"
            headers = table.rows[0].cells
            headers[0].text = "PII Type"
            headers[1].text = "Redactions"

            for entry in redaction_summary:
                row = table.add_row()
                row.cells[0].text = entry.get("original_type", "Unknown")
                row.cells[1].text = str(entry.get("count", 0))

        # Literature citations
        if profile.analysis.literature:
            self._doc.add_heading("Literature Citations", level=2)
            for i, citation in enumerate(profile.analysis.literature, 1):
                ref = f"{i}. {citation.title}"
                if citation.authors:
                    ref = f"{i}. {citation.authors}. {citation.title}"
                if citation.journal and citation.year:
                    ref += f". {citation.journal}, {citation.year}"
                if citation.doi:
                    ref += f". DOI: {citation.doi}"
                if citation.pubmed_id:
                    ref += f". PMID: {citation.pubmed_id}"
                self._doc.add_paragraph(ref)

    # ── Helpers ───────────────────────────────────────────────

    @staticmethod
    def _format_provenance(provenance) -> str:
        """Format a Provenance object as a readable citation."""
        if provenance is None:
            return "Unknown source"

        parts = []
        if provenance.source_file:
            parts.append(provenance.source_file)
        if provenance.source_page is not None:
            parts.append(f"p.{provenance.source_page}")
        if provenance.extraction_model:
            parts.append(provenance.extraction_model)
        return ", ".join(parts) if parts else "Unknown source"

    @staticmethod
    def _severity_icon(severity: AlertSeverity) -> str:
        """Map severity to a text indicator for Word docs."""
        mapping = {
            AlertSeverity.CRITICAL: "[CRITICAL]",
            AlertSeverity.HIGH: "[HIGH]",
            AlertSeverity.MODERATE: "[MODERATE]",
            AlertSeverity.LOW: "[LOW]",
            AlertSeverity.INFO: "[INFO]",
        }
        return mapping.get(severity, "[—]")
