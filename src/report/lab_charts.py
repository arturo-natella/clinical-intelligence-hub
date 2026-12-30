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

from src.analysis.flag_questions import TYPICAL, beside_the_newest, critical_note, in_order, lab_name, range_text
from src.analysis.med_lab_mapping import BEYOND_BOTH, dosed_by_inr, inr_goals, inr_words, raised_by_dose
from src.standardization.loinc import is_typical_range
from src.standardization.record_categories import (
    FLAG_ONLY_TEXT, against, is_flagged, lab_flag, lab_result_text, lab_test_key, mark_differs, mark_text, marked_critical,
    newest_results, number_text, plain_number, rank, result_day, unit_key,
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


def _is_outside(lab, value, ranged) -> bool:
    """ranged: the entry whose range is drawn, for a result that came without one."""
    low, high = map((lab if range_text(lab) else ranged).get, ("reference_low", "reference_high"))
    return is_flagged(lab_flag(lab)) or (low is not None and value < low) or (high is not None and value > high)


def _in_numbers(results) -> list:
    """A test's results in numbers up to today, in the order given: (entry, value, day)."""
    return [(lab, float(value), day) for lab in results
            if (value := plain_number(lab)) is not None and (day := measured_on(lab)) and day <= date.today()]


def newest_in_words(labs, standing=None) -> dict:
    """test -> its newest result up to today that is no plain number: ">8.0", "Trace", or only a mark."""
    found = {}
    for lab in newest_results(labs or [], standing):
        if plain_number(lab) is None and (day := measured_on(lab)) and day <= date.today():
            found.setdefault(lab_test_key(lab), lab)
    return found


def in_words(lab, own_goal=False) -> dict:
    """What to say about a result that no line can hold. own_goal: an INR on warfarin, which has goals of its own.

    outside: marked in the records, or surely beyond the range. kind: good news, bad news or "watch" for neither.
    """
    day, flag, result = measured_on(lab), mark_text(lab), lab_result_text(lab)
    side = "" if own_goal else against(lab, lab.get("reference_low"), lab.get("reference_high"))
    outside = inr_goals(lab) in BEYOND_BOTH if own_goal else is_flagged(flag) or side in ("below", "above")
    on_day = f"({day:%b} {day.day}, {day.year})"
    mark = f", marked {flag} in the records" if flag and (is_flagged(flag) or not side) else (
        f", {'inside' if side == 'within' else side} {'the typical' if is_typical_range(lab) else 'its'} range "
        f"({range_text(lab)})" + (f", though the records mark it {flag}" if flag and side != "within" else "") if side else "")
    says = f"The newest result is {result} {on_day}{mark}. It isn't an exact number, so it can't be drawn or compared."
    was = f"was {result}"
    if result == FLAG_ONLY_TEXT:
        says = f"The newest result {on_day} has no value in the records, only the mark {flag}."
        was, mark, result = f"was marked {flag}", "", "value not recorded"
    good = not own_goal and (side == "within" or flag)
    return {"day": day, "result": result, "was": was, "mark": mark, "says": says, "outside": outside,
            "kind": "bad" if outside else "good" if good else "watch"}


def outside_now(item) -> bool:
    """Whether the newest result of a test is outside, also when it can't be drawn."""
    return item["newer"]["outside"] if item["newer"] else item["points"][-1][2]


def how_off(item) -> str:
    """How the newest result is off: by its mark, or by its side of the range. '' for one that isn't."""
    if item["newer"]:
        return item["newer"]["mark"]
    if is_flagged(item["mark"]):
        return f", marked {item['mark']} in the records"
    side = against({"value": item["points"][-1][1]}, item["low"], item["high"])
    return f", {side} {'the typical' if item['typical'] else 'its'} range" if side in ("below", "above") else ""


def _in_one_unit(dated) -> list:
    """The entries in the unit of the newest one.

    One without a unit joins the others when its value is of their size: 6.1 beside 5.8 %, and not 43.
    """
    unit = next((unit_key(lab) for lab, _, _ in dated if unit_key(lab)), "")
    values = [value for lab, value, _ in dated if unit_key(lab) == unit]
    low, high = min(min(values) / 2, min(values) * 2), max(max(values) / 2, max(values) * 2)

    def fits(entry):
        return unit_key(entry[0]) == unit or (not unit_key(entry[0]) and low <= entry[1] <= high)

    return [entry for entry in dated if (fits(entry) if fits(dated[0]) else not unit_key(entry[0]))]


def borrowed_ranges(results) -> dict:
    """id(result) -> the entry whose range it is read against, for each of a test's results (newest first) that came
    without one and stands in one line with others that have one."""
    numbers = [(lab, value, None) for lab in results if (value := plain_number(lab)) is not None]
    alike = _in_one_unit(numbers) if numbers else []
    ranged = next((lab for lab, _, _ in alike if range_text(lab)), None)
    return {id(lab): ranged for lab, _, _ in alike if not range_text(lab)} if ranged else {}


def in_no_one_unit(labs, days=MIN_DAYS) -> list:
    """The tests with enough results, but not in one unit: no line can hold them."""
    return [lab_name(dated[0][0]) for dated in map(_in_numbers, in_order({"labs": labs}, []).tests)
            if len({day for _, _, day in dated}) >= days > len({day for _, _, day in _in_one_unit(dated)})]


def without_a_day(labs) -> list:
    """Results with no day, or one still to come. series draws none of them, and says which are off."""
    return [lab for lab in labs or [] if not result_day(lab)]


def dated_ahead(labs) -> list:
    """Results with a day that is still to come, so probably misread: none of them is drawn."""
    return [f"{lab_name(lab)} ({day:%b} {day.day}, {day.year})" for lab in labs or []
            if (day := measured_on(lab)) and day > date.today()]


def beside_the_mark(item, where) -> str:
    """Where a marked newest result lies: ", though it's inside the typical range", or ", and it's above it" for a
    critical one."""
    newest = {"value": item["points"][-1][1], "flag": item["mark"]}
    side = against(newest, item["low"], item["high"])
    link = "though" if mark_differs(newest, item["low"], item["high"]) else "and"
    return f", {link} it's {'inside' if side == 'within' else side} {where}" if item["range"] else ""


def _other_mark(item, newest) -> str:
    low, high = item["low"], item["high"]
    if marked := next((lab for lab in newest if is_flagged(lab_flag(lab))), None):
        return mark_text(marked) if mark_differs(marked, low, high) or marked_critical(marked) else ""
    outside = item["typical"] and against({"value": item["points"][-1][1]}, low, high) in ("below", "above")
    return mark_text(next((lab for lab in newest if lab_flag(lab)), {})) if outside else ""


def series(labs, days=MIN_DAYS, medicines=()) -> list:
    """Every test measured on three or more days (or the number given) in one unit.

    Tests whose newest result is outside its range come first, the farthest outside before
    the others, then those that changed most.

    medicines: as the chart reads them (one_axis.medicines_of). An INR isn't judged by the usual range
    when warfarin was taken: "unfit" says so, and "notes" hold what else a reader has to know.
    newer: a newest result that is no plain number, like ">8.0". The last point is not the newest then.
    typical: the range may be the app's own (loinc.is_typical_range), and every text about it says so.
    points: by day, and of one day the one that counts as the newest last (flag_questions.in_order).
    aside: "also 7.5 mmol/L, date unclear" when a result is off that no day puts in order. None is drawn, "notes" say each.
    mark: what the records call the newest point when its range says something else: "High" inside or below the
    range or without one, "Normal" outside a typical one. A critical mark always, for no range says as much.
    flag: the mark of the last point, whatever its range says.
    by_dose: some of the results were raised on purpose by a dose of warfarin, so a line through them foretells nothing.
    """
    found, order = [], in_order({"labs": labs}, medicines)

    def beyond_goal(lab, value, day, ranged):
        return inr_goals(lab) in BEYOND_BOTH if dosed_by_inr(lab, day, medicines) else _is_outside(lab, value, ranged)

    for results in order.tests:
        dated = _in_numbers(results)
        dated = _in_one_unit(dated) if dated else []
        if len({day for _, _, day in dated}) < days:
            continue
        ranged, places = next((lab for lab, _, _ in dated if range_text(lab)), {}), {}
        for lab, value, day in dated:  # the same value twice on one day is one point, where the one that counts stands
            places.setdefault((day, value), beyond_goal(lab, value, day, ranged))
        points = [(day, value, outside) for (day, value), outside in reversed(places.items())]
        unit = next((lab["unit"] for lab, _, _ in dated if unit_key(lab)), "")
        item = {
            "name": lab_name(dated[0][0]), "unit": unit, "points": points,
            "low": ranged.get("reference_low"), "high": ranged.get("reference_high"),
            "range": range_text(ranged), "typical": is_typical_range(ranged), "unfit": "", "notes": [], "newer": None,
            "by_dose": any(raised_by_dose(lab, day, medicines) for lab, _, day in dated),
            "sources": {(day, value): lab.get("provenance") or {} for lab, value, day in reversed(dated)},
        }
        newest, last = dated[0][0], next(iter(newest_in_words(results, order.standing).values()), None)
        if last and rank(last, order.standing) > rank(newest, order.standing):
            newest, item["newer"] = last, in_words(last, bool(dosed_by_inr(last, measured_on(last), medicines)))
        at_the_end = [lab for lab, value, day in dated if (day, value) == points[-1][:2]]
        item["flag"] = next((mark_text(lab) for lab in at_the_end if is_flagged(lab_flag(lab))), "")
        item["mark"] = "" if item["newer"] else _other_mark(item, at_the_end)
        if thinner := dosed_by_inr(newest, measured_on(newest), medicines):
            item.update(low=None, high=None, range="", typical=False, mark="",
                        unfit=f"The range doesn't fit with {thinner['name']}",
                        notes=[inr_words(thinner, newest, range_text(newest) or item["range"])])
        beside = [lab for lab in order.alone if lab_test_key(lab) == lab_test_key(newest)]
        item["aside"] = f"also {' and '.join(map(lab_result_text, beside))}, date unclear" if beside else ""
        urgent = critical_note(newest)
        item["notes"] = [*([(f"The records mark the newest result {mark_text(newest)}. " if thinner else "") + urgent] if urgent else []),
                         *(beside_the_newest(lab, order) for lab in beside), *item["notes"]]
        bare = sum(1 for lab, _, _ in dated if unit and not unit_key(lab))
        if bare:
            item["notes"].append(f"{'One result has' if bare == 1 else f'{bare} results have'} no unit in the records and "
                                 f"{'is' if bare == 1 else 'are'} read in {unit}, like the others.")
        found.append(item)
    first_last = lambda item: (item["points"][0][1], item["points"][-1][1])

    def beyond(item):
        """How far the newest result is beyond the edge of its range, as a share of that edge."""
        value, low, high = item["points"][-1][1], item["low"], item["high"]
        edge = high if high is not None and value > high else low if low is not None and value < low else None
        return abs(value - edge) / (abs(edge) or 1) if edge is not None else 0

    found.sort(key=lambda item: (
        not (item["newer"] and item["newer"]["outside"]),
        not outside_now(item),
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


def add_lab_charts(doc, labs, level=1, without=(), medicines=()) -> int:
    """Put the charts into a Word document; returns how many there are. without: tests that have a chart already."""
    from docx.oxml import OxmlElement
    from docx.shared import Inches, Pt, RGBColor

    found = [item for item in series(labs, medicines=medicines) if item["name"] not in without]
    if not found:
        return 0
    shown, rest = found[:MAX_CHARTS], found[MAX_CHARTS:]
    doc.add_heading("Lab Results Over Time", level=level).paragraph_format.page_break_before = not without
    key = doc.add_paragraph().add_run(
        f"Every {'other ' if without else ''}test measured on three or more days, as it stands in the records. "
        "● outside the reference range   ○ inside it   Gray band: the reference range."
        + (f" {TYPICAL}" if any(item["typical"] for item in shown) else ""))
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
            whose = "Typical range: " if item["typical"] else "Reference range: "
            title.add_run(f"{item['name']}{f' ({item_unit})' if (item_unit := item['unit']) else ''}").bold = True
            small(title, f"\n{item['unfit'] or whose + (item['range'] or 'not in the records')}")
            try:
                picture = cell.add_paragraph()
                picture.paragraph_format.space_after = Pt(0)
                run = picture.add_run()
                run.add_picture(draw(item), width=Inches(2.65))
                run._r.xpath(".//wp:docPr")[0].set("descr", f"{item['name']} over time. {_values_line(item)}")
            except Exception as e:  # the values below still tell it
                logger.error("Lab chart could not be drawn (error_type=%s)", type(e).__name__)
            values = cell.add_paragraph()
            small(values, "\n".join([*([item["newer"]["says"]] if item["newer"] else []), _values_line(item), *item["notes"]]))
            values.paragraph_format.space_after = Pt(5)
    if rest:
        small(doc.add_paragraph(), f"{len(rest)} more {'test was' if len(rest) == 1 else 'tests were'} "
                                   "measured on three or more days: "
                                   + ", ".join(item["name"] for item in rest) + ".")
    return len(shown)
