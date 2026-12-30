"""
Clinical Intelligence Hub — Lab trends

For every lab test with three or more results in one unit: a straight line through them,
which way it goes, and where it would be in 6 and 12 months. That is arithmetic, not a
forecast, and every text says so. How well the results fit the line says how straight they
lie, not how sure anybody can be of the next one.

The unit is the lab's own. The range is the one saved with the results: the lab's, or a typical one from the
app's own table, which is wrong for some people. The page says which (loinc.is_typical_range).
Results are gathered by lab_charts.series, like those of the chart.

Results feed into:
  - Trajectories page (D3 line charts, with the medicines as bars)
  - Doctor visit printout, section 8b
"""

import logging
import math
import re
from collections import Counter
from datetime import date, timedelta
from typing import Optional

from src.analysis.flag_questions import TYPICAL, day_text
from src.standardization.record_categories import is_flagged, number_text

logger = logging.getLogger("CIH-Trajectory")


_FIT = {"close": "The results lie close to one line.", "loose": "The results lie roughly along one line."}


class TrajectoryForecaster:
    """Puts a straight line through the results of each lab test with 3+ data points."""

    def analyze(self, profile_data: dict) -> dict:
        """
        Returns:
        {
            "trajectories": [
                {
                    "test_name": "HbA1c",
                    "unit": "%",
                    "data_points": [
                        {"date": "2025-01-15", "value": 5.4, "days_from_first": 0},
                        {"date": "2025-06-15", "value": 5.7, "days_from_first": 151},
                        ...
                    ],
                    "trend": {
                        "direction": "rising",  # rising/falling/stable/varying
                        "slope_per_month": 0.06,
                        "r_squared": 0.94,
                        "fit": "close",         # close (r²>0.7), loose, scattered
                    },
                    "newest": "5.9 %",          # also one no line can hold: ">14 %"
                    "about": "Rising from 5.4 to 5.9 % between January 2025 and February 2026 (4 results). ...",
                    "ahead": "If it went on in a straight line: 6.1 % in 6 months, 6.5 % in 12 months.",
                    "question": "My HbA1c went from 5.4 to 5.9 %. Should we keep an eye on it, ...",
                    # None, like "ahead", where a line says nothing, and beyond the time the results reach back
                    "projection_6mo": {
                        "date": "2026-08-28",
                        "value": 6.1,
                        "ci_low": 5.8,
                        "ci_high": 6.4,
                    },
                    "projection_12mo": {
                        "date": "2027-02-28",
                        "value": 6.5,
                        "ci_low": 5.9,
                        "ci_high": 7.1,
                    },
                    "reference_range": {"low": 4.0, "high": 6.0},  # or None
                    "typical_range": False,                        # it may be the app's own
                    "unfit": "",                                   # why no range is used
                    "warnings": [
                        {
                            "type": "threshold_crossing",
                            "message": "If it went on in a straight line, it would pass the upper end of its range ...",
                            "crossing_date": "2026-04-15",
                            "threshold": 6.0,
                        },
                    ],
                    "trend_line": [
                        {"date": "2025-01-15", "value": 5.38},
                        {"date": "2027-02-28", "value": 6.5},
                    ],
                    "medicines": [{"name": "Metformin", "dose": "1000mg", "since": "At this dose since ...",
                                   "doses": [{"start": "2020-04-01", "end": None, "dose": "1000mg"}],
                                   "logged": [{"name": "Nausea", "text": "linked by you: twice, ..."}]}],
                    "medicine_notes": ["That things happen at the same time doesn't mean one led to the other."],
                },
            ],
            "summary": {
                "total_tracked": 5,
                "rising_count": 2,
                "falling_count": 1,
                "stable_count": 2,
                "varying_count": 0,
                "warnings_count": 1,
            },
            "left_out": [],  # sentences about results that no line can hold
        }
        """
        timeline = profile_data.get("clinical_timeline") or {}
        labs = timeline.get("labs") or []
        from src.report.lab_charts import dated_ahead, in_no_one_unit, series

        # Anomaly detection integration
        try:
            from src.analysis.anomaly_investigator import AnomalyInvestigator
            anomaly_investigator = AnomalyInvestigator()
        except Exception as exc:
            logger.warning(
                "Could not load AnomalyInvestigator (error_type=%s)",
                type(exc).__name__,
            )
            anomaly_investigator = None

        medicines = self._medicines(timeline)
        trajectories = []
        directions = Counter()
        total_warnings = 0

        for item in series(labs, medicines=[medicine for medicine, _ in medicines]):
            trajectory = self._analyze_test(item)
            if trajectory:
                trajectory.update(self._medicines_of(trajectory, medicines))

                # Detect anomalies for this trajectory
                if anomaly_investigator:
                    try:
                        anomalies = anomaly_investigator.detect_anomalies(trajectory)
                        trajectory["anomalies"] = anomalies
                    except Exception as exc:
                        logger.warning(
                            "Anomaly detection failed for one trajectory "
                            "(error_type=%s)",
                            type(exc).__name__,
                        )
                        trajectory["anomalies"] = []
                else:
                    trajectory["anomalies"] = []

                trajectories.append(trajectory)
                directions[trajectory["trend"]["direction"]] += 1
                total_warnings += len(trajectory.get("warnings", []))

        # Sort by warning count (most concerning first), then by r²
        trajectories.sort(key=lambda t: (
            -len(t.get("warnings", [])),
            -t["trend"].get("r_squared", 0),
        ))

        return {
            "trajectories": trajectories,
            "summary": {
                "total_tracked": len(trajectories),
                "rising_count": directions["rising"],
                "falling_count": directions["falling"],
                "stable_count": directions["stable"],
                "varying_count": directions["varying"],
                "warnings_count": total_warnings,
            },
            "left_out": [f"{title}: {', '.join(names)}." for title, names in (
                ("Tests whose results aren't in one unit", in_no_one_unit(labs)),
                ("Results left out because their day is still to come", dated_ahead(labs))) if names]
            + ([TYPICAL] if any(trend["typical_range"] for trend in trajectories) else []),
        }

    # ── Internal Methods ─────────────────────────────────

    @staticmethod
    def _medicines(timeline: dict) -> list:
        """Every medicine as the app's chart reads it, beside its row for the page:
        one row with all its doses, and what the person logged with it."""
        from src.report.one_axis import medicines_of
        from src.report.treatment_response import _felt, _since

        today = date.today()
        return [(med, {
            "name": med["name"],
            "dose": med["periods"][-1][2] if med["periods"] else str(med["record"].get("dosage") or med["record"].get("dose") or ""),
            "since": _since(med),
            "doses": [{"start": start.isoformat(), "end": end and end.isoformat(), "dose": dose}
                      for start, end, dose in med["periods"]],
            "logged": [{"name": row[2], "text": row[4]} for row in _felt(timeline.get("symptoms"), med, today)],
        }) for med in medicines_of(timeline, today)]

    @staticmethod
    def _medicines_of(trajectory: dict, medicines: list) -> dict:
        """The medicines that act on this test and were taken in its time, and those whose dose it decides about."""
        from src.report.one_axis import _acts_on, dosed_words

        test, first = trajectory["test_name"], trajectory["data_points"][0]["date"]
        mine = [row for med, row in medicines if _acts_on(med, test)
                and not (row["doses"] and row["doses"][-1]["end"] and row["doses"][-1]["end"] < first)]
        notes = ["That things happen at the same time doesn't mean one led to the other." if mine else
                 "The app's list names none of the medicines in your records for this test."] if medicines else []
        dosed = dosed_words([med for med, _ in medicines], test)
        return {"medicines": mine, "medicine_notes": notes + ([dosed] if dosed else [])}

    def _analyze_test(self, item: dict) -> Optional[dict]:
        """A straight line through one test's results, and what can be said about it."""
        from src.report.lab_charts import how_off, outside_now

        # Convert dates to days from first measurement
        first_date, last_date = item["points"][0][0], item["points"][-1][0]
        xs = [(day - first_date).days for day, _, _ in item["points"]]
        ys = [value for _, value, _ in item["points"]]
        unit, back = item["unit"], xs[-1]  # how many days the results reach back

        n = len(xs)

        # Linear regression: y = mx + b
        sum_x = sum(xs)
        sum_y = sum(ys)
        sum_xy = sum(x * y for x, y in zip(xs, ys))
        sum_x2 = sum(x * x for x in xs)

        denom = n * sum_x2 - sum_x * sum_x
        if denom == 0:
            return None

        slope = (n * sum_xy - sum_x * sum_y) / denom
        intercept = (sum_y - slope * sum_x) / n

        # R-squared
        y_mean = sum_y / n
        ss_tot = sum((y - y_mean) ** 2 for y in ys)
        ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
        r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0
        r_squared = max(0, min(1, r_squared))

        # Standard error of prediction
        if n > 2:
            se = math.sqrt(ss_res / (n - 2))
        else:
            se = 0

        # Slope per month (30.44 days)
        slope_per_month = slope * 30.44
        decimals = max(len(number_text(y).partition(".")[2]) for y in ys)  # no more exact than the results
        fit = "close" if r_squared > 0.7 else "loose" if r_squared > 0.4 else "scattered"
        direction = self._direction(ys, slope, fit, decimals, item)
        turned = (ys[-1] - ys[-2]) * slope < 0

        # Confidence intervals (approximate: ±1.96 * SE * sqrt(1 + 1/n + (x-mean_x)²/SSx))
        mean_x = sum_x / n
        ss_x = sum((x - mean_x) ** 2 for x in xs)

        def said(value):
            return f"{number_text(round(value, decimals))} {unit}".rstrip()

        newer = item["newer"]

        def ahead(days):
            """Where the line would be, or None where it says nothing: results of a few hospital days don't reach
            a year ahead, nothing falls below zero, and a dose of warfarin is set by the INR, not by a line.
            A line that leaves out the newest result says nothing either."""
            day, x = last_date + timedelta(days=days), back + days
            value = slope * x + intercept
            if (direction not in ("rising", "falling") or turned or newer or item["by_dose"] or back * 1.1 < days
                    or value <= 0 < min(ys) or (value - ys[-1]) * slope <= 0):
                return None
            spread = se * 1.96 * math.sqrt(1 + 1 / n + (x - mean_x) ** 2 / ss_x)
            return {"date": day.isoformat(), "value": round(value, decimals),
                    "ci_low": round(value - spread, decimals), "ci_high": round(value + spread, decimals)}

        in_6, in_12 = ahead(183), ahead(365)
        ref_range = {"low": item["low"], "high": item["high"]} if (item["low"], item["high"]) != (None, None) else None
        warnings = self._toward_the_edge(slope, intercept, first_date, back, ref_range, ys[-1], unit, item["typical"]) if ref_range and in_6 else []

        # Trend line, from the first data point as far ahead as the results allow
        end = date.fromisoformat((in_12 or in_6 or {"date": last_date.isoformat()})["date"])
        trend_line = [{"date": day.isoformat(), "value": round(slope * (day - first_date).days + intercept, 4)}
                      for day in (first_date, end)]

        first, last = f"{first_date:%B %Y}", f"{last_date:%B %Y}"
        if first == last:
            first, last = day_text(first_date), day_text(last_date)
        when = f"between {first} and {last} ({n} results)."
        low, high = number_text(min(ys)), said(max(ys))
        ask = "Should we keep an eye on it, and how often should it be checked?"
        if item["unfit"]:
            ask = "Is that where it should be for me?"
        moved = (f"is {said(ys[-1])}" if item["unfit"] else
                 f"went from {number_text(ys[0])} to {said(ys[-1])}" if number_text(ys[0]) != number_text(ys[-1]) else
                 f"stayed at {high}" if min(ys) == max(ys) else f"stayed between {low} and {high}")
        if direction == "stable":
            about = f"Hardly changed: {f'{low} to {high}' if min(ys) != max(ys) else high} {when}"
        elif direction == "varying":
            about = f"Goes up and down between {low} and {high} ({n} results, {first} to {last})."
            moved = moved if item["unfit"] else f"goes up and down between {low} and {high}"
        else:
            about = f"{direction.capitalize()} from {number_text(ys[0])} to {said(ys[-1])} {when} {_FIT[fit]}"
            if turned:
                about += f" {'Then it' if newer else 'The newest result'} went the other way: from {number_text(ys[-2])} to {said(ys[-1])}."
        off = how_off(item) if outside_now(item) and not item["unfit"] else ""
        if is_flagged(item["mark"]):  # inside the range, and marked all the same: the mark counts
            warnings = []
            about += f" The records mark the newest result {item['mark']}."
        elif off and not newer:
            about += f" {'It' if turned and direction in ('rising', 'falling') else 'The newest result'} is {off[2:]}."
        if off and not newer:
            moved += f". The newest one, {said(ys[-1])}, is{off[1:]}" if " between " in moved else off
            ask = "What does that mean for me, and what should we do about it?"
        if newer:
            about = f"{newer['says']} {about}"
            moved = f"{newer['was']} on {day_text(newer['day'])}"
            if newer["outside"] and not item["unfit"]:
                ask = "What does that mean for me, and what should we do about it?"

        return {
            "test_name": item["name"],
            "unit": unit,
            "data_points": [{"date": day.isoformat(), "value": value, "days_from_first": x}
                            for x, (day, value, _) in zip(xs, item["points"])],
            "trend": {
                "direction": direction,
                "slope_per_month": round(slope_per_month, 4),
                "r_squared": round(r_squared, 3),
                "fit": fit,
            },
            "newest": newer["result"] if newer else said(ys[-1]),
            "off": off or (f", {item['aside']}" if item.get("aside") else ""),
            "about": " ".join([about, *item["notes"]]),
            "ahead": "If it went on in a straight line: " + ", ".join(
                f"{said(point['value'])} in {months} months" for months, point in ((6, in_6), (12, in_12)) if point) + "."
                if in_6 or in_12 else "",
            "question": f"My {item['name']} {moved}. {ask}",
            "projection_6mo": in_6,
            "projection_12mo": in_12,
            "trend_line": trend_line,
            "reference_range": ref_range,
            "typical_range": item["typical"],
            "unfit": item["unfit"],
            "warnings": warnings,
        }

    @staticmethod
    def _direction(ys, slope, fit, decimals, item) -> str:
        """rising, falling, stable, or varying when the results go up and down.

        Potassium between 2.9 and 5.9 had "hardly changed", because the line through it was flat. A value counts
        as steady only when all results lie close together: within a tenth of their mean (a twentieth without a
        range to compare with), or a step of the last digit, and within a third of the range. The pH
        counts in steps ten times smaller: a blood pH of 7.2 instead of 7.4 is an emergency.
        """
        spread, mean = max(ys) - min(ys), abs(sum(ys) / len(ys))
        wide = item["high"] - item["low"] if None not in (item["low"], item["high"]) else None
        near = max(mean * (0.05 if wide is None else 0.1), 10 ** -decimals)
        if re.search(r"\bph\b", item["name"], re.I):
            near = 0.03
        if spread <= near * 1.001 and (wide is None or spread <= wide / 3):
            return "stable"
        if fit == "scattered" or (ys[-1] - ys[0]) * slope <= 0:
            return "varying"
        return "rising" if slope > 0 else "falling"

    @staticmethod
    def _toward_the_edge(slope, intercept, first_date, back, ref_range, value, unit, typical=False) -> list:
        """The day a straight line would leave the range, for a value inside it now, no farther ahead than the
        results reach back and within two years."""
        low, high = ref_range.get("low"), ref_range.get("high")
        edge = high if slope > 0 else low
        if not edge or (low is not None and value <= low) or (high is not None and value >= high):
            return []
        days = (edge - intercept) / slope
        if not back < days <= back + min(730, back * 1.1):
            return []
        crossing_date = first_date + timedelta(days=int(days))
        return [{
            "type": "threshold_crossing",
            "message": (
                f"If it went on in a straight line, it would pass the {'upper' if slope > 0 else 'lower'} end of {'the typical' if typical else 'its'} range "
                f"({f'{number_text(edge)} {unit}'.rstrip()}) around {crossing_date:%B %Y}."
            ),
            "crossing_date": crossing_date.isoformat(),
            "threshold": edge,
        }]
