"""
Clinical Intelligence Hub: what the log says, symptom by symptom

How often and when each symptom was logged, how strong it was, and which medicine the person
linked it to or names in a note. It names no reason and no trend: a few entries don't carry
one, and the app can't know the other. What else happened around those days is on the chart
"With Labs and Medicines" (src/report/one_axis.py).
"""

from collections import Counter
from datetime import date, timedelta

from src.analysis.symptom_analytics import part_of_day, standout, symptoms_together
from src.report.one_axis import _STRENGTH, _full, _listing, _medicines
from src.report.treatment_response import _logged, _names

_FOUR_WEEKS = timedelta(days=28)
_SHOWN = 8  # strengths in one line


class SymptomPatternMonitor:
    """What the symptom log says about each symptom, and which ones were logged close together."""

    def analyze(self, symptoms: list, medications: list = None, today: date = None) -> dict:
        today = today or date.today()
        found, _, loose = _medicines({"medications": medications or []}, today)
        return {
            "per_symptom": [self._card(symptom, [*found, *loose], today) for symptom in symptoms or []],
            "together": symptoms_together(symptoms),
        }

    def _card(self, symptom: dict, medicines: list, today: date) -> dict:
        name = str(symptom.get("symptom_name") or "Unknown").strip()
        entries = _logged([{**symptom, "symptom_name": name}], date.min, today).get(name, [])
        parts = Counter(filter(None, (part_of_day(entry.get("time_of_day")) for entry in symptom.get("episodes") or [])))
        peak = standout(parts)
        return {
            "symptom_id": symptom.get("symptom_id"),
            "name": name,
            "entries": len(entries),
            "lately": sum(day > today - _FOUR_WEEKS for day, *_ in entries),
            "peak": {"part": peak, "times": parts[peak], "of": sum(parts.values())} if peak else None,
            "weekly_sparkline": self._weekly_sparkline(entries, today),
            "lines": self._lines(entries, medicines),
        }

    @staticmethod
    def _lines(entries: list, medicines: list) -> list:
        """The log of one symptom in sentences."""
        if not entries:
            return []
        first, last = _full(entries[0][0]), _full(entries[-1][0])
        lines = [f"First on {first}, last on {last}." if len(entries) > 1 else f"Logged once, on {last}."]

        strengths = [_STRENGTH.get(strength, (0, "not given"))[1] for _, strength, *_ in entries]
        if set(strengths) != {"not given"} and len(entries) > 1:
            newest = f"Strength of the newest {_SHOWN}" if len(entries) > _SHOWN else "Strength"
            lines.append(f"{newest}, oldest first: {', '.join(strengths[-_SHOWN:])}.")

        for med in medicines:
            linked = sum(entry[3] in med["known_as"] for entry in entries)
            noted = [_full(day) for day, _, note, _ in entries if _names(note, med)]
            if linked:
                of = f"{linked} of the {len(entries)} entries" if linked < len(entries) else (
                    {1: "this entry", 2: "both entries"}.get(linked, f"all {linked} entries"))
                lines.append(f"You linked {of} to {med['name']}.")
            elif noted:
                lines.append(f"Your {'note' if len(noted) == 1 else 'notes'} of {_listing(noted)} "
                             f"{'names' if len(noted) == 1 else 'name'} {med['name']}.")
        return lines

    @staticmethod
    def _weekly_sparkline(entries: list, today: date, weeks: int = 12) -> list:
        """How often it was logged in each of the last weeks, the newest last."""
        counted = Counter((today - day).days // 7 for day, *_ in entries)
        return [counted[week] for week in reversed(range(weeks))]
