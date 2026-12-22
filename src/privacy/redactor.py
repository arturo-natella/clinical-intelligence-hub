"""
Clinical Intelligence Hub — Pass 1.5: PII Redaction

Uses Microsoft Presidio to strip personally identifiable information
before any data leaves the machine for cloud APIs (Gemini, Deep Research).

What gets redacted:
  - Patient names, provider names
  - Dates of birth (not clinical dates like lab dates)
  - Social Security numbers
  - Phone numbers, email addresses
  - Postal addresses, towns and states — rules in addresses.py
  - Medical Record Numbers (MRN) — custom recognizer
  - Patient account/ID numbers — custom recognizer

What is preserved:
  - Medication names, dosages
  - Lab values and units
  - Diagnosis names and codes (SNOMED, ICD-10, LOINC)
  - Procedure names
  - Clinical dates (lab dates, imaging dates, prescription dates)
  - Anatomical terms
  - Clinical names that look like people or places — rules in clinical_terms.py

What is not looked for:
  - Names of clinics, employers and schools

Every redaction is logged to SQLite for the Section 10 audit trail.
"""

import logging
import re
from typing import Optional

from src.models import RedactionEntry
from src.privacy.addresses import find_addresses
from src.privacy.clinical_terms import (
    clinical_phrases,
    is_clinical,
    people_with_clinical_names,
    start_of_full_name,
)

logger = logging.getLogger("CIH-Redactor")


class Redactor:
    """
    Pass 1.5: PII redaction with Microsoft Presidio + custom medical recognizers.

    Must be called before any cloud API call (Gemini, Deep Research, etc.).
    Logs all redactions to the database for the report's audit trail.
    """

    def __init__(self, db=None):
        """
        Args:
            db: Optional Database instance for logging redactions to SQLite
        """
        self.db = db
        self._presidio_available = False
        self._analyzer = None
        self._anonymizer = None
        self._setup_presidio()

    def redact(self, text: str, source_file: str = "unknown") -> str:
        """
        Redact PII from text while preserving clinical content.

        Args:
            text: Raw clinical text that may contain PII
            source_file: Source filename for audit trail

        Returns:
            Text with PII replaced by type-specific placeholders
        """
        if not text or not text.strip():
            return text

        # Presidio first, then regex as a safety net for anything Presidio missed
        if self._presidio_available:
            text = self._redact_with_presidio(text, source_file)
            return self._redact_with_regex(text, source_file)
        else:
            return self._redact_with_regex(text, source_file)

    def redact_dict(self, data: dict, source_file: str = "unknown") -> dict:
        """
        Recursively redact PII from a dictionary of clinical data.

        Walks through all string values and redacts them.
        Preserves structure and non-string values.
        """
        # Where the person lives, as typed in Settings. A town or a ZIP alone has no shape to find.
        demographics = data.get("demographics")
        if isinstance(demographics, dict) and demographics.get("location"):
            placeholder = self._get_placeholder("LOCATION")
            data = {**data, "demographics": {**demographics, "location": placeholder}}
            self._log_redaction("LOCATION", placeholder, source_file)

        return self._walk_and_redact(data, source_file)

    def get_redaction_summary(self) -> dict:
        """Get summary of all redactions performed (from database)."""
        if self.db:
            return self.db.get_redaction_summary()
        return {}

    # ── Presidio Setup ──────────────────────────────────────

    def _setup_presidio(self):
        """Initialize Microsoft Presidio with custom medical recognizers."""
        try:
            from presidio_analyzer import AnalyzerEngine, PatternRecognizer, Pattern
            from presidio_anonymizer import AnonymizerEngine
            from presidio_anonymizer.entities import OperatorConfig

            # Create analyzer with custom recognizers
            self._analyzer = AnalyzerEngine()

            # Add custom medical recognizers
            self._add_medical_recognizers()

            # Create anonymizer with type-specific replacements
            self._anonymizer = AnonymizerEngine()

            self._presidio_available = True
            logger.info("Presidio PII redaction engine initialized")

        except ImportError:
            logger.warning(
                "Presidio not available. Install with: "
                "pip install presidio-analyzer presidio-anonymizer"
            )
            self._presidio_available = False

    def _add_medical_recognizers(self):
        """Add custom recognizers for medical-specific PII patterns."""
        from presidio_analyzer import (
            LocalRecognizer,
            Pattern,
            PatternRecognizer,
            RecognizerResult,
        )

        class SpanRecognizer(LocalRecognizer):
            """For rules one regex cannot hold: find(text) returns (start, end) pairs."""

            def __init__(self, entity, name, find, score):
                super().__init__(supported_entities=[entity], name=name)
                self._find = find
                self._score = score

            def load(self):
                pass

            def analyze(self, text, entities, nlp_artifacts=None):
                entity = self.supported_entities[0]
                return [
                    RecognizerResult(entity, start, end, self._score)
                    for start, end in self._find(text)
                ]

        # Medical Record Number (MRN) — common patterns
        mrn_recognizer = PatternRecognizer(
            supported_entity="MEDICAL_RECORD_NUMBER",
            name="MRN Recognizer",
            patterns=[
                Pattern(
                    name="mrn_labeled",
                    regex=r"(?i)(?:MRN|Medical Record(?:\s+Number)?|Patient\s+ID"
                          r"|Account\s*#?|Chart\s*#?)\s*[:#]?\s*([A-Z0-9]{4,15})",
                    score=0.85,
                ),
                Pattern(
                    name="mrn_format",
                    regex=r"\b[A-Z]{1,3}\d{6,10}\b",
                    score=0.4,  # Lower confidence for bare patterns
                ),
            ],
            context=["mrn", "medical record", "patient id", "account", "chart"],
        )

        # Health insurance ID numbers
        insurance_recognizer = PatternRecognizer(
            supported_entity="INSURANCE_ID",
            name="Insurance ID Recognizer",
            patterns=[
                Pattern(
                    name="insurance_labeled",
                    regex=r"(?i)(?:Insurance|Policy|Member|Subscriber|Group)"
                          r"\s*(?:ID|#|Number|No\.?)\s*[:#]?\s*([A-Z0-9]{5,20})",
                    score=0.8,
                ),
            ],
            context=["insurance", "policy", "member", "subscriber", "group"],
        )

        # Date of Birth (distinguish from clinical dates)
        dob_recognizer = PatternRecognizer(
            supported_entity="DATE_OF_BIRTH",
            name="DOB Recognizer",
            patterns=[
                Pattern(
                    name="dob_labeled",
                    regex=r"(?i)(?:DOB|Date\s+of\s+Birth|Birth\s*Date|Born)"
                          r"\s*[:#]?\s*(\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4})",
                    score=0.95,
                ),
                Pattern(
                    name="dob_labeled_iso",
                    regex=r"(?i)(?:DOB|Date\s+of\s+Birth|Birth\s*Date|Born)"
                          r"\s*[:#]?\s*(\d{4}[/\-]\d{1,2}[/\-]\d{1,2})",
                    score=0.95,
                ),
            ],
            context=["dob", "birth", "born", "age"],
        )

        # Presidio drops a finding that lies inside a higher-scored one of the
        # same type, and the language model scores 0.85. So a town inside an
        # address counts once, and so does a surname inside a full name.
        address_recognizer = SpanRecognizer(
            "LOCATION", "Street Address Recognizer", find_addresses, score=0.9
        )
        # The model knows Parkinson as a disease, and can miss "Dr. Parkinson"
        clinical_name_recognizer = SpanRecognizer(
            "PERSON", "Clinical Name Recognizer", people_with_clinical_names, score=0.8
        )

        # Register all custom recognizers
        registry = self._analyzer.registry
        registry.add_recognizer(mrn_recognizer)
        registry.add_recognizer(insurance_recognizer)
        registry.add_recognizer(dob_recognizer)
        registry.add_recognizer(address_recognizer)
        registry.add_recognizer(clinical_name_recognizer)

        logger.debug("Added 5 custom medical PII recognizers")

    # ── Presidio Redaction ──────────────────────────────────

    def _redact_with_presidio(self, text: str, source_file: str) -> str:
        """Redact using Microsoft Presidio NLP engine."""
        from presidio_analyzer import EntityRecognizer
        from presidio_anonymizer.entities import OperatorConfig

        # Entities to detect
        entities = [
            "PERSON",
            "PHONE_NUMBER",
            "EMAIL_ADDRESS",
            "US_SSN",
            "LOCATION",
            "DATE_OF_BIRTH",
            "MEDICAL_RECORD_NUMBER",
            "INSURANCE_ID",
            "US_DRIVER_LICENSE",
            "CREDIT_CARD",
            "US_PASSPORT",
        ]

        # Analyze text for PII
        results = self._analyzer.analyze(
            text=text,
            entities=entities,
            language="en",
            score_threshold=0.5,
        )

        # A name in a clinical phrase is not a person or a place: Bell palsy,
        # Glasgow Coma Scale. With a first name it is: Alan Bell palsy.
        phrases = clinical_phrases(text)
        results = [
            result for result in results
            if result.entity_type not in ("PERSON", "LOCATION")
            or not is_clinical(text, result.start, result.end, phrases)
        ]
        for result in results:
            if result.entity_type == "PERSON":
                result.start = start_of_full_name(text, result.start)
        results = EntityRecognizer.remove_duplicates(results)

        if not results:
            return text

        # Build type-specific replacement operators
        operators = {}
        for entity_type in set(r.entity_type for r in results):
            placeholder = self._get_placeholder(entity_type)
            operators[entity_type] = OperatorConfig(
                "replace", {"new_value": placeholder}
            )

        # Anonymize
        anonymized = self._anonymizer.anonymize(
            text=text,
            analyzer_results=results,
            operators=operators,
        )

        # Log each redaction
        for result in results:
            original_snippet = text[result.start:result.end]
            context_start = max(0, result.start - 30)
            context_end = min(len(text), result.end + 30)
            context = (
                text[context_start:result.start]
                + self._get_placeholder(result.entity_type)
                + text[result.end:context_end]
            )

            self._log_redaction(
                entity_type=result.entity_type,
                context=context,
                source_file=source_file,
            )

        redacted_text = anonymized.text
        logger.info("Redacted %d PII entities", len(results))
        return redacted_text

    # ── Regex Fallback ──────────────────────────────────────

    def _redact_with_regex(self, text: str, source_file: str) -> str:
        """
        Fallback PII redaction using regex patterns.
        Used when Presidio is not installed.
        """
        redaction_count = 0

        # Street addresses, by the same rules Presidio gets
        for start, end in reversed(find_addresses(text)):
            text = f"{text[:start]}[ADDRESS_REDACTED]{text[end:]}"
            redaction_count += 1
            self._log_redaction("LOCATION", "[ADDRESS_REDACTED]", source_file)

        # SSN: XXX-XX-XXXX
        ssn_pattern = r'\b\d{3}-\d{2}-\d{4}\b'
        matches = re.findall(ssn_pattern, text)
        if matches:
            text = re.sub(ssn_pattern, '[SSN_REDACTED]', text)
            redaction_count += len(matches)
            for m in matches:
                self._log_redaction("US_SSN", "[SSN_REDACTED]", source_file)

        # Phone numbers (US format)
        phone_pattern = r'\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b'
        matches = re.findall(phone_pattern, text)
        if matches:
            text = re.sub(phone_pattern, '[PHONE_REDACTED]', text)
            redaction_count += len(matches)
            for m in matches:
                self._log_redaction("PHONE_NUMBER", "[PHONE_REDACTED]", source_file)

        # Email addresses
        email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        matches = re.findall(email_pattern, text)
        if matches:
            text = re.sub(email_pattern, '[EMAIL_REDACTED]', text)
            redaction_count += len(matches)
            for m in matches:
                self._log_redaction("EMAIL_ADDRESS", "[EMAIL_REDACTED]", source_file)

        # DOB with label
        dob_pattern = (
            r'(?i)(?:DOB|Date\s+of\s+Birth|Birth\s*Date|Born)'
            r'\s*[:#]?\s*\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}'
        )
        matches = re.findall(dob_pattern, text)
        if matches:
            text = re.sub(dob_pattern, 'DOB: [DOB_REDACTED]', text)
            redaction_count += len(matches)
            for m in matches:
                self._log_redaction("DATE_OF_BIRTH", "[DOB_REDACTED]", source_file)

        # MRN with label
        mrn_pattern = (
            r'(?i)(?:MRN|Medical Record\s*(?:Number)?|Patient\s*ID'
            r'|Account\s*#?|Chart\s*#?)\s*[:#]?\s*[A-Z0-9]{4,15}'
        )
        matches = re.findall(mrn_pattern, text)
        if matches:
            text = re.sub(mrn_pattern, 'MRN: [MRN_REDACTED]', text)
            redaction_count += len(matches)
            for m in matches:
                self._log_redaction("MEDICAL_RECORD_NUMBER", "[MRN_REDACTED]", source_file)

        if redaction_count > 0:
            logger.info(
                "Regex fallback redacted %d patterns",
                redaction_count,
            )
        return text

    # ── Helpers ──────────────────────────────────────────────

    @staticmethod
    def _get_placeholder(entity_type: str) -> str:
        """Get a type-specific placeholder for redacted content."""
        placeholders = {
            "PERSON": "[NAME_REDACTED]",
            "PHONE_NUMBER": "[PHONE_REDACTED]",
            "EMAIL_ADDRESS": "[EMAIL_REDACTED]",
            "US_SSN": "[SSN_REDACTED]",
            "LOCATION": "[ADDRESS_REDACTED]",
            "DATE_OF_BIRTH": "[DOB_REDACTED]",
            "MEDICAL_RECORD_NUMBER": "[MRN_REDACTED]",
            "INSURANCE_ID": "[INSURANCE_ID_REDACTED]",
            "US_DRIVER_LICENSE": "[DL_REDACTED]",
            "CREDIT_CARD": "[CC_REDACTED]",
            "US_PASSPORT": "[PASSPORT_REDACTED]",
        }
        return placeholders.get(entity_type, f"[{entity_type}_REDACTED]")

    def _log_redaction(self, entity_type: str, context: str, source_file: str):
        """Log a redaction event to the database audit trail."""
        if self.db:
            self.db.log_redaction(
                original_type=entity_type,
                context=context[:200],  # Truncate context for storage
                file_source=source_file,
            )

    def _walk_and_redact(self, obj, source_file: str):
        """Recursively walk a data structure and redact string values."""
        if isinstance(obj, str):
            return self.redact(obj, source_file)
        elif isinstance(obj, dict):
            return {k: self._walk_and_redact(v, source_file) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._walk_and_redact(item, source_file) for item in obj]
        return obj


# Alias for backward compatibility — pipeline imports PIIRedactor
PIIRedactor = Redactor


# ── Convenience function for ad-hoc cloud calls ─────────

_shared_redactor: Optional[Redactor] = None


def redact_for_cloud(text: str, source: str = "cloud_call") -> str:
    """
    Redact PII from text before sending to a cloud API.

    Use this in any code path that sends patient data to Gemini
    or other external services outside the main pipeline.
    """
    global _shared_redactor
    if _shared_redactor is None:
        _shared_redactor = Redactor()
    return _shared_redactor.redact(text, source)


def redact_dict_for_cloud(data: dict, source: str = "cloud_call") -> dict:
    """Redact PII from a dict before sending to a cloud API."""
    global _shared_redactor
    if _shared_redactor is None:
        _shared_redactor = Redactor()
    return _shared_redactor.redact_dict(data, source)
