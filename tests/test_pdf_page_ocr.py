"""
Tests for page-level OCR of mixed PDFs and OCR language settings.

Patient-portal exports mix typed notes (with a text layer) and faxed or
scanned outside reports (images whose only text is the printed header and
footer). The preprocessor used to label a whole PDF "text" if its first
pages had text, so every scanned page after them was silently skipped.

Covers:
  - Only image-only pages are picked for OCR; text and blank pages are not
  - Headers and footers repeated across pages don't count as content
  - Vector-drawn pages (text printed as outlines) are picked for OCR
  - process() merges OCR text into a mostly digital PDF, marked source "ocr"
  - OCR text that is not clearly longer does not replace the text layer
  - A fully digital PDF never calls OCR
  - OCR language list: default, environment override, Tesseract mapping
  - Page OCR renders only the requested pages and deletes its temp images
  - (macOS only) Apple Vision keeps German umlauts with the language list
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fitz  # PyMuPDF
import pytest

from src.extraction import ocr as ocr_module
from src.extraction.ocr import OCREngine, ocr_languages, tesseract_language_string
from src.extraction.preprocessor import Preprocessor
from src.models import FileType

HEADER = "Example Health Services   Patient: SAMPLE, TEST   DOB: 01/01/1970"
NOTE = (
    "Clinic note. Seen for follow-up of seasonal allergies. Symptoms improved "
    "on the current regimen. Exam unremarkable. Plan: continue the current "
    "medication and return in six months. "
) * 3
SCAN_TEXT = (
    "OUTSIDE HOSPITAL REPORT. Hematology consultation. Laboratory studies were "
    "within normal limits. Recommend observation and follow-up as needed. "
) * 3


class _PreprocessorDB:
    def is_duplicate(self, _sha256_hash):
        return False

    def get_file_state_by_hash(self, _sha256_hash):
        return None

    def upsert_file_state(self, **_kwargs):
        return None


def _footer(page_number, total):
    return f"Example Health Services   Page {page_number} of {total}   Printed 1/2/2026"


def _scan_png(text):
    """Rasterize text the way a fax or scanner would deliver it."""
    src = fitz.open()
    page = src.new_page(width=612, height=792)
    page.insert_textbox(fitz.Rect(72, 72, 540, 720), text, fontsize=12)
    data = page.get_pixmap(dpi=100).tobytes("png")
    src.close()
    return data


def _make_record(path, layout):
    """Build a PDF; layout items are "text", "scan", "vector" or "blank"."""
    doc = fitz.open()
    total = len(layout)
    for number, kind in enumerate(layout, start=1):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 40), HEADER, fontsize=9)
        page.insert_text((72, 770), _footer(number, total), fontsize=9)
        if kind == "text":
            page.insert_textbox(fitz.Rect(72, 72, 540, 720), NOTE, fontsize=11)
        elif kind == "scan":
            page.insert_image(fitz.Rect(36, 60, 576, 750), stream=_scan_png(SCAN_TEXT))
        elif kind == "vector":
            # Text printed as outlines: many short paths, no text layer
            for row in range(30):
                for col in range(6):
                    x, y = 72 + col * 70, 90 + row * 20
                    page.draw_line(fitz.Point(x, y), fitz.Point(x + 50, y))
        elif kind == "form":
            # A table or form grid: a few dozen rules around little text
            for row in range(20):
                y = 90 + row * 30
                page.draw_line(fitz.Point(72, y), fitz.Point(540, y))
            for col in range(8):
                x = 72 + col * 66
                page.draw_line(fitz.Point(x, 90), fitz.Point(x, 660))
    doc.save(str(path))
    doc.close()
    return path


def _stub_ocr(texts_by_page, calls):
    def fake(self, pdf_path, page_numbers):
        calls.append(list(page_numbers))
        return {n: texts_by_page[n] for n in page_numbers if n in texts_by_page}
    return fake


def test_only_image_only_pages_need_ocr(tmp_path):
    pdf = _make_record(tmp_path / "record.pdf", ["text", "scan", "blank", "text", "text"])
    assert Preprocessor(_PreprocessorDB()).find_pages_needing_ocr(pdf) == [2]


def test_vector_drawn_page_needs_ocr_but_form_grid_does_not(tmp_path):
    pdf = _make_record(tmp_path / "record.pdf", ["text", "vector", "form", "text"])
    assert Preprocessor(_PreprocessorDB()).find_pages_needing_ocr(pdf) == [2]


def test_process_reads_scanned_pages_inside_a_digital_pdf(tmp_path, monkeypatch):
    """Regression: a PDF whose first page has text used to skip all scans."""
    pdf = _make_record(tmp_path / "record.pdf", ["text", "text", "scan", "text", "scan"])
    calls = []
    monkeypatch.setattr(
        Preprocessor,
        "_ocr_pages",
        _stub_ocr({3: SCAN_TEXT, 5: SCAN_TEXT}, calls),
    )

    preprocessor = Preprocessor(_PreprocessorDB())
    assert preprocessor.classify_file(pdf) == FileType.PDF_TEXT
    result = preprocessor.process(pdf)

    assert calls == [[3, 5]]
    pages = {p["page"]: p for p in result["pages"]}
    assert sorted(pages) == [1, 2, 3, 4, 5]
    assert pages[3]["source"] == "ocr" and "OUTSIDE HOSPITAL REPORT" in pages[3]["text"]
    assert pages[5]["source"] == "ocr"
    assert "source" not in pages[1] and "Clinic note" in pages[1]["text"]
    assert "OUTSIDE HOSPITAL REPORT" in result["text"]


def test_short_ocr_text_does_not_replace_text_layer(tmp_path, monkeypatch):
    pdf = _make_record(tmp_path / "record.pdf", ["text", "scan", "text"])
    monkeypatch.setattr(Preprocessor, "_ocr_pages", _stub_ocr({2: "Page 2"}, []))

    pages = Preprocessor(_PreprocessorDB()).extract_pdf_pages(pdf)

    page_two = next(p for p in pages if p["page"] == 2)
    assert "source" not in page_two
    assert "Example Health Services" in page_two["text"]


def test_fully_digital_pdf_never_calls_ocr(tmp_path, monkeypatch):
    pdf = _make_record(tmp_path / "record.pdf", ["text", "text", "text", "text"])
    calls = []
    monkeypatch.setattr(Preprocessor, "_ocr_pages", _stub_ocr({}, calls))

    pages = Preprocessor(_PreprocessorDB()).extract_pdf_pages(pdf)

    assert calls == []
    assert [p["page"] for p in pages] == [1, 2, 3, 4]


def test_ocr_language_defaults_and_override(monkeypatch):
    monkeypatch.delenv("MEDPREP_OCR_LANGUAGES", raising=False)
    assert ocr_languages() == list(ocr_module.DEFAULT_OCR_LANGUAGES)
    assert "de-DE" in ocr_languages()

    monkeypatch.setenv("MEDPREP_OCR_LANGUAGES", " de-DE, en-US ,")
    assert ocr_languages() == ["de-DE", "en-US"]
    assert OCREngine().languages == ["de-DE", "en-US"]
    assert OCREngine(languages=["fr-FR"]).languages == ["fr-FR"]


def test_tesseract_language_string_uses_installed_packs():
    languages = ["en-US", "de-DE", "fr-FR", "en-GB"]
    assert tesseract_language_string(languages, {"eng", "deu"}) == "eng+deu"
    assert tesseract_language_string(languages, set()) == "eng"
    assert tesseract_language_string(["xx-YY"], {"eng"}) == "eng"


def test_page_ocr_renders_only_requested_pages_and_cleans_up(tmp_path, monkeypatch):
    pdf = _make_record(tmp_path / "record.pdf", ["text", "scan", "text", "scan"])
    seen = []

    def fake_ocr_image(self, image_path):
        seen.append(image_path)
        assert image_path.exists()
        return f"text of {image_path.name}"

    monkeypatch.setattr(OCREngine, "ocr_image", fake_ocr_image)

    texts = OCREngine(languages=["en-US"]).ocr_pdf_pages(pdf, [2, 4, 99])

    assert sorted(texts) == [2, 4]
    assert [p.name for p in seen] == ["page_2.png", "page_4.png"]
    assert not seen[0].parent.exists()

    # An empty list means no pages, not the whole document
    assert OCREngine(languages=["en-US"]).ocr_pdf_pages(pdf, []) == {}
    assert len(seen) == 2


def _vision_available():
    try:
        import Vision  # noqa: F401
        return True
    except Exception:
        return False


@pytest.mark.skipif(
    sys.platform != "darwin" or not _vision_available(),
    reason="Apple Vision is only available on macOS",
)
def test_vision_keeps_german_umlauts(tmp_path):
    doc = fitz.open()
    page = doc.new_page(width=612, height=300)
    page.insert_text((40, 100), "Übelkeit und Bauchschmerzen seit drei Wochen.", fontsize=20)
    page.insert_text((40, 160), "Körpergröße 168 cm, Gewicht 54 kg.", fontsize=20)
    image = tmp_path / "german.png"
    page.get_pixmap(dpi=200).save(str(image))
    doc.close()

    text = OCREngine(languages=["de-DE", "en-US"]).ocr_image(image) or ""

    assert "Übelkeit" in text
    assert "Körpergröße" in text
