"""
Pass 1.5: street addresses must go, clinical wording must stay.

Every name, address and number in this file is invented.
"""

import time

import pytest

from src.models import PatientProfile
from src.privacy.addresses import find_addresses
from src.privacy.clinical_terms import clinical_phrases, people_with_clinical_names
from src.privacy.redactor import Redactor

ADDRESS = "[ADDRESS_REDACTED]"
NAME = "[NAME_REDACTED]"


class RegexOnlyRedactor(Redactor):
    """The redactor as it behaves when Presidio is not installed."""

    def _setup_presidio(self):
        pass


@pytest.fixture(scope="module")
def presidio():
    redactor = Redactor()
    assert redactor._presidio_available, "page text may not be sent without Presidio"
    return redactor


@pytest.fixture(scope="module", params=["presidio", "regex only"])
def redactor(request, presidio):
    """Both ways text can be cleaned. Address rules must agree between them."""
    return presidio if request.param == "presidio" else RegexOnlyRedactor()


# ── Addresses that must be removed ──────────────────────────


@pytest.mark.parametrize("address", [
    pytest.param("14 Maple Street, Apt 3, Dunmore, PA 18512", id="the line that got through"),
    pytest.param("14 Maple Street, Dunmore, PA 18512-4417", id="zip plus four"),
    pytest.param("14 Maple Street, Dunmore, PA", id="no zip"),
    pytest.param("14 Maple Street, Dunmore, Pennsylvania 18512", id="state spelled out"),
    pytest.param("14 MAPLE ST APT 3 DUNMORE PA 18512", id="capitals without commas"),
    pytest.param("14 maple street, apt 3, dunmore, pa 18512", id="lower case"),
    pytest.param("1200 N. 5th Ave, Scranton, PA 18503", id="direction and ordinal"),
    pytest.param("1200 5th Ave. NW, Scranton, PA 18503", id="direction after the street"),
    pytest.param("14 Maple Dr., Dunmore, PA 18512", id="drive"),
    pytest.param("14 Maple St., Dunmore, PA 18512", id="street abbreviated"),
    pytest.param("88 St. Charles Blvd, Scranton, PA 18503", id="saint in the street name"),
    pytest.param("88 Martin Luther King Jr. Blvd., Suite 200, Scranton, PA 18503", id="long street name"),
    pytest.param("7 Court Street, Dunmore, PA 18512", id="street named like a suffix"),
    pytest.param("7 Park Place Blvd, Dunmore, PA 18512", id="two suffixes"),
    pytest.param("221B Oak Ct., Unit 7, Moscow, PA 18444", id="letter in the house number"),
    pytest.param("42-17 Elm Road, #3B, Dalton, PA 18414", id="hyphen in the house number"),
    pytest.param("14 1/2 Maple Lane, 2nd Floor, Dalton, PA 18414", id="half in the house number"),
    pytest.param("9 O'Hara Way, Bldg 4, Apt 12, St. Clair, PA 17970", id="apostrophe and two units"),
    pytest.param("1200 Broadway, Scranton, PA 18503", id="street without a suffix"),
    pytest.param("1842 State Route 307, Dalton, PA 18414", id="numbered highway"),
    pytest.param("P.O. Box 118, Dunmore, PA 18512", id="po box"),
    pytest.param("PO BOX 118 DUNMORE PA 18512", id="po box in capitals"),
    pytest.param("Post Office Box 118, Dunmore, PA 18512", id="po box spelled out"),
    pytest.param("RR 2 Box 118, Dalton, PA 18414", id="rural route box"),
    pytest.param("Box 118, Dunmore, PA 18512", id="box without the po"),
    pytest.param("P.0. Box 118, Dunmore, PA 18512", id="scanner read O as zero"),
    pytest.param("l4 Maple Street, Dunmore, PA 18512", id="scanner read 1 as l"),
    pytest.param("One Maple Street, Dunmore, PA 18512", id="house number spelled out"),
    pytest.param("14 J.F. Kennedy Blvd, Dunmore, PA 18512", id="initials in the street name"),
    pytest.param("15200 E 8 Mile Rd, Detroit, MI 48205", id="number in the street name"),
    pytest.param("4410 US-11, Dalton, PA 18414", id="highway with a hyphen"),
    pytest.param("14 Neck Ln, Dunmore, PA 18512", id="street named like a body part"),
    pytest.param("14 MAPLE ST, DUNMORE, PA 185124417", id="zip plus four run together"),
    pytest.param("14 Maple Street, Dunmore, PA 18512 – 4417", id="zip plus four with a long dash"),
    pytest.param("14 Maple Street | Dunmore | PA | 18512", id="table columns"),
    pytest.param("14 MAPLE ST. EAST, APT 3, DUNMORE, PENNSYLVANIA", id="capitals and no zip"),
    pytest.param("14 Maple ST, Dunmore, PA", id="only the suffix in capitals"),
    pytest.param("14 Maple Street, Fond du Lac, WI", id="small word in the town"),
    pytest.param("14 maple street, dunmore, pa", id="lower case and no zip"),
    pytest.param("14 maple dr", id="lower case and nothing else"),
    pytest.param("14 Fox Run", id="uncommon suffix"),
    pytest.param("Dunmore, PA 18512", id="town and zip alone"),
])
def test_whole_address_is_removed(redactor, address):
    assert redactor.redact(f"Address: {address}") == f"Address: {ADDRESS}"


@pytest.mark.parametrize("address", [
    pytest.param("14 Maple Street, Apt 3\nDunmore, PA 18512", id="split before the town"),
    pytest.param("14 Maple Street, Apt 3,\n         Dunmore, PA 18512", id="comma and indent"),
    pytest.param("14 Maple Street, Apt 3\r\nDunmore, PA 18512", id="windows line ending"),
    pytest.param("14 Maple Street\nApt 3\nDunmore, PA 18512", id="apartment on its own line"),
    pytest.param("14 MAPLE ST APT 3\nDUNMORE PA 18512", id="mailing label"),
    pytest.param("1200 Broadway\nScranton, PA 18503", id="street without a suffix"),
    pytest.param("P.O. Box 118\nDunmore, PA 18512", id="po box"),
])
def test_address_split_over_lines_is_removed(redactor, address):
    assert redactor.redact(f"Address: {address}\nAllergies: none") == (
        f"Address: {ADDRESS}\nAllergies: none"
    )


def test_address_is_removed_when_other_columns_sit_between_its_lines(redactor):
    page = (
        "Address: 14 Maple Street, Apt 3    Allergies: none\n"
        "         Dunmore, PA 18512         Weight: 140 lb"
    )

    assert redactor.redact(page) == (
        f"Address: {ADDRESS}    Allergies: none\n"
        f"         {ADDRESS}         Weight: 140 lb"
    )


@pytest.mark.parametrize("text, expected", [
    ("She lives at 14 Maple Street with her husband.",
     f"She lives at {ADDRESS} with her husband."),
    ("She lives at 14 Maple Street in Dunmore, PA with her husband.",
     f"She lives at {ADDRESS} with her husband."),
    ("Lives at 14 Maple Dr. Reports knee pain.",
     f"Lives at {ADDRESS} Reports knee pain."),
    ("Lives at 1200 Broadway with two cats.",
     f"Lives at {ADDRESS} with two cats."),
    ("lives at 14 maple circle with her husband",
     f"lives at {ADDRESS} with her husband"),
    ("LIVES AT 14 MAPLE LN WITH HER HUSBAND",
     f"LIVES AT {ADDRESS} WITH HER HUSBAND"),
    ("Discharged to 14 Maple Ct, follow up in 2 weeks.",
     f"Discharged to {ADDRESS}, follow up in 2 weeks."),
    ("Records mailed to 1200 Broadway, Apt 3 on request.",
     f"Records mailed to {ADDRESS} on request."),
    ("She lives on Maple Street with her sister.",
     f"She lives on {ADDRESS} with her sister."),
])
def test_address_inside_a_sentence_is_removed(redactor, text, expected):
    assert redactor.redact(text) == expected


def test_address_fields_on_a_registration_form_are_removed(redactor):
    form = "Street: 14 Maple Street\nCity: Dunmore\nState: PA\nZip Code: 18512"

    assert redactor.redact(form) == (
        f"Street: {ADDRESS}\nCity: {ADDRESS}\nState: PA\nZip Code: {ADDRESS}"
    )


@pytest.mark.parametrize("field, expected", [
    ("City, State: Dunmore, PA", f"City, State: {ADDRESS}"),
    ("City/State/Zip: Dunmore, PA 18512", f"City/State/Zip: {ADDRESS}"),
    ("County: Lackawanna", f"County: {ADDRESS}"),
    ("ZIP 18512", f"ZIP {ADDRESS}"),
])
def test_other_form_fields_are_removed(redactor, field, expected):
    assert redactor.redact(field) == expected


def test_address_fields_in_a_fhir_file_are_removed(redactor):
    """FHIR files are read as raw text, so quotes sit between a field and its value."""
    record = '"line": ["14 Maple Street"], "city": "Dunmore", "state": "PA", "postalCode": "18512"'

    assert redactor.redact(record) == (
        f'"line": ["{ADDRESS}"], "city": "{ADDRESS}", "state": "PA", "postalCode": "{ADDRESS}"'
    )


# ── Clinical wording that looks like an address ─────────────


@pytest.mark.parametrize("text", [
    # Visit instructions
    "Return in 3 months for repeat labs.",
    "Do not drive for 24 hours after the procedure.",
    "Wait 24 hours before you drive.",
    "Walk 2 miles a day on a flat road.",
    "FASTING 8 HOURS BEFORE THE TEST, PARK IN LOT B",
    # Doses
    "Take 2 tablets by mouth every morning.",
    "TAKE 1 TABLET BY MOUTH EVERY DAY",
    "Heparin 5000 units every 8 hours.",
    "HEPARIN SC 25000 UNITS",
    "St. John's wort 300 mg three times a day.",
    # Lab values
    "Hemoglobin 14.2 g/dL",
    "Glucose 105 High",
    "Platelets 250,000",
    "CA 125 35 U/mL",
    # Scans, tracings and nodes: CT, ST and LN are also Court, Street and Lane
    "64 Slice CT",
    "2 View Chest CT, no acute findings",
    "CHEST CT 71250",
    "CHEST PA 71046",
    "2 Left Hip CT",
    "128 SLICE DUAL SOURCE CT",
    "2 OUTSIDE CT SCANS REVIEWED",
    "12 Lead ST depression",
    "2 mm ST elevation in leads II and III",
    "RATE 88 NORMAL ST AND T WAVES",
    "3 AXILLARY LN NEGATIVE",
    "2 Left LN biopsies",
    # Procedures, devices and grading
    "2 sutures in place",
    "3 DRAINS IN PLACE",
    "4 Point Restraints",
    "6 Minute Walk Test",
    "3-way stopcock",
    "2 ONE WAY VALVES",
    "Type 2 Diabetes",
    # Dates and times next to a specialty
    "Seen 11/02/2026 Cardiology",
    "PCR 10:30 Lab Court",
])
def test_clinical_text_is_not_mistaken_for_an_address(redactor, text):
    assert redactor.redact(text) == text


@pytest.mark.parametrize("before, after", [
    ("Follow up in 2 weeks with Dr. ", "."),
    ("FOLLOW UP IN 2 WEEKS WITH DR. ", "."),
    ("Nov 2 Cardiology Dr. ", ""),
    ("11/02/2026 Cardiology Dr. ", ""),
    ("RTC 3 Months Dr. ", ""),
    ("Nov 2 Ortho Dr. ", ""),
    ("NOVEMBER 2, 2026 ORTHO DR. ", ""),
    ("02-Nov-2026 Ortho Dr. ", ""),
    ("Room 4 Consulting Dr. ", ""),
    ("Copy 2 Referring Dr. ", ""),
])
def test_doctor_after_a_number_is_a_person_not_a_street(presidio, before, after):
    """'2 weeks with Dr' has the same shape as '14 Maple Dr'."""
    result = presidio.redact(f"{before}Whitcombe{after}")

    assert result == f"{before}{NAME}{after}"


# ── Clinical names that look like people or places ──────────


@pytest.mark.parametrize("text", [
    "Glasgow Coma Scale 15",
    "GCS (Glasgow Coma Scale): 15",
    "GLASGOW COMA SCALE 15",
    "Hashimoto thyroiditis",
    "Assessment: Hashimoto's thyroiditis, stable.",
    "Parkinson disease",
    "Parkinson's disease, stage 2",
    "Bell palsy",
    "Bell's palsy, left side",
    "Romberg negative",
    "Romberg sign negative",
    "Neuro exam: Romberg negative, reflexes 2+.",
    # The ones the model damages most often
    "Barrett's esophagus",
    "Huntington disease",
    "Ménière's disease",
    "Wilson's disease",
    "Guillain-Barré syndrome",
    "Kernig sign negative",
    "McMurray test positive",
    "Foley catheter removed",
    "Braden score 18",
    "Whipple procedure",
    "West Nile virus",
    "Baker's cyst",
    "Todd's paralysis",
    "Ann Arbor stage II",
    "Los Angeles grade B esophagitis",
    "Philadelphia chromosome positive",
    "HISTORY OF ALLEN TEST NORMAL.",
    "FITZPATRICK SKIN TYPE II",
    "Patient has Familial Mediterranean fever and hypertension.",
    "Naranjo scale 6",
    # As laboratories and nurses print them
    "EPSTEIN BARR VIRUS VCA AB (IGM)",
    "Epstein-Barr VCA IgG positive",
    "Bence Jones Protein, Urine",
    "Smith Antibody negative",
    "16 French Foley",
    # Other ways a chart writes them
    "PMH: Ehlers-Danlos, POTS, migraine",
    "PMH: Crohn, Barrett's esophagus, HTN",
    "Foley to gravity",
    "Foley discontinued",
    "Huntington's chorea",
    "Hawkins and Neer positive",
    "Los Angeles class A esophagitis",
    "Fitzpatrick type III",
    "Mantle cell lymphoma",
    "Hx: West Nile 2019",
    "Family: Huntington disease in mother",
    "QTc 420 ms Brugada pattern",
    "Negative Romberg. Normal gait.",
    "Romberg: negative",
    "Kernig and Brudzinski signs negative",
    "Soft, non-tender, Murphy's negative.",
    "The circle of Willis is patent.",
    "PMH: HTN, Barrett's, GERD",
    "Guillain Barre syndrome",
    "History of Barrett's\nesophagus.",
])
def test_clinical_names_are_kept(presidio, text):
    assert presidio.redact(text) == text


@pytest.mark.parametrize("text, expected", [
    ("Seen by Dr. Parkinson for Parkinson disease.",
     f"Seen by Dr. {NAME} for Parkinson disease."),
    ("Mrs. Bell has Bell palsy.",
     f"Mrs. {NAME} has Bell palsy."),
    ("Margaret Hashimoto has Hashimoto thyroiditis.",
     f"{NAME} has Hashimoto thyroiditis."),
    ("Dr. Romberg recorded Romberg negative.",
     f"Dr. {NAME} recorded Romberg negative."),
    ("Alan Wilson was tested for Wilson's disease.",
     f"{NAME} was tested for Wilson's disease."),
    ("Dr. Alan Crohn treats Crohn disease.",
     f"Dr. {NAME} treats Crohn disease."),
    ("Patient: Bell, Margaret\nDiagnosis: Bell palsy",
     f"Patient: {NAME}\nDiagnosis: Bell palsy"),
])
def test_person_is_removed_and_the_condition_they_share_a_name_with_is_kept(
    presidio, text, expected
):
    assert presidio.redact(text) == expected


@pytest.mark.parametrize("text, name", [
    pytest.param("Dr. Romberg negative for fever.", "Romberg", id="title in front"),
    pytest.param("Romberg negative for influenza.", "Romberg", id="a person tests negative for something"),
    pytest.param("Alan Parkinson disease free since 2019.", "Parkinson", id="first name in front"),
    pytest.param("Provider: Alan Romberg\nNegative for fever.", "Romberg", id="line break between"),
    pytest.param("Patient: Alan Wilson   Disease: none", "Wilson", id="next column between"),
    pytest.param("Wilson disease free since 2019.", "Wilson", id="disease free"),
    pytest.param("Mr. Barrett's esophagus was biopsied.", "Barrett", id="title and possessive"),
    pytest.param("Patient: Wilson disease: none", "Wilson", id="form label in front"),
    pytest.param("Ordered by Dr. Foley catheter removed today.", "Foley", id="ordered by and a title"),
    pytest.param("Foley removed the sutures.", "Foley", id="Foley did it"),
    pytest.param("Murphy tests negative for influenza.", "Murphy", id="tests as a verb"),
    pytest.param("Allen signs consent forms today.", "Allen", id="signs as a verb"),
    pytest.param("Thomas test positive for strep.", "Thomas", id="positive for something"),
    pytest.param("Romberg test results pending.", "Romberg", id="test results"),
    pytest.param("Forrest type 2 diabetes follow up.", "Forrest", id="type 2 diabetes"),
    pytest.param("Fitzpatrick skin check is due.", "Fitzpatrick", id="skin check"),
    pytest.param("Fitzpatrick type 2 diabetes follow up.", "Fitzpatrick", id="type 2, not type II"),
    pytest.param("Weber midline catheter placed.", "Weber", id="midline catheter"),
])
def test_person_is_removed_when_the_next_word_completes_a_clinical_name(
    presidio, text, name
):
    assert name not in presidio.redact(text)


@pytest.mark.parametrize("name", ["Braxton Hicks", "Reed Sternberg", "Bernard Soulier"])
def test_clinical_name_that_could_be_a_full_name_is_removed(presidio, name):
    assert name.split()[1] not in presidio.redact(f"{name} was seen today.")


@pytest.mark.parametrize("name", ["Parkinson", "Bell", "Graves", "Crohn", "Morse", "Still"])
@pytest.mark.parametrize("text", [
    "Dr. {} reviewed the films.",
    "Dr. Alan B. {} reviewed the films.",
    "Drs. {} and Whitcombe agree.",
    "Patient: {}, Margaret",
    "{}, Margaret L.   03/15/1962   F",
    "PCP: {}",
    "Electronically signed by {}, Alan MD",
    "A. {}, MD",
    "{} reports knee pain.",
    '"family": "{}", "given": ["Margaret"]',
])
def test_person_is_removed_although_the_model_knows_the_name_as_a_disease(
    presidio, text, name
):
    assert name not in presidio.redact(text.format(name))


def test_name_that_is_not_listed_is_removed_even_before_a_clinical_word(presidio):
    """Only known names are kept, because "Ellery's disease" is about a patient."""
    result = presidio.redact("Ellery's disease has progressed.")

    assert result == f"{NAME}'s disease has progressed."


def test_place_is_removed_when_it_is_not_the_scale(presidio):
    result = presidio.redact("She moved here from Glasgow. Glasgow Coma Scale 15.")

    assert result == f"She moved here from {ADDRESS}. Glasgow Coma Scale 15."


# ── What reaches the cloud step ─────────────────────────────


PAGE = (
    "Patient: Margaret Ellery    DOB: 03/15/1962\n"
    "Address: 14 Maple Street, Apt 3\n"
    "         Dunmore, PA 18512\n"
    "Glasgow Coma Scale 15. Lisinopril 10 mg daily.\n"
    "Follow up in 2 weeks with Dr. Whitcombe."
)


def _pipeline_with_fallback_page(tmp_path):
    from src.ui.pipeline import Pipeline

    pipeline = Pipeline(tmp_path, "passphrase")
    pipeline._profile = PatientProfile()
    pipeline._fallback_candidates = [{"source_file": "invented.pdf", "text": PAGE}]
    return pipeline


def test_page_text_prepared_for_gemini_has_no_address(tmp_path):
    pipeline = _pipeline_with_fallback_page(tmp_path)

    assert pipeline._pass_1_5_redaction() is True

    sent = pipeline._redacted_fallback_documents[0]["redacted_text"]
    for private in ("Ellery", "1962", "14 Maple", "Apt 3", "Dunmore", "18512", "Whitcombe"):
        assert private not in sent
    for clinical in ("Glasgow Coma Scale 15", "Lisinopril 10 mg daily", "Follow up in 2 weeks"):
        assert clinical in sent


def test_page_text_still_needs_presidio_now_that_regex_covers_addresses(
    monkeypatch, tmp_path
):
    """The regex rules cannot find names, so they are never enough on their own."""
    import src.privacy.redactor as redactor_module

    monkeypatch.setattr(redactor_module, "PIIRedactor", RegexOnlyRedactor)
    pipeline = _pipeline_with_fallback_page(tmp_path)

    assert pipeline._pass_1_5_redaction() is False
    assert pipeline._redacted_fallback_documents == []


def test_address_inside_profile_data_is_removed(redactor):
    profile = {"notes": [{"summary": "Lives at 14 Maple Street, Dunmore, PA 18512.", "page": 3}]}

    assert redactor.redact_dict(profile) == {
        "notes": [{"summary": f"Lives at {ADDRESS}.", "page": 3}]
    }


class AuditLog:
    def __init__(self):
        self.types = []

    def log_redaction(self, original_type, context, file_source):
        self.types.append(original_type)


def test_one_address_is_one_entry_in_the_audit_trail(redactor, monkeypatch):
    monkeypatch.setattr(redactor, "db", AuditLog())
    redactor.redact("Address: 14 Maple Street, Apt 3\nDunmore, PA 18512")

    assert redactor.db.types == ["LOCATION"]


@pytest.mark.parametrize("text", [
    "Seen by Dr. Alan Parkinson today.",
    "Patient: Parkinson, Margaret",
])
def test_one_person_is_one_entry_in_the_audit_trail(presidio, monkeypatch, text):
    monkeypatch.setattr(presidio, "db", AuditLog())
    presidio.redact(text)

    assert presidio.db.types == ["PERSON"]


@pytest.mark.parametrize("page", [
    pytest.param("14 Maple 7 Oak N. 5th 1200 High PA 105 St. " * 500, id="long table"),
    pytest.param("14 Maple Street" + " " * 4_000 + "Allergies: none", id="wide columns"),
    pytest.param("Q" * 12_000, id="unbroken text such as a file inside a FHIR record"),
    pytest.param("x-" * 10_000, id="ruled line"),
    pytest.param("Negative Romberg" + " " * 15_000 + "gait normal", id="wide exam table"),
])
def test_unusual_pages_do_not_stall_the_rules(page):
    """Some patterns take four times as long when a page is twice as long."""
    started = time.perf_counter()
    find_addresses(page)
    clinical_phrases(page)
    people_with_clinical_names(page)

    assert time.perf_counter() - started < 5
