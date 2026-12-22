"""
Find US postal addresses in clinical text.

Presidio has no rule for street addresses. It leaves them to the language
model, which in a printed header can take the town for an organization, the
house number for a count and the ZIP for a date, and so miss all three.

The shape of an address is not enough to go on, because charts are full of it:
"2 weeks with Dr." looks like "14 Maple Dr.", and CT, ST and LN are a scan, a
tracing and a lymph node as well as Court, Street and Lane. The word lists
below tell them apart. When a case is still unclear, it counts as an address.
"""

import re


def _any_of(words: str) -> str:
    return "|".join(words.split())


# ── Words that show a number is not a house number ──────────

# Never part of a street name. "2 WEEKS WITH DR", "1 TABLET DAILY", "2 SUTURES IN PLACE"
_NOT_A_STREET_NAME = _any_of(r"""
    after ago an and are as at before by(?!-pass\b) down during every for from had has have if in into is
    not off on one or per same since than that then this to until up was were when while with without
    secs? seconds mins? minutes? hrs? hours? nights? wks? mos? months? yrs? years? weekly monthly am pm
    feb apr jun jul aug sept? oct nov dec
    (?:daily|days|miles|times|weeks?)(?!\W+(?:(?:ave|avenue|blvd|boulevard|rd|road|square)\b|dr\.?,))
    mg mcg gm kg ml(?!\W+king\b) cc dl iu units? meq mmol mm cm lbs? oz bpm gauge percent degrees?
    tablets? tabs? capsules? caps pills? puffs? drops sprays patches doses? refills? vials?
""")

# The number after one of these is a date or a label: Nov 2, 2026   Room 4   Page 1
# Not the second number in "Nov 2, 1422 Maple Street".
_LABELED_NUMBER = (
    r"(?i:\b(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?[ \t]+\d{1,2}\b"
    r"(?:,?[ \t]*(?:19|20)\d\d\b)?"
    r"|(?:age|bed|case|class|copy|dose|exam|factor|floor|grade|hr|image|lead|level|page|part|phase"
    # "OR 4" is an operating room. "To visit 14 Maple Street" and "or 14 Maple Street" are not labels.
    r"|pulse|rate|room|section|series|stage|step|type|unit|(?-i:OR|V(?:isit|ISIT)))[ \t]+\d{1,3}\b))"
)

# Suffixes that mean something else after these words. A chart writes CT or ct, and Ct is a court.
_CHART_MEANING = "|".join(rf"(?:{_any_of(words)})[ \t\v]+{suffix}\b" for suffix, words in {
    # CT scan
    "(?-i:CT|ct)": r"""abd\w* angio\w* ankle await\w* body bone brain cardiac cervical chest
              contrast coronary detector dose elbow energy extremity face facial follow-?up foot get
              hand head helical hip hold kidney knee limited liver lumbar lung maxillofacial neck
              needs? no non-?contrast obtain orbit\w* order\w* outpatient outside pancreas pelvi[cs]
              pending pet phase prior recent renal repeat resolution screening serial shoulder
              sinus\w* slice source spine spiral stat stone stroke temporal thoracic trauma views wrist
              cell needle platelets? plt rbc sponge wbc""",         # and a count
    # Lymph node
    "(?-i:LN|ln)": r"""abnormal axillary benign cervical enlarged hilar iliac inguinal involved left
              malignant mediastinal mesenteric metastatic neck negative nodal palpable para\w+ pelvic
              peri\w+ positive prominent reactive regional retroperitoneal right sentinel subcarinal
              rt lt small subcentim\w* submandibular supraclavicular suspicious total""",
    # ST segment, or speech therapy after PT and OT
    "(?-i:ST|st)": "flat leads? nonspecific normal ot pt rhythm sessions? visits?",
    "dr": """admitting assistant attending called consulting covering family informed notified paged
             per primary referring signed surgeon told""",
    "drive": "inspiratory respiratory sex ventilatory",
    "way": "one two three four",                                    # a three-way valve
    # Cancer, treatment and identification, when a billing code looks like the ZIP: LUNG CA 96413
    "ca": """adrenal bladder bone brain breast cell cervical colon colorectal endometrial esophageal
             gastric ionized kidney liver lung oral ovarian pancreatic papillary prostate rectal
             renal serum skin stage testicular thyroid tongue total uterine vulvar""",
    "tx": "chemo chemotherapy dialysis infusion light pt radiation rad therapy wound xrt",
    "id": "culture isolate organism pathogen patient species",
}.items())

# "ST elevation", "ST-T changes"
_ECG = r"[ \t-]*(?:segments?|elevat\w*|depress\w*|chang\w*|abnormal\w*|deviat\w*|waves?|t[ \t-])"


# ── Town, state and ZIP ─────────────────────────────────────

# The first digits of a ZIP belong to one state. That separates "DUNMORE PA 18512"
# from "CHEST CT 71250", a scan and its billing code.
_STATES = [state.rsplit(" ", 1) for state in """
    AK Alaska 99, AL Alabama 3[56], AR Arkansas 7[12], AZ Arizona 8[56], CA California 9[0-5]|96[01],
    CO Colorado 8[01], CT Connecticut 06, DC District of Columbia 20, DE Delaware 19,
    FL Florida 3[2-4], FL Fla 3[2-4], GA Georgia 3[01]|39[89], GU Guam 96, HI Hawaii 96,
    IA Iowa 5[0-2], ID Idaho 83, IL Illinois 6[0-2], IN Indiana 4[67], KS Kansas 6[67],
    KY Kentucky 4[0-2], LA Louisiana 7[01], MA Massachusetts 0[125], MD Maryland 2[01],
    ME Maine 0[34], MI Michigan 4[89], MN Minnesota 5[56], MO Missouri 6[3-5], MS Mississippi 3[89],
    MT Montana 59, NC North Carolina 2[78], ND North Dakota 58, NE Nebraska 6[89],
    NH New Hampshire 03, NJ New Jersey 0[78], NM New Mexico 8[78], NV Nevada 8[89],
    NY New York 0[06]|1[0-4], OH Ohio 4[3-5], OK Oklahoma 7[34], OR Oregon 97, PA Pennsylvania 1[5-9],
    PR Puerto Rico 00, RI Rhode Island 02, SC South Carolina 29, SD South Dakota 57,
    TN Tennessee 3[78], TX Texas 7[35-9]|88, UT Utah 84, VA Virginia 2[0-4], VI Virgin Islands 00,
    VT Vermont 05, WA Washington 9[89], WI Wisconsin 5[34], WV West Virginia 2[4-6], WY Wyoming 8[23],
    AA 34, AE 09, AP 96""".replace("\n   ", "").strip().split(", ")]


def _spellings(state: str) -> str:
    """'PA Pennsylvania' matches PA, P.A., Pennsylvania and Penna."""
    code, _, name = state.partition(" ")
    spellings = rf"{code[0]}\.?{code[1]}\b\.?"
    if name:
        spellings += rf"|(?i:{name.replace(' ', '[ \t\v]+')}\b|{name[:3]}[a-z]{{0,2}}\.)"
    return spellings


# "*+" and "}+" never give characters back. Without them, the wide gaps between
# printed columns and long unbroken strings take minutes instead of milliseconds.
_SEPARATOR = r"(?:[,|.;]|-(?=[ ]))"
_COMMA = rf"\s*+(?:{_SEPARATOR}\s*+)?"              # comma, table column or just a space
_PLUS_FOUR = r"(?:[ \t]?[-–—][ \t]?\d{4}|\d{4})?(?![\w-])"
_ZIP = rf"\b\d{{5}}{_PLUS_FOUR}"
_STATE = rf"\b(?:{'|'.join(_spellings(state) for state, _ in _STATES)})"
_STATE_AND_ZIP = r"\b(?:" + "|".join(
    # Dunmore,PA18512. Without a comma in front it can be the number of a sample.
    rf"(?:(?:{_spellings(state)})(?:\s|[,|;]){_COMMA}|(?:(?<=[,|])|(?<=[,|] )){state[:2]})(?={zips})"
    for state, zips in _STATES
) + rf")\d{{5}}{_PLUS_FOUR}(?![ \t]*(?i:{_any_of('units? iu mg mcg ml')})\b)"
_FIELD_END = r"(?=[ \t]*(?:[,.;)|\"'\r\n\v]|$)|[ ]{2}|\t)"   # a wide gap starts the next column
_TO_STATE = rf"(?:[ \t]*+{_SEPARATOR}[ \t\v]*+|[ \t\v]+)"


# ── Street ──────────────────────────────────────────────────

_SPACE = r"[ \t]{1,2}"
_GAP = r"[ \t\v]{1,2}"                                # \v is a line wrap, see _joined_lines
_BREAK = rf"[ \t]*+(?:{_SEPARATOR}[ \t]*+)?(?:\r?\n[ \t]*+|\v)?"  # and at most one new line

# 14   221B   42-17   14 1/2   W204N11912   One. Not a phone number, or the end of a date, a time,
# a decimal or a number like 250,000. A scanner can read the 1 in 14 as a letter: l4
_NUMBER = (
    r"(?<!\w)(?:(?<!\w-)|(?<=[a-z]-)(?=\d{3}))(?<!\d[./:])(?!\d{3}-\d{4}\b)"
    r"(?!(?:(?<=[\s(]\d,)|(?<=[\s(]\d\d,)|(?<=[\s(]\d\d\d,))\d{3}\b)"
    r"(?:[lI]?\d{1,6}(?:-?[A-Za-z]|-\d{1,5}[A-Za-z]?)?(?:[ \t]1/2|½)?"
    r"|[NSEW]\d{2,6}(?:[NSEW]\d{2,6})?|One|ONE)"
)

_LETTERS = r"(?:[^\W\d_]|['’-])"
_STOP = rf"(?!(?i:{_NOT_A_STREET_NAME})\b|{_LETTERS}{{1,30}}+[ \t]?:)"    # stop word or a new label
_WORD = (
    rf"{_STOP}(?!(?i:{_CHART_MEANING}))(?:"
    r"\d{1,3}(?i:st|nd|rd|th)\b"                # 5th
    r"|\d{1,2}[ \t](?i:mile)\b"                 # 8 Mile
    r"|(?:[A-Z]\.){2,3}"                        # J.F.
    r"|[NSEW]\.?(?:[EW]\.?)?(?![\w./])"         # N.   SW
    r"|[A-Z][A-Za-z]{0,2}\."                    # St.  Jr.
    rf"|(?=[^\W\d_a-z]){_LETTERS}{{2,30}}+"     # Maple   O'Hara
    r")"
)
_LINKED_WORD = (                                # Isle [of Palms]   Fox [and Hounds]   Coeur [d'Alene]
    rf"(?:(?:of|the|and|de|del|du|la|las|los|el)[ \t]){{0,2}}(?:d['’])?{_WORD}"
)
_ANY_WORD = rf"{_STOP}(?=[\d.]{{0,9}}[^\W\d_])[\w.'’-]{{1,30}}+"

_TOWN = rf"{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,3}}"
_ANY_TOWN = r"[^,;:|\n\d]{2,30}?"                   # only used where a ZIP follows
_LOWER_CASE_TOWN = (                                # winston-salem, nc   st. louis 63101
    r"[a-z][a-z'’-]{1,30}+(?:\.?[ \t][a-z][a-z'’-]{1,30}+){0,2}"
    rf"(?:,[ \t]*(?i:{_STATE}){_FIELD_END}|,?\s++{_ZIP})"
)

_UNIT = (
    r"(?i:(?:(?:apartment|apt|unit|suite|ste|room|rm|floor|fl|building|bldg|lot|trailer|trlr|space)"
    r"\b\.?[ \t\v]*(?:no\.?|\#)?|\#)[ \t\v]*(?:\d{1,5}[a-z]?|[a-z]\d{0,4})(?:-\w{1,4})?\b"
    r"|\d{1,2}(?:st|nd|rd|th)[ \t]+fl(?:oor)?\b)"
)

# What may follow a street: apartment, then town, state and ZIP
_REST = (
    rf"(?:(?:{_BREAK}|/){_UNIT}|[ ]\d{{1,4}}[A-Z]\b){{0,2}}"
    rf"(?:(?:{_BREAK}|[ \t]+in[ \t]+)(?:"
    rf"{_ANY_TOWN}{_COMMA}(?i:{_STATE}){_COMMA}{_ZIP}"                              # Dunmore, PA 18512
    # Dunmore, PA   Dunmore PA 1851 2, as a scanner splits it
    rf"|{_TOWN}(?:[ \t]*+[,|][ \t]*+{_STATE}|[ \t]+{_STATE}(?:{_FIELD_END}|(?=[ \t]+\d))|,?[ \t]+{_ZIP})"
    rf"|{_LOWER_CASE_TOWN}|{_ZIP})"
    # In Dunmore. A dose follows a drug, not a town: 14 Maple Street, Metoprolol 25 mg
    rf"|(?:,|[ \t]+in)[ \t]+(?=[A-Z][a-z])(?>{_TOWN})(?![ \t]+\d))?"
)

_LONG_SUFFIX = _any_of("""
    Avenue Road Drive Lane Boulevard Court Place Way Circle Terrace Parkway Highway Trail
    Turnpike Pike Alley Square Plaza Cove Crossing
""")
_SHORT_SUFFIX = _any_of("Ave Rd Dr Ln Blvd Ct Pl Cir Terr? Pkwy Hwy Trl Tpke Aly Plz (?-i:Av|Wy)")
_PLACE_SUFFIX = _any_of("""
    Commons Concourse Estates Expressway Farms? Freeway Gardens Glen Grove Heights Hills Hollow
    Knolls? Landing Manor Meadows? Mews Oaks Orchard Pines Springs Village Woods Cv Hts Xing
""")
# "5 beat run" is a heart rhythm, so these need a town and a state after them
_UNCOMMON_SUFFIX = _PLACE_SUFFIX + "|" + _any_of("""
    Bend Creek Green Harbor Hill Lake Loop Mill Park Pass Path Pointe? Ranch Ridge Row Run Shores?
    Spring Station Trace Valley Vista Walk Lp Pt Rdg Sq
""")
_END = rf"(?![\w'’]|-(?!\s)|/(?!{_UNIT}|[A-Z][a-z]))"   # CT/MRI is not a street. Street/Apt 3 is.
# At the start of a line, "Dr. Whitcombe" is a doctor and "Dr, Apt 3" is the end of Maple Dr
_NO_NEW_LINE_DOCTOR = rf"(?!(?<=\v)(?i:Dr)\b\.?[ \t]+(?!{_UNIT})(?:[^\W\d_]|\[NAME))"
_NEXT_SUFFIX = (
    rf"{_NO_NEW_LINE_DOCTOR}"
    rf"(?i:{_LONG_SUFFIX}|Street|Extension|(?:{_SHORT_SUFFIX}|St|Ext)\b\.?+){_END}"
)
_SUFFIX = _NO_NEW_LINE_DOCTOR + (
    # "2 Left Hip CT": capitals after a small letter are a scan, unless more of an address follows
    rf"(?!(?<=[a-z][ \t])(?:CT|ST|LN)\b(?!{_BREAK}(?:{_UNIT}|{_TOWN},?[ \t]+{_STATE})))"
    rf"(?:(?i:{_LONG_SUFFIX}|(?:{_SHORT_SUFFIX})\b\.?+|Street(?![ \t]+drugs?\b))"
    # St is Saint when one more word and a suffix follow: Old St. Clair Road
    rf"|(?i:St)\b(?!(?i:{_ECG}))(?!\.?{_GAP}{_WORD}{_GAP}{_NEXT_SUFFIX})\.?){_END}"
)
_DIRECTION = r"(?:(?i:north|south|east|west|ne|nw|se|sw)|[NSEW])\b\.?(?![/\w])"

# Maple Street   N. 5th Ave   G St NW
_STREET_NAME = (
    rf"(?:{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,4}}?(?:{_GAP}[A-Z])?|[A-Z]){_GAP}{_SUFFIX}"
    rf"(?:{_GAP}{_NEXT_SUFFIX})?(?:{_GAP}{_DIRECTION})?"
)
_NOT_IN_A_LOWER_CASE_STREET = _any_of("""
    able blocks? can cannot could did different do does lane may must no of safely should test the
    way will would
""")
_NUMBERED_ROAD = (
    # State Route 307   County Road K   CR 210   E 3300 S
    r"(?:(?i:(?:(?:state|us|u\.s\.|county|farm|old|ranch|rural|north|south|east|west|[nsew])\.?[ \t\v]+){0,2}"
    r"(?:route|rte|highway|hwy|road|rd)\.?|(?:state|us|u\.s\.|county)[ \t\v]+rt\.?)[ \t\v]+\d{1,4}[A-Za-z]?\b"
    r"|(?i:county|state)[ ](?i:road|rd|highway|hwy|trunk)\.?[ ][A-Z]{1,2}\b"
    r"|(?:(?:US|SR)[ -]\d{1,3}|(?:CR|FM|RM)[ -]\d{3,4})\b|[NSEW]\.?[ ]\d{2,5}(?=[ ][NSEW]\b))"
    rf"(?:{_GAP}{_DIRECTION})?"
)
_STREET = (
    rf"(?:{_NUMBERED_ROAD}|{_STREET_NAME}"
    # maple street
    r"|(?:(?:\d{1,3}(?:st|nd|rd|th)"
    rf"|{_STOP}(?!(?:{_NOT_IN_A_LOWER_CASE_STREET})\b|{_CHART_MEANING}){_LETTERS}{{1,30}}+)"
    rf"{_GAP}){{1,2}}(?:street(?![ \t]+drugs?\b)|avenue|ave|road|rd|lane|drive|court|circle"
    r"|boulevard|blvd|parkway|pkwy|highway|hwy|terrace)"
    rf"\b\.?{_END}(?:[ ](?:{_DIRECTION}|[nsew](?![/\w])))?"
    # 730 Broadway   917 Camino de la Cruz
    rf"|(?:{_DIRECTION}{_GAP})?(?i:broadway)\b"
    rf"|(?i:avenida|calle|camino|carretera|paseo){_GAP}{_LINKED_WORD}(?:{_GAP}{_LINKED_WORD})?)"
)
# "412 Called Dr. Whitcombe" is a value and a doctor. "14 Maple Dr Dunmore, PA" is an address.
# The rules also run after names are removed, when it says "412 Called Dr. [NAME_REDACTED]".
_NOT_A_DOCTOR = (
    r"(?!(?:(?<=[ \t\v](?i:Dr))|(?<=[ \t\v](?i:Dr)\.))[ ]"
    rf"(?!{_UNIT}|{_DIRECTION}|{_TOWN},?[ ](?:{_STATE}|\d{{5}})"
    r"|(?i:cell|dob|e-?mail|fax|home|ph(?:one)?|tel(?:ephone)?|work)\b|\w+:)(?:[A-Z]|\[NAME))"
)
# 14 maple ct, which needs more than its shape to be an address
_LOWER_CASE_STREET = (
    rf"{_NUMBER}[ ](?:(?!{_CHART_MEANING}|(?:{_NOT_IN_A_LOWER_CASE_STREET})\b){_STOP}"
    r"(?:(?:[a-z]\.){1,3}|[nsew]|\d{1,3}(?:st|nd|rd|th)|[a-z][a-z'’-]{1,30}+\.?)[ ]){1,3}?"
    rf"(?=[a-z]){_NEXT_SUFFIX}(?:[ ](?:{_DIRECTION}|[nsew](?![/\w])))?"
)
# 1716 Quail Hollow. "120 Dr. Woods" is a reading and a doctor.
_PLACE, _UNCOMMON_STREET = (
    rf"(?!(?i:Drs?|Mrs?|Ms|Nurse)\b){_WORD}(?:{_GAP}{_LINKED_WORD}){{0,3}}?{_GAP}"
    rf"(?i:{suffix})\b\.?{_END}(?:{_GAP}{_DIRECTION})?"
    for suffix in (_PLACE_SUFFIX, _UNCOMMON_SUFFIX)
)
_BOX = (
    r"(?i:\b(?:P\.?[ \t]?[O0]\.?[ \t]?Box|P\.?O\.?B\.?|Post[ \t]+Office[ \t]+Box"
    r"|(?:R\.?R\.?|R\.?D\.?|H\.?C\.?|Rural[ \t]+Route)[ \t]*\#?\d{1,3},?[ \t]+Box)"
    r"[ \t]*(?:no\.?|\#)?[ \t]*\d{1,6}[a-z]?\b)"
)


# ── Form fields ─────────────────────────────────────────────

# A name without a colon has to start its line or column, or "Mental state   OK" is in Oklahoma
_CELL = (
    r"(?:(?<![^\n|\t\"'])|(?<=[\n|\t] )|(?<=  ))"
    r"(?:(?:billing|guarantor|home|mailing|patient|permanent|street|subscriber)[ \t]+)?"
)


def _field(name: str, before: str = r"\b") -> str:
    """The name of a form field and what separates it from its value.

    City: Dunmore     "city": "Dunmore"     City.....Dunmore     City | Dunmore     City      Dunmore
    """
    return (
        rf"(?i:{before}(?:{name})[\"']?[ \t]*+(?:[:=]|\.{{3,}}+)[ \t]*+(?:\r?\n[ \t]*+)?[\"']?"
        rf"|{_CELL}(?:{name})(?:[ \t]*+\||\t| {{2}})[ \t]*+)"
    )


_ADDRESS_FIELD = (
    # addressLine1 and address_line_1 are for data files
    _field(r"(?<!to )(?:current[ \t]+)?addr(?:ess)?(?:\b|(?=_|Line))[^\n:|\d]{0,20}\d?|street(?:[ \t]+\d)?")
    + r"\s*+"
)
_TOWN_FIELD = (
    r"(?:city|town|county|district)"
    r"(?:[ \t]*[,/&][ \t]*(?:town|state|zip(?:[ \t]*code)?))*"             # City/State/Zip
)
_ZIP_FIELD = r"(?:zip|postal)(?:[ \t_]*code|\+4)?"
_NOT_A_TOWN = rf"(?!(?i:{_any_of('address city county date phone state street tel telephone town zip')})\b)"

# Lives alone in a walk-up at   her apartment at   the address is
_LIVES_AT = (
    r"(?i:\b(?:(?:liv(?:es?|ed|ing)|resid(?:es?|ed|ing))\b[^.:;\n\d]{0,60}?[ \t\v](?:at\b|@)"
    r"|(?:apartment|home|house|residence)[ \t]+at\b|address[ \t]+(?:is|at)\b))\s*"
)
# Moved to   pt home is   EMS to   rx went to old address,
_WENT_TO = (
    r"(?i:\b(?:addr(?:ess)?|ambulance|deliver\w*|ems|eval\w*|fell|found|home|house|liv(?:es?|ed|ing)"
    r"|mail\w*|mov(?:ed?|es|ing)|pick(?:ed)?(?:[ -]?up)?|relocat\w*|resid(?:es?|ed|ing)|sen[dt]|ship\w*"
    r"|stay\w*|visit\w*|went)\b[^\n.;:]{0,30}?[ ])"
)


# A label says that this is an address, so the street needs no "Street": 1200 Broadway
_LABELED_STREET = (
    rf"(?:{_UNIT}(?:{_BREAK}{_UNIT})?"
    rf"|{_NUMBER}{_GAP}(?:{_STREET}|{_ANY_WORD}(?:{_SPACE}(?!{_UNIT}){_ANY_WORD}){{0,4}}){_REST}"
    rf"(?:,[ \t]+{_TOWN})?)"
)


# ── Rules ───────────────────────────────────────────────────

_LINE_TEXT = r"(?:[^\s:;]|[ ](?![ ]))"                    # up to a new label or a wide gap

_RULES = [re.compile(rule) for rule in (
    # 14 Maple Street and what follows it. A labeled number is matched first, so it is passed over.
    rf"{_LABELED_NUMBER}|(?P<address>(?:{_UNIT},{_BREAK})?"
    rf"(?:{_NUMBER}(?:{_GAP}|(?=[A-Z][a-z]{{2}}))(?:{_STREET}{_NOT_A_DOCTOR}|{_PLACE})|{_BOX}){_REST})",
    # 14 maple ct, when it is alone on its line, or an apartment or a town and a state follow
    rf"(?:^|(?<=[\n\t|])|(?<=  ))[ ]*+(?P<address>{_LOWER_CASE_STREET})(?=[ \t]*(?:[\r\n|]|$)|[ ]{{2}}|\t)",
    rf"(?P<address>{_LOWER_CASE_STREET}(?={_BREAK}(?:{_UNIT}|{_LOWER_CASE_TOWN})){_REST})",
    # Anything between a number and a ZIP: 1200 Broadway, Scranton, PA 18503
    rf"(?P<address>(?:{_NUMBER}{_GAP}(?!(?i:high|low|lives?|living|normal|abnormal|of|out|resid\w+)\b)"
    rf"{_ANY_WORD}"
    rf"(?:{_GAP}(?:{_ANY_WORD}|\d{{1,4}}\b)){{0,6}}?|(?i:\bbox)[ \t]*\#?\d{{1,6}})"
    rf"(?:{_BREAK}{_UNIT}){{0,2}}{_BREAK}(?!(?i:{_CHART_MEANING})){_ANY_TOWN}{_COMMA}(?i:{_STATE_AND_ZIP}))",
    # An apartment number: 1200 Broadway, Apt 3
    rf"(?P<address>{_NUMBER}{_GAP}{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,3}}?"
    rf"(?={_BREAK}(?i:apartment|apt)\b){_REST})",
    # 14 Fox Run, Dunmore, PA
    rf"(?P<address>{_NUMBER}{_GAP}{_UNCOMMON_STREET}(?:(?:{_BREAK}|/){_UNIT}){{0,2}}"
    rf"{_BREAK}{_TOWN}{_TO_STATE}{_STATE}{_FIELD_END})",
    # The text says it is an address. Address: 14 Fox Run
    rf"{_ADDRESS_FIELD}(?P<address>{_LABELED_STREET})",
    # And then anything up to a ZIP or a state. Address: Lot 17, Shady Pines Park, Dunmore, PA 18512
    rf"{_ADDRESS_FIELD}(?=[^\n:;]{{0,30}}\d)(?P<address>{_LINE_TEXT}{{3,80}}?(?:"
    rf"(?:\r?\n[ \t]*+{_LINE_TEXT}{{0,50}}?){{0,2}}(?i:{_STATE_AND_ZIP})|,[ ]?{_STATE}{_FIELD_END}))",
    # In a FHIR file: "line": ["14 Fox Run", "Apt 3"]
    r'"line"\s*+:\s*+\[\s*+"(?P<address>[^\]]{1,200}?)"\s*+\]',
    # House No: 14   Street Name: Maple
    rf"{_field(r'(?:house|street)[ ](?:no|num(?:ber)?)[.]?')}(?P<address>{_NUMBER})\b",
    rf"{_field(r'street[ ]name')}(?P<address>{_ANY_WORD}(?:[ ]{_ANY_WORD}){{0,3}})",
    # Lives at 1200 Broadway   Verified address 1200 Broadway
    rf"(?:{_LIVES_AT}|(?i:(?<!to )(?<!we )(?<!will )\baddress)[ \t]+(?=[^ ]+[ ][A-Z][a-z]))"
    rf"(?P<address>{_NUMBER}{_GAP}(?:{_STREET}"
    rf"|(?:{_ANY_WORD}{_GAP}){{1,4}}?(?:{_NEXT_SUFFIX}|(?i:{_UNCOMMON_SUFFIX})\b)"
    rf"|{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,4}}){_REST})",
    # Moved to 14 maple ct   EMS to 14 Fox Run
    rf"{_WENT_TO}(?P<address>{_NUMBER}{_GAP}(?:"
    rf"(?:(?!(?i:{_CHART_MEANING})){_ANY_WORD}{_GAP}){{1,3}}?{_NEXT_SUFFIX}{_NOT_A_DOCTOR}"
    rf"|{_UNCOMMON_STREET}){_REST})",
    # Lives on Maple Street
    r"(?i:\b(?:liv(?:es?|ed|ing)|resid(?:es?|ed|ing)|apartment|farm|house|place)[ \t]+(?:on|off)[ \t]+)"
    rf"(?P<address>{_STREET_NAME}{_NOT_A_DOCTOR}{_REST})",
    # A town on its own line or away from its street: Dunmore, PA 18512
    rf"(?<![\w'’-])(?P<address>{_TOWN}(?:\s*+[,|]\s*+(?i:{_STATE_AND_ZIP})|\s++{_STATE_AND_ZIP}))",
    rf"\b(?P<address>(?!(?i:{_CHART_MEANING}))[a-z]{{2,30}}+(?:[ \t][a-z]{{2,30}}+)?"
    rf",[ \t]*(?i:{_STATE_AND_ZIP}))",
    # City: Dunmore   State | PA   "postalCode": "18512"
    rf"{_field(_TOWN_FIELD)}{_NOT_A_TOWN}"
    rf"(?P<address>{_ANY_WORD}(?:[ \t]{_ANY_WORD}){{0,3}}(?:,[ \t]*{_STATE})?)",
    rf"{_field(r'state(?:[ \t]*/[ \t]*province)?', _CELL)}(?P<address>(?i:{_STATE})){_FIELD_END}",
    rf"(?i:\b{_ZIP_FIELD}[\"']?)\s*+(?:[:=|\#]|\.{{3,}}+)?\s*+[\"']?(?P<address>{_ZIP})",
    # Without colons, the name of the next field confirms each one: Street 14 Fox Run City Dunmore State PA
    rf"(?i:\b(?:address|street))\s+(?P<address>{_NUMBER}{_GAP}{_ANY_WORD}(?:{_GAP}{_ANY_WORD}){{0,4}}?"
    rf"(?:{_BREAK}{_UNIT})?)(?=\s+(?i:city|town)\b)",
    rf"(?i:\bcity)\s+(?P<address>{_TOWN})(?=\s+(?i:state)\b)",
    rf"(?i:\bstate:?)\s+(?P<address>{_STATE})(?=\s+(?i:{_ZIP_FIELD})\b)",
)]

# A line can wrap after any word of an address. Joining two lines can also join an address to a
# lab value, so a ZIP, a state or a label has to confirm these. (rule, how many wraps it may have)
_NEAR = r"(?:[,.]{0,2}[ \t\v]|,)"
_LINE_TOWN = rf"(?=[A-Z][a-z])(?>{_WORD}(?:{_SPACE}{_LINKED_WORD}){{0,3}})(?![ \t]+\d)"
_UP_TO_TOWN = (
    rf"(?:{_NEAR}{_UNIT}){{0,2}}{_NEAR}(?:{_TOWN}|[a-z]{{2,30}}+(?:[ \v][a-z]{{2,30}}+){{0,2}})"
)
_UP_TO_ZIP = rf"{_UP_TO_TOWN}{_COMMA}(?i:{_STATE_AND_ZIP})"
_UP_TO_STATE = rf"(?:{_UP_TO_ZIP}|{_UP_TO_TOWN}{_TO_STATE}{_STATE}{_FIELD_END})"
_ANY_NAME = rf"{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,3}}?"
_UP_TO_WHERE_IT_ENDS = rf"(?:{_UP_TO_STATE}|(?:{_NEAR}{_UNIT}){{1,2}}|,[ \v]{_LINE_TOWN})?"
_WRAPPED_RULES = [(re.compile(rule), most_wraps) for rule, most_wraps in (
    # 14 Maple / Street, Dunmore, PA 18512
    (rf"{_LABELED_NUMBER}|(?P<address>(?:{_UNIT},[ \v])?"
     rf"(?:{_NUMBER}{_GAP}(?:{_STREET}{_NOT_A_DOCTOR}|{_UNCOMMON_STREET})|{_BOX}){_UP_TO_STATE})", 3),
    # 1200 Broadway, Flower / Mound, TX 75022. A state alone could be a signature: Harlow, MD
    (rf"(?P<address>{_NUMBER}{_SPACE}{_ANY_NAME}{_UP_TO_ZIP})", 1),
    # 1200 / Broadway, Apt 3   14 Maple / Rd, Unit 7
    (rf"(?P<address>{_NUMBER}{_GAP}(?:{_ANY_NAME}{_NEAR}(?=(?i:apartment|apt)\b)"
     rf"|(?:{_STREET}|{_UNCOMMON_STREET}){_NEAR}(?=(?i:bldg|building|lot|ste|suite|unit)\b)){_UNIT})", 1),
    # Lives at 14 Maple / Street, Dunmore
    (rf"(?:{_ADDRESS_FIELD}|{_LIVES_AT})(?P<address>{_NUMBER}{_GAP}(?:"
     rf"(?:{_STREET}|{_UNCOMMON_STREET}|(?:{_ANY_WORD}{_GAP}){{1,4}}?{_NEXT_SUFFIX}){_UP_TO_WHERE_IT_ENDS}"
     rf"|{_ANY_NAME}(?:{_UP_TO_ZIP}|,[ ]{_LINE_TOWN})))", 3),
    # Moved to 14 / Maple Street   Deliver to: 1200 / Broadway, Scranton, PA 18503
    (rf"(?i:\b(?:at|from|near|outside|to)[ ])(?P<address>{_NUMBER}{_GAP}(?:{_STREET}{_NOT_A_DOCTOR}|{_PLACE})"
     rf"{_UP_TO_WHERE_IT_ENDS})", 1),
    (rf"(?i:\bto:[ ])(?P<address>{_NUMBER}{_GAP}{_ANY_NAME}{_UP_TO_ZIP})", 1),
    # 14 Maple / Street
    (rf"(?P<address>{_NUMBER}{_SPACE}{_WORD}(?:{_SPACE}{_LINKED_WORD}){{0,3}}\v"
     r"(?:(?i:avenue|boulevard|blvd|highway|hwy|lane|parkway|pkwy|road|street|terrace|turnpike)"
     r"|Ave|Rd)\b\.?)", 1),
)]


# ── Forms with headings above the values ────────────────────

# A PDF or a scan gives such a form as  City / State / Zip Code / Dunmore / PA / 18512
_CELL_TEXT = re.compile(r"[^\s|]+(?:[ ][^\s|]+)*+")

# A cell with only these words is a heading: 5. PATIENT'S ADDRESS (No., Street)
_HEADING_WORDS = frozenset("""
    a account address admission age allergies alternate and apartment apt area bed billing birth bp
    cell city code contact country county current date daytime diagnosis dob email emergency employer
    ethnicity evening facility fax first full gender group guarantor height home id include initial
    insurance insured language last legal line mailing marital medical medications member middle
    mobile mrn name no notes number occupation of office or other pain party patient pcp permanent
    pharmacy phone physical physician policy postal preferred present primary provider province pulse
    race reason relation relationship religion residence responsible room s secondary security sex
    social ssn state status street subscriber suite telephone temperature temporary time town type
    unit visit weight work your zip
""".split())

# What an address heading asks for, and what the answer looks like
_HEADINGS = [(kind, re.compile(rf"(?i)\b(?:{asks})\b"), re.compile(answer)) for kind, asks, answer in (
    ("street", r"(?<!mail )address|street", rf"(?:{_LABELED_STREET}|{_BOX}{_REST})"),
    ("town", "city|county|town", r"[^\W\d_][^\d:;@()]{1,29}"),
    ("zip", "postal|zip", _ZIP),
    ("state", "state", rf"(?i:{_STATE})"),
    ("unit", "apartment|apt", r"\#?[ ]?(?:\d{1,5}[A-Za-z]?|[A-Za-z]\d{0,3})"),
)]
_ANSWERS = {kind: answer for kind, _, answer in _HEADINGS}
_CLEAR_STREET = re.compile(rf"(?:{_NUMBER}{_GAP}(?:{_STREET}|{_UNCOMMON_STREET})|{_BOX}){_REST}")


def _heading_kind(cell: str) -> str | None:
    """street, town, zip, state or unit; "other" for a heading like Phone; None for a value."""
    name = re.sub(r"^\d{1,2}[a-z]?[.)]?[ ]|\(.*?\)|[ ]\d$", "", cell)
    words = set(re.findall(r"[^\W\d_]+", name.lower()))
    if words <= {"id", "no"} or re.search(r"\d", name) or not words <= _HEADING_WORDS:
        return None
    return next((kind for kind, asks, _ in _HEADINGS if asks.search(name)), "other")


def _values_of_headings(text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of the addresses on a form whose headings are not beside the values."""
    cells = list(_CELL_TEXT.finditer(text))
    kinds = [_heading_kind(cell[0]) for cell in cells]
    spans, first = [], 0
    while first < len(cells):
        last = first
        while last < len(cells) and kinds[last]:
            last += 1
        headings = kinds[first:last]
        if _ANSWERS.keys() & set(headings):
            until = last + 10 * len(headings) + 10
            values = [cell for cell, kind in zip(cells[last:until], kinds[last:until]) if not kind]
            spans += _pair(text, headings, values)
        first = last + 1
    return spans


def _pair(text: str, headings: list[str], values: list[re.Match]) -> list[tuple[int, int]]:
    """Give each address heading its value."""

    def span(kind: str, place: int, expected: int) -> tuple[int, int] | None:
        if not 0 <= place < len(values):
            return None
        start, end = values[place].span()
        if kind != "street":
            return (start, end) if _ANSWERS[kind].fullmatch(text, start, end) else None
        street = _CLEAR_STREET.match(text, start)
        if not street and place <= expected:
            street = _ANSWERS[kind].match(text, start)
            street = street if street and street.end() >= end else None
        return street.span() if street else None

    # A street, a state and a ZIP are known by their looks. An empty box makes the next value come
    # early, and a heading that is not in the list makes the first one come late.
    found: dict[int, int] = {}
    for heading, kind in enumerate(headings):
        if kind in ("street", "state", "zip"):
            nearest = max(found, default=None)
            start, stop = (0, heading + 6) if nearest is None else (
                found[nearest] + 1, found[nearest] + heading - nearest)
            for place in range(start, stop + 1):
                if span(kind, place, heading):
                    found[heading] = place
                    break
    late = max((place - heading for heading, place in found.items()), default=0)

    # A town and an apartment are known by what is next to them
    for heading in reversed(range(len(headings))):
        if headings[heading] in ("town", "unit"):
            place = (found[heading + 1] - 1 if heading + 1 in found
                     else found[heading - 1] + 1 if heading - 1 in found else heading)
            if place not in found.values() and span(headings[heading], place, heading):
                found[heading] = place

    spans = [span(headings[heading], place, place) for heading, place in found.items()]
    # A table has more rows
    row = len(headings) + max(late, 0)
    while len(headings) >= 3 and found:
        found = {heading: place + row for heading, place in found.items()}
        more = [span(headings[heading], place, place) for heading, place in found.items()]
        if None in more:
            break
        spans += more
    return spans


# ── Search ──────────────────────────────────────────────────

_TO_DIGITS = str.maketrans("OoIl", "0011")
_TO_LETTERS = str.maketrans("01", "ol")


def _plain(text: str) -> str:
    """
    The text without what hides an address: web page tags, odd spaces, scanner mistakes.

    Every character keeps its place, so a position here is a position in the text.
    """
    text = re.sub(r"[^\S \t\r\n]", " ", text)                             # non-breaking spaces
    text = text.translate(str.maketrans("•·│", "|||"))
    text = re.sub(r"(?:</?[A-Za-z][^<>]{0,200}+>\s*+)+", lambda tags: "|".ljust(len(tags[0])), text)
    text = re.sub(r"(?:\\r)?\\n", lambda escaped: "\n".rjust(len(escaped[0])), text)     # in JSON
    text = re.sub(r"\\u([\da-fA-F]{4})", lambda escaped: chr(int(escaped[1], 16)) * 6, text)  # \u00f1 is ñ
    text = re.sub(r"(?i)\b(addr)ess(?=\d)", r"\1   ", text)                 # Address14 Maple Street
    # 12O8   ll8   MA O1970   0H   Dr1ve   C0lumbus   0rchard. Not I10, which is a diagnosis code.
    text = re.sub(r"\b(?=\w*\d)[\dl][\dOoIl]{2,5}\b", lambda number: number[0].translate(_TO_DIGITS), text)
    text = re.sub(r"(?<=[A-Z][A-Z] )O(?=\d{4}\b)", "0", text)
    text = re.sub(r"\b0(?=[HKR]\b|[a-z]{3})", "O", text)
    return re.sub(r"\b[A-Z][a-z]*[01][a-z01]*[a-z]\b", lambda word: word[0].translate(_TO_LETTERS), text)


def _joined_lines(text: str) -> tuple[str, list[int]]:
    """The text with every line wrap as one \\v, and where each character was."""
    parts, positions, last = [], [], 0
    for wrap in re.finditer(r"[ \t]*+\r?\n[ \t]*+(?=\S)", text):
        parts += text[last:wrap.start()], "\v"
        positions += range(last, wrap.start() + 1)
        last = wrap.end()
    return "".join(parts) + text[last:], [*positions, *range(last, len(text))]


def find_addresses(text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of every postal address, in order and without overlaps."""
    text = _plain(text)
    spans = [
        match.span("address")
        for rule in _RULES
        for match in rule.finditer(text)
        if match["address"]
    ]

    spans += _values_of_headings(text)

    joined, positions = _joined_lines(text)
    for rule, most_wraps in _WRAPPED_RULES:
        for match in rule.finditer(joined):
            if match["address"] and 1 <= match["address"].count("\v") <= most_wraps:
                start, end = match.span("address")
                spans.append((positions[start], positions[end - 1] + 1))

    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged
