"""
Clinical Intelligence Hub — Passes 3-4: Deep Research

Pass 3: Pattern Detection & Cross-Disciplinary Analysis
  - Cross-provider contradictions
  - Drug-drug / drug-gene interactions
  - Screening gaps per guidelines
  - Imaging change tracking
  - 29-specialty cross-disciplinary search
  - 7 adjacent domain analysis

Pass 4: Literature Search
  - The model lists studies, guidelines and pharmacogenomic evidence from memory
  - Each one is looked up in PubMed, and only papers PubMed has are kept

Model: gemini-3-flash-preview

This module keeps the two-pass research workflow but uses the standard Flash
model rather than the separately billed managed Deep Research agent.
"""

import json
import logging
import re
from typing import Optional

from src.models import (
    AlertSeverity,
    ClinicalFlag,
    CrossDisciplinaryConnection,
    FindingCategory,
    LiteratureCitation,
)
from src.analysis.gemini_config import (
    GEMINI_MODEL_ID,
    create_client,
    generate_content,
)
from src.validation.pubmed import PubMedClient

logger = logging.getLogger("CIH-DeepResearch")

# Backward-compatible names; every paid generation uses the same Flash model.
DEEP_RESEARCH_MODEL = GEMINI_MODEL_ID
FALLBACK_MODEL = GEMINI_MODEL_ID


class DeepResearch:
    """
    Passes 3-4: Deep Research for pattern detection and literature search.

    Uses Gemini Deep Research for comprehensive medical analysis,
    falling back to standard Gemini 3.1 Pro if Deep Research is unavailable.
    """

    def __init__(self, api_key: str):
        self._api_key = api_key
        self._client = None
        self._pubmed = PubMedClient()
        self._setup_client()

    def analyze(self, profile_summary: str,
                cross_disciplinary_queries: list[dict]) -> dict:
        """
        Run Pass 3 (patterns) and Pass 4 (literature) analysis.

        Args:
            profile_summary: PII-redacted patient profile summary
            cross_disciplinary_queries: Queries from CrossDisciplinaryEngine

        Returns:
            dict with:
              - flags: list of ClinicalFlag
              - connections: list of CrossDisciplinaryConnection
              - literature: list of LiteratureCitation
              - questions: list of str (questions for doctor)
        """
        results = {
            "flags": [],
            "connections": [],
            "literature": [],
            "questions": [],
        }

        if not self._client:
            logger.error("Gemini client not initialized")
            return results

        # Pass 3: Pattern Detection & Cross-Disciplinary
        logger.info("Pass 3: Running cross-disciplinary pattern analysis...")
        pass3_results = self._run_pass3(profile_summary, cross_disciplinary_queries)
        if pass3_results:
            results["flags"].extend(pass3_results.get("flags", []))
            results["connections"].extend(pass3_results.get("connections", []))
            results["questions"].extend(pass3_results.get("questions", []))

        # Pass 4: Literature Search
        logger.info("Pass 4: Running literature search...")
        pass4_results = self._run_pass4(profile_summary, results["connections"])
        if pass4_results:
            results["literature"].extend(pass4_results.get("literature", []))
            # Literature may generate additional questions
            results["questions"].extend(pass4_results.get("questions", []))

        logger.info(
            f"Deep Research complete: {len(results['flags'])} flags, "
            f"{len(results['connections'])} connections, "
            f"{len(results['literature'])} citations, "
            f"{len(results['questions'])} questions for doctor"
        )
        return results

    # ── Pass 3: Pattern Detection ───────────────────────────

    def _run_pass3(self, profile_summary: str,
                   queries: list[dict]) -> Optional[dict]:
        """
        Pass 3: Cross-disciplinary pattern detection.

        This is the core analytical pass — finds connections between
        conditions, labs, medications, and genetics across specialties.
        """
        from src.analysis.cross_disciplinary import CrossDisciplinaryEngine

        engine = CrossDisciplinaryEngine()
        prompt = engine.get_deep_research_prompt(queries, profile_summary)

        try:
            response = generate_content(
                self._client,
                prompt,
                temperature=0.2,
                max_output_tokens=16384,
                response_mime_type="application/json",
            )

            raw_findings = json.loads(response.text)
            return self._parse_pass3_results(raw_findings)

        except json.JSONDecodeError as e:
            logger.warning(
                "Pass 3 returned invalid JSON (error_type=%s)",
                type(e).__name__,
            )
            return None
        except Exception as e:
            logger.error(
                "Pass 3 analysis failed (error_type=%s)",
                type(e).__name__,
            )
            return None

    def _parse_pass3_results(self, findings: list | dict) -> dict:
        """Parse Pass 3 raw JSON into structured results."""
        results = {"flags": [], "connections": [], "questions": []}

        # Handle both list and dict responses
        if isinstance(findings, dict):
            findings = findings.get("findings", [findings])

        for finding in findings:
            if not isinstance(finding, dict):
                continue

            # Create CrossDisciplinaryConnection
            specialties = finding.get("specialties", [])
            connection = finding.get("connection", "")
            evidence = finding.get("evidence", "")
            significance = finding.get("significance", "moderate")
            question = finding.get("question_for_doctor", "")

            if connection:
                severity = self._map_significance(significance)

                results["connections"].append(CrossDisciplinaryConnection(
                    title=connection[:200] if len(connection) > 200 else connection,
                    description=str(evidence),
                    specialties=specialties if isinstance(specialties, list) else [str(specialties)],
                    patient_data_points=[str(evidence)],
                    severity=severity,
                    question_for_doctor=question or None,
                ))

                # Also create a ClinicalFlag for high/critical findings
                if severity in (AlertSeverity.CRITICAL, AlertSeverity.HIGH):
                    results["flags"].append(ClinicalFlag(
                        category=FindingCategory.CROSS_DISCIPLINARY,
                        severity=severity,
                        title=connection[:100],
                        description=str(evidence),
                        specialties_involved=specialties if isinstance(specialties, list) else [],
                        question_for_doctor=question or None,
                        source_pass="pass_3_deep_research",
                    ))

            if question:
                results["questions"].append(question)

        return results

    # ── Pass 4: Literature Search ───────────────────────────

    def _run_pass4(self, profile_summary: str,
                   connections: list) -> Optional[dict]:
        """
        Pass 4: Literature search for evidence supporting findings.
        """
        # Build literature search prompt from connections
        connection_summaries = []
        for conn in connections[:10]:  # Limit to top 10
            title = conn.title if hasattr(conn, 'title') else str(conn)
            connection_summaries.append(f"- {title}")

        connections_text = "\n".join(connection_summaries) if connection_summaries else "No specific connections to validate."

        prompt = f"""You are a medical literature researcher. Search for published
evidence supporting or refuting the following clinical connections
found in a patient's profile.

PATIENT CONTEXT (PII-redacted):
{profile_summary}

CONNECTIONS TO VALIDATE:
{connections_text}

For each connection, find:
1. Published studies (prioritize meta-analyses, RCTs, systematic reviews)
2. Clinical guideline recommendations
3. Pharmacogenomic evidence if applicable

For each citation, provide:
- title: Full paper title
- authors: First author et al.
- journal: Journal name
- year: Publication year
- doi: DOI if available
- relevance_summary: 1-2 sentences on how this relates to the patient
- connection_title: the exact text of the listed connection this citation supports

Also generate any additional questions the patient should ask their doctor
based on the literature findings.

Output as JSON with:
  "literature": [array of citation objects],
  "questions": [array of question strings]"""

        try:
            response = generate_content(
                self._client,
                prompt,
                temperature=0.1,
                max_output_tokens=8192,
                response_mime_type="application/json",
            )

            raw = json.loads(response.text)
            return self._parse_pass4_results(raw, connections)

        except json.JSONDecodeError as e:
            logger.warning(
                "Pass 4 returned invalid JSON (error_type=%s)",
                type(e).__name__,
            )
            return None
        except Exception as e:
            logger.error(
                "Pass 4 literature search failed (error_type=%s)",
                type(e).__name__,
            )
            return None

    def _parse_pass4_results(self, raw: dict, connections: list | None = None) -> dict:
        """Parse Pass 4 raw JSON into LiteratureCitation models, for papers PubMed has.

        Citations that name a connection_title also attach to that
        connection's supporting_literature, so evidence travels with the
        finding into the report instead of dying in the flat list.
        """
        results = {"literature": [], "questions": []}
        connections = connections or []

        for cite, citation in self._found_in_pubmed(raw.get("literature", [])):
            results["literature"].append(citation)

            target = self._match_connection(
                cite.get("connection_title", ""), connections
            )
            if target is not None:
                target.supporting_literature.append(citation)

        results["questions"] = [
            q for q in raw.get("questions", []) if isinstance(q, str)
        ]

        return results

    def _found_in_pubmed(self, cites: list) -> list[tuple[dict, LiteratureCitation]]:
        """The listed papers PubMed has, each with PubMed's own details.

        A model can make a paper up, so any that PubMed does not confirm is dropped.
        Once PubMed stops answering, so are the rest.
        """
        found = []
        for cite in cites:
            if not isinstance(cite, dict) or not isinstance(cite.get("title"), str):
                continue
            try:
                paper = self._pubmed.find_paper(cite["title"], cite.get("year"), cite.get("doi"))
            except Exception as e:
                logger.warning("PubMed is not answering (error_type=%s)", type(e).__name__)
                break
            if paper:
                note = cite.get("relevance_summary")
                paper.relevance_summary = note if isinstance(note, str) else None
                found.append((cite, paper))

        logger.info("Pass 4: %d of %d listed papers found in PubMed", len(found), len(cites))
        return found

    @staticmethod
    def _normalize_connection_title(text) -> str:
        text = re.sub(r"\([^)]*\)", " ", str(text or ""))
        return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()

    def _match_connection(self, connection_title: str, connections: list):
        """Fuzzy-match a Pass 4 connection_title back to its connection."""
        wanted = self._normalize_connection_title(connection_title)
        if len(wanted) < 8:
            return None
        for conn in connections:
            have = self._normalize_connection_title(getattr(conn, "title", ""))
            if not have:
                continue
            if have == wanted or wanted in have or have in wanted:
                return conn
        return None

    # ── Setup ───────────────────────────────────────────────

    def _setup_client(self):
        """Initialize the Gemini 3 Flash client."""
        try:
            self._client = create_client(self._api_key)
            logger.info("Research model initialized: %s", GEMINI_MODEL_ID)

        except ImportError:
            logger.error(
                "google-genai not installed. Run: pip install google-genai"
            )
        except Exception as e:
            logger.error(
                "Failed to initialize Gemini (error_type=%s)",
                type(e).__name__,
            )

    # ── Helpers ─────────────────────────────────────────────

    @staticmethod
    def _map_significance(significance: str) -> AlertSeverity:
        """Map text significance to AlertSeverity enum."""
        sig_lower = str(significance).lower()
        if sig_lower == "critical":
            return AlertSeverity.CRITICAL
        elif sig_lower == "high":
            return AlertSeverity.HIGH
        elif sig_lower == "moderate":
            return AlertSeverity.MODERATE
        elif sig_lower == "low":
            return AlertSeverity.LOW
        return AlertSeverity.INFO
