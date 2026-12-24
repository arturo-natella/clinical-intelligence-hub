"""
Clinical Intelligence Hub — PubMed Monitoring (v2.0)

Checks for new publications relevant to the patient's conditions,
medications, genetic variants, and tracked symptoms.

Uses NCBI E-utilities (free, 3 req/sec without API key, 10/sec with key).

v2.0 additions:
  - Symptom-based queries from the symptom log
  - Medication combination queries (polypharmacy interaction research)
  - Expanded genetic variant queries (all variants, not just "actionable")
  - Gemini relevance scoring to filter noise
  - Dict-based input for vault compatibility
"""

import json
import logging
from collections.abc import Callable
from datetime import date, timedelta
from itertools import combinations
from typing import NamedTuple

from src.analysis.gemini_config import create_client, generate_content
from src.models import AlertSeverity, MonitoringAlert, PatientProfile
from src.monitoring.api_monitors import as_recorded
from src.monitoring.search_terms import SearchTerms
from src.privacy import redactor

logger = logging.getLogger("CIH-Monitor-PubMed")


# ── Query Category Tags ──────────────────────────────────

CATEGORY_SYMPTOM = "symptom_research"
CATEGORY_MED_SAFETY = "medication_safety"
CATEGORY_MED_COMBO = "medication_combination"
CATEGORY_DIAGNOSIS = "diagnosis_treatment"
CATEGORY_GENETICS = "genetic_variant"

# Someone is waiting at "Sweep Now". After this long the articles are shown unscored.
SCORING_SECONDS = 60


class _Entry(NamedTuple):
    """A condition, medicine, symptom or gene from the profile."""
    typed: str  # for the page, the database and the report, which stay on this Mac
    cleaned: str  # for PubMed and Gemini


def _reasons(sentence: Callable[..., str], *entries: _Entry) -> dict[str, str]:
    """Why a search matters: for the page, and for Gemini."""
    return {
        "relevance": sentence(*(entry.typed for entry in entries)),
        "relevance_context": sentence(*(entry.cleaned for entry in entries)),
    }


class PubMedMonitor:
    """Monitors PubMed for new relevant publications.

    Builds targeted queries across 5 categories:
      1. Symptom research — new findings for tracked symptoms
      2. Medication safety — adverse reactions for active meds
      3. Medication combinations — interaction studies for drug pairs
      4. Diagnosis treatment — clinical trials and reviews for conditions
      5. Genetic variants — pharmacogenomic updates for all known variants
    """

    def __init__(self, api_key: str = None, gemini_api_key: str = None,
                 search_terms: SearchTerms = None):
        self._api_key = api_key
        self._gemini_api_key = gemini_api_key
        self._search_terms = search_terms or SearchTerms()
        self._search_term = self._search_terms.clean
        self.not_searched = self._search_terms.not_searched
        self.failed = self._search_terms.failed
        self._contexts: dict[str, str] = {}  # what Gemini is told about each alert, by its id

    # ── Public API ──────────────────────────────────────────

    def check(self, profile: PatientProfile,
              days_back: int = 7) -> list[MonitoringAlert]:
        """Legacy interface: check using PatientProfile model."""
        alerts = []
        queries = self._build_queries(profile)
        return self._execute_queries(queries, days_back)

    def check_from_dict(self, profile_data: dict,
                        days_back: int = 30) -> list[MonitoringAlert]:
        """
        v2.0 interface: check using raw profile_data dict from vault.

        Supports symptom-based queries, medication combos, and expanded
        genetic queries. Optionally scores results with Gemini.

        Args:
            profile_data: The patient profile dict from the vault
            days_back: How many days back to search (default 30 for sweeps)

        Returns:
            List of monitoring alerts, optionally ranked by relevance
        """
        queries = self._build_queries_from_dict(profile_data)
        alerts = self._execute_queries(queries, days_back)

        # Score with Gemini if available
        if self._gemini_api_key and alerts:
            alerts = self._score_relevance(alerts, profile_data)

        return alerts

    # ── Query Execution ────────────────────────────────────

    def _execute_queries(self, queries: list[dict],
                         days_back: int) -> list[MonitoringAlert]:
        """Execute a batch of PubMed queries and return alerts."""
        if not queries:
            return []

        try:
            from src.validation.pubmed import PubMedClient
            client = PubMedClient(api_key=self._api_key)
        except Exception as e:
            self._search_terms.failed["PubMed"] += len(queries)
            logger.error("PubMed client init failed (error_type=%s)", type(e).__name__)
            return []

        # Date filter
        end_date = date.today()
        start_date = end_date - timedelta(days=days_back)
        date_filter = (
            f' AND ("{start_date.strftime("%Y/%m/%d")}"'
            f'[Date - Publication] : "{end_date.strftime("%Y/%m/%d")}"'
            f'[Date - Publication])'
        )

        alerts = []
        seen_titles = set()  # deduplicate across queries

        for query_info in queries:
            try:
                full_query = query_info["query"] + date_filter
                citations = client.search(full_query, max_results=3)

                for cit in citations:
                    # Skip duplicates
                    title_key = (cit.title or "").lower().strip()
                    if title_key in seen_titles:
                        continue
                    seen_titles.add(title_key)

                    alert = MonitoringAlert(
                        source="PubMed",
                        title=cit.title or "New publication",
                        description=(
                            f"New study: \"{cit.title}\" "
                            f"({cit.authors or 'Unknown'}, {cit.year}). "
                            f"Published in {cit.journal or 'Unknown journal'}."
                        ),
                        # Half an emoji, as in an entry that was cut short, can't be saved
                        relevance_explanation=(
                            query_info["relevance"].encode(errors="ignore").decode()
                        ),
                        severity=query_info.get("severity", AlertSeverity.LOW),
                        url=(
                            f"https://pubmed.ncbi.nlm.nih.gov/{cit.pubmed_id}/"
                            if cit.pubmed_id else None
                        ),
                        finding_id=cit.pubmed_id,
                        state="",  # The journal is added, or the title corrected, days later
                    )
                    self._contexts[alert.alert_id] = query_info.get("relevance_context", "")
                    alerts.append(alert)

            except Exception as e:
                self._search_terms.failed["PubMed"] += 1
                logger.debug("PubMed query failed (error_type=%s)", type(e).__name__)

        self._search_terms.failed["PubMed"] += client.failed
        logger.info("PubMed monitor found %d alerts from %d queries",
                     len(alerts), len(queries))
        return alerts

    # ── What May Leave This Mac ────────────────────────────

    def _entry(self, typed: str) -> _Entry:
        return _Entry(typed, self._search_term(typed))

    # ── Query Builders ─────────────────────────────────────

    def _build_queries(self, profile: PatientProfile) -> list[dict]:
        """Build queries from PatientProfile (legacy v1 interface)."""
        queries = []
        timeline = profile.clinical_timeline

        if not timeline:
            return []

        # Medication safety
        for med in (timeline.medications or []):
            status_val = getattr(med.status, "value", str(med.status)).lower()
            if med.status and status_val in ("active", "prn"):
                med_name = self._search_term(med.name)
                if not med_name:
                    continue
                queries.append({
                    "query": (
                        f'"{med_name}"[MeSH Terms] AND '
                        f'("drug-related side effects and adverse reactions"[MeSH] '
                        f'OR "safety"[Title])'
                    ),
                    "relevance": f"Patient is currently taking {med.name}.",
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_MED_SAFETY,
                })

        # Diagnosis treatment
        for dx in (timeline.diagnoses or []):
            if dx.status and dx.status.lower() in ("active", "chronic"):
                dx_name = self._search_term(dx.name)
                if not dx_name:
                    continue
                queries.append({
                    "query": (
                        f'"{dx_name}"[MeSH Terms] AND '
                        f'("therapy"[Subheading] OR "treatment"[Title]) AND '
                        f'(clinical trial[pt] OR meta-analysis[pt])'
                    ),
                    "relevance": f"Patient has active diagnosis: {dx.name}.",
                    "severity": AlertSeverity.LOW,
                    "category": CATEGORY_DIAGNOSIS,
                })

        # Genetic variants
        for variant in (timeline.genetics or []):
            if variant.clinical_significance and "actionable" in variant.clinical_significance.lower():
                gene = self._search_term(variant.gene)
                if not gene:
                    continue
                stored = as_recorded(
                    variant.gene, variant.variant, "variant", details=[variant.phenotype]
                )
                queries.append({
                    "query": (
                        f'"{gene}"[Title] AND '
                        f'"pharmacogenomics"[MeSH Terms]'
                    ),
                    "relevance": f"Patient has {stored}.",
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_GENETICS,
                })

        logger.info("Built %d PubMed queries, %d entries not searched",
                    len(queries), len(self.not_searched))
        return queries

    def _build_queries_from_dict(self, profile_data: dict) -> list[dict]:
        """
        Build expanded queries from raw profile_data dict.

        Generates 5 categories of queries:
          1. Symptom research
          2. Medication safety
          3. Medication combinations (pairs)
          4. Diagnosis treatment advances
          5. Genetic variant updates
        """
        queries = []
        timeline = profile_data.get("clinical_timeline", {})

        # ── 1. Symptom-based queries ──────────────────────
        symptoms = timeline.get("symptoms", [])
        for symptom in symptoms:
            name = symptom.get("symptom_name", "")
            if not name:
                continue

            episodes = symptom.get("episodes", [])
            episode_count = len(episodes)

            # Only search for symptoms with enough data to be meaningful
            if episode_count < 2:
                continue

            tracked = self._entry(name)
            if not tracked.cleaned:
                continue

            # Core symptom research
            queries.append({
                "query": (
                    f'"{tracked.cleaned}"[Title/Abstract] AND '
                    f'("etiology"[Subheading] OR "pathophysiology"[MeSH] '
                    f'OR "diagnosis"[Subheading]) AND '
                    f'(review[pt] OR systematic review[pt])'
                ),
                **_reasons(
                    lambda name: f"Patient tracks {name} ({episode_count} episodes logged). "
                    f"Searching for recent research on causes and diagnosis.",
                    tracked,
                ),
                "severity": AlertSeverity.LOW,
                "category": CATEGORY_SYMPTOM,
            })

            # If the symptom has counter-evidence, search for that too
            counters = symptom.get("counter_definitions", [])
            for counter in counters:
                archived = counter.get("archived", False)
                claim = self._entry("" if archived else counter.get("doctor_claim", ""))
                if claim.cleaned:
                    queries.append({
                        "query": (
                            f'"{tracked.cleaned}"[Title/Abstract] AND '
                            f'"{claim.cleaned}"[Title/Abstract] AND '
                            f'("risk factors"[MeSH] OR "causality"[MeSH])'
                        ),
                        **_reasons(
                            lambda name, claim: f"Doctor attributes {name} to {claim}. "
                            f"Searching for evidence on this association.",
                            tracked, claim,
                        ),
                        "severity": AlertSeverity.LOW,
                        "category": CATEGORY_SYMPTOM,
                    })

        # ── 2. Medication safety queries ──────────────────
        active_meds = []
        for med in timeline.get("medications", []):
            status = med.get("status", "")
            if isinstance(status, dict):
                status = status.get("value", "")
            status = str(status).lower()
            if status in ("active", "prn", "current"):
                entry = self._entry(med.get("name", ""))
                if entry.cleaned:
                    active_meds.append(entry)
                    queries.append({
                        "query": (
                            f'"{entry.cleaned}"[MeSH Terms] AND '
                            f'("drug-related side effects and adverse reactions"[MeSH] '
                            f'OR "safety"[Title])'
                        ),
                        **_reasons(lambda med: f"Patient is currently taking {med}.", entry),
                        "severity": AlertSeverity.MODERATE,
                        "category": CATEGORY_MED_SAFETY,
                    })

        # ── 3. Medication combination queries ─────────────
        # Search for interaction research between pairs of active meds
        if len(active_meds) >= 2:
            # Limit to first 5 meds to avoid query explosion
            med_subset = active_meds[:5]
            for drug_a, drug_b in combinations(med_subset, 2):
                queries.append({
                    "query": (
                        f'"{drug_a.cleaned}"[MeSH Terms] AND "{drug_b.cleaned}"[MeSH Terms] '
                        f'AND ("drug interactions"[MeSH Terms] '
                        f'OR "polypharmacy"[MeSH Terms])'
                    ),
                    **_reasons(
                        lambda drug_a, drug_b: f"Patient takes both {drug_a} and {drug_b}. "
                        f"Searching for interaction studies.",
                        drug_a, drug_b,
                    ),
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_MED_COMBO,
                })

        # Also search for medication + condition combos
        diagnoses = timeline.get("diagnoses", [])
        active_dx = []
        for dx in diagnoses:
            dx_status = str(dx.get("status", "")).lower()
            if dx_status in ("active", "chronic"):
                entry = self._entry(dx.get("name", ""))
                if entry.cleaned:
                    active_dx.append(entry)

        # For each active med × active condition (limit combos)
        for med in active_meds[:3]:
            for dx in active_dx[:3]:
                queries.append({
                    "query": (
                        f'"{med.cleaned}"[MeSH Terms] AND '
                        f'"{dx.cleaned}"[MeSH Terms] AND '
                        f'("efficacy"[Title/Abstract] OR "outcome"[Title/Abstract]) '
                        f'AND (clinical trial[pt] OR meta-analysis[pt])'
                    ),
                    **_reasons(
                        lambda med, dx: f"Patient takes {med} for {dx}. "
                        f"Searching for treatment efficacy updates.",
                        med, dx,
                    ),
                    "severity": AlertSeverity.LOW,
                    "category": CATEGORY_MED_COMBO,
                })

        # ── 4. Diagnosis treatment queries ────────────────
        for dx in active_dx:
            queries.append({
                "query": (
                    f'"{dx.cleaned}"[MeSH Terms] AND '
                    f'("therapy"[Subheading] OR "treatment"[Title]) AND '
                    f'(clinical trial[pt] OR meta-analysis[pt])'
                ),
                **_reasons(lambda dx: f"Patient has active diagnosis: {dx}.", dx),
                "severity": AlertSeverity.LOW,
                "category": CATEGORY_DIAGNOSIS,
            })

        # ── 5. Genetic variant queries (expanded) ─────────
        genetics = timeline.get("genetics", [])
        for variant in genetics:
            gene = self._entry(variant.get("gene", ""))
            variant_name = variant.get("variant", "")
            phenotype = variant.get("phenotype", "")

            if not gene.cleaned:
                continue

            # Pharmacogenomic research (all variants, not just actionable)
            queries.append({
                "query": (
                    f'"{gene.cleaned}"[Title] AND '
                    f'("pharmacogenomics"[MeSH Terms] OR '
                    f'"pharmacogenetics"[MeSH Terms])'
                ),
                **_reasons(
                    lambda gene: f"Patient has {gene} variant"
                    f"{' (' + variant_name + ')' if variant_name else ''}"
                    f"{' — ' + phenotype if phenotype else ''}.",
                    gene,
                ),
                "severity": AlertSeverity.MODERATE,
                "category": CATEGORY_GENETICS,
            })

            # If we have the specific allele, search for that too
            allele = self._entry(variant_name if "*" in (variant_name or "") else "")
            if allele.cleaned:
                queries.append({
                    "query": (
                        f'"{gene.cleaned}"[Title] AND "{allele.cleaned}"[Title/Abstract]'
                    ),
                    **_reasons(
                        lambda gene, allele: f"Searching for research on specific allele "
                        f"{gene} {allele}.",
                        gene, allele,
                    ),
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_GENETICS,
                })

            # Gene × active medications
            for med in active_meds[:5]:
                queries.append({
                    "query": (
                        f'"{gene.cleaned}"[Title/Abstract] AND '
                        f'"{med.cleaned}"[MeSH Terms] AND '
                        f'"pharmacogenomics"[MeSH Terms]'
                    ),
                    **_reasons(
                        lambda gene, med: f"Patient has {gene} variant and takes {med}. "
                        f"Searching for gene-drug interaction updates.",
                        gene, med,
                    ),
                    "severity": AlertSeverity.HIGH,
                    "category": CATEGORY_GENETICS,
                })

        logger.info("Built %d PubMed queries across 5 categories, %d entries not searched",
                    len(queries), len(self.not_searched))
        return queries

    # ── Gemini Relevance Scoring ───────────────────────────

    def _score_relevance(self, alerts: list[MonitoringAlert],
                         profile_data: dict) -> list[MonitoringAlert]:
        """
        Use Gemini to score alert relevance and filter noise.

        Each alert is scored 0.0-1.0 for clinical relevance to the
        specific patient. Alerts below 0.3 are dropped.

        Falls back to returning all alerts if Gemini is unavailable, or if
        the patient's details can't be redacted first.
        """
        try:
            scored = self._gemini_score(alerts, profile_data)
            # Filter out low-relevance noise
            filtered = [a for a in scored if a.get("score", 1.0) >= 0.3]
            # Sort by score descending
            filtered.sort(key=lambda x: x.get("score", 0), reverse=True)
            return [a["alert"] for a in filtered]
        except Exception as e:
            logger.warning(
                "Gemini relevance scoring failed; returning unscored results "
                "(error_type=%s)",
                type(e).__name__,
            )
            return alerts

    def _gemini_score(self, alerts: list[MonitoringAlert],
                      profile_data: dict) -> list[dict]:
        """Call Gemini to score alert relevance, without saying who the patient is."""
        if not self._search_terms.finds_names:
            raise RuntimeError("Presidio is required before Gemini relevance scoring")

        # Build a concise patient summary for context
        summary = redactor.redact_for_cloud(
            self._build_patient_summary(profile_data), "pubmed_relevance"
        )

        # Build alert summaries. Redact before json.dumps: it writes Muñoz as
        # Mu\u00f1oz, which the redactor would not recognize as a name.
        alert_items = []
        for i, alert in enumerate(alerts):
            alert_items.append({
                "index": i,
                "title": alert.title,
                "relevance_context": redactor.redact_for_cloud(
                    self._contexts[alert.alert_id], "pubmed_relevance"
                ),
            })

        prompt = (
            "You are a clinical relevance assessor. Score each PubMed article "
            "for relevance to this specific patient (0.0 = irrelevant, "
            "1.0 = highly relevant).\n\n"
            f"PATIENT SUMMARY:\n{summary}\n\n"
            f"ARTICLES TO SCORE:\n{json.dumps(alert_items, indent=2)}\n\n"
            "Return ONLY a JSON array of objects with 'index' and 'score' "
            "fields. No explanation needed."
        )

        response = generate_content(
            create_client(self._gemini_api_key),
            prompt,
            temperature=0.1,
            max_output_tokens=8192,  # this model's thinking counts toward it
            response_mime_type="application/json",
            timeout_seconds=SCORING_SECONDS,
        )

        # Parse the JSON response — strip markdown fences if present
        text = response.text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        scores = json.loads(text)
        score_map = {s["index"]: s["score"] for s in scores}

        results = []
        for i, alert in enumerate(alerts):
            score = score_map.get(i, 0.5)
            # The redactor takes some drug names for people's names. A low score then
            # only means that Gemini couldn't see why the article matters.
            if alert_items[i]["relevance_context"] != self._contexts[alert.alert_id]:
                score = max(score, 0.5)
            results.append({
                "alert": alert,
                "score": score,
            })

        return results

    def _build_patient_summary(self, profile_data: dict) -> str:
        """Build a concise patient summary for Gemini context."""
        parts = []
        timeline = profile_data.get("clinical_timeline", {})

        # Demographics
        demo = profile_data.get("demographics", {})
        if demo:
            age = demo.get("age", "")
            sex = demo.get("sex", "")
            if age or sex:
                parts.append(f"Demographics: {sex} {age}")

        # Diagnoses
        dx_names = []
        for dx in timeline.get("diagnoses", []):
            status = str(dx.get("status", "")).lower()
            if status in ("active", "chronic") and (name := self._search_term(dx.get("name"))):
                dx_names.append(name)
        if dx_names:
            parts.append(f"Active diagnoses: {', '.join(dx_names)}")

        # Medications
        med_names = []
        for med in timeline.get("medications", []):
            status = str(med.get("status", "")).lower()
            if status in ("active", "prn", "current") and (
                name := self._search_term(med.get("name"))
            ):
                med_names.append(name)
        if med_names:
            parts.append(f"Active medications: {', '.join(med_names)}")

        # Symptoms
        symptom_names = []
        for sym in timeline.get("symptoms", []):
            name = self._search_term(sym.get("symptom_name"))
            count = len(sym.get("episodes", []))
            if name:
                symptom_names.append(f"{name} ({count} episodes)")
        if symptom_names:
            parts.append(f"Tracked symptoms: {', '.join(symptom_names)}")

        # Genetics
        gene_info = []
        for g in timeline.get("genetics", []):
            gene = self._search_term(g.get("gene"))
            phenotype = g.get("phenotype", "")
            if gene:
                gene_info.append(f"{gene} ({phenotype})" if phenotype else gene)
        if gene_info:
            parts.append(f"Genetic variants: {', '.join(gene_info)}")

        return "\n".join(parts) if parts else "No patient data available."
