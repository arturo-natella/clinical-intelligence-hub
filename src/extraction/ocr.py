"""
Clinical Intelligence Hub — OCR Engine

Primary: Apple Vision framework (macOS native, runs locally, no network calls)
Fallback: Tesseract OCR

Converts scanned PDFs and images to searchable text with page tracking.
"""

import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger("CIH-OCR")

# Languages OCR should expect, in priority order (BCP-47 codes, as Apple
# Vision uses them). Without a list, Vision assumes English and its language
# correction turns German or French words into English-looking ones and
# drops umlauts and accents.
DEFAULT_OCR_LANGUAGES = ("en-US", "de-DE", "fr-FR", "es-ES")

# Apple Vision language codes -> Tesseract language packs.
_TESSERACT_CODES = {
    "en": "eng",
    "de": "deu",
    "fr": "fra",
    "es": "spa",
    "pt": "por",
    "it": "ita",
    "nl": "nld",
}


def ocr_languages() -> list[str]:
    """OCR languages: MEDPREP_OCR_LANGUAGES (comma-separated) or the default."""
    raw = os.environ.get("MEDPREP_OCR_LANGUAGES", "")
    languages = [part.strip() for part in raw.split(",") if part.strip()]
    return languages or list(DEFAULT_OCR_LANGUAGES)


def tesseract_language_string(languages: list[str], installed: set[str]) -> str:
    """Tesseract ``lang`` value for the installed packs, e.g. "eng+deu"."""
    codes = []
    for language in languages:
        code = _TESSERACT_CODES.get(language.split("-")[0].lower())
        if code and code in installed and code not in codes:
            codes.append(code)
    return "+".join(codes) or "eng"


class OCREngine:
    """OCR with Apple Vision primary, Tesseract fallback."""

    def __init__(self, languages: Optional[list[str]] = None):
        self.languages = list(languages) if languages else ocr_languages()
        self._vision_available = self._check_vision()
        self._tesseract_available = self._check_tesseract()

        if self._vision_available:
            logger.info("OCR engine: Apple Vision framework (primary)")
        elif self._tesseract_available:
            logger.info("OCR engine: Tesseract (fallback)")
        else:
            logger.warning("No OCR engine available. Scanned documents cannot be processed.")

    def process_pdf(self, pdf_path: Path) -> list[dict]:
        """
        OCR a scanned PDF page by page.
        Returns list of {page: int, text: str}.
        """
        texts = self.ocr_pdf_pages(pdf_path)
        results = [{"page": n, "text": t} for n, t in sorted(texts.items())]
        logger.info("OCR extracted text from %d pages", len(results))
        return results

    def ocr_pdf_pages(
        self,
        pdf_path: Path,
        page_numbers: Optional[list[int]] = None,
    ) -> dict[int, str]:
        """
        OCR the given 1-indexed pages of a PDF (all pages if None).

        Pages are rendered one at a time and each image is deleted as soon
        as it has been read, so scanned patient pages don't pile up on disk.
        Returns {page_number: text} for pages where OCR found text.
        """
        texts: dict[int, str] = {}
        temp_dir = Path(tempfile.mkdtemp(prefix="medprep-ocr-"))
        try:
            for page_number, image_path in self._iter_page_images(
                pdf_path, page_numbers, temp_dir
            ):
                text = self.ocr_image(image_path)
                image_path.unlink(missing_ok=True)
                if text and text.strip():
                    texts[page_number] = text
        except Exception as e:
            logger.error(
                "Failed to render PDF pages for OCR (error_type=%s)",
                type(e).__name__,
            )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
        return texts

    def ocr_image(self, image_path: Path) -> Optional[str]:
        """OCR a single image file."""
        if self._vision_available:
            text = self._ocr_with_vision(image_path)
            if text:
                return text

        if self._tesseract_available:
            return self._ocr_with_tesseract(image_path)

        logger.error("No OCR engine available")
        return None

    # ── Apple Vision Framework ─────────────────────────────

    def _ocr_with_vision(self, image_path: Path) -> Optional[str]:
        """Use macOS Apple Vision framework for OCR."""
        try:
            import objc
            from Foundation import NSURL
            from Vision import (
                VNRecognizeTextRequest,
                VNImageRequestHandler,
                VNRequestTextRecognitionLevelAccurate,
            )

            image_url = NSURL.fileURLWithPath_(str(image_path))
            request_handler = VNImageRequestHandler.alloc().initWithURL_options_(
                image_url, None
            )

            request = VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(VNRequestTextRecognitionLevelAccurate)
            request.setUsesLanguageCorrection_(True)
            languages = self._supported_vision_languages(request)
            if languages:
                request.setRecognitionLanguages_(languages)

            success = request_handler.performRequests_error_([request], None)
            if not success[0]:
                return None

            observations = request.results()
            if not observations:
                return None

            lines = []
            for obs in observations:
                candidates = obs.topCandidates_(1)
                if candidates:
                    lines.append(candidates[0].string())

            return "\n".join(lines)

        except Exception as e:
            logger.debug(
                "Apple Vision OCR failed (error_type=%s)",
                type(e).__name__,
            )
            return None

    # ── Tesseract Fallback ─────────────────────────────────

    def _ocr_with_tesseract(self, image_path: Path) -> Optional[str]:
        """Use Tesseract OCR as fallback."""
        try:
            import pytesseract
            from PIL import Image

            try:
                installed = set(pytesseract.get_languages(config=""))
            except Exception:
                installed = {"eng"}
            image = Image.open(image_path)
            text = pytesseract.image_to_string(
                image,
                lang=tesseract_language_string(self.languages, installed),
            )
            return text

        except Exception as e:
            logger.error(
                "Tesseract OCR failed (error_type=%s)",
                type(e).__name__,
            )
            return None

    # ── PDF to Images ──────────────────────────────────────

    def _iter_page_images(
        self,
        pdf_path: Path,
        page_numbers: Optional[list[int]],
        temp_dir: Path,
    ):
        """Render pages one at a time at 300 DPI; yields (page_number, png_path)."""
        import fitz  # PyMuPDF

        doc = fitz.open(str(pdf_path))
        try:
            numbers = range(1, len(doc) + 1) if page_numbers is None else page_numbers
            matrix = fitz.Matrix(300 / 72, 300 / 72)
            for page_number in numbers:
                if not 1 <= page_number <= len(doc):
                    continue
                pix = doc.load_page(page_number - 1).get_pixmap(matrix=matrix)
                image_path = temp_dir / f"page_{page_number}.png"
                pix.save(str(image_path))
                yield page_number, image_path
        finally:
            doc.close()

    def _supported_vision_languages(self, request) -> list[str]:
        """The configured languages this Vision revision supports, in order."""
        try:
            supported = request.supportedRecognitionLanguagesAndReturnError_(None)
            if isinstance(supported, tuple):
                supported = supported[0]
            supported = {str(language) for language in (supported or [])}
        except Exception:
            supported = set()
        if not supported:
            return list(self.languages)
        return [language for language in self.languages if language in supported]

    # ── Availability Checks ────────────────────────────────

    def _check_vision(self) -> bool:
        """Check if Apple Vision framework is available."""
        try:
            import Vision
            return True
        except ImportError:
            return False

    def _check_tesseract(self) -> bool:
        """Check if Tesseract is installed."""
        try:
            import pytesseract
            pytesseract.get_tesseract_version()
            return True
        except Exception:
            return False
