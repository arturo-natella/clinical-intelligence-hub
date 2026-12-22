"""
Pass 1.5: street addresses must go, clinical wording must stay.

Every name, address and number in this file is invented.
"""

import json
import re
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
    pytest.param("14 Maple Street, Coeur d'Alene, ID", id="town with a small letter first"),
    pytest.param("14 Maple Street/Apt 3, Dunmore, PA 18512", id="slash before the apartment"),
    pytest.param("14 Maple St,Dunmore,PA18512", id="no spaces"),
    pytest.param("14 maple street, dunmore, pa", id="lower case and no zip"),
    pytest.param("14 maple dr", id="lower case and nothing else"),
    pytest.param("14 Fox Run", id="uncommon suffix"),
    pytest.param("Dunmore, PA 18512", id="town and zip alone"),
    pytest.param("Apt 12, 900 Lakeshore Drive, Evanston, Illinois", id="apartment first"),
    pytest.param("99 Cypress Pt, Key West, Fla. 33040", id="old state abbreviation"),
    pytest.param("22 Mountain View Ct, Dunmore PA", id="court after view"),
    pytest.param("W204N11912 Goldendale Rd, Germantown, WI 53022", id="grid number"),
    pytest.param("Lot 17, Shady Pines Mobile Home Park, Ocala, FL 34470", id="no street at all"),
    pytest.param("PSC 1234 Box 5678, APO AE 09021", id="military"),
    pytest.param("Bldg C Apt 208", id="building and apartment"),
    pytest.param("Urb. Las Flores, Calle 4 B-12, Dunmore, PR 00956", id="puerto rico"),
    # What a scanner makes of 1208, 18372, Drive and OH
    pytest.param("12O8 W Pinecrest Ave , Dunmore Fa11s , 0H 44872", id="scanned number"),
    pytest.param("44l7 Larkmoor Dr1ve, Tannersvi1le, PA l8372", id="scanned street"),
    pytest.param("310 N . 5th St . Lewisburg , PA . 17837", id="scanned commas"),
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


@pytest.mark.parametrize("address", [
    "14 Maple Street, Apt 3, Dunmore, PA 18512",
    "1200 N. 5th Ave, Suite 210, Flower Mound, TX 75022",
    "1842 State Route 307, Dalton, PA 18414",
    "14 Fox Run, Dunmore, PA 18512",
])
@pytest.mark.parametrize("space", [
    pytest.param("\n", id="new line"),
    pytest.param("\r\n     ", id="new line and indent"),
    pytest.param("\u00a0", id="non-breaking space"),
])
def test_address_is_removed_wherever_the_line_wraps(redactor, address, space):
    left = []
    for position, character in enumerate(address):
        if character == " ":
            wrapped = address[:position] + space + address[position + 1:]
            result = redactor.redact(f"Please mail the results to {wrapped} this week.")
            if result != f"Please mail the results to {ADDRESS} this week.":
                left.append(result)

    assert left == []


@pytest.mark.parametrize("text", [
    "She lives at 14\nMaple Street, Dunmore.",
    "She lives at 14 Maple\nStreet, Dunmore.",
    "Address: 14 Fox\nRun, Dunmore, PA",
    "She moved to 14\nMaple Street.",
    "She moved to 14 Maple\nStreet.",
    "Found outside 14 North\nMaple Ave; brought in by ambulance.",
    "Staying with a brother at 14\nMaple, Apt 3 until May.",
    "Mail goes to 14\nFox Hollow now.",
    "She lives alone in a walk-up at 14\nMaple, Dunmore.",
    "new address is 14\nmaple ln, dunmore pa 18512, please update",
    "Deliver to: 14\nMaple, Dunmore, PA 18512",
    "Address: 14\nMaple, Dunmore, PA 18512",
    "Address: Lot 14, Maple Park, Dunmore,\nPA 18512",
    "Apt 3,\n14 Maple Street, Dunmore, PA",
    "Apt 3, 14 Maple\nStreet, Dunmore, PA",
    "Home: 14 Maple\nAve., 2nd Fl., Dunmore, P.A. 18512",
    "14 Maple\nCt.\nApt 3\nDunmore, PA",
    "Address: 14\nMaple Way\nBldg 4, Apt 3\nDunmore, PA 18512",
    "14 Fox Run, Dunmore, New\nYork 12512",
    "14 Maple\nRd, Unit 7",
    "14 Maple\nDr Unit 7\nDunmore, PA 18512",
    "14 Maple\nBlvd.",
])
def test_street_is_removed_when_the_line_wraps_inside_it(redactor, text):
    result = redactor.redact(text)

    for private in ("14", "maple", "fox", "dunmore", "york", "apt 3", "unit 7", "2nd", "18512"):
        assert private not in result.lower()


@pytest.mark.parametrize("text, expected", [
    pytest.param("HR 72\nHarlow Family Medicine\nDunmore, PA 18512",
                 f"HR 72\nHarlow Family Medicine\n{ADDRESS}", id="a value above the letterhead"),
    pytest.param("Strength 4 of 5\nDunmore, PA 18512",
                 f"Strength 4 of 5\n{ADDRESS}", id="a score above the town"),
    pytest.param("Creatinine fell from 180 to 80\nHarlow Family Medicine, Dunmore, PA 18512",
                 f"Creatinine fell from 180 to 80\nHarlow Family Medicine, {ADDRESS}", id="a range"),
    pytest.param("14 Maple Street   Allergies Penicillin\nDunmore, PA 18512",
                 f"{ADDRESS}   Allergies Penicillin\n{ADDRESS}", id="a column beside the address"),
    pytest.param("Address: 14 Maple Street   Allergies Penicillin\nDunmore, PA 18512",
                 f"Address: {ADDRESS}   Allergies Penicillin\n{ADDRESS}", id="and a label"),
    pytest.param("ADDRESS: 14 FOX RUN\nALLERGIES NONE",
                 f"ADDRESS: {ADDRESS}\nALLERGIES NONE", id="the next line is another field"),
    pytest.param("Lives at 14 Maple Street, Metoprolol 25 mg twice daily.",
                 f"Lives at {ADDRESS}, Metoprolol 25 mg twice daily.", id="a dose after the street"),
])
def test_what_surrounds_an_address_is_kept(redactor, text, expected):
    # The letterhead's own name can be taken for a person
    assert redactor.redact(text).replace(NAME, "Harlow") == expected


@pytest.mark.parametrize("value, signature", [
    ("Pain 3 Constant Ache", "\nHarlow, MD"),
    ("Heart Rate 72 Regular", "\nWhitcombe, PA"),
    ("Seen Nov 2 Cardiology Dr.", " Whitcombe\nHarlow, MD"),
    ("Room 4 Consulting Dr.", " Whitcombe\nHarlow, PA"),
    ("Resp 16", "\nHarlow Family Medicine\nDr. Ellery Whitcombe\nDunmore, PA 18512"),
    ("RESP 16", "\nHARLOW CLINIC\nDR WHITCOMBE\nHARLOW, MD"),
    ("ECG 2 LEAD\nST MONITORING", "\nDUNMORE, PA 18512"),
    ("Wt 164", " lives in Dunmore, PA 18512"),
])
def test_value_above_a_signature_is_kept(redactor, value, signature):
    """MD and PA are credentials as well as states, so "Harlow, MD" looks like a town."""
    assert redactor.redact(value + signature).startswith(value)


def test_phone_number_is_not_a_house_number(redactor):
    assert redactor.redact("Phone 570 555-0142 Oak Street") == "Phone [PHONE_REDACTED] Oak Street"


@pytest.mark.parametrize("page", [
    pytest.param("<tr><td>Address</td><td><span>14 Fox Run </span><br/><span>Dunmore </span>"
                 "<span>PA </span></td></tr>", id="table"),
    pytest.param("<city>Dunmore</city><state>PA</state><postalCode>18512</postalCode>", id="tags"),
    pytest.param(r'"text": "14 Fox Run\r\nDunmore, PA 18512"', id="line break inside a value"),
    pytest.param(r'"text": "14 Fox Run, Dunmore, PA"', id="one value"),
])
def test_address_written_with_markup_is_removed(redactor, page):
    """FHIR files hold web page fragments, and their line breaks are written as \\n."""
    result = redactor.redact(page)

    for private in ("14", "Fox", "Dunmore", "PA", "18512"):
        assert private not in result


@pytest.mark.parametrize("address", [
    pytest.param("14 Fox Run, Dunmore, PA", id="one line"),
    pytest.param("14 Fox Run\nDunmore, PA", id="two lines"),
    pytest.param("14 QUAIL RIDGE\nDUNMORE PA", id="capitals"),
    pytest.param("14 Old Mill Hollow, Dunmore, Pennsylvania", id="state spelled out"),
    pytest.param("14 Fox Xing., Dunmore, PA", id="abbreviated"),
    pytest.param("14 Fox Run N, Unit 7, Dunmore, PA", id="direction and unit"),
])
@pytest.mark.parametrize("next_field", ["\nAllergies: none", "    Allergies: none"])
def test_uncommon_street_is_removed_without_a_label_or_a_zip(redactor, address, next_field):
    """Run, Ridge and Hollow also have other meanings, so the town and state decide."""
    assert redactor.redact(address + next_field) == ADDRESS + next_field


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
    ("Moved to a new apartment at 452 east 9th street apt 6, wants refills sent there.",
     f"Moved to a new apartment at {ADDRESS}, wants refills sent there."),
    ("He lives alone in a walk-up at 338 Delancey, Dunmore.",
     f"He lives alone in a walk-up at {ADDRESS}."),
    ("Climbs 3 flights to her apartment at 1901 Grand Concourse #6E, Dunmore.",
     f"Climbs 3 flights to her apartment at {ADDRESS}."),
    ("Verified address 812 Magnolia Biloxi 39530 by phone.",
     f"Verified address {ADDRESS} by phone."),
    ("Mail goes to 1716 Quail Hollow now.",
     f"Mail goes to {ADDRESS} now."),
    ("Seen at home, 58 Whispering Pines, Dunmore PA, on Monday.",
     f"Seen at home, {ADDRESS}, on Monday."),
    ("Home health nurse to visit 14 Maple Street on Monday.",
     f"Home health nurse to visit {ADDRESS} on Monday."),
    ("Moved from 9 Elm Street or 14 Maple Street.",
     f"Moved from {ADDRESS} or {ADDRESS}."),
    ("She rents a house on Maple Street with her sister.",
     f"She rents a house on {ADDRESS} with her sister."),
    ("pt moved to 14 maple court last week",
     f"pt moved to {ADDRESS} last week"),
    ("pt moved last month to 14 maple ct, dunmore, pa",
     f"pt moved last month to {ADDRESS}"),
    ("pls mail results to 14 old mill ln and call",
     f"pls mail results to {ADDRESS} and call"),
    ("staying at 14 maple dr. with her son",
     f"staying at {ADDRESS} with her son"),
])
def test_address_inside_a_sentence_is_removed(redactor, text, expected):
    assert redactor.redact(text) == expected


@pytest.mark.parametrize("address", [
    # Streets that share a word with the chart
    "9912 Miles Ave, Dunmore, PA 18512",
    "1750 WEEKS AVE\nAPT 3F\nDUNMORE, PA 18512",
    "1400 ML King Jr Blvd\nDunmore, PA 18512",
    "14 Stone Ct, Dunmore",
    "412 Normal St, Dunmore",
    "22 Fox and Hounds Ln, Dunmore",
    # Numbered roads and grids
    "N6243 County Road K\nFond du Lac, WI 54937",
    "W3410 State Road 67, Fond du Lac, WI 54937",
    "1417 Rural Route 4, Dunmore, PA 18512",
    "1475 E 3300 S, Salt Lake City, UT 84106",
    "8802 Old Hwy 99, Dunmore",
    "940 Ranch Road 620 S, Dunmore",
    "4410 CR 210, Dunmore",
    # No suffix, or a rare one
    "730 Broadway",
    "917 Camino de la Cruz",
    "415 Calle Flores",
    "2206 Harbor Wy",
    "2105 Daily Dr, Dunmore, PA 18512",
    "1204 By-Pass Rd, Dunmore, PA 18512",
    "5120 W Grand Av",
    "412 Harbor Terr, Dunmore",
    # Other separators, or none
    "1822Elm Street, Dunmore, PA 18512",
    "I4 Maple Street, Dunmore, PA 18512",
    "1822 Elm St; Dunmore; PA; 18512",
    "1822 Elm Street - Dunmore - Pennsylvania - 18512",
    "1550 N LAKE SHORE DR 22B, DUNMORE PA",
])
def test_unusual_street_is_removed_without_a_label(redactor, address):
    assert redactor.redact(f"Seen at home: {address}\nAllergies: none") == (
        f"Seen at home: {ADDRESS}\nAllergies: none"
    )


@pytest.mark.parametrize("text, expected", [
    ("Nov 4   2290 Log Cabin Dr    INR", f"Nov 4   {ADDRESS}    INR"),
    ("Moved Jan 5, 1422 Maple St, Dunmore", f"Moved Jan 5, {ADDRESS}"),
    ("0093318,1951-02-09,262 Lakeshore Blvd,Dunmore,PA,18512", f"0093318,1951-02-09,{ADDRESS}"),
    ("4410983,812 N Fairview Ave,Saint Paul,MN,55104", f"4410983,{ADDRESS}"),
    ("Harlow Clinic 1200 Oak Dr Phone: none", f"Harlow Clinic {ADDRESS} Phone: none"),
    ("Home-1822 Elm St- call first", f"Home-{ADDRESS}- call first"),
    ("House No: 318   Street Name: CASCADE ST   Sex: F",
     f"House No: {ADDRESS}   Street Name: {ADDRESS}   Sex: F"),
    ('"addressLine1": "1187 Glade Run", "zip_code": "18512"',
     f'"addressLine1": "{ADDRESS}", "zip_code": "{ADDRESS}"'),
    ('"line": ["Bldg 3 Apt 210", "Calle San Justo"]', f'"line": ["{ADDRESS}"]'),
])
def test_only_the_address_is_removed_from_a_row(redactor, text, expected):
    assert redactor.redact(text) == expected


@pytest.mark.parametrize("before, address, after", [
    ("pt home is ", "418 birch st", ", needs ride"),
    ("pick up ", "905 buena vista dr", " 7:15 am, dialysis at 8"),
    ("ems to ", "77 spruce ln", " for fall, pt refused transport"),
    ("rx went to old address, ", "640 tamarack dr", ", not the new one"),
    ("she lives @ ", "88 orchard st", " w/ her mom"),
    ("Lives @ ", "88 Orchard", " with her mother."),
    ("pt lives at ", "2206 s 14th st", ", needs ride"),
    ("lives at ", "14 peachtree rd ne #1109", ", needs ride"),
    ("EMS to ", "1187 Glade Run", " for syncope."),
    ("Home safety eval at ", "214 Hickory Ridge", " completed."),
    ("Mailed results to ", "9016 Timber Trace", " on 6/12."),
    ("Home visit ", "2206 Linden Way", " today, BP 142/80."),
])
def test_address_in_an_informal_note_is_removed(redactor, before, address, after):
    assert redactor.redact(before + address + after) == before + ADDRESS + after


@pytest.mark.parametrize("before, address, after", [
    ("patient: whitcombe\n", "14 maple st", "\nphone: none"),
    ("patient: whitcombe\n", "14 old mill ct.", "    allergies: none"),
    ("", "14c maple pl", ""),
    ("seen, ", "14 maple ct apt 3", ", stable"),
    ("seen, ", "14 maple ln, unit 7, dunmore, pa", ""),
    ("seen, ", "14 maple dr, st. louis, mo", ""),
    ("address: ", "14 maple alley lot 4", "\nallergies: none"),
    ("lives at ", "14 maple drive, winston-salem, nc", ""),
    ("visits are at daughters, ", "14 maple ct dunmore\n18512", ". order is 2 l at night"),
    ("lives at ", "14 fox run", ", needs ride"),
    ("lives at ", "14 fox run, dunmore, pa", ""),
])
def test_street_in_lower_case_is_removed_when_its_place_shows_what_it_is(redactor, before, address, after):
    """"14 maple ct" could be a scan. Alone on its line, or with an apartment, it is an address."""
    assert redactor.redact(before + address + after) == before + ADDRESS + after


def test_address_fields_with_dotted_lines_are_removed(redactor):
    form = (
        "Name.........\nAddress......14 Fox Run\nCity.........Dunmore\nState........PA\n"
        "Zip..........18512\nAllergies....none"
    )
    assert redactor.redact(form) == (
        f"Name.........\nAddress......{ADDRESS}\nCity.........{ADDRESS}\nState........{ADDRESS}\n"
        f"Zip..........{ADDRESS}\nAllergies....none"
    )


def test_address_fields_on_a_registration_form_are_removed(redactor):
    form = "Street: 14 Maple Street\nCity: Dunmore\nState: PA\nZip Code: 18512"

    assert redactor.redact(form) == (
        f"Street: {ADDRESS}\nCity: {ADDRESS}\nState: {ADDRESS}\nZip Code: {ADDRESS}"
    )


@pytest.mark.parametrize("row", [
    pytest.param("{}: {}\n", id="colon"),
    pytest.param("{} | {}\n", id="column"),
    pytest.param("| {} | {} |\n", id="framed table"),
    pytest.param("{}\t{}\n", id="tab"),
    pytest.param("{}      {}\n", id="wide gap"),
    pytest.param("{} = {}\n", id="equals sign"),
    pytest.param("Home {} | {}\n", id="longer label"),
    pytest.param("{}: {} ", id="one line"),
    pytest.param("{} {} ", id="paper form"),
    # A PDF table comes back with every cell on its own line
    pytest.param("{}:\n{}\n", id="value below"),
    pytest.param("{}\n{}\n", id="value below without a colon"),
])
@pytest.mark.parametrize("street", ["14 Maple Street", "14 Fox Run"])
def test_every_address_field_is_removed(redactor, row, street):
    fields = {"Street": street, "City": "Dunmore", "State": "PA", "Zip": "18512"}
    result = redactor.redact("".join(row.format(label, value) for label, value in fields.items()))

    for private in ("14", "Maple", "Fox", "Dunmore", "PA", "18512"):
        assert private not in result


# The order in which the PDF reader and the scanner give a form whose headings are not beside
# their values
@pytest.mark.parametrize("form", [
    pytest.param(
        "Street Address\nApt/Unit\nPhone\n14 Fox Run\n3B\n(570) 555-0142\n"
        "City\nState\nZip Code\nDunmore\nPA\n18512-4417\nAllergies\nWeight\nSulfa\n72 kg\n",
        id="a row of headings, then a row of values"),
    pytest.param(
        "Street Address\n14 Fox Run\nCity\nDunmore\nAllergies\nSulfa\nDate of Birth\n03/15/1962\n"
        "Apt/Unit\n3B\nState\nPA\nWeight\n72 kg\nZip Code\n18512-4417\n",
        id="each value below its heading"),
    pytest.param(
        "Address:\nApt:\nCity:\nState:\nZip Code:\nHome Phone:\nAllergies:\nWeight:\n"
        "14 Fox Run\n3B\nDunmore\nPA\n18512-4417\n(570) 555-0142\nSulfa\n72 kg\n",
        id="all headings, then all values"),
    pytest.param(
        "Address\nApt\nCity\nState\nZip\nFavorite Color\n"
        "14 Fox Run\n3B\nDunmore\nPA\n18512-4417\nBlue\nAllergies\nWeight\nSulfa\n72 kg\n",
        id="a heading nobody expected"),
    pytest.param(
        "Address\nAddress Line 2\nApt\nCity\nCounty\nState\nZip\nAllergies\nWeight\n"
        "14 Fox Run\nDunmore\nPA\n18512-4417\nSulfa\n72 kg\n",
        id="empty boxes"),
    pytest.param(
        "5. PATIENT'S ADDRESS (No., Street)\n7. INSURED'S ADDRESS (No., Street)\n14 FOX RUN\n14 FOX RUN\n"
        "CITY\nSTATE\nCITY\nSTATE\nDUNMORE\nPA\nDUNMORE\nPA\n"
        "ZIP CODE\nTELEPHONE (Include Area Code)\nZIP CODE\nTELEPHONE\n"
        "18512\n570 555 0142\n18512\n570 555 0142\nAllergies\nWeight\nSulfa\n72 kg\n",
        id="claim form"),
    pytest.param(
        "5. PATIENT'S ADDRESS (No., Street)       7. INSURED'S ADDRESS (No., Street)\n"
        "14 FOX RUN                               14 FOX RUN\n"
        "CITY                     STATE           CITY                     STATE\n"
        "DUNMORE                  PA              DUNMORE                  PA\n"
        "ZIP CODE     TELEPHONE                   ZIP CODE     TELEPHONE\n"
        "18512        (570) 555 0142              18512        (570) 555 0142\n"
        "Allergies    Weight\nSulfa        72 kg\n",
        id="claim form with its columns"),
    pytest.param(
        "Name\nAddress\nCity\nState\nZip\nPhone\nEllen Ellery\n14 Fox Run\nDunmore\nPA\n18512\n570-555-0142\n"
        "Tobias Harlow\n14 Fox Walk\nDunmore\nPA\n18512\n570-555-0177\nAllergies\nWeight\nSulfa\n72 kg\n",
        id="table with two people"),
    pytest.param(
        "Name | Address | City | State | Zip\nEllen Ellery | 14 Fox Run | Dunmore | PA | 18512\n"
        "Tobias Harlow | 14 Fox Walk | Dunmore | PA | 18512\n\nAllergies | Sulfa\nWeight | 72 kg\n",
        id="table with lines"),
])
def test_form_with_its_headings_above_the_values(redactor, form):
    result = redactor.redact(form)

    for private in ("14", "Fox", "FOX", "3B", "Dunmore", "DUNMORE", "PA\n", "PA ", "18512", "4417"):
        assert private not in result
    headings = re.compile(r"address|city|state|zip", re.IGNORECASE)
    assert len(headings.findall(result.replace(ADDRESS, ""))) == len(headings.findall(form))
    for kept in ("Allergies", "Sulfa", "Weight", "72 kg"):
        assert kept in result


@pytest.mark.parametrize("page", [
    "Test\nResult\nUnits\nFlag\nReference Range\nTSH\n6.8\nmIU/L\nH\n0.4-4.5\n",
    "Address\nPhone\n\nCurrent Medications\n1 Lisinopril 20 mg daily\n2 Metformin 500 mg twice daily\n",
    "City\nState\nZip\n\nWeight\n72 kg\nBP\n128/76\n",
    "State\nAlert and oriented\nUnit\n4 West\n",
    "Address\n2 weeks after discharge the wound care plan.\n",
])
def test_empty_form_fields_do_not_take_what_follows(redactor, page):
    assert redactor.redact(page) == page


@pytest.mark.parametrize("street", ["14 Maple Street", "14 Fox Run"])
def test_label_may_touch_the_house_number(redactor, street):
    """A PDF can print a label right against its value."""
    assert redactor.redact(f"Address{street}, Dunmore, PA 18512") == f"Address{ADDRESS}"


def test_labels_of_a_table_are_kept(redactor):
    table = "Street | 1903 Fennel Terrace\nCity | Ashland\nState | OR\nZip | 97520-1174\nAllergies | none"

    assert redactor.redact(table) == (
        f"Street | {ADDRESS}\nCity | {ADDRESS}\nState | {ADDRESS}\nZip | {ADDRESS}\nAllergies | none"
    )


@pytest.mark.parametrize("space", ["", " ", "\n  "])
def test_address_in_a_fhir_file_is_removed(redactor, space):
    address = (
        '"line":~[~"14 Fox Run",~"Apt 3"~],~"city":~"Dunmore",~"state":~"PA",~"postalCode":~"18512"'
    ).replace("~", space)

    result = redactor.redact(address)

    for private in ("14", "Fox Run", "Apt 3", "Dunmore", "PA", "18512"):
        assert private not in result
    for field in ("line", "city", "state", "postalCode"):
        assert f'"{field}":' in result


def test_accented_letters_do_not_split_an_address_in_a_json_file(redactor):
    """Many programs write ñ as \\u00f1 in JSON, and the app reads these files as they are."""
    result = redactor.redact(json.dumps({"line": ["14 Peña Blanca Street"], "city": "Cañon City"}))

    for private in ("14", "Pe", "Blanca", "Ca", "City"):
        assert private not in result


@pytest.mark.parametrize("label", [
    "Address | ", "Address:\n", "Address 1: ", "Address Line 1: ", "Street | ",
])
def test_label_marks_an_uncommon_street_as_an_address(redactor, label):
    assert redactor.redact(f"{label}14 Fox Run\nAllergies: none") == f"{label}{ADDRESS}\nAllergies: none"


def test_table_headings_are_kept(redactor):
    table = "Street | City | State | Zip\n14 Maple Street | Dunmore | PA | 18512"

    assert redactor.redact(table) == f"Street | City | State | Zip\n{ADDRESS}"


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
        f'"line": ["{ADDRESS}"], "city": "{ADDRESS}", "state": "{ADDRESS}", "postalCode": "{ADDRESS}"'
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
    "5 Beat Run, asymptomatic",
    "5 BEAT RUN, NO SYMPTOMS, PATIENT STABLE",
    "2 Pass Biopsy, Left, Core",
    "Street drugs: 2 times a week",
    "Issues to address: 3 falls this month",
    "Issues to address\n3 falls this month",
    "Mental state: OK",
    "General state: OK. No distress.",
    "Steady state: 12.4 ng/mL",
    "State: in no distress",
    "City | State | Zip",
    "Name\tCity\tPhone",
    "Maple Street | 3 refills",
    # Billing and diagnosis codes, and CT for a count
    "LUNG CA 96413",
    "Lung CA 99213",
    "2 nodules, lung ca 96413",
    "RADIATION TX 77427",
    "ORGANISM ID 87077",
    "HCT 39 PLATELET CT 245",
    "I10 Hypertension",
    "Current state: OK, no distress",
    "3 Alveolar Ridge defects",
    "Advised 24 h no drive.",
    "After 2 surgeries cannot drive.",
    "Fell twice on a tennis court, 2 bruises.",
    "Reduced from 120 to 72\nChest CT 71250",
    "WEIGHT 140 STABLE\nRD CONSULTED",             # a dietitian
    "Pain 3 Constant\nCt chest, Room 4",
    "Moved to 4 West for telemetry.",
    "moved to 2 west for telemetry",
    "Oxygen moved to 2 L nasal cannula.",
    "Samples sent to 2 reference labs.",
    "2 Vessel Loop",
    "2 Left LN biopsies",
    "2 SUBCENTIMETER LN",
    "2 view chest ct\n3 month repeat ct\n12 lead st changes\n3 small ln\n14 nov cardiology dr\nran 5 k trail",
    "WBC 14 WILL GET CT ABD PELVIS",
    "CREATININE 2 HOLD CT CONTRAST",
    "LACTATE 4 NEEDS CT",
    "NIHSS 14 STROKE CT NEGATIVE",
    "12 PERICOLIC LN NEGATIVE, MARGINS CLEAR",
    "PT 3 VISITS, 1 VISIT ST FOR SWALLOW EVAL",
    # A billing code or a dose after two letters that are also a state
    "PORT PLACEMENT   GA   36561   60 MIN",
    "CABG GA 33533, 33518",
    "THYROID FNA LA 76942",
    "ANTIBODY ID 86870   1 UNIT",
    "HEAD NECK CA 96413 CHEMO INFUSION",
    "CARBOXYHEMOGLOBIN CO 82375",
    "Epoetin SC 20000 weekly",
    # "Address" and "drive" as verbs, "way" as a direction
    "Will address 2 Major problems today.",
    "We address 3 Vessel disease at conference.",
    "RR 12 respiratory drive intact",
    "RR 12 RESPIRATORY DRIVE INTACT",
    "22 Fr Three Way catheter placed",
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
    ("Visit 3 Primary Dr. ", ""),
    ("I10 Hypertension Dr. ", ""),
    ("Glucose 412 Called Dr. ", ", 10 units given"),
    ("GLUCOSE 412 NOTIFIED DR. ", ", 10 UNITS GIVEN"),
    ("HR up to 130\nNotified Dr. ", ", EKG ordered"),
    ("SPO2 82 PLACED NONREBREATHER DR. ", " AT BEDSIDE"),
    ("K 6 Repeat Drawn Dr. ", " aware"),
    ("Appointments: 0900 Cardiology Dr. ", ", 1030 Labs"),
    ("Dose reduced from 40\nto 20 Lasix Dr. ", " agrees"),
    ("Place on Lovenox Dr. ", " agrees"),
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
    "Boston brace 18 hours per day.",
    "Ebola and Marburg exposure screen negative.",
    "Do 10 Kegel squeezes 3 times a day.",
    "Lachman negative, Thessaly positive at 20 degrees.",
    "Dix-Hallpike positive to the right, Epley performed x 2.",
    "Timed Up and Go 14 seconds, Berg Balance 42 of 56.",
    "Pfannenstiel incision, Kocher clamps placed, EBL 600 mL.",
    "Miller 2 blade, Cormack-Lehane grade 1",
    "4 mm nodule, Fleischner guidelines apply.",
    # Words and tests that report something, like a person does
    "She still reports knee pain.",
    "Still reports knee pain.",
    "Pap reports reviewed.",
    "Doppler reports no clot.",
    # An MR scan, not Mister
    "MR Lisfranc joint",
    "MR ACHILLES TENDON LEFT",
    # Abbreviations that are also places
    "LA 4.2 cm, EF 35 to 40 percent",
    "6 beat run of NSVT at 14:20, asymptomatic.",
    "1 mm ST depression V4 to V6.",
    "Tdap 0.5 mL IM left deltoid",
    "Chest x-ray, 2 views, PA and lateral",
])
def test_clinical_names_are_kept(presidio, text):
    assert presidio.redact(text) == text


@pytest.mark.parametrize("text", [
    # The model's name for it is longer than the phrase
    "Stop St. John's Wort 2 weeks before surgery",
    "MRCP: pancreas divisum, duct of Santorini 3 mm",
    "Charcot-Marie-Tooth 1A, AFO bilat",
    "Osgood-Schlatter R, improving",
    "Small Meckel diverticulum",
    "Graves dz s/p RAI 2014",
    # What looks like a title or a label is not one
    "PMH: MS Graves disease HTN",
    "MR Baker cyst, left knee",
    "Patient: Down syndrome, trisomy 21",
    # Exam
    "McMurray + medially",
    "Austin Flint murmur, 2/6, apex",
    "Graham Steell murmur at LUSB",
    "No Sister Mary Joseph nodule",
    "Fothergill sign positive",
    "Finkelstein neg bilat",
    "Kussmaul absent, JVP 8",
    "Argyll Robertson neg, Marcus Gunn 1+ OS",
    "Rovsing neg, McBurney nontender",
    "Sonographic Murphy negative",
    "Thompson squeeze neg, Achilles intact",
    "Mulder click +",
    "Dix-Hallpike positive left, Epley x 2 with relief",
    "Moro symmetric",
    "No Cullen or Grey Turner",
    # Scores
    "Braden 14, Morse 55, Hendrich II 6, bed alarm on",
    "Hunt and Hess 2, modified Fisher 3",
    "Chiari I with tonsils 7 mm below the foramen magnum",
    "Los Angeles grade B, Forrest III",
    "Hartmann 3/21 for Hinchey III",
    "Framingham 12%, Reynolds 9%",
    "Paris Is polyp 8 mm",
    "Ranson 2 at admit, revised Atlanta: mild",
    "Killip I, TIMI 3, GRACE 118",
    "Evans index 0.28",
    "Harris hip score 82",
    "Rancho Los Amigos VI",
    "Lake Louise criteria 2 of 2",
    "Fleischner low risk, repeat 12 mo",
    "Cormack-Lehane 2a",
    "Wagner 2 ulcer plantar R hallux",
    "Humphrey 24-2 MD -2.1",
    # Procedures, devices, drugs
    "s/p Whipple, tolerating clears",
    "Miami J when ready",
    "Buck traction 5 lb",
    "Zio x 14 d",
    "Yankauer at bedside",
    "Dakin 0.25% BID",
    "Prevalon boots",
    "MS Contin 15 mg q12h",
    "SULFA (STEVENS-JOHNSON)",
    "Stevens-Johnson to Bactrim 2008, ALLERGY",
    "Virchow-Robin spaces",
    "Riedel lobe",
    # Abbreviations
    "1000 mL NS bolus x2, then LR 125 mL/hr",
    "2 L NC, sats 94%, weaned to RA by noon",
    "US abdomen: CBD 4 mm",
    "Bosniak IIF cyst, 14 mm, 22 HU",
    "4 of 12 cores, max 40%",
    "Paget disease of bone, L tibia, ALP 312",
    "Scored 14 on the PHQ-9 and 6 on the GAD-7.",
    # After words that can also come before a person
    "Pt: still in pain, down 5 lb since March",
    "Patient: Still in pain.",
    "Mother: Parkinson, father: CAD",
    "Name: Barrett's esophagus   Onset: 2012",
    "Severe pancreatitis per Ranson criteria",
    "Told Down syndrome was likely.",
    "So-called Barrett's, no dysplasia",
    "Nurse: Foley in place, draining well",
    "Pulses present per Doppler",
    "Per Doppler, no DVT in the left leg",
    "No atrial fibrillation per Holter.",
    "Transferred per Hoyer x2 assist",
    "Fall risk per Morse",
    "Moderate probability per Wells",
    "Severe pancreatitis per Ranson.",
    "Per Lugano, complete response",
    "Told Parkinson was likely",
    "Pt: Crohn's flare",
    "Neurologist: Parkinson's likely, start levodopa",
    "Seen by Mohs surgeon",
    "Reviewed w/ Montreal Cognitive Assessment",
    "Test name: Doppler",
    "RN: Morse 45, bed alarm on",
    "Braden 14, turn q2h",
])
def test_clinical_names_in_shorthand_are_kept(presidio, text):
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
    pytest.param("Allen signs his consent form.", "Allen", id="signs something"),
    pytest.param("Foley discontinued the heparin drip.", "Foley", id="discontinued something"),
    pytest.param("Spurling was present and agrees with the plan.", "Spurling", id="was present"),
    pytest.param("Dr. Still reviewed the films.", "Still", id="a word that is also a name"),
    pytest.param("Thompson signs AMA form at 1410.", "Thompson", id="signs a form"),
    pytest.param("Katz scores 14 on the PHQ-9.", "Katz", id="scores as a verb"),
    pytest.param("Margaret Bell palsy follow up.", "Bell", id="first name and a condition"),
    pytest.param("M. Bell palsy follow up.", "Bell", id="initial and a condition"),
    pytest.param("MS PARKINSON WAS SEEN TODAY.", "PARKINSON", id="MS in capitals"),
    pytest.param("MS Parkinson was seen today.", "Parkinson", id="MS, not Ms"),
    pytest.param("MR Parkinson was seen today.", "Parkinson", id="MR, not Mr"),
    pytest.param("Case reviewed w/ Dupuytren, hand surgery fellow.", "Dupuytren", id="reviewed with"),
    pytest.param("Discussed with Parkinson, will call family.", "Parkinson", id="discussed with"),
    pytest.param("Harris hip pain since March.", "Harris", id="hip pain"),
    pytest.param("Braden 55 y/o female with cough.", "Braden", id="an age, not a score"),
    pytest.param("Discussed with Parkinson's daughter.", "Parkinson", id="a relative"),
    pytest.param("John Forrest III called.", "Forrest", id="the third"),
    pytest.param("Marcus Gunn called at 1410.", "Gunn", id="a full name"),
    pytest.param("Stevens-Johnson to call back.", "Stevens", id="a double surname"),
])
def test_person_is_removed_when_the_next_word_completes_a_clinical_name(
    presidio, text, name
):
    assert name not in presidio.redact(text)


@pytest.mark.parametrize("text", [
    "Braden 570-555-0142", "Morse 14 Maple Street", "MORSE 14 MAPLE STREET", "Morse 55 y/o",
    "Braden 14:10", "Braden 12/22/1962", "Morse 8 am",
])
def test_number_after_a_person_named_like_a_score_is_not_a_score(text):
    assert clinical_phrases(text) == []


@pytest.mark.parametrize("name", ["Braxton Hicks", "Reed Sternberg", "Bernard Soulier"])
def test_clinical_name_that_could_be_a_full_name_is_removed(presidio, name):
    assert name.split()[1] not in presidio.redact(f"{name} was seen today.")


@pytest.mark.parametrize("name", ["Parkinson", "Bell", "Graves", "Crohn", "Morse", "Holter"])
@pytest.mark.parametrize("text", [
    "Dr. {} reviewed the films.",
    "Dr. Alan B. {} reviewed the films.",
    "Drs. {} and Whitcombe agree.",
    "Patient: {}, Margaret",
    "Guarantor: {}, Alan",
    "{}, Margaret L.   03/15/1962   F",
    "PCP: {}",
    "Electronically signed by {}, Alan MD",
    "A. {}, MD",
    "{} reports knee pain.",
    '"family": "{}", "given": ["Margaret"]',
    "Name: {}   DOB: 03/15/1962",
    "Last name: {}",
    "Mother's maiden name: {}",
    "Guarantor name: {}",
    "Emergency contact: {}",
    "Spouse: {}",
])
def test_person_is_removed_although_the_model_knows_the_name_as_a_disease(
    presidio, text, name
):
    assert name not in presidio.redact(text.format(name))


@pytest.mark.parametrize("name", ["Parkinson", "Bell", "Graves", "Wells", "Wood", "Brown", "Lewis"])
@pytest.mark.parametrize("text", [
    "Name: {}   DOB: 03/15/1962",
    "Pt: {}   DOB: 03/15/1962",
    "Accepting MD: {}",
    "RN: {}",
    "Cardiologist: {}",
    "Referring: {}",
    "Dictated by: {}",
    "Performed by {}",
    "Called {} with results.",
    "Spoke to {} at 1410.",
])
def test_person_with_a_clinical_name_is_removed_after_a_role_or_a_verb(presidio, text, name):
    assert name not in presidio.redact(text.format(name))


@pytest.mark.parametrize("text", ["Per {}, hold the evening dose.", "Hold the evening dose per {}."])
@pytest.mark.parametrize("name", ["Parkinson", "Bell", "Graves", "Crohn"])
def test_person_named_like_a_disease_is_removed_after_per(presidio, text, name):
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


@pytest.mark.parametrize("location", ["18512", "Dunmore", "dunmore pa", "Lackawanna County, PA"])
def test_saved_location_is_removed_from_the_profile(redactor, location):
    """The person types it in Settings, so it can be a bare ZIP or town that no rule would know."""
    profile = {"demographics": {"location": location, "biological_sex": "female"}}

    assert redactor.redact_dict(profile) == {
        "demographics": {"location": ADDRESS, "biological_sex": "female"}
    }
    assert profile["demographics"]["location"] == location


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


@pytest.mark.parametrize("location", ["Dunmore", "Lackawanna County, PA"])
def test_saved_location_is_one_entry_in_the_audit_trail(redactor, monkeypatch, location):
    monkeypatch.setattr(redactor, "db", AuditLog())
    redactor.redact_dict({"demographics": {"location": location}})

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
    pytest.param("Maple\n" * 5_000, id="one word on each line"),
    pytest.param("14 Maple\nApt 3 " * 1_500, id="wrapped apartments"),
])
def test_unusual_pages_do_not_stall_the_rules(page):
    """Some patterns take four times as long when a page is twice as long."""
    started = time.perf_counter()
    find_addresses(page)
    clinical_phrases(page)
    people_with_clinical_names(page)

    assert time.perf_counter() - started < 5
