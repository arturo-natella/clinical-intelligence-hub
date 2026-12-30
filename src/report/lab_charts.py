"""
Clinical Intelligence Hub: lab results over time, for the printed page

Small charts a doctor can read at a glance: the measured values, the days they were
measured, and the reference range. No forecast and no judgment. A line through three
results predicts nothing, and drawing conclusions is the doctor's part.
"""

import io
import logging
import math
from datetime import date

from src.analysis.flag_questions import lab_name, range_text
from src.standardization.record_categories import (
    is_flagged, lab_flag, lab_test_key, newest_results, number_text, plain_number, unit_key,
)

logger = logging.getLogger("CIH-LabCharts")

MIN_DAYS = 3        # fewer show no course
MAX_CHARTS = 8      # one printed page
CONVERSATION_STARTER = (
    "For a conversation with your doctor. This is not a diagnosis: it gathers what is in your "
    "records and entries, and questions that may be worth asking.")
_INK, _GRAY, _GRID, _BAND = "#191919", "#666666", "#e7e7e7", "#ececec"
_INSIDE, _OUTSIDE = "#257de0", "#dc3c3d"


def measured_on(lab):
    try:
        return date.fromisoformat(str(lab.get("test_date") or lab.get("date") or lab.get("collected_date"))[:10])
    except ValueError:
        return None


def _is_outside(lab, value) -> bool:
    low, high = lab.get("reference_low"), lab.get("reference_high")
    return is_flagged(lab_flag(lab)) or (low is not None and value < low) or (high is not None and value > high)


def series(labs, days=MIN_DAYS) -> list:
    """Every test measured on three or more days (or the number given) in one unit.

    Tests whose newest result is outside its range come first, the farthest outside before
    the others, then those that changed most.
    """
    groups = {}
    for lab in labs or []:
        groups.setdefault(lab_test_key(lab), []).append(lab)
    found = []
    for entries in groups.values():
        dated = [(lab, plain_number(lab), measured_on(lab)) for lab in newest_results(entries)]
        dated = [entry for entry in dated if entry[1] is not None and entry[2]]
        dated = [entry for entry in dated if unit_key(entry[0]) == unit_key(dated[0][0])]
        points = sorted({(day, float(value), _is_outside(lab, value)) for lab, value, day in dated})
        if len({day for day, _, _ in points}) < days:
            continue
        newest = dated[0][0]
        ranged = next((lab for lab, _, _ in dated if range_text(lab)), {})
        found.append({
            "name": lab_name(newest), "unit": newest.get("unit") or "", "points": points,
            "low": ranged.get("reference_low"), "high": ranged.get("reference_high"),
            "range": range_text(ranged),
            "sources": {(day, float(value)): lab.get("provenance") or {} for lab, value, day in reversed(dated)},
        })
    first_last = lambda item: (item["points"][0][1], item["points"][-1][1])

    def beyond(item):
        """How far the newest result is beyond the edge of its range, as a share of that edge."""
        value, low, high = item["points"][-1][1], item["low"], item["high"]
        edge = high if high is not None and value > high else low if low is not None and value < low else None
        return abs(value - edge) / (abs(edge) or 1) if edge is not None else 0

    found.sort(key=lambda item: (
        not item["points"][-1][2],
        -beyond(item),
        -abs(first_last(item)[1] - first_last(item)[0]) / (abs(first_last(item)[0]) or 1),
        item["name"],
    ))
    return found


def _ticks(low, high) -> list:
    """Two to five round values between low and high."""
    raw = (high - low) / 4
    size = 10 ** math.floor(math.log10(raw))
    step = next(size * m for m in (1, 2, 2.5, 5, 10) if size * m >= raw)
    first = math.ceil(low / step - 1e-9)
    return [round(step * i, 10) for i in range(first, int(math.floor(high / step + 1e-9)) + 1)]


def limits(item) -> tuple:
    """The lowest and the highest value in the picture, with room for the labels."""
    values = [value for _, value, _ in item["points"]]
    low, high = min(values), max(values)
    edges = [edge for edge in (item["low"], item["high"]) if edge is not None]
    if edges:  # the edge nearest to the results belongs in the picture, a far one doesn't
        near = min(edges, key=lambda edge: max(low - edge, edge - high) if edge < low or edge > high
                   else min(edge - low, high - edge))
        low, high = min(low, near), max(high, near)
    room = (high - low) * 0.22 or abs(high) * 0.1 or 1
    return low - room, high + room


def _month(day) -> str:
    return f"{day:%b %Y}"


def draw(item) -> io.BytesIO:
    """One chart as a PNG, sharp at three inches wide on paper."""
    from PIL import Image, ImageDraw, ImageFont

    k = 2  # drawn twice as large, then scaled down, for smooth lines
    width, height = 930 * k, 400 * k
    x0, x1, y0, y1 = 120 * k, width - 60 * k, 24 * k, height - 62 * k
    image = Image.new("RGB", (width, height), "white")
    pen, font = ImageDraw.Draw(image), ImageFont.load_default(33 * k)

    points = item["points"]
    values = [value for _, value, _ in points]
    low, high = limits(item)
    first, last = points[0][0], points[-1][0]
    span = (last - first).days or 1

    def across(day):
        return x0 + 34 * k + (x1 - x0 - 68 * k) * (day - first).days / span

    def up(value):
        return y1 - (y1 - y0) * (min(max(value, low), high) - low) / (high - low)

    if item["low"] is not None or item["high"] is not None:
        top = up(item["high"]) if item["high"] is not None else y0
        bottom = up(item["low"]) if item["low"] is not None else y1
        if bottom > top:
            pen.rectangle([x0, top, x1, bottom], fill=_BAND)
    for tick in _ticks(low, high):
        pen.line([x0, up(tick), x1, up(tick)], fill="#d8d8d8", width=2 * k)
        pen.text((x0 - 14 * k, up(tick)), number_text(tick), font=font, fill=_GRAY, anchor="rm")

    path = [(across(day), up(value)) for day, value, _ in points]
    pen.line(path, fill=_INSIDE, width=5 * k, joint="curve")
    for (x, y), (_, _, outside) in zip(path, points):
        r = 12 * k
        pen.ellipse([x - r - 4 * k, y - r - 4 * k, x + r + 4 * k, y + r + 4 * k], fill="white")
        if outside:
            pen.ellipse([x - r, y - r, x + r, y + r], fill=_OUTSIDE)
        else:
            pen.ellipse([x - r, y - r, x + r, y + r], fill="white", outline=_INSIDE, width=5 * k)

    # The first and the newest value, on the side the line leaves free
    for at, beside in ((0, 1), (-1, -2)):
        below = values[beside] > values[at]
        x, y = path[at]
        pen.text((x, y + (24 if below else -24) * k), number_text(values[at]), font=font, fill=_INK,
                 anchor="mt" if below else "mb", stroke_width=5 * k, stroke_fill="white")
    pen.text((path[0][0], height - 10 * k), _month(first), font=font, fill=_GRAY, anchor="mb")
    pen.text((path[-1][0], height - 10 * k), _month(last), font=font, fill=_GRAY, anchor="mb")

    out = io.BytesIO()
    image.resize((width // k, height // k), Image.LANCZOS).save(out, "PNG", dpi=(300, 300))
    out.seek(0)
    return out


def _values_line(item, most=6) -> str:
    points = item["points"]
    text = " · ".join(f"{_month(day)}: {number_text(value)}" for day, value, _ in points[-most:])
    return text if len(points) <= most else f"Newest {most} of {len(points)}: {text}"


def add_lab_charts(doc, labs, level=1, without=()) -> int:
    """Put the charts into a Word document; returns how many there are. without: tests that have a chart already."""
    from docx.oxml import OxmlElement
    from docx.shared import Inches, Pt, RGBColor

    found = [item for item in series(labs) if item["name"] not in without]
    if not found:
        return 0
    shown, rest = found[:MAX_CHARTS], found[MAX_CHARTS:]
    doc.add_heading("Lab Results Over Time", level=level).paragraph_format.page_break_before = not without
    key = doc.add_paragraph().add_run(
        f"Every {'other ' if without else ''}test measured on three or more days, as it stands in the records. "
        "● outside the reference range   ○ inside it   Gray band: the reference range.")
    key.font.size = Pt(9)

    def small(paragraph, text):
        run = paragraph.add_run(text)
        run.font.size, run.font.color.rgb = Pt(8.5), RGBColor(0x55, 0x55, 0x55)
        paragraph.paragraph_format.space_after = Pt(0)

    table = doc.add_table(rows=0, cols=2)
    for i in range(0, len(shown), 2):
        row = table.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for cell, item in zip(row.cells, shown[i:i + 2]):
            title = cell.paragraphs[0]
            title.add_run(f"{item['name']}{f' ({item_unit})' if (item_unit := item['unit']) else ''}").bold = True
            small(title, f"\nReference range: {item['range'] or 'not in the records'}")
            try:
                picture = cell.add_paragraph()
                picture.paragraph_format.space_after = Pt(0)
                run = picture.add_run()
                run.add_picture(draw(item), width=Inches(2.65))
                run._r.xpath(".//wp:docPr")[0].set("descr", f"{item['name']} over time. {_values_line(item)}")
            except Exception as e:  # the values below still tell it
                logger.error("Lab chart could not be drawn (error_type=%s)", type(e).__name__)
            values = cell.add_paragraph()
            small(values, _values_line(item))
            values.paragraph_format.space_after = Pt(5)
    if rest:
        small(doc.add_paragraph(), f"{len(rest)} more {'test was' if len(rest) == 1 else 'tests were'} "
                                   "measured on three or more days: "
                                   + ", ".join(item["name"] for item in rest) + ".")
    return len(shown)
