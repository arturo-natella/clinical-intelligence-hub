"""
Clinical Intelligence Hub — Lab trends

For every lab test with three or more results in one unit: a straight line through them,
which way it goes, and where it would be in 6 and 12 months. That is arithmetic, not a
forecast, and every text says so. How well the results fit the line says how straight they
lie, not how sure anybody can be of the next one.

Unit and range are the lab's own; a typical range only stands in for a missing one.

Results feed into:
  - Trajectories page (D3 line charts, with the medicines as bars)
  - Doctor visit printout, section 8b
"""

import logging
import math
from datetime import date, timedelta
from typing import Optional

from src.standardization.record_categories import matches_test, number_text, plain_number, unit_key

logger = logging.getLogger("CIH-Trajectory")


# ── Common Reference Ranges ─────────────────────────────
#
# Simplified reference ranges for common lab tests, for results whose lab
# printed none. In practice these vary by lab, age, sex.

REFERENCE_RANGES = {
    "hba1c": {"low": 4.0, "high": 5.6, "unit": "%", "critical_high": 6.5},
    "hemoglobin a1c": {"low": 4.0, "high": 5.6, "unit": "%", "critical_high": 6.5},
    "glucose": {"low": 70, "high": 100, "unit": "mg/dL", "critical_high": 126},
    "fasting glucose": {"low": 70, "high": 100, "unit": "mg/dL", "critical_high": 126},
    "creatinine": {"low": 0.6, "high": 1.2, "unit": "mg/dL", "critical_high": 2.0},
    "egfr": {"low": 60, "high": 120, "unit": "mL/min", "critical_low": 30},
    "tsh": {"low": 0.4, "high": 4.0, "unit": "mIU/L"},
    "free t4": {"low": 0.8, "high": 1.8, "unit": "ng/dL"},
    "free t3": {"low": 2.3, "high": 4.2, "unit": "pg/mL"},
    "alt": {"low": 7, "high": 56, "unit": "U/L"},
    "ast": {"low": 10, "high": 40, "unit": "U/L"},
    "crp": {"low": 0, "high": 3.0, "unit": "mg/L", "critical_high": 10.0},
    "esr": {"low": 0, "high": 20, "unit": "mm/hr"},
    "ferritin": {"low": 20, "high": 300, "unit": "ng/mL"},
    "iron": {"low": 60, "high": 170, "unit": "mcg/dL"},
    "vitamin d": {"low": 30, "high": 100, "unit": "ng/mL", "critical_low": 20},
    "25-hydroxy vitamin d": {"low": 30, "high": 100, "unit": "ng/mL", "critical_low": 20},
    "vitamin b12": {"low": 200, "high": 900, "unit": "pg/mL", "critical_low": 150},
    "folate": {"low": 2.7, "high": 17.0, "unit": "ng/mL"},
    "potassium": {"low": 3.5, "high": 5.0, "unit": "mEq/L"},
    "sodium": {"low": 136, "high": 145, "unit": "mEq/L"},
    "calcium": {"low": 8.5, "high": 10.5, "unit": "mg/dL"},
    "total cholesterol": {"low": 0, "high": 200, "unit": "mg/dL"},
    "ldl": {"low": 0, "high": 100, "unit": "mg/dL", "critical_high": 160},
    "hdl": {"low": 40, "high": 100, "unit": "mg/dL"},
    "triglycerides": {"low": 0, "high": 150, "unit": "mg/dL", "critical_high": 500},
    "uric acid": {"low": 2.5, "high": 7.0, "unit": "mg/dL"},
    "bun": {"low": 7, "high": 20, "unit": "mg/dL"},
    "albumin": {"low": 3.5, "high": 5.0, "unit": "g/dL"},
    "total protein": {"low": 6.0, "high": 8.3, "unit": "g/dL"},
    "bilirubin": {"low": 0.1, "high": 1.2, "unit": "mg/dL"},
    "alkaline phosphatase": {"low": 44, "high": 147, "unit": "U/L"},
    "ggt": {"low": 0, "high": 45, "unit": "U/L"},
    "wbc": {"low": 4.5, "high": 11.0, "unit": "K/uL"},
    "rbc": {"low": 4.0, "high": 5.5, "unit": "M/uL"},
    "hemoglobin": {"low": 12.0, "high": 17.5, "unit": "g/dL"},
    "hematocrit": {"low": 36, "high": 50, "unit": "%"},
    "platelets": {"low": 150, "high": 400, "unit": "K/uL"},
    "inr": {"low": 0.8, "high": 1.1, "unit": "ratio"},
    "psa": {"low": 0, "high": 4.0, "unit": "ng/mL"},
}


_FIT = {"close": "The results lie close to one line.", "loose": "The results lie roughly along one line.",
        "scattered": "The results go up and down, so a line through them says little."}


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
                        "direction": "rising",  # rising/falling/stable
                        "slope_per_month": 0.06,
                        "r_squared": 0.94,
                        "fit": "close",         # close (r²>0.7), loose, scattered
                    },
                    "about": "Rising from 5.4 to 5.9 % between January 2025 and February 2026 (4 results). ...",
                    "ahead": "If it went on in a straight line: 6.1 % in 6 months, 6.5 % in 12 months.",
                    "question": "My HbA1c went from 5.4 to 5.9 %. Should we keep an eye on it, ...",
                    # None, like "ahead", for a value that hardly changes or goes up and down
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
                    "reference_range": {"low": 4.0, "high": 6.0, "from": "lab"},  # or "typical", or None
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
                "warnings_count": 1,
            },
        }
        """
        timeline = profile_data.get("clinical_timeline", {})
        labs = timeline.get("labs", [])

        # Group labs by test name
        grouped = self._group_labs(labs)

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
        rising = 0
        falling = 0
        stable = 0
        total_warnings = 0

        for test_key, group in grouped.items():
            if len(group["points"]) < 3:
                continue

            trajectory = self._analyze_test(test_key, group)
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
                d = trajectory["trend"]["direction"]
                if d == "rising":
                    rising += 1
                elif d == "falling":
                    falling += 1
                else:
                    stable += 1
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
                "rising_count": rising,
                "falling_count": falling,
                "stable_count": stable,
                "warnings_count": total_warnings,
            },
        }

    # ── Internal Methods ─────────────────────────────────

    @staticmethod
    def _medicines(timeline: dict) -> list:
        """Every medicine as the app's chart reads it, beside its row for the page:
        one row with all its doses, and what the person logged with it."""
        from src.report.one_axis import _medicines
        from src.report.treatment_response import _felt, _since

        today = date.today()
        found, _, loose = _medicines(timeline, today)
        return [(med, {
            "name": med["name"],
            "dose": med["periods"][-1][2] if med["periods"] else str(med["record"].get("dosage") or med["record"].get("dose") or ""),
            "since": _since(med),
            "doses": [{"start": start.isoformat(), "end": end and end.isoformat(), "dose": dose}
                      for start, end, dose in med["periods"]],
            "logged": [{"name": row[2], "text": row[4]} for row in _felt(timeline.get("symptoms"), med, today)],
        }) for med in [*found, *loose]]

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

    def _group_labs(self, labs: list) -> dict:
        """Group lab results by test name, keeping only numeric values."""
        groups = {}
        for lab in labs:
            name = (lab.get("name") or lab.get("test_name") or "").strip()
            if not name:
                continue

            # '<0.01' or a value beside other text is not a measured point.
            value = plain_number(lab)
            if value is None:
                continue

            test_date = self._parse_date(lab.get("test_date") or lab.get("date"))
            if not test_date:
                continue

            key = name.lower()
            if key not in groups:
                groups[key] = {"display_name": name, "points": []}
            groups[key]["points"].append({"date": test_date, "value": value, "lab": lab})

        # Sort each group by date, keeping the newest point's unit: one line
        # cannot hold 8.4 % and 64 mmol/mol.
        for group in groups.values():
            group["points"].sort(key=lambda p: p["date"])
            newest = group["points"][-1]["lab"]
            points = [p for p in group["points"] if unit_key(p["lab"]) == unit_key(newest)]
            group["unit"] = str(newest.get("unit") or "").strip()
            group["range"] = next(
                ({"low": p["lab"].get("reference_low"), "high": p["lab"].get("reference_high"), "from": "lab"}
                 for p in reversed(points)
                 if p["lab"].get("reference_low") is not None or p["lab"].get("reference_high") is not None), None)
            group["points"] = [{"date": p["date"], "value": p["value"]} for p in points]

        return {k: v for k, v in groups.items()}

    def _analyze_test(self, test_key: str, group: dict) -> Optional[dict]:
        """Perform linear regression and projection for a single lab test."""
        display_name = group["display_name"]
        points = group["points"]
        if len(points) < 3:
            return None

        # Convert dates to days from first measurement
        first_date = points[0]["date"]
        xs = []
        ys = []
        data_points = []

        for p in points:
            days = (p["date"] - first_date).days
            xs.append(days)
            ys.append(p["value"])
            data_points.append({
                "date": p["date"].isoformat(),
                "value": p["value"],
                "days_from_first": days,
            })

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

        # Direction
        # A trend is "stable" if the projected 12-month change is less than
        # 2% of the mean value (or absolute < 0.05 for very small values).
        annual_change = abs(slope_per_month) * 12
        stable_threshold = max(0.05, 0.02 * abs(y_mean)) if y_mean != 0 else 0.05
        if annual_change < stable_threshold:
            direction = "stable"
        elif slope > 0:
            direction = "rising"
        else:
            direction = "falling"

        fit = "close" if r_squared > 0.7 else "loose" if r_squared > 0.4 else "scattered"
        goes_on = direction != "stable" and fit != "scattered"  # otherwise a line ahead says nothing

        # Projections
        last_date = points[-1]["date"]
        proj_6mo_date = last_date + timedelta(days=183)
        proj_12mo_date = last_date + timedelta(days=365)
        proj_6mo_days = (proj_6mo_date - first_date).days
        proj_12mo_days = (proj_12mo_date - first_date).days

        proj_6mo_val = slope * proj_6mo_days + intercept
        proj_12mo_val = slope * proj_12mo_days + intercept

        # Confidence intervals (approximate: ±1.96 * SE * sqrt(1 + 1/n + (x-mean_x)²/SSx))
        mean_x = sum_x / n
        ss_x = sum((x - mean_x) ** 2 for x in xs)

        def ci_width(x_pred):
            if ss_x == 0 or n <= 2:
                return se * 1.96
            return se * 1.96 * math.sqrt(1 + 1 / n + (x_pred - mean_x) ** 2 / ss_x)

        ci_6 = ci_width(proj_6mo_days)
        ci_12 = ci_width(proj_12mo_days)

        unit = group["unit"]
        ref_range = group["range"] or self._typical_range(display_name, unit)
        warnings = self._toward_the_edge(
            slope, intercept, first_date, last_date, ref_range, ys[-1], unit) if ref_range and goes_on else []

        # Trend line, from the first data point to 12 months ahead, or to the last one
        end, end_value = (proj_12mo_date, proj_12mo_val) if goes_on else (last_date, slope * xs[-1] + intercept)
        trend_line = [
            {"date": first_date.isoformat(), "value": round(intercept, 2)},
            {"date": end.isoformat(), "value": round(end_value, 2)},
        ]

        decimals = max(len(number_text(y).partition(".")[2]) for y in ys)  # no more exact than the results

        def ahead(day, value, spread):
            return {"date": day.isoformat(), "value": round(value, decimals),
                    "ci_low": round(value - spread, decimals), "ci_high": round(value + spread, decimals)}

        def said(value):
            return f"{number_text(round(value, decimals))} {unit}".rstrip()

        when = f"between {first_date:%B %Y} and {last_date:%B %Y} ({n} results)."
        if direction == "stable":
            low, high = number_text(min(ys)), said(max(ys))
            about = f"Hardly changed: {f'{low} to {high}' if min(ys) != max(ys) else high} {when}"
        else:
            about = f"{direction.capitalize()} from {number_text(ys[0])} to {said(ys[-1])} {when} {_FIT[fit]}"
            if (ys[-1] - ys[-2]) * slope < 0 and fit != "scattered":
                about += f" The newest result went the other way: from {number_text(ys[-2])} to {said(ys[-1])}."

        return {
            "test_name": display_name,
            "unit": unit,
            "data_points": data_points,
            "trend": {
                "direction": direction,
                "slope_per_month": round(slope_per_month, 4),
                "r_squared": round(r_squared, 3),
                "fit": fit,
            },
            "about": about,
            "ahead": (f"If it went on in a straight line: {said(proj_6mo_val)} in 6 months, "
                      f"{said(proj_12mo_val)} in 12 months.") if goes_on else "",
            "question": (f"My {display_name} went from {number_text(ys[0])} to {said(ys[-1])}. "
                         "Should we keep an eye on it, and how often should it be checked?"),
            "projection_6mo": ahead(proj_6mo_date, proj_6mo_val, ci_6) if goes_on else None,
            "projection_12mo": ahead(proj_12mo_date, proj_12mo_val, ci_12) if goes_on else None,
            "trend_line": trend_line,
            "reference_range": ref_range,
            "warnings": warnings,
        }

    @staticmethod
    def _toward_the_edge(slope, intercept, first_date, last_date, ref_range, value, unit) -> list:
        """The day a straight line would leave the range, for a value inside it now and within two years."""
        low, high = ref_range.get("low"), ref_range.get("high")
        edge = high if slope > 0 else low
        if not edge or (low is not None and value <= low) or (high is not None and value >= high):
            return []
        days = (edge - intercept) / slope
        since = (last_date - first_date).days
        if not since < days < since + 730:
            return []
        crossing_date = first_date + timedelta(days=int(days))
        its = "its range" if ref_range["from"] == "lab" else "the typical range"
        return [{
            "type": "threshold_crossing",
            "message": (
                f"If it went on in a straight line, it would pass the {'upper' if slope > 0 else 'lower'} end of {its} "
                f"({f'{number_text(edge)} {unit}'.rstrip()}) around {crossing_date:%B %Y}."
            ),
            "crossing_date": crossing_date.isoformat(),
            "threshold": edge,
        }]

    @staticmethod
    def _typical_range(name: str, unit: str) -> Optional[dict]:
        """The typical range of exactly this test in this unit."""
        for test, typical in REFERENCE_RANGES.items():
            same_unit = not unit or unit_key({"unit": unit}).startswith(unit_key(typical))
            if same_unit and matches_test({"name": name}, test):
                return {"low": typical["low"], "high": typical["high"], "from": "typical"}
        return None

    def _parse_numeric(self, value) -> Optional[float]:
        """Extract numeric value from various formats."""
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            # Strip common prefixes/suffixes
            cleaned = value.strip().replace(",", "")
            # Handle ranges like "5.4-5.6" — take the first number
            if "-" in cleaned and not cleaned.startswith("-"):
                cleaned = cleaned.split("-")[0]
            # Handle "< 0.5" or "> 100"
            for prefix in ("<", ">", "<=", ">="):
                if cleaned.startswith(prefix):
                    cleaned = cleaned[len(prefix):].strip()
            try:
                return float(cleaned)
            except (ValueError, TypeError):
                return None
        return None

    def _parse_date(self, date_val) -> Optional[date]:
        """Parse date from various formats."""
        if isinstance(date_val, date):
            return date_val
        if isinstance(date_val, str):
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y"):
                try:
                    from datetime import datetime
                    return datetime.strptime(date_val.strip(), fmt).date()
                except ValueError:
                    continue
        return None
