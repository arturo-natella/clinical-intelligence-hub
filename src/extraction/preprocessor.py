"""
Clinical Intelligence Hub — Pass 0: Preprocessing

Responsibilities:
  - File type classification (PDF, DICOM, FHIR, image, genetic)
  - SHA-256 deduplication
  - Text layer detection (digital vs scanned PDF)
  - OCR for scanned documents
  - File routing to correct extraction pipeline
  - State checkpointing in SQLite for crash recovery
"""

import hashlib
import logging
import os
import re
from collections import Counter
from pathlib import Path
from typing import Optional

from src.models import FileType, ProcessedFile, ProcessingStatus
from src.database import Database

logger = logging.getLogger("CIH-Preprocessor")

# ── Page-level OCR for mixed PDFs ──────────────────────────
# Patient-portal exports often mix typed notes (with a text layer) and faxed
# or scanned outside reports (images whose only text is the printed header
# and footer). Each page is judged on its own, so those reports get OCR even
# when the rest of the PDF has text.

# A page with less real text than this (after headers and footers repeated
# across the document are removed) is a candidate for OCR.
MIN_PAGE_CONTENT_CHARS = int(os.environ.get("MEDPREP_MIN_PAGE_TEXT_CHARS", "200"))
# A line repeated on at least this many pages, and this share of the
# document, is treated as a header or footer rather than content.
BOILERPLATE_MIN_PAGES = 3
BOILERPLATE_MIN_SHARE = 0.05
# A candidate page is only sent to OCR if it has something to read: an image
# covering this share of the page, or this many vector paths. Text printed to
# PDF as outlines runs to hundreds or thousands of paths per page; table
# rules and form boxes are a few dozen.
MIN_IMAGE_AREA_SHARE = 0.10
MIN_VECTOR_PATHS = 100
# OCR text replaces the text layer only when it is clearly longer.
OCR_MIN_GAIN_CHARS = 80


def _normalize_line(line: str) -> str:
    """Line key for header/footer detection: digits and spacing ignored."""
    return re.sub(r"\s+", " ", re.sub(r"\d", "#", line)).strip().lower()

# Supported file extensions mapped to types
EXTENSION_MAP = {
    ".pdf": None,          # Needs text layer check → pdf_text or pdf_scanned
    ".dcm": FileType.DICOM,
    ".dicom": FileType.DICOM,
    ".json": None,         # Could be FHIR or config → checked at content level
    ".jpg": FileType.IMAGE,
    ".jpeg": FileType.IMAGE,
    ".png": FileType.IMAGE,
    ".tif": FileType.IMAGE,
    ".tiff": FileType.IMAGE,
    ".bmp": FileType.IMAGE,
}


class Preprocessor:
    """Pass 0: classifies, deduplicates, and routes files for extraction."""

    def __init__(self, db: Database):
        self.db = db

    def classify_file(self, file_path: Path) -> FileType:
        """Determine the type of a medical record file."""
        ext = file_path.suffix.lower()

        # Check extension first
        mapped = EXTENSION_MAP.get(ext)
        if mapped is not None:
            return mapped

        # PDF needs text layer check
        if ext == ".pdf":
            return self._classify_pdf(file_path)

        # JSON might be FHIR
        if ext == ".json":
            return self._classify_json(file_path)

        # Genetic test formats
        if ext in (".vcf", ".tsv") or "genetic" in file_path.name.lower():
            return FileType.GENETIC

        return FileType.UNKNOWN

    def compute_hash(self, file_path: Path) -> str:
        """SHA-256 hash of a file for deduplication."""
        sha256 = hashlib.sha256()
        with open(file_path, 'rb') as f:
            while chunk := f.read(65536):
                sha256.update(chunk)
        return sha256.hexdigest()

    def is_duplicate(self, sha256_hash: str) -> bool:
        """Check if this exact file has already been processed."""
        return self.db.is_duplicate(sha256_hash)

    def register_file(self, file_path: Path) -> Optional[ProcessedFile]:
        """
        Classify, hash, and register a file for processing.
        Returns None if the file is a duplicate or unsupported.
        """
        file_type = self.classify_file(file_path)

        if file_type == FileType.UNKNOWN:
            logger.warning("Unsupported file type encountered")
            return None

        sha256 = self.compute_hash(file_path)

        if self.is_duplicate(sha256):
            logger.debug("Duplicate file skipped")
            return None

        existing_state = self.db.get_file_state_by_hash(sha256)
        file_size = file_path.stat().st_size
        page_count = self._count_pages(file_path, file_type)

        identity = {}
        if existing_state and existing_state.get("file_id"):
            identity["file_id"] = existing_state["file_id"]

        processed = ProcessedFile(
            **identity,
            filename=file_path.name,
            file_type=file_type,
            sha256_hash=sha256,
            file_size_bytes=file_size,
            page_count=page_count,
        )

        # Register in database for checkpoint tracking
        self.db.upsert_file_state(
            file_id=processed.file_id,
            filename=processed.filename,
            file_type=processed.file_type.value,
            sha256_hash=processed.sha256_hash,
            file_size_bytes=processed.file_size_bytes,
            status=ProcessingStatus.PREPROCESSING.value,
            page_count=page_count,
        )

        logger.info(
            "Registered record (type=%s, bytes=%d)",
            file_type.value,
            file_size,
        )
        return processed

    def process(self, file_path: Path) -> Optional[dict]:
        """
        Full preprocessing pipeline for a single file.

        Classifies, deduplicates, extracts text (for PDFs), and returns
        a result dict ready for downstream passes.

        Returns None for duplicates/unsupported files.
        Returns dict with keys: file_id, filename, filepath, file_type,
            sha256, page_count, text, pages, images
        """
        registered = self.register_file(file_path)
        if registered is None:
            return None

        state = self.db.get_file_state_by_hash(registered.sha256_hash) or {}

        result = {
            "file_id": registered.file_id,
            "filename": registered.filename,
            "filepath": str(file_path),
            "file_type": registered.file_type.value,
            "sha256": registered.sha256_hash,
            "page_count": registered.page_count,
            "text": "",
            "pages": [],
            "images": [],
            "text_chunks_completed": int(
                state.get("text_chunks_completed") or 0
            ),
            "text_chunks_total": int(state.get("text_chunks_total") or 0),
        }

        # Extract text from PDFs (the primary medical record format).
        # Pages without a usable text layer are read with OCR.
        if registered.file_type == FileType.PDF_TEXT:
            pages = self.extract_pdf_pages(file_path)
            result["pages"] = pages
            result["text"] = "\n\n".join(p["text"] for p in pages)

        elif registered.file_type == FileType.PDF_SCANNED:
            pages = self.extract_text_with_ocr(file_path)
            result["pages"] = pages
            result["text"] = "\n\n".join(p["text"] for p in pages)
            if not pages:
                logger.warning("OCR returned no text for one scanned PDF")

        # Image files → pass path for vision analysis
        elif registered.file_type in (FileType.IMAGE, FileType.DICOM):
            result["images"] = [str(file_path)]

        # FHIR JSON → read raw content for structured extraction
        elif registered.file_type == FileType.FHIR_JSON:
            try:
                result["text"] = file_path.read_text(encoding="utf-8")
            except Exception as e:
                logger.error(
                    "Failed to read one FHIR JSON record (error_type=%s)",
                    type(e).__name__,
                )

        # Update DB status
        self.db.upsert_file_state(
            file_id=registered.file_id,
            filename=registered.filename,
            file_type=registered.file_type.value,
            sha256_hash=registered.sha256_hash,
            file_size_bytes=registered.file_size_bytes,
            status=ProcessingStatus.EXTRACTING.value,
            page_count=registered.page_count,
        )

        text_len = len(result["text"])
        img_count = len(result["images"])
        logger.info(
            "Processed record (characters=%d, images=%d)",
            text_len,
            img_count,
        )
        return result

    def extract_text_from_pdf(self, pdf_path: Path) -> list[dict]:
        """
        Extract text from a digital PDF using PyMuPDF.
        Returns list of {page: int, text: str} for each page.

        Salvaged from old medgemma_text.py PyMuPDF extraction pattern,
        enhanced with page-level tracking for provenance.
        """
        try:
            import fitz  # PyMuPDF

            doc = fitz.open(str(pdf_path))
            pages = []

            for page_num in range(len(doc)):
                page = doc.load_page(page_num)
                # 'blocks' preserves layout better than raw text
                text_blocks = page.get_text("blocks")
                text_blocks.sort(key=lambda b: (b[1], b[0]))

                page_text = "\n".join(
                    block[4].strip()
                    for block in text_blocks
                    if len(block) >= 5 and isinstance(block[4], str)
                )

                if page_text.strip():
                    pages.append({
                        "page": page_num + 1,  # 1-indexed for human readability
                        "text": page_text,
                    })

            doc.close()
            logger.info("Extracted text from %d PDF pages", len(pages))
            return pages

        except ImportError:
            logger.error("PyMuPDF not installed. Run: pip install PyMuPDF")
            return []
        except Exception as e:
            logger.error(
                "Failed to extract PDF text (error_type=%s)",
                type(e).__name__,
            )
            return []

    def extract_pdf_pages(self, pdf_path: Path) -> list[dict]:
        """
        Extract every page of a PDF, using OCR only where it is needed.

        Pages with a real text layer keep it. Pages whose content is an image
        (a scan or fax inside an otherwise digital record) are read with OCR
        and marked ``"source": "ocr"`` for provenance.
        Returns list of {page: int, text: str[, source: "ocr"]}.
        """
        pages = self.extract_text_from_pdf(pdf_path)
        candidates = self.find_pages_needing_ocr(pdf_path)
        if not candidates:
            return pages

        ocr_text = self._ocr_pages(pdf_path, candidates)
        by_page = {p["page"]: p for p in pages}
        used = 0
        for page_number in candidates:
            text = (ocr_text.get(page_number) or "").strip()
            if not text:
                continue
            current = by_page.get(page_number, {}).get("text", "").strip()
            needed = max(len(current) * 1.5, len(current) + OCR_MIN_GAIN_CHARS)
            if len(text) < needed:
                continue
            by_page[page_number] = {
                "page": page_number,
                "text": text,
                "source": "ocr",
            }
            used += 1

        logger.info(
            "Read %d of %d image-only PDF pages with OCR",
            used,
            len(candidates),
        )
        return [by_page[n] for n in sorted(by_page)]

    def find_pages_needing_ocr(self, pdf_path: Path) -> list[int]:
        """
        Return 1-indexed numbers of pages whose content is an image.

        A page qualifies when its text, after removing lines repeated across
        the document (headers, footers, print stamps), is shorter than
        MIN_PAGE_CONTENT_CHARS and it carries a sizable image or vector
        drawing. Blank pages are skipped.
        """
        try:
            import fitz  # PyMuPDF
        except ImportError:
            return []

        try:
            doc = fitz.open(str(pdf_path))
        except Exception as e:
            logger.error(
                "Could not open PDF to look for scanned pages (error_type=%s)",
                type(e).__name__,
            )
            return []

        try:
            page_lines = [
                self._text_lines(doc.load_page(i)) for i in range(len(doc))
            ]
            repeated = self._repeated_lines(page_lines)
            candidates = []
            for i, lines in enumerate(page_lines):
                content = sum(
                    len(line.strip())
                    for line in lines
                    if _normalize_line(line) not in repeated
                )
                if content >= MIN_PAGE_CONTENT_CHARS:
                    continue
                if self._has_visual_content(doc.load_page(i)):
                    candidates.append(i + 1)
            return candidates
        except Exception as e:
            logger.error(
                "Scanned-page check failed (error_type=%s)",
                type(e).__name__,
            )
            return []
        finally:
            doc.close()

    def extract_text_with_ocr(self, pdf_path: Path) -> list[dict]:
        """
        Extract text from a scanned PDF using OCR.
        Delegates to src.extraction.ocr module.
        Returns list of {page: int, text: str}.
        """
        try:
            from src.extraction.ocr import OCREngine
            engine = OCREngine()
            return engine.process_pdf(pdf_path)
        except Exception as e:
            logger.error("OCR failed (error_type=%s)", type(e).__name__)
            return []

    # ── Private helpers ────────────────────────────────────

    def _ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]:
        """OCR selected pages; {page_number: text}. Empty on failure."""
        try:
            from src.extraction.ocr import OCREngine
            return OCREngine().ocr_pdf_pages(pdf_path, page_numbers)
        except Exception as e:
            logger.error("Page OCR failed (error_type=%s)", type(e).__name__)
            return {}

    @staticmethod
    def _text_lines(page) -> list[str]:
        return [line for line in page.get_text("text").splitlines() if line.strip()]

    @staticmethod
    def _repeated_lines(page_lines: list[list[str]]) -> set[str]:
        """Normalized lines that recur on many pages (headers, footers)."""
        counts = Counter()
        for lines in page_lines:
            counts.update({_normalize_line(line) for line in lines})
        threshold = max(
            BOILERPLATE_MIN_PAGES,
            int(len(page_lines) * BOILERPLATE_MIN_SHARE),
        )
        return {line for line, n in counts.items() if line and n >= threshold}

    @staticmethod
    def _has_visual_content(page) -> bool:
        """True if the page has a sizable image or many vector paths."""
        page_area = page.rect.width * page.rect.height
        if page_area <= 0:
            return False
        for info in page.get_image_info():
            x0, y0, x1, y1 = info.get("bbox", (0, 0, 0, 0))
            if (x1 - x0) * (y1 - y0) >= page_area * MIN_IMAGE_AREA_SHARE:
                return True
        try:
            return len(page.get_drawings()) >= MIN_VECTOR_PATHS
        except Exception:
            return False

    def _classify_pdf(self, pdf_path: Path) -> FileType:
        """Check if a PDF has an extractable text layer."""
        try:
            import fitz
            doc = fitz.open(str(pdf_path))

            text_found = False
            # Check first 3 pages for text content
            for i in range(min(3, len(doc))):
                page = doc.load_page(i)
                text = page.get_text("text").strip()
                if len(text) > 50:  # Meaningful text threshold
                    text_found = True
                    break

            doc.close()
            return FileType.PDF_TEXT if text_found else FileType.PDF_SCANNED

        except Exception:
            return FileType.PDF_SCANNED  # Safer default

    def _classify_json(self, json_path: Path) -> FileType:
        """Check if a JSON file is a FHIR bundle."""
        try:
            import json
            with open(json_path, 'r') as f:
                data = json.load(f)

            # FHIR bundles have resourceType
            if isinstance(data, dict) and data.get("resourceType") in ("Bundle", "Patient", "Observation"):
                return FileType.FHIR_JSON

            return FileType.UNKNOWN
        except Exception:
            return FileType.UNKNOWN

    def _count_pages(self, file_path: Path, file_type: FileType) -> Optional[int]:
        """Count pages for PDFs, None for other types."""
        if file_type not in (FileType.PDF_TEXT, FileType.PDF_SCANNED):
            return None
        try:
            import fitz
            doc = fitz.open(str(file_path))
            count = len(doc)
            doc.close()
            return count
        except Exception:
            return None
