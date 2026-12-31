"""
Clinical Intelligence Hub — Pydantic V2 Data Models

Every clinical data type carries provenance fields:
  source_file, source_page, date_extracted, confidence

This is the single source of truth for data shapes across the entire system.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from enum import Enum
from typing import Optional, Union

from pydantic import BaseModel, Field, model_validator


# ── Enums ──────────────────────────────────────────────────

class FileType(str, Enum):
    PDF_TEXT = "pdf_text"          # PDF with extractable text layer
    PDF_SCANNED = "pdf_scanned"   # PDF requiring OCR
    DICOM = "dicom"
    FHIR_JSON = "fhir_json"
    IMAGE = "image"               # JPG/PNG medical images
    GENETIC = "genetic"           # Genetic test result files
    UNKNOWN = "unknown"


class ProcessingStatus(str, Enum):
    PENDING = "pending"
    PREPROCESSING = "preprocessing"   # Pass 0
    EXTRACTING = "extracting"         # Pass 1a/1b/1c
    REDACTING = "redacting"           # Pass 1.5
    ANALYZING = "analyzing"           # Pass 2-4
    VALIDATING = "validating"         # Pass 5
    COMPLETE = "complete"
    FAILED = "failed"
    SKIPPED = "skipped"               # Duplicate or unsupported


class BodySystem(str, Enum):
    GI = "gi"
    MUSCULOSKELETAL = "musculoskeletal"
    NEUROLOGICAL = "neurological"
    MOOD_ENERGY = "mood_energy"
    CARDIOVASCULAR = "cardiovascular"
    SLEEP = "sleep"
    SKIN = "skin"
    OTHER = "other"


class MedicationStatus(str, Enum):
    ACTIVE = "active"
    DISCONTINUED = "discontinued"
    PRN = "prn"                       # As-needed
    UNKNOWN = "unknown"


class AlertSeverity(str, Enum):
    CRITICAL = "critical"     # Drug interaction, dangerous threshold
    HIGH = "high"             # Significant clinical finding
    MODERATE = "moderate"     # Worth discussing with doctor
    LOW = "low"               # Informational
    INFO = "info"             # Background context


class FindingCategory(str, Enum):
    DRUG_INTERACTION = "drug_interaction"
    DRUG_GENE_INTERACTION = "drug_gene_interaction"
    LAB_THRESHOLD = "lab_threshold"
    SCREENING_GAP = "screening_gap"
    IMAGING_CHANGE = "imaging_change"
    CROSS_DISCIPLINARY = "cross_disciplinary"
    COMMUNITY_PATTERN = "community_pattern"
    GUIDELINE_UPDATE = "guideline_update"
    ADVERSE_EVENT = "adverse_event"


# ── Provenance (attached to every clinical data point) ─────

class Provenance(BaseModel):
    """Tracks where every piece of data came from."""
    source_file: str = Field(description="Original filename")
    source_page: Optional[int] = Field(default=None, description="Page number in source document")
    date_extracted: datetime = Field(default_factory=datetime.now, description="When this data was extracted")
    extraction_model: Optional[str] = Field(default=None, description="Which model extracted this (e.g., 'medgemma-27b', 'monai-lung')")
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0, description="Model confidence score")
    raw_text: Optional[str] = Field(default=None, description="Original text snippet this was extracted from")


# ── File Tracking ──────────────────────────────────────────

class ProcessedFile(BaseModel):
    """Tracks each file through the pipeline."""
    file_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    filename: str
    file_type: FileType
    sha256_hash: str
    file_size_bytes: int
    status: ProcessingStatus = ProcessingStatus.PENDING
    current_pass: Optional[str] = None
    error_message: Optional[str] = None
    date_added: datetime = Field(default_factory=datetime.now)
    date_completed: Optional[datetime] = None
    page_count: Optional[int] = None


# ── Patient Demographics ───────────────────────────────────

class Demographics(BaseModel):
    """Basic patient information (stored encrypted)."""
    biological_sex: Optional[str] = None
    birth_year: Optional[int] = None
    blood_type: Optional[str] = None
    ethnicity: Optional[str] = None
    location: Optional[str] = None  # County + State (e.g., "Maricopa County, AZ")


# ── Clinical Data Types (all carry Provenance) ─────────────

class Medication(BaseModel):
    """A single medication entry."""
    name: str
    generic_name: Optional[str] = None
    rxnorm_cui: Optional[str] = Field(default=None, description="RxNorm Concept Unique Identifier")
    dosage: Optional[str] = None
    frequency: Optional[str] = None
    route: Optional[str] = None             # oral, IV, topical, etc.
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    status: MedicationStatus = MedicationStatus.UNKNOWN
    prescriber: Optional[str] = None
    reason: Optional[str] = None            # Why prescribed
    provenance: Provenance


class LabResult(BaseModel):
    """A lab test, with a result only when explicitly recorded."""
    source_procedure: Optional[dict] = None  # Original entry when reclassified
    name: str
    loinc_code: Optional[str] = Field(default=None, description="LOINC code for this lab test")
    value: Optional[float] = None
    value_text: Optional[str] = None        # For non-numeric results (e.g., "Positive")
    unit: Optional[str] = None
    reference_low: Optional[float] = None
    reference_high: Optional[float] = None
    reference_range_source: Optional[str] = None  # "record" printed it, "app" filled it in, None: not known
    flag: Optional[str] = None              # "High", "Low", "Critical", "Normal"
    test_date: Optional[date] = None
    ordering_provider: Optional[str] = None
    lab_facility: Optional[str] = None
    provenance: Provenance


class ImagingStudy(BaseModel):
    """A single imaging study with findings."""
    study_date: Optional[date] = None
    modality: Optional[str] = None          # CT, MRI, X-ray, Ultrasound, PET
    body_region: Optional[str] = None       # Chest, Abdomen, Head, etc.
    description: Optional[str] = None       # Free-text description from MedGemma 4B
    facility: Optional[str] = None
    ordering_provider: Optional[str] = None
    findings: list[ImagingFinding] = Field(default_factory=list)
    provenance: Provenance


class ImagingFinding(BaseModel):
    """A specific finding within an imaging study."""
    description: str
    snomed_code: Optional[str] = None
    body_region: Optional[str] = None
    measurements: Optional[dict] = None     # e.g., {"volume_mm3": 120, "diameter_mm": 8}
    monai_model: Optional[str] = None       # Which MONAI model detected this
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    comparison_to_prior: Optional[str] = None  # "Stable", "Increased", "Decreased", "New"
    radiomic_features: Optional[dict] = None  # Quantitative texture/shape/intensity features


class Diagnosis(BaseModel):
    """A diagnosis or medical condition."""
    name: str
    snomed_code: Optional[str] = Field(default=None, description="SNOMED CT code")
    icd10_code: Optional[str] = None
    date_diagnosed: Optional[date] = None
    status: Optional[str] = None            # "Active", "Resolved", "Chronic", "Ruled out"
    diagnosing_provider: Optional[str] = None
    provenance: Provenance


# Status strings that mark a condition the record explicitly negates —
# e.g. a "Pertinent Negatives" table, "denies", "no history of". These must
# never be stored or displayed as conditions the patient has.
NEGATED_DIAGNOSIS_STATUSES = frozenset({
    "ruled out",
    "denied",
    "denies",
    "negative",
    "refuted",
    "pertinent negative",
    "pertinent negatives",
    "not present",
    "absent",
    "excluded",
})

# Prefixes that introduce a negated finding whatever follows them.
_UNAMBIGUOUS_NEGATED_PREFIXES = (
    "ruled out",
    "pertinent negative",
)

# Cue phrases the extraction model may echo from the record instead of the
# canonical "Ruled out" the prompt asks for. Each takes an object —
# "negative for X" — and negates only when X is the diagnosis it is attached
# to. Matching these blindly is dangerous: the identical wording is routine
# oncology SURVEILLANCE language for a condition the patient definitively
# has ("No evidence of disease" = NED, "negative for recurrence"), and the
# storage guard is a permanent drop.
_NEGATION_CUES = tuple(sorted(
    (
        "no evidence of",
        "no history of",
        "no known",
        "no history",
        "negative for",
        "denies",
        "denied",
    ),
    key=len,
    reverse=True,  # longest first, so "no history of" wins over "no history"
))

# Objects describing the STATE of a known condition rather than naming a
# condition that was excluded. These never license a negation.
_SURVEILLANCE_OBJECTS = frozenset({
    "disease", "recurrence", "relapse", "metastasis", "metastases",
    "progression", "residual", "evidence", "activity", "abnormality",
    "abnormalities", "available", "known", "change", "changes",
    "findings", "symptoms", "complaints", "distress", "deficits",
})

# A positive clause anywhere in the status means the record is asserting a
# condition, not excluding one: "negative for diabetes, positive for
# prediabetes" is a status on prediabetes, which the patient has.
_POSITIVE_ASSERTIONS = (
    "positive for",
    "consistent with",
    "confirmed",
    "diagnosed",
)

_WORD_RE = re.compile(r"[a-z0-9]+")


def _condition_words(text: str) -> set[str]:
    """Words specific enough to identify a condition by name."""
    return {
        word for word in _WORD_RE.findall(text.lower())
        if len(word) >= 4 and word not in _SURVEILLANCE_OBJECTS
    }


def is_negated_status(status: Optional[str], name: Optional[str] = None) -> bool:
    """True when a diagnosis status marks a condition the record ruled out.

    `name` is the diagnosis the status belongs to. Cue phrases such as
    "negative for X" negate only when X is that diagnosis; without a name
    they do not negate at all. That asymmetry is deliberate — a missed
    pertinent negative is visible on screen and correctable, whereas a
    wrongly negated diagnosis is dropped at the storage choke point and
    logged as a bare count, so it is both unrecoverable and invisible.
    """
    if not status:
        return False

    normalized = re.sub(r"[\s_\-]+", " ", str(status)).strip().lower()
    if normalized in NEGATED_DIAGNOSIS_STATUSES:
        return True
    if normalized.startswith(_UNAMBIGUOUS_NEGATED_PREFIXES):
        return True

    if not name or any(claim in normalized for claim in _POSITIVE_ASSERTIONS):
        return False

    for cue in _NEGATION_CUES:
        if not normalized.startswith(cue):
            continue
        # Only the first clause is about this condition.
        negated_object = re.split(r"[;,]", normalized[len(cue):], maxsplit=1)[0]
        subject = _condition_words(negated_object)
        return bool(subject and subject & _condition_words(str(name)))

    return False


class Procedure(BaseModel):
    """A medical procedure or surgery."""
    name: str
    snomed_code: Optional[str] = None
    procedure_date: Optional[date] = None
    provider: Optional[str] = None
    facility: Optional[str] = None
    outcome: Optional[str] = None
    provenance: Provenance


class Allergy(BaseModel):
    """An allergy or adverse reaction."""
    allergen: str
    reaction: Optional[str] = None
    severity: Optional[str] = None          # "Mild", "Moderate", "Severe", "Life-threatening"
    date_reported: Optional[date] = None
    provenance: Provenance


class GeneticVariant(BaseModel):
    """A genetic test result."""
    gene: str
    variant: Optional[str] = None
    phenotype: Optional[str] = None         # e.g., "Poor Metabolizer"
    clinical_significance: Optional[str] = None  # "Pathogenic", "Benign", "VUS"
    implications: Optional[str] = None
    test_date: Optional[date] = None
    testing_lab: Optional[str] = None
    provenance: Provenance


class ClinicalNote(BaseModel):
    """A clinical note, visit summary, or patient diary entry."""
    note_date: Optional[date] = None
    note_type: Optional[str] = None         # "visit_summary", "referral", "patient_log", "provider_note"
    provider: Optional[str] = None
    facility: Optional[str] = None
    summary: str
    provenance: Provenance


class Vital(BaseModel):
    """A vital sign measurement."""
    name: str                               # "Blood Pressure", "Heart Rate", "Weight", etc.
    value: Optional[str] = None             # String to handle "120/80" for BP
    unit: Optional[str] = None
    measurement_date: Optional[date] = None
    provenance: Provenance


# ── Symptom Tracking (user-reported) ──────────────────────

class SymptomIntensity(str, Enum):
    HIGH = "high"
    MID = "mid"
    LOW = "low"


# Backward-compatible alias for existing code
SymptomSeverity = SymptomIntensity


class SymptomEpisode(BaseModel):
    """A single occurrence of a symptom."""
    episode_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    episode_date: Optional[date] = None
    time_of_day: Optional[str] = None      # morning/afternoon/evening/night
    intensity: Optional[SymptomIntensity] = None  # None when nobody said how strong it was
    description: Optional[str] = None      # "Throbbing pain behind left eye, lasted 2 hours"
    duration: Optional[str] = None
    triggers: Optional[str] = None         # "after skipping lunch"
    end_date: Optional[date] = Field(default=None, description="When the symptom resolved (null = still ongoing)")
    resolution_notes: Optional[str] = Field(default=None, description="What helped resolve it (e.g. 'had tea', 'took ibuprofen')")
    linked_medication_id: Optional[str] = Field(
        default=None,
        description="Medication name this symptom is associated with (patient-reported)",
    )
    counter_values: dict = Field(default_factory=dict)  # {"stress": 2} or {"sitting_weird": false}
    body_system: Optional[str] = Field(default=None, description="Auto-classified body system (gi, neurological, etc.)")
    date_logged: datetime = Field(default_factory=datetime.now)


class CounterMeasureType(str, Enum):
    SCALE = "scale"        # 1-5
    YES_NO = "yes_no"
    FREE_TEXT = "free_text"


class CounterDefinition(BaseModel):
    """Defines how to track a doctor's claimed cause.

    Example: Doctor says headaches = stress → track stress level 1-5 each episode.
    NEVER deleted — archived when resolved but data stays in analytics.
    Can be unarchived if doctor revisits the claim.
    """
    counter_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    doctor_claim: str                      # "stress", "sitting weird"
    measure_type: CounterMeasureType       # scale/yes_no/free_text
    measure_label: Optional[str] = None    # "Stress level" (auto-generated from claim)
    date_added: datetime = Field(default_factory=datetime.now)
    date_archived: Optional[datetime] = None  # when resolved (None = active)
    archived: bool = False                 # UI toggle; data always included in analytics


class Symptom(BaseModel):
    """A named symptom category containing episodes and counter-evidence.

    Example: 'Nerve pain on left leg' with 5 episodes and 2 counter definitions.
    """
    symptom_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    symptom_name: str                      # "Headaches", "Nerve pain on left leg"
    episodes: list[SymptomEpisode] = Field(default_factory=list)
    counter_definitions: list[CounterDefinition] = Field(default_factory=list)
    date_created: datetime = Field(default_factory=datetime.now)
    archived: bool = False                 # Hidden from the active list; never deleted


# ── Health Tracker (user-logged) ──────────────────────────

class VitalsLogEntry(BaseModel):
    """A reading the patient logged in the health tracker."""
    id: str
    vital_type: str                         # Tracker key, e.g. "heart_rate"
    value: float
    unit: str = ""
    timestamp: str = ""                     # Local time as logged: "2026-11-03T08:30:00"
    notes: str = ""


# ── Analysis Results ───────────────────────────────────────

class ClinicalFlag(BaseModel):
    """A finding, pattern, or alert from the analysis pipeline."""
    flag_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    category: FindingCategory
    severity: AlertSeverity
    title: str                              # Short summary (one line)
    description: str                        # Full explanation
    specialties_involved: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)   # References to supporting data
    literature_citations: list[str] = Field(default_factory=list)  # PubMed DOIs
    question_for_doctor: Optional[str] = None
    missing_test: Optional[str] = None      # For a monitoring gap: the test itself
    date_flagged: datetime = Field(default_factory=datetime.now)
    source_pass: Optional[str] = None       # Which pipeline pass generated this
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    provenance: list[Provenance] = Field(default_factory=list)


class DrugInteraction(BaseModel):
    """A drug-drug or drug-gene interaction."""
    drug_a: str
    drug_b: Optional[str] = None            # None for drug-gene interactions
    gene: Optional[str] = None              # For pharmacogenomic interactions
    severity: AlertSeverity
    description: str
    source: str                             # "OpenFDA", "DrugBank", "PharmGKB"
    evidence_url: Optional[str] = None


class CommunityInsight(BaseModel):
    """A pattern from Reddit community analysis (anecdotal, NOT clinical)."""
    subreddit: str
    description: str
    upvote_count: int
    post_url: Optional[str] = None
    cross_disciplinary_context: Optional[str] = None  # Gemini explanation of biological mechanism
    date_found: datetime = Field(default_factory=datetime.now)
    disclaimer: str = "Unverified community report — NOT clinical data. For discussion with your doctor only."


class LiteratureCitation(BaseModel):
    """A published research paper citation."""
    title: str
    authors: Optional[str] = None
    journal: Optional[str] = None
    year: Optional[int] = None
    doi: Optional[str] = None
    pubmed_id: Optional[str] = None
    relevance_summary: Optional[str] = None


# ── Cross-Disciplinary Connection ──────────────────────────

class CrossDisciplinaryConnection(BaseModel):
    """A connection found across medical specialties or adjacent domains."""
    connection_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    description: str
    specialties: list[str]                  # Which specialties are involved
    patient_data_points: list[str]          # Which patient data supports this
    supporting_literature: list[LiteratureCitation] = Field(default_factory=list)
    severity: AlertSeverity
    question_for_doctor: Optional[str] = None
    date_found: datetime = Field(default_factory=datetime.now)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    provenance: list[Provenance] = Field(default_factory=list)
    # Which layer produced it: "pattern_database" | "local_ai" | "cloud_analysis"
    connection_type: str = "cloud_analysis"
    total_hits: Optional[int] = None        # Rule engine: matched indicators
    total_possible: Optional[int] = None    # Rule engine: known indicators
    matched_labs: list[str] = Field(default_factory=list)
    evidence_source: str = ""
    diagnostic_source: str = ""
    pubmed_verified: Optional[bool] = None  # Local-AI layer only


# ── Monitoring Alert ───────────────────────────────────────

class MonitoringAlert(BaseModel):
    """An alert from continuous monitoring (new research, drug safety, etc.)."""
    alert_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    source: str                             # "PubMed", "OpenFDA", "ClinVar", "AHA", etc.
    title: str
    description: str
    relevance_explanation: str              # Why this matters for THIS patient
    severity: AlertSeverity
    url: Optional[str] = None
    date_detected: datetime = Field(default_factory=datetime.now)
    addressed: bool = False
    # Every check finds the same things again. These two tell which of them are new.
    finding_id: Optional[str] = None        # Which finding it is. None: its whole text tells
    state: Optional[str] = None             # A dismissed alert comes back when this changes


# ── Patient Profile (top-level aggregate) ──────────────────

class ClinicalTimeline(BaseModel):
    """All clinical data organized for the patient."""
    medications: list[Medication] = Field(default_factory=list)
    labs: list[LabResult] = Field(default_factory=list)
    imaging: list[ImagingStudy] = Field(default_factory=list)
    diagnoses: list[Diagnosis] = Field(default_factory=list)
    procedures: list[Procedure] = Field(default_factory=list)
    allergies: list[Allergy] = Field(default_factory=list)
    genetics: list[GeneticVariant] = Field(default_factory=list)
    notes: list[ClinicalNote] = Field(default_factory=list)
    vitals: list[Vital] = Field(default_factory=list)
    symptoms: list[Symptom] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def separate_lab_tests(cls, data):
        if isinstance(data, dict):
            from src.standardization.record_categories import normalize_lab_procedures
            return normalize_lab_procedures(data)
        return data


class DeepInsightSnapshot(BaseModel):
    """Cached local analysis output tied to its exact clinical inputs."""
    insight_type: str
    generated_at: datetime = Field(default_factory=datetime.now)
    input_fingerprint: str = Field(
        description="SHA-256 of the clinical inputs used for this analysis"
    )
    provenance: list[Provenance] = Field(default_factory=list)
    data: dict = Field(default_factory=dict)


class DismissedFinding(BaseModel):
    """A finding the reader marked 'not relevant'. Lives in the encrypted vault."""
    key: str                                # Normalized title (merge dedupe key)
    kind: str = "cross_disciplinary"
    title: str = ""
    dismissed_at: datetime = Field(default_factory=datetime.now)


class DoctorQuestion(BaseModel):
    """A question saved to the visit prep list (/api/questions)."""
    question: str
    context: str = ""
    priority: str = "moderate"
    source: str = "analysis"                # Defaults match the UI's render contract


class VolumetricTwin(BaseModel):
    """Patient-specific 3D mesh built from a DICOM series (Pass 1c).

    Only what the Body Map needs to load the mesh — the local DICOM path
    is deliberately not stored, since directory names can carry patient
    identifiers.
    """
    url: str
    generated_at: datetime = Field(default_factory=datetime.now)


class AnalysisResults(BaseModel):
    """All analysis outputs from the pipeline."""
    flags: list[ClinicalFlag] = Field(default_factory=list)
    drug_interactions: list[DrugInteraction] = Field(default_factory=list)
    cross_disciplinary: list[CrossDisciplinaryConnection] = Field(default_factory=list)
    community_insights: list[CommunityInsight] = Field(default_factory=list)
    literature: list[LiteratureCitation] = Field(default_factory=list)
    monitoring_alerts: list[MonitoringAlert] = Field(default_factory=list)
    # Legacy entries are plain strings; the UI saves DoctorQuestion objects.
    questions_for_doctor: list[Union[str, DoctorQuestion]] = Field(default_factory=list)
    snowball_differential: Optional[DeepInsightSnapshot] = None
    biomarker_cascades: Optional[DeepInsightSnapshot] = None
    pgx_collision_map: Optional[DeepInsightSnapshot] = None
    lab_trajectories: Optional[DeepInsightSnapshot] = None
    cross_specialty_patterns: Optional[DeepInsightSnapshot] = None
    dismissed_findings: list[DismissedFinding] = Field(default_factory=list)
    volumetric_twin: Optional[VolumetricTwin] = None


class PatientProfile(BaseModel):
    """Top-level patient profile — the complete data model."""
    profile_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    demographics: Demographics = Field(default_factory=Demographics)
    clinical_timeline: ClinicalTimeline = Field(default_factory=ClinicalTimeline)
    analysis: AnalysisResults = Field(default_factory=AnalysisResults)
    processed_files: list[ProcessedFile] = Field(default_factory=list)
    vitals_log: list[VitalsLogEntry] = Field(default_factory=list)
    pipeline_version: str = "1.0.0"
    # The LOINC matcher version whose codes this profile's labs carry; older
    # profiles are repaired once when they load (src/standardization/loinc.py).
    lab_codes_version: int = 0


# ── PII Redaction Log ─────────────────────────────────────

class RedactionEntry(BaseModel):
    """A single PII redaction event for the audit trail."""
    original_type: str                      # "PERSON", "DATE_OF_BIRTH", "ADDRESS", etc.
    context: str                            # Surrounding text (with redacted item replaced)
    file_source: str
    timestamp: datetime = Field(default_factory=datetime.now)


# Forward reference resolution for ImagingStudy -> ImagingFinding
ImagingStudy.model_rebuild()
