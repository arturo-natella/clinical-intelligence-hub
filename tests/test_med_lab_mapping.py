"""The app's own list of which medicine acts on which lab test."""

import pytest

from src.analysis.med_lab_mapping import DOSED_BY_KIDNEYS, MED_LAB_EFFECTS
from src.report.one_axis import _acts_on, _key


@pytest.mark.parametrize("test, acting, not_acting", [
    ("HbA1c", ("Metformin", "Insulin Glargine", "Glipizide"), ("Atorvastatin", "Omeprazole", "UnknownDrug XR")),
    ("hba1c", ("Metformin 1000mg",), ()),
    ("LDL", ("Atorvastatin 20mg",), ("Metformin",)),
    ("Creatinine", ("Lisinopril",), DOSED_BY_KIDNEYS),  # their dose depends on the kidneys, they don't change the value
    ("eGFR", ("Lisinopril",), DOSED_BY_KIDNEYS),
    ("Vitamin D", ("Vitamin D3",), ()),
    ("Vitamin B12", ("Omeprazole", "Metformin"), ()),
])
def test_which_medicine_acts_on_which_test(test, acting, not_acting):
    assert [name for name in (*acting, *not_acting) if _acts_on({"known_as": {_key(name)}}, test)] == list(acting)


def test_all_names_are_lowercase():
    assert len(MED_LAB_EFFECTS) >= 40
    for medicine, tests in MED_LAB_EFFECTS.items():
        assert medicine == medicine.lower() and all(test == test.lower() for test in tests), medicine
