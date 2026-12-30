"""
Clinical Intelligence Hub — Anomaly Investigation Engine

Detects anomalous lab values (spikes/drops that deviate significantly from
the linear regression trend) and investigates what happened in the days
leading up to each anomaly by aggregating medical records, medication
changes, and symptom reports.

Key features:
  - Flags data points whose residual exceeds 2x the regression SE
  - Detects direction reversals (improving trend that suddenly worsens)
  - Configurable investigation windows per lab type (7–90 days)
  - Aggregates events from multiple clinical sources with provenance
  - Says in plain words what the records hold from that time, without naming a reason

Results feed into:
  - Trajectories overlay (pulsing anomaly indicators)
  - Investigation panel ("What Happened Here?")
"""

import logging
import math
import re
from datetime import date, datetime, timedelta
from typing import Optional

from src.analysis.text_match import tells_of_family_or_past
from src.models import is_negated_status
from src.standardization.record_categories import lab_has_result, matches_test, number_text

logger = logging.getLogger("CIH-AnomalyInvestigator")


# ── Investigation Windows ────────────────────────────────────
#
# How many days before the anomalous lab draw to search for
# contributing events.  Each window reflects how long the test's
# values are influenced by clinical changes.

INVESTIGATION_WINDOWS = {
    "hba1c": 90, "hemoglobin a1c": 90,       # 3-month glycation window
    "average glucose": 90,                    # worked out from the HbA1c
    "glucose": 7, "fasting glucose": 7,       # point-in-time, 1 week context
    "blood sugar": 7,
    "crp": 14, "c-reactive protein": 14,      # acute phase, 2 weeks
    "tsh": 60,                                # thyroid is slow-moving
    "egfr": 60, "creatinine": 60,             # kidney changes over weeks
    "alt": 30, "ast": 30,                     # liver enzymes, 1 month
    "ldl": 60, "hdl": 60, "triglycerides": 60,  # lipids, 2 months
    "default": 60,
}


# Closer to the line than this, a result is on it: two measurements of the same blood
# can differ by as much. Without it, creatinine 1.0 beside 0.99 counted as a major spike.
MIN_DEVIATION_PCT = 5


class AnomalyInvestigator:
    """
    Finds lab results away from the line through the others, and gathers what the
    records hold from the time before.
    """

    # ── Anomaly Detection ─────────────────────────────────────

    def detect_anomalies(self, trajectory: dict) -> list:
        """
        Flag data points where:
        1. Residual from trend line > 2 x standard_error, OR
        2. Direction reversal (was improving, now worsening based on
           reference range context).

        Uses the regression parameters already computed in trajectory['trend'].
        Recomputes residuals from the linear regression.

        Args:
            trajectory: A single trajectory dict from TrajectoryForecaster
                        containing data_points, trend, trend_line, and
                        optionally reference_range.

        Returns:
            List of anomaly dicts:
            [{
                date: ISO string,
                value: float,
                expected: float,
                deviation: float,
                deviation_pct: float,
                direction: 'spike' | 'drop',
                severity: 'major' | 'moderate',
            }]
        """
        data_points = trajectory.get("data_points", [])
        trend = trajectory.get("trend", {})
        trend_line = trajectory.get("trend_line", [])

        if len(data_points) < 3 or len(trend_line) < 2:
            return []

        # Reconstruct regression parameters from trend_line endpoints.
        # trend_line[0] = {date: first_date_iso, value: intercept}
        # trend_line[1] = {date: proj_date_iso, value: proj_value}
        first_date = self._parse_date(trend_line[0]["date"])
        last_tl_date = self._parse_date(trend_line[1]["date"])
        if not first_date or not last_tl_date:
            logger.warning("Cannot parse trend_line dates for anomaly detection")
            return []

        tl_span_days = (last_tl_date - first_date).days
        if tl_span_days == 0:
            return []

        intercept = trend_line[0]["value"]
        slope = (trend_line[1]["value"] - intercept) / tl_span_days

        # Compute residuals and SE
        xs = []
        ys = []
        for dp in data_points:
            d = self._parse_date(dp["date"])
            if not d:
                continue
            days = (d - first_date).days
            xs.append(days)
            ys.append(dp["value"])

        n = len(xs)
        if n < 3:
            return []

        residuals = []
        for x, y in zip(xs, ys):
            expected = slope * x + intercept
            residuals.append(y - expected)

        ss_res = sum(r * r for r in residuals)
        se = math.sqrt(ss_res / (n - 2)) if n > 2 else 0

        # Use Median Absolute Deviation (MAD) as a robust SE estimate.
        # Standard SE is inflated by the very outliers we're trying to detect,
        # so MAD gives a stable baseline that doesn't mask anomalies.
        abs_residuals = sorted(abs(r) for r in residuals)
        median_idx = len(abs_residuals) // 2
        if len(abs_residuals) % 2 == 1:
            mad = abs_residuals[median_idx]
        else:
            mad = (abs_residuals[median_idx - 1] + abs_residuals[median_idx]) / 2

        # Convert MAD to SE-equivalent (MAD * 1.4826 approximates std dev
        # for normally distributed data)
        robust_se = mad * 1.4826 if mad > 0 else se

        # Use the more conservative (smaller) of robust_se and se to
        # detect anomalies — if either method flags it, it's anomalous.
        # In practice, robust_se will be smaller when outliers inflate se.
        detection_se = min(se, robust_se) if robust_se > 0 else se

        if detection_se == 0 and se == 0:
            # Perfect fit — no anomalies possible
            return []

        # Get reference range for direction context
        ref_range = trajectory.get("reference_range") or {}
        trend_direction = trend.get("direction", "stable")

        anomalies = []
        for i, (x, y, r) in enumerate(zip(xs, ys, residuals)):
            abs_r = abs(r)
            expected = slope * x + intercept

            # Check 1: Residual exceeds threshold
            se_multiple = abs_r / detection_se if detection_se > 0 else 0
            is_anomalous = se_multiple > 2.0

            # Check 2: Direction reversal detection
            is_reversal = False
            if i >= 2 and not is_anomalous:
                is_reversal = self._check_direction_reversal(
                    i, xs, ys, trend_direction, ref_range
                )
                if is_reversal:
                    is_anomalous = True

            if not is_anomalous:
                continue

            dp_date = self._parse_date(data_points[i]["date"])
            if not dp_date:
                continue

            deviation = y - expected
            deviation_pct = (abs(deviation) / abs(expected) * 100) if expected != 0 else 0
            if expected and deviation_pct < MIN_DEVIATION_PCT:
                continue

            # Determine direction relative to trend
            direction = "spike" if deviation > 0 else "drop"

            # Severity: major if > 3xSE, moderate if > 2xSE
            severity = "major" if se_multiple > 3.0 else "moderate"
            if is_reversal and not (se_multiple > 2.0):
                severity = "moderate"

            anomalies.append({
                "date": dp_date.isoformat(),
                "value": round(y, 2),
                "expected": round(expected, 2),
                "deviation": round(deviation, 2),
                "deviation_pct": round(deviation_pct, 1),
                "direction": direction,
                "severity": severity,
            })

        return anomalies

    def _check_direction_reversal(
        self, idx: int, xs: list, ys: list,
        trend_direction: str, ref_range: dict
    ) -> bool:
        """
        Detect if data point at idx represents a direction reversal:
        the trend was improving but this point worsens.

        "Improving" depends on the test and its reference range:
        - For tests where high is bad (most): improving = falling toward range
        - For tests where low is bad (eGFR, HDL): improving = rising toward range
        """
        if idx < 2:
            return False

        # Determine what "improving" means for this test
        # By default, assume lower is better (most lab tests)
        high_is_bad = True

        ref_high = ref_range.get("high")
        ref_low = ref_range.get("low")

        # If the trend is falling and the most recent value is above reference,
        # falling is improving.  If trend is rising and below reference,
        # rising is improving.
        if trend_direction == "falling":
            # Falling trend — was this improving or worsening?
            # If values are above reference high, falling = improving
            # If values are below reference low, falling = worsening
            if ref_low is not None and ys[idx] < ref_low:
                high_is_bad = False  # low is bad, falling is worsening already
            else:
                high_is_bad = True   # high is bad, falling is improving
        elif trend_direction == "rising":
            if ref_high is not None and ys[idx] > ref_high:
                high_is_bad = True   # high is bad, rising is worsening
            else:
                high_is_bad = False  # low is bad, rising is improving

        # Look at the local trajectory (last 3 points including current)
        recent_ys = ys[max(0, idx - 2):idx + 1]
        if len(recent_ys) < 3:
            return False

        # Was improving (moving toward normal) but now reversed?
        prev_change = recent_ys[1] - recent_ys[0]
        curr_change = recent_ys[2] - recent_ys[1]

        if high_is_bad:
            # High is bad: improving = falling, worsening = rising
            was_improving = prev_change < 0
            now_worsening = curr_change > 0
        else:
            # Low is bad: improving = rising, worsening = falling
            was_improving = prev_change > 0
            now_worsening = curr_change < 0

        # Only flag if the reversal is significant (> 50% of prev change magnitude)
        if was_improving and now_worsening:
            if abs(prev_change) > 0 and abs(curr_change) / abs(prev_change) > 0.5:
                return True

        return False

    # ── Event Investigation ───────────────────────────────────

    def investigate(
        self,
        anomaly_date: str,
        test_name: str,
        profile_data: dict,
    ) -> dict:
        """
        Gather all clinical events within the investigation window
        before the anomaly date.

        Args:
            anomaly_date: ISO date string of the anomalous lab draw
            test_name: Name of the lab test (e.g. "HbA1c")
            profile_data: Full patient profile dict

        Returns:
            {
                anomaly: {date, value, expected, deviation},
                window: {start_date, end_date, days},
                events_by_source: {
                    medical_records: [...],
                    medication_changes: [...],
                    symptom_reports: [...],
                },
                event_count: int,
                correlation_summary: {
                    discuss_because: str,
                    how_to_bring_up: str,
                },
            }
        """
        anom_date = self._parse_date(anomaly_date)
        if not anom_date:
            logger.warning("Cannot parse anomaly_date: %s", anomaly_date)
            return self._empty_investigation(anomaly_date, test_name)

        # Determine investigation window
        window_days = self._get_window_days(test_name)
        window_start = anom_date - timedelta(days=window_days)

        # Find the anomaly data in the trajectory
        anomaly_info = self._find_anomaly_info(
            anom_date, test_name, profile_data
        )

        # Gather events
        timeline = profile_data.get("clinical_timeline") or {}

        medical_records = self._gather_medical_records(
            timeline, window_start, anom_date
        )
        medication_changes = self._gather_medication_changes(
            timeline, window_start, anom_date
        )
        symptom_reports = self._gather_symptom_reports(
            timeline, window_start, anom_date
        )

        all_events = medical_records + medication_changes + symptom_reports
        event_count = len(all_events)

        # Build correlation summary
        correlation_summary = self._build_correlation_summary(
            anomaly_info, window_days, medical_records, medication_changes, symptom_reports,
            *self._taken_then(timeline, window_start, anom_date, test_name)
        )

        return {
            "anomaly": anomaly_info,
            "window": {
                "start_date": window_start.isoformat(),
                "end_date": anom_date.isoformat(),
                "days": window_days,
            },
            "events_by_source": {
                "medical_records": medical_records,
                "medication_changes": medication_changes,
                "symptom_reports": symptom_reports,
            },
            "event_count": event_count,
            "correlation_summary": correlation_summary,
        }

    # ── Private Helpers ───────────────────────────────────────

    def _get_window_days(self, test_name: str) -> int:
        """Look up investigation window for a lab test."""
        key = test_name.lower().strip()
        if key in INVESTIGATION_WINDOWS:
            return INVESTIGATION_WINDOWS[key]

        # The same test under another name: "Hgb A1c"
        for wk, wv in INVESTIGATION_WINDOWS.items():
            if wk != "default" and matches_test({"name": test_name}, wk):
                return wv

        # Whole words only: "fasting" holds the letters of AST, "cobalt" those of ALT
        for wk, wv in INVESTIGATION_WINDOWS.items():
            if wk != "default" and (re.search(rf"\b{re.escape(wk)}\b", key) or re.search(rf"\b{re.escape(key)}\b", wk)):
                return wv

        return INVESTIGATION_WINDOWS["default"]

    def _find_anomaly_info(
        self, anom_date: date, test_name: str, profile_data: dict
    ) -> dict:
        """The result of that day, with its unit."""
        timeline = profile_data.get("clinical_timeline") or {}
        labs = timeline.get("labs") or []

        # Find the matching lab result
        key = test_name.lower().strip()
        actual_value, unit = None, ""
        for lab in labs:
            lab_name = (lab.get("name") or lab.get("test_name") or "").strip()
            if lab_name.lower() != key:
                continue
            lab_date = self._parse_date(lab.get("test_date") or lab.get("date"))
            # A same-day test listed without a value of its own says nothing about it.
            if lab_date and lab_date == anom_date and lab_has_result(lab, include_outcome=False):
                value = lab.get("value")
                actual_value = self._parse_numeric(
                    value if value is not None else lab.get("value_text")
                )
                if actual_value is not None:
                    unit = str(lab.get("unit") or "").strip()
                    break

        return {
            "date": anom_date.isoformat(),
            "value": actual_value,
            "unit": unit,
            "test_name": test_name,
        }

    def _gather_medical_records(
        self, timeline: dict, window_start: date, window_end: date
    ) -> list:
        """Diagnoses, procedures, scans, visits and hospital stays within the window. What was ruled out is
        no diagnosis, and "Family history of diabetes" is nothing that happened then."""
        from src.report.one_axis import is_hospital, scan_name

        records = []

        def add(kind, day, name, more, entry):
            day = self._parse_date(day)
            if name and day and window_start <= day <= window_end:
                # The page the entry comes from; older records hold it beside the other fields
                held = {"provider": entry.get("diagnosing_provider"), **entry, **(entry.get("provenance") or {})}
                records.append({
                    "date": day.isoformat(), "title": f"{kind}: {name}", "description": f"{name}{more}",
                    "event_type": kind.lower(),
                    "provenance": {key: held[key] for key in ("source_file", "source_page", "provider") if held.get(key)},
                })

        for dx in timeline.get("diagnoses") or []:
            name, status = dx.get("name"), str(dx.get("status") or "").strip()
            if not is_negated_status(status, name) and not tells_of_family_or_past(name):
                usual = status.lower() in ("", "active", "current", "chronic")
                add("Diagnosis", dx.get("date_diagnosed") or dx.get("date"), name, "" if usual else f" ({status.lower()})", dx)

        for proc in timeline.get("procedures") or []:
            add("Procedure", proc.get("procedure_date"), proc.get("name"),
                f" \u2014 {proc['outcome']}" if proc.get("outcome") else "", proc)

        def short(text):
            text = " ".join(str(text or "").split())
            return text if len(text) <= 160 else text[:157].rstrip() + "…"

        for study in timeline.get("imaging") or []:
            said = short(study.get("description"))
            add("Scan", study.get("study_date"), scan_name(study), f": {said}" if said else "", study)

        for note in timeline.get("notes") or []:
            add("Hospital" if is_hospital(note) else "Visit", note.get("note_date"), short(note.get("summary")), "", note)

        # Sort by date
        records.sort(key=lambda r: r["date"])
        return records

    def _gather_medication_changes(
        self, timeline: dict, window_start: date, window_end: date
    ) -> list:
        """Every start, stop and change of dose within the window, in the words of the app's chart."""
        from src.report.one_axis import _day, _key

        def source(names, day):
            """The page that gives this day for this medicine."""
            for med in timeline.get("medications") or []:
                if names & {_key(med.get("name")), _key(med.get("generic_name"))} and day in (
                        _day(med.get("start_date")), _day(med.get("end_date"))):
                    found = med.get("provenance") or {}
                    return {key: found[key] for key in ("source_file", "source_page") if found.get(key)}
            return {}

        found, loose = self._medicines_now(timeline, window_end)
        changes = [(med, day, text) for med in found for day, text, _ in med["changes"]]
        changes += [(med, day, f"{med['name']} stopped") for med in loose for day in self._stops(timeline, med)]
        return sorted(({"date": day.isoformat(), "medication": med["name"], "detail": text,
                        "provenance": source(med["known_as"], day)}
                       for med, day, text in changes if window_start <= day <= window_end),
                      key=lambda change: change["date"])

    @staticmethod
    def _medicines_now(timeline: dict, day: date) -> tuple:
        """The medicines with and without a date, as the records know them today.

        As of the day of an old result, one that began later would count as one without a date.
        """
        from src.report.one_axis import _medicines

        dated, _, loose = _medicines(timeline, max(day, date.today()))
        return dated, loose

    @staticmethod
    def _stops(timeline: dict, med: dict) -> list:
        """The days on which a medicine was stopped whose start isn't in the records."""
        from src.report.one_axis import _day, _key

        return [day for row in timeline.get("medications") or []
                if med["known_as"] & {_key(row.get("name")), _key(row.get("generic_name"))} and (day := _day(row.get("end_date")))]

    def _gather_symptom_reports(
        self, timeline: dict, window_start: date, window_end: date
    ) -> list:
        """Find symptom episodes within the window."""
        reports = []

        for symptom in timeline.get("symptoms") or []:
            symptom_name = symptom.get("symptom_name") or "Unknown symptom"

            for episode in symptom.get("episodes") or []:
                ep_date = self._parse_date(episode.get("episode_date"))
                if not ep_date:
                    continue
                if window_start <= ep_date <= window_end:
                    reports.append({
                        "date": ep_date.isoformat(),
                        "symptom_name": symptom_name,
                        "intensity": episode.get("intensity", "unknown"),
                        "description": episode.get("description", ""),
                        "triggers": episode.get("triggers", ""),
                    })

        reports.sort(key=lambda r: r["date"])
        return reports

    def _taken_then(self, timeline: dict, window_start: date, day: date, test_name: str) -> tuple:
        """Of the medicines the app's list names for this test: those taken on that day, and those that may have been."""
        from src.report.one_axis import _acts_on

        dated, loose = self._medicines_now(timeline, day)
        return ([med["name"] for med in dated if _acts_on(med, test_name)
                 and any(start <= day and (end is None or day <= end) for start, end, _ in med["periods"])],
                [med["name"] for med in loose if _acts_on(med, test_name)
                 and max(self._stops(timeline, med), default=day) >= window_start])

    @staticmethod
    def _build_correlation_summary(anomaly_info: dict, window_days: int, medical_records: list, medication_changes: list,
                                   symptom_reports: list, taken: list, undated: list) -> dict:
        """What the records hold from the time before, and one question for the doctor. It names no reason."""
        from src.report.one_axis import _full, _listing

        test, day = anomaly_info["test_name"], _full(date.fromisoformat(anomaly_info["date"]))
        value = "" if anomaly_info.get("value") is None else (
            f" of {number_text(anomaly_info['value'])} {anomaly_info.get('unit') or ''}".rstrip())
        kinds = {kind: [entry for entry in medical_records if entry["event_type"] in names] for kind, names in (
            ("diagnosis", ("diagnosis",)), ("procedure", ("procedure",)), ("scan", ("scan",)), ("visit", ("visit", "hospital")))}
        counts = [f"{len(found)} {one if len(found) == 1 else many}" for found, one, many in (
            (kinds["diagnosis"], "diagnosis", "diagnoses"), (kinds["procedure"], "procedure", "procedures"),
            (kinds["scan"], "scan or X-ray", "scans or X-rays"),
            (kinds["visit"], "visit or hospital stay", "visits or hospital stays"),
            (medication_changes, "change of medicine", "changes of medicine"),
            (symptom_reports, "entry in your symptom log", "entries in your symptom log")) if found]
        about = f"Your {test}{value} on {day} lies away from the line through your results. In the {window_days} days before, "
        noticed = f"I noticed that my {test}{value} ({day}) is away from my other results"
        also = (f" You were taking {_listing(taken)} then, which the app's list names for this test." if taken else "") + (
            f" When {_listing(undated)} {'was' if len(undated) == 1 else 'were'} started isn't in your records."
            if undated else "")
        if not counts:
            return {
                "discuss_because": about + "the app finds no diagnosis, no procedure, no scan, no visit, no change of medicine "
                                   f"and no entry in your symptom log.{also} What isn't in your records, like a missed dose, a change of diet or an "
                                   "infection, is worth telling your doctor.",
                "how_to_bring_up": noticed + (f". I was taking {_listing(taken)} then. Could that have to do with it, and should "
                                              "it be checked again?" if taken else
                                              ", and I don't know of anything that changed. Should it be checked again?"),
            }
        held = ", ".join(counts[:-1]) + (" and " if counts[1:] else "") + counts[-1]
        only_one = len(medical_records) + len(medication_changes) + len(symptom_reports) == 1
        first = f"{'it' if only_one else 'they'} came first doesn't mean that {'it is' if only_one else 'they are'}"
        return {
            "discuss_because": about + f"the app finds {held}. That {first} the reason.{also}",
            "how_to_bring_up": noticed + f". Could anything in the {window_days} days before have to do with it?",
        }

    def _empty_investigation(self, anomaly_date: str, test_name: str) -> dict:
        """Return an empty investigation result on error."""
        return {
            "anomaly": {"date": anomaly_date, "value": None, "test_name": test_name},
            "window": {"start_date": anomaly_date, "end_date": anomaly_date, "days": 0},
            "events_by_source": {
                "medical_records": [],
                "medication_changes": [],
                "symptom_reports": [],
            },
            "event_count": 0,
            "correlation_summary": {
                "discuss_because": "The day of this result couldn't be read.",
                "how_to_bring_up": f"I have a question about one of my {test_name} results.",
            },
        }

    def _parse_date(self, date_val) -> Optional[date]:
        """Parse date from various formats."""
        if isinstance(date_val, date) and not isinstance(date_val, datetime):
            return date_val
        if isinstance(date_val, datetime):
            return date_val.date()
        if isinstance(date_val, str):
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y"):
                try:
                    return datetime.strptime(date_val.strip(), fmt).date()
                except ValueError:
                    continue
        return None

    def _parse_numeric(self, value) -> Optional[float]:
        """Extract numeric value from various formats."""
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            cleaned = value.strip().replace(",", "")
            if "-" in cleaned and not cleaned.startswith("-"):
                cleaned = cleaned.split("-")[0]
            for prefix in ("<", ">", "<=", ">="):
                if cleaned.startswith(prefix):
                    cleaned = cleaned[len(prefix):].strip()
            try:
                return float(cleaned)
            except (ValueError, TypeError):
                return None
        return None
