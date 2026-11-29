# Changelog

All notable changes to the Clinical Intelligence Hub will be documented in this file.

## [Unreleased] — 2026-07-30

### Fixed

#### Scanned pages inside digital PDFs were never read
Patient-portal exports mix typed notes with faxed or scanned outside reports.
`Preprocessor._classify_pdf` labels the whole file "text" when its first pages
have a text layer, so every image-only page after them was skipped. In a long
portal export that can be hundreds of pages of outside reports.
- `Preprocessor.extract_pdf_pages()` now checks each page. After removing
  lines repeated across the document (headers, footers, print stamps), a page
  with under 200 characters of text and a sizable image or many vector paths
  is read with OCR and marked `"source": "ocr"`. OCR text replaces the text
  layer only when it is clearly longer. `MEDPREP_MIN_PAGE_TEXT_CHARS` changes
  the threshold.
- `OCREngine.ocr_pdf_pages()` renders only the requested pages, one at a time,
  deleting each image after reading it and removing its temp folder. The old
  path rendered the whole PDF to disk before reading any page.

#### OCR garbled non-English reports
Apple Vision was given no language list, so it assumed English and
"corrected" German and French words. OCR now expects English, German, French
and Spanish; set `MEDPREP_OCR_LANGUAGES` (comma-separated, e.g. `en-US,de-DE`)
to change that. Tesseract gets the matching installed language packs.

#### Continuous monitoring could never run unattended
`install_monitors.sh` stored the vault passphrase in the macOS Keychain
(service `com.medprep.vault`), but nothing ever read it back. Under launchd
there is no TTY, so `scheduler.py` fell through to an interactive `getpass`
and died on EOF — the daily API monitors, weekly Playwright guideline
monitors, and addendum generation were unreachable except by hand.
- `resolve_passphrase()` now resolves `--passphrase` → Keychain → prompt
  (TTY only), and `main()` exits with a clear message instead of crashing
  when none is available. Missing `security` binary degrades cleanly.

### Added

#### Deep Analysis dashboard card
Saved analyses (biomarker cascades, gene–medication collisions, lab
trajectories, differential diagnosis) persist in the encrypted profile, but
`GET /api/deep-insights` had no caller — results were invisible after a
reload and the overlays showing them were buried in Labs/Genetics.
- New card lists each saved analysis with the date it was generated and
  reopens its existing overlay. Frontend/backend insight types are asserted
  equal in tests, so adding one backend-side fails loudly instead of silently
  omitting it from the card.

#### Per-symptom history drill-down
`GET /api/symptom-analytics/<id>` returns `episode_timeline`, which the
aggregate endpoint never computes; it shipped with no caller.
- "History" button on each symptom card opens that symptom's own episode
  history, severity mix, trend, and ranked triggers. Named "History" rather
  than "Patterns" because the view already has a Patterns sub-tab.

#### Patient-specific 3D mesh wiring (Pass 1c, opt-in)
`volumetric_renderer.py` (DICOM → MONAI → marching cubes → GLB) was fully
orphaned — nothing imported it.
- New `src/imaging/volumetric_twin.py` drives it from the imaging pass,
  `GET /api/patient-mesh` reports availability, and the Body Map gains a
  "Show My Scan" control that appears only when a mesh exists.
- **Gated closed by default.** Requires `MEDPREP_VOLUMETRIC_TWIN=1` *and*
  `MEDPREP_VOLUMETRIC_MODEL` pointing at a real trained checkpoint. Without
  a checkpoint the renderer falls back to an untrained UNet whose
  segmentation is meaningless; presenting that as the patient's own anatomy
  would be worse than showing nothing, so no checkpoint means no mesh.
- Local DICOM paths are never persisted or served — directory names can
  carry patient identifiers.

### Changed

- `GET /api/tracker/vitals-types` is now wired to the tracker form, which
  had been maintaining a hardcoded duplicate of the backend's `VITALS_TYPES`.
  The form also applies each type's accepted range to the value input, so
  out-of-range entries are caught before a rejected round-trip. Response is
  an ordered array — `jsonify` sorts object keys, which alphabetized the
  dropdown and put BP Diastolic ahead of Systolic.

### Removed

- `GET /api/profile`, which returned the entire decrypted profile in one
  response. It had no callers; the UI reads the narrow per-section endpoints.
  An unused endpoint that dumps every identifier the vault holds is attack
  surface with no benefit.

## [2.6.0] — 2026-03-07

### Changed

#### Symptom Logging UX Improvements
Better episode logging workflow and clinical data capture for non-technical users.

**Severity → Intensity rename (codebase-wide)**
- Renamed `SymptomSeverity` enum → `SymptomIntensity` across 20+ files (models, API, JS, CSS, analysis modules, tests)
- Backward-compatible alias `SymptomSeverity = SymptomIntensity` preserved for safety
- Kept `AlertSeverity` and interaction/anomaly severity unchanged (distinct clinical concepts)

**New episode fields: end_date + resolution_notes**
- `SymptomEpisode` model now tracks when a symptom ended and what helped resolve it
- API route and Symptom Landscape endpoint pass through new fields

**Episode form UX overhaul**
- Every form field now has a contextual "why" hint explaining its clinical value (e.g., "Timing patterns can reveal triggers like meals, medication schedules, or sleep")
- New "When did it end?" date field with "Still ongoing" checkbox
- New "What helped?" textarea for tracking resolution strategies
- Fixed center-alignment bleed from `.wizard-card` into form fields

**Wizard → first episode logging flow**
- Creating a new symptom now auto-transitions into logging the first episode (instead of closing)
- "Skip for now" link lets users defer episode logging

**Episode display table**
- Added "Ended" column showing end date or "Ongoing" in muted italic
- Added "What Helped" column for resolution notes
- Old episodes with null values display gracefully (em dash or "Ongoing")
- Fixed leftover "Severity" header → "Intensity"

## [2.5.0] — 2026-03-07

### Added

#### Lab Trends + Treatment Timeline (6 Phases)
Unified clinical intelligence dashboard integrating medications, symptoms, and lab data on shared timelines.

**Phase 1 — Treatment Bars on Lab Charts**
- Medication bars appear below lab trend charts showing which drugs were active, with dose change ticks and start/stop markers
- `src/analysis/med_lab_mapping.py` — 60+ medication → lab test mapping table
- D3 treatment bar rendering inside trajectory charts

**Phase 2 — Side Effect Overlay**
- Patients tag symptoms to medications; tagged symptoms render as severity-colored dots on treatment bars
- `src/analysis/side_effect_scorer.py` — 5-factor adverse reaction scoring (SIDER, temporal, dose-response, genetic, alternative explanations)
- Side effect dots rendered INSIDE each medication's `.med-group` container for unambiguous attribution
- "Associate with medication" dropdown added to symptom episode logging form

**Phase 3 — Treatment Response Report Section**
- Per-medication scorecard: lab effectiveness + tolerability + conversation guide
- `src/analysis/treatment_response.py` — baseline vs current comparison using full medication duration, linear regression on lab values during medication period
- New report section 4b: "What your labs show" + "What you reported" + "Discuss with your doctor"

**Phase 4 — "What Happened Here?" Investigation Panel**
- Pulsing indicator on anomalous lab points (residual > 2×MAD or direction reversal)
- Click opens investigation panel showing all events in the 30-90 day window before the draw
- `src/analysis/anomaly_investigator.py` — MAD-based anomaly detection with configurable investigation windows per lab type

**Phase 5 — Unified Symptom Landscape**
- New view grouping ALL symptoms by body system on a single D3 swim-lane timeline
- `src/analysis/symptom_classifier.py` — keyword-scored body system classification (8 systems)
- Temporal cluster detection (union-find algorithm, 14-day window)
- Unattributed symptoms highlighted with dashed border + "?" indicator
- New report section 7b: symptoms by body system, temporal clusters, conversation guides

**Phase 6 — Drug-Drug Interaction Timeline**
- Interaction zones on treatment bars where interacting meds overlap, color-coded by severity
- `src/analysis/interaction_timeline.py` — 4-tier interaction lookup (pre-computed → DDinter → RxNorm → static fallback)
- Pharmacogenomic context flags from PharmGKB
- New report section 7c: interaction table, overlap durations, symptoms during overlap, PGx context

### Fixed
- Treatment response analyzer API mismatch with med_lab_mapping (medication→labs direction vs lab→medications)
- Side effect scorer integration — properly handles `{med_name: [scored_episodes]}` dict return format
- Symptom Landscape UX — changed from full-screen overlay to tab-style view matching other views in the app

---

## [2.4.0] — 2026-03-07

### Added

#### Live Pipeline Terminal
- Real-time terminal log viewer during analysis — shows every step (file classification, chunk progress, extraction counts) as it happens
- Timestamped, color-coded log lines: blue for passes, gray for details, red for errors, green for completion

#### Pause/Resume Pipeline
- Pause button during analysis — safe to close laptop mid-processing
- Pipeline resumes from the exact chunk where it left off
- Pause state checked between every MedGemma chunk and between pipeline passes

#### Page-Capped Extraction
- First 50 pages processed by default for fast initial results (configurable via `MEDPREP_MAX_PAGES` env var)
- Full document can be processed later in batches

### Fixed

#### Upload-to-Dashboard Pipeline (Root Cause of Empty Dashboard)
- Added missing `Preprocessor.process()` method — the root cause of "nothing populated" after upload
- Fixed Pass 1a to pass `pages` list (not `text` string) to TextExtractor
- Fixed encrypted profile decryption crash when passphrase changes between sessions
- Fixed SHA-256 duplicate constraint error on re-uploaded files
- Updated MedGemma model reference to `jwang580/medgemma_27b_q8_0` (Q8 quantization)
- Made drop zone clickable (previously only drag-and-drop worked)

---

## [2.3.0] — 2026-03-06 (more updates coming)

### Added

#### Supplementary Muscle Coverage
- Integrated Z-Anatomy HQ supplementary GLBs: `muscular-system.glb` (579 meshes) + `muscular-insertions.glb` (705 meshes) for deep muscle and insertion point coverage
- Runtime bilateral mirroring: 24 left-side torso muscles (pectoralis major, deltoid, latissimus dorsi) cloned to right side for full symmetry

#### Viewport Controls
- Vertical drag-to-pan: left-click drag up/down pans the camera along the body instead of orbiting
- Horizontal orbit preserved via polar angle locking (`minPolarAngle = maxPolarAngle = π/2`)
- Default camera recentered from Y=0.5 to Y=0.65 so full body (head to feet) is visible on load

### Fixed

#### Female Model Rendering
- Removed incompatible NIH HRA `3d-vh-f-united.glb` from female model cascade — it is a Y-up skin-only surface with no layer prefixes, causing upside-down duplication and bone fragment bleed-through when combined with Z-Anatomy supplementary muscles
- Female model now falls through to male Z-Anatomy model with full layered anatomy until a dedicated female GLB is available
- Added Z-Anatomy format guard in `_loadSupplementaryMuscles()` — supplementary muscles only load when base model has MUSC__/SKEL__/etc. prefixed meshes, preventing coordinate frame mismatches

#### Muscle Layer Bugs
- Fixed cross-layer material overwrite: muscle material functions now filter by name prefix during group traversal to avoid overwriting bone-white skeleton materials on torso muscles parented under skeleton bone groups
- Fixed muscles hidden by parent skeleton group visibility cascade: `setLayer()` no longer sets `visible=false` on group nodes, uses material-swap hiding instead
- Fixed Tensor fasciae latae incorrectly hidden by fascia filter
- Fixed supplementary muscle transform: removed double-applied coordinate conversion (scene wrapper child instead of baking matrixWorld)

---

## [2.2.0] — 2026-03-06

### Added

#### Renderer Upgrade — Production-Level 3D Rendering
- HDR studio environment (Poly Haven studio_small_08, CC0, 2K) via RGBELoader + PMREMGenerator
- EffectComposer post-processing pipeline: RenderPass → SSAO → UnrealBloom → OutputPass
- SSAO contact shadows (kernelRadius 0.5) — visible between ribs, organ boundaries, joint surfaces
- Subtle bloom (strength 0.15, threshold 0.85) — specular highlight glow on wet tissue surfaces
- Per-tissue HDR env map reflections: skin 0.5, muscle 0.4, skeleton 0.35, vasculature 0.6, nerves 0.3, organs 0.45

### Changed

#### Material Upgrades
- Muscles: MeshStandardMaterial → MeshPhysicalMaterial with clearcoat (0.08) + sheen (0.25) for wet muscle appearance
- Organs: MeshStandardMaterial → MeshPhysicalMaterial with clearcoat (0.08) for moist organ surfaces
- Skeleton: roughness 0.55 → 0.5, clearcoat 0.1 → 0.12 — waxy porcelain bone surface
- Vasculature: roughness lowered, clearcoat raised — wet taut membrane appearance
- Nerves: clearcoat 0.08 → 0.1 — myelin sheath subtle sheen

### Fixed
- Muscles + organs no longer bypass ACES Filmic tone mapping (removed `toneMapped: false`)
- All materials now receive HDR env reflections (removed `envMapIntensity: 0.0` overrides)
- Muscle base colors bumped ~10% to compensate for ACES tone mapping darkening

---

## [2.1.0] — 2026-03-03

### Added

#### 3D Anatomy Viewer — Z-Anatomy Integration (Body Map)
- Full Z-Anatomy model support (CC BY-SA 4.0): 11,356 meshes, Draco compressed, 28.5MB GLB
- 6 dissection layers (was 4): Skin, Muscle, Skeleton, Organs, Vasculature, Nervous system
- Blender export pipeline (`export_zanatomy.py`): Z-Anatomy `.blend` → name-prefixed, color-coded GLB
- Name-prefix layer system (SKEL__, MUSC__, ORGN__, VASC__, NERV__, SKIN__) for reliable JS parsing
- 3-point studio lighting (hemisphere + key + fill + rim) for realistic skin rendering
- Gender toggle (♂/♀) with model fallback cascade: full → basic → male fallback → placeholder
- Gender-aware organ filtering (hides opposite-sex organs client-side)
- Zoom in/out toolbar buttons
- ResizeObserver for SPA visibility changes (fixes canvas sizing when section first becomes visible)

### Fixed

#### Body Map Rendering
- Z-Anatomy text labels (FONT objects converted to meshes by GLTF exporter) no longer render as floating 3D text. Two-layer defense: regex glyph filter + geometric flatness filter for unprefixed meshes.
- Model centering: fixed double-counting bug where world-space bounding box included prior offset, causing body to shift right. Wrapper position now reset before computing center.
- Toolbar wraps on smaller viewports (`flex-wrap`)

### Known Issues
- **Z-Anatomy text labels in 3D model**: The Z-Anatomy source data contains 3D font objects (region labels like "BRACHIAL REGION", "MUSCLES OF THORAX") that get converted to meshes by Blender's GLTF exporter. These are filtered out at runtime by a two-layer system (regex + flatness heuristic), but the filter is heuristic — some edge cases may slip through on future Z-Anatomy updates. If unexpected floating text appears, check the glyph detection logic in `bodymap3d.js`.
- **Female model GLB not yet generated**: The gender toggle infrastructure is complete (UI, JS loader, organ filtering), but the female-specific GLB has not been exported yet. When female is selected, it falls back to the male Z-Anatomy model (v2.3.0 removed the broken NIH HRA fallback). A dedicated female Z-Anatomy export is planned.
- **WebGL screenshots**: `preview_screenshot` cannot capture the Three.js canvas (shows blank). Must test in actual browser.

## [2.0.0] — 2026-03-02

### Added

#### 26-Source Clinical Validation Pipeline (was 4)
- Expanded from 4 validation sources to 26 independent API clients, each in its own module under `src/validation/`
- Shared HTTP utility (`_http.py`) with certifi SSL for macOS Python compatibility
- **Drug & Pharmacology (7)**: OpenFDA, DrugBank, RxNorm, DailyMed, DDinter, PharmGKB, PubChem
- **Literature & Evidence (2)**: PubMed (E-utilities), ClinicalTrials.gov
- **Genetics & Genomics (5)**: ClinVar, dbSNP, gnomAD, OMIM, DisGeNET
- **Ontology & Terminology (6)**: SNOMED CT, ICD-11, MeSH, HPO, LOINC, UMLS
- **Rare Disease (2)**: Orphanet, GARD
- **Molecular & Network (3)**: BioGRID, Open Targets, UniProt
- **Side Effects (1)**: SIDER (dual mode: local TSV + API)
- MIMIC-IV placeholder module (awaiting PhysioNet credentialing)

#### Validator Orchestrator Expansion
- `validator.py` now runs 14 validation steps (was 7) across all 26 sources
- New result keys: `drug_labels`, `interaction_severity`, `pharmacogenomics`, `mechanisms`, `genetic_variants`, `disease_network`, `cross_vocabulary`
- 7 new enrichment methods: drug label analysis, interaction severity scoring, pharmacogenomics profiling, mechanism-of-action mapping, genetic variant analysis, disease network construction, cross-vocabulary resolution
- All clients use graceful degradation (return None/[] on failure, never crash the pipeline)

#### Cross-Disciplinary Connections Graph
- D3.js v7 force-directed network visualization showing how findings connect across medical specialties
- Node coloring by discipline, edge thickness by connection strength
- Zoom/pan/drag with collision detection

#### Flowing Timeline Visualization
- D3.js swim-lane timeline with 6 lanes: medication, diagnosis, lab, procedure, imaging, symptom
- Time axis with zoom (0.5x–20x) via `d3.zoom()`, mini-map with brush navigation via `d3.brushX()`
- Flow/List toggle preserving both visualization modes
- Safe DOM rendering (no innerHTML) — all user content via `textContent`

#### Health Tracker with Vitals Logging
- 8 vital types: blood pressure (sys/dia), heart rate, blood glucose, weight, temperature, oxygen saturation, A1C
- Full CRUD API: log entries with validation (type + range checks), delete, list with filters
- Trend sparklines per vital type (latest value, average, count)
- Risk Score Breakdown: factor-by-factor analysis (polypharmacy, drug interactions, critical/high/moderate flags, missing monitoring) with 0–100 composite score
- Encrypted vault persistence for all vitals data

#### PubMed Citation Verification
- Every validation finding now carries PubMed citation links
- UI badges showing verification source count per finding
- Citation tooltips with PMID, title, and journal

#### UI Enhancements
- GNOME/Adwaita dark theme design system with CSS custom properties
- Collapsible sidebar navigation replacing top tabs
- Dashboard diagnostic command center with analytics grid
- Environmental health risks as dedicated nav tab
- Embedded chat panel in dashboard

### Changed
- Validation pipeline completely rewritten from monolithic to modular architecture
- Each data source is an independent client class with consistent interface
- Timeline view upgraded from flat list to interactive D3 swim-lane chart

## [1.2.0] — 2026-02-28

### Added

#### Snowball Differential Diagnostician
- `src/analysis/snowball_engine.py`: Graph-theory differential diagnosis engine with 20-condition knowledge base (cardiac, pulmonary, hepatic, endocrine, renal, hematologic, vascular, neurologic, autoimmune, infectious, GI, musculoskeletal)
- `src/ui/static/js/snowball.js`: D3.js v7 force-directed network visualization with zoom/pan/drag, ranked differentials sidebar, and per-condition detail panel
- `/api/snowball-diagnoses` POST endpoint in app.py
- Algorithm: seed patient findings → match against condition patterns → expand related conditions → rank by confidence → build D3-compatible graph
- Each condition scores by match ratio weighted by severity; contradicting evidence triggers rule-out (80% penalty)
- Click any condition node to see matched/missing findings, confidence bar, and "consider ordering" suggestions
- "Differential Dx" button in Body Map toolbar (amethyst accent)
- Full CSS for snowball overlay, graph, detail panel, ranked list, legend, and disclaimer

## [1.1.0] — 2026-02-28

### Added

#### Body Map Enhancements
- Before/After toggle: "Show Healthy" / "Show My State" button instantly switches between healthy baseline and patient's deformed organ state. Uses cached findings to avoid re-fetching.
- AI Body Translation panel: "What does this mean?" button on findings panel generates plain-English explanations of organ damage. Cascading provider: Gemini -> Ollama (MedGemma) -> static fallback. Includes suggested doctor questions.
- "Why Does This Hurt?" symptom mapping: 40+ condition-to-symptom lookup table correlates clinical findings (e.g. cirrhosis, heart failure) with patient-experienced symptoms (e.g. fatigue, shortness of breath). Shows in findings panel with source attribution.

#### Volumetric Renderer Pipeline
- `VolumetricRenderer` class in `src/imaging/volumetric_renderer.py`: DICOM -> MONAI segmentation -> marching cubes -> GLB export
- MPS (Apple Silicon) accelerated inference with aggressive memory management
- DICOM series validation (dimension consistency, slice sorting)
- Per-organ marching cubes with configurable step size (1=full, 2=fast)
- Trimesh-based GLB export with organ-layer naming for Three.js integration
- JSON metadata sidecar for scan provenance
- CLI entry point for standalone pipeline execution

#### Backend
- `/api/body-translation` endpoint: Generates patient-friendly organ explanations via Gemini, Ollama, or static fallback

## [1.0.0] — 2026-02-27

### Added

#### Phase 0: Foundation
- Project structure, governance files (BSD 2-Clause license), dependency manifest
- `setup.sh` one-command environment setup (venv, Playwright, Ollama, Tesseract checks)
- `start.command` double-click launcher with caffeinate and passphrase prompt
- `.gitignore` for medical data protection

#### Phase 1: Data Layer
- Pydantic V2 models with clinical provenance on every data type
- SQLite WAL-mode database with sqlite-vec vector storage
- AES-256-GCM encryption with Argon2id key derivation (EncryptedVault)
- Processing state checkpointing for crash recovery

#### Phase 2: Preprocessing (Pass 0)
- File classification (PDF, DICOM, FHIR JSON, images)
- Dual OCR: Apple Vision framework primary, Tesseract fallback
- SHA-256 deduplication
- FHIR Bundle parsing via fhir.resources
- DICOM metadata extraction and PNG conversion

#### Phase 3: Local Extraction (Passes 1a, 1b, 1c)
- MedGemma 27B text extraction (Pass 1a) via Ollama with keep_alive: "0"
- MedGemma 4B vision analysis (Pass 1b) for clinical images
- MONAI detection (Pass 1c) — lung nodule, whole body CT, brain tumor, cardiac, pancreas, pathology nuclei
- Sequential model load/unload with memory tracking (ModelManager)

#### Phase 4: Privacy (Pass 1.5)
- Microsoft Presidio PII redaction with custom medical recognizers
- Regex fallback for MRNs, patient IDs, SSNs
- Redaction audit log to SQLite

#### Phase 5: Cloud Analysis (Passes 2, 3, 4)
- Gemini 3.1 Pro Preview fallback extraction (Pass 2)
- Deep Research pattern detection and literature search (Passes 3-4)
- 29-specialty + 7-domain cross-disciplinary analysis
- Reddit community insights (clearly labeled as unverified anecdotal reports)
- PII redaction enforced before every cloud API call

#### Phase 6: Clinical Validation (Pass 5)
- OpenFDA adverse events and drug recalls
- DrugBank drug-drug interaction checking
- PubMed E-utilities literature search
- RxNorm medication standardization and interaction API
- Full standardization databases: LOINC (~90K), SNOMED CT (~300K), RxNorm (~100K) with curated seed fallbacks

#### Phase 7: Report Generation (Pass 6)
- 10-section Word document with clinical provenance
- Patient Summary, Health Timeline, Active Conditions/Meds, Lab Trends, Imaging Analysis
- Genetic Profile, Patterns/Flags, Cross-Disciplinary Insights, Questions for Doctor
- Disclaimer and Sources/Methods with PII redaction summary
- Every finding footnoted with source file, page number, and date

#### Phase 8: Clinical Intelligence Hub UI
- Single-page Flask application with 13 views
- Dashboard with patient overview, drop zone, progress bar (SSE)
- 3D Interactive Anatomy Viewer with 4 dissection layers and 8 clickable body regions
- Timeline explorer with type filters
- Medication tracker with drug interaction alerts
- Lab trends table with flagged results
- Imaging studies with MONAI findings
- Genetics table with pharmacogenomic significance
- Patterns and flags with severity-sorted evidence cards
- Cross-disciplinary connections view
- Community insights with unverified warning styling
- RAG clinical assistant chat (sqlite-vec backed)
- Monitoring alerts display
- Report generation and download
- Settings overlay for API key management
- XSS protection via escapeHtml() and DOM-based rendering

#### Phase 9: Continuous Monitoring
- 6 daily API monitors: PubMed, OpenFDA, ClinVar, RxNorm, ClinicalTrials.gov, PharmGKB
- Weekly Playwright monitors: ADA, AHA, USPSTF guideline pages
- Relevance assessor filters alerts against patient profile
- Severity-sorted output with addendum generation for critical/high alerts
- MonitoringScheduler with error isolation per source and CLI entry point

#### Phase 10: Polish
- launchd plists for automated monitoring (daily API at 6 AM, weekly Playwright Sunday 3 AM)
- install_monitors.sh with macOS Keychain passphrase storage
- End-to-end test suite covering all phases
- Full module import chain verification (36 modules)

### Removed
- Gemini prototype code (archived in git history at commit ca7f040)
