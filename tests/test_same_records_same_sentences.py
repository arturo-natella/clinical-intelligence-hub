"""The same records give the same pages every time the app is started (December 30, 2026).

Python orders a set differently on every start. A question named "vitamin D low" on one day and
"25-OH vitamin D low" on the next, and the body systems of a group changed places.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
ASK = '''
import json
from src.analysis import deep_insights
from src.analysis.snowball_engine import SnowballEngine
from src.analysis.symptom_analytics import SymptomAnalytics
SnowballEngine._discover_conditions = lambda self, corpus, scored: {}
import src.analysis.ai_matcher as ai_matcher
ai_matcher.call_local_text_model = lambda *a, **k: None
def symptom(name, part): return {"symptom_name": name, "body_system": part, "episodes": [{"episode_date": "2026-11-02"}]}
symptoms = [symptom("Muscle weakness", "musculoskeletal"), symptom("Fatigue", "mood_energy"), symptom("Headache", "neurological"),
            symptom("Nausea", "gi_digestive"), symptom("Rash", "skin"), symptom("Cough", "other")]
labs = [{"name": "25-OH Vitamin D", "value": 12, "unit": "ng/mL", "flag": "Low", "test_date": "2026-11-01"}]
found, _ = deep_insights.compute_deep_insight({"clinical_timeline": {"symptoms": symptoms, "labs": labs}}, "snowball", force=True)
print(json.dumps([found["ranked_conditions"], SymptomAnalytics().detect_temporal_clusters(symptoms, 14)], default=str))
'''


def test_two_starts_say_the_same():
    said = [subprocess.run([sys.executable, "-c", ASK], cwd=ROOT, capture_output=True, text=True, check=True,
                           env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT)}).stdout
            for seed in ("1", "2", "3")]
    assert said[0] == said[1] == said[2]
    assert "vitamin D low, muscle weakness and fatigue" in said[0] and "25-OH vitamin D low," not in said[0]
