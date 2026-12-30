"""The app's own lists of known side effects and of genes that matter for a medicine."""

import pytest

from src.analysis.side_effect_scorer import COMMON_SIDE_EFFECTS, GENE_DRUG_RISK


@pytest.mark.parametrize("medicine, effects", [
    ("metformin", {"nausea", "diarrhea"}), ("gabapentin", {"dizziness", "drowsiness"}),
    ("atorvastatin", {"muscle pain"}), ("rosuvastatin", {"muscle pain"}), ("simvastatin", {"muscle pain"})])
def test_the_best_known_side_effects_are_listed(medicine, effects):
    assert effects <= set(COMMON_SIDE_EFFECTS[medicine])
    assert len(COMMON_SIDE_EFFECTS) > 30 and len(GENE_DRUG_RISK) > 10


def test_nothing_rates_how_likely_a_medicine_is_the_reason():
    """The app counted up to five points and called the result "VERY HIGH"."""
    from src.analysis import side_effect_scorer

    assert [name for name in vars(side_effect_scorer) if not name.startswith("_")] == ["COMMON_SIDE_EFFECTS", "GENE_DRUG_RISK"]
