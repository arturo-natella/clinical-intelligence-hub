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
_NOT_A_STREET_NAME = _any_of("""
    after ago an and are as at before by down during every for from had has have if in into is
    not off on one or per same since than that then this to until up was were when while with without
    secs? seconds mins? minutes? hrs? hours? days nights? wks? weeks? mos? months? yrs? years?
    daily weekly monthly am pm times miles
    mg mcg gm kg ml cc dl iu units? meq mmol mm cm lbs? oz bpm gauge percent degrees?
    tablets? tabs? capsules? caps pills? puffs? drops sprays patches doses? refills? vials?
""")

# The number after one of these is a date or a label: Nov 2, 2026   Room 4   Page 1
_LABELED_NUMBER = (
    r"(?i:\b(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?[ \t]+\d{1,2}\b(?:,?[ \t]+\d{4}\b)?"
    r"|(?:age|bed|case|class|copy|dose|exam|factor|floor|grade|hr|image|lead|level|or|page|part|phase"
    r"|pulse|rate|room|section|series|stage|step|type|unit|visit)[ \t]+\d{1,3}\b))"
)

# Street abbreviations that mean something else after these words
_CHART_MEANING = "|".join(rf"(?:{_any_of(words)})[ \t]+{suffix}\b" for suffix, words in {
    # CT scan
    "ct": r"""abd\w* angio\w* ankle body bone brain cardiac cervical chest contrast coronary
              detector dose elbow energy extremity facial follow-?up foot hand head helical hip
              kidney knee limited liver lumbar lung maxillofacial neck non-?contrast orbit\w*
              outpatient outside pancreas pelvi[cs] pet phase prior recent renal repeat resolution
              screening serial shoulder sinus\w* slice source spine spiral stat stone temporal
              thoracic trauma views? wrist""",
    # Lymph node
    "ln": r"""abnormal axillary benign cervical enlarged hilar iliac inguinal involved left
              malignant mediastinal mesenteric metastatic neck negative nodal palpable pelvic
              perihilar positive prominent reactive regional right sentinel submandibular
              supraclavicular suspicious total""",
    # ST segment, or speech therapy after PT and OT
    "st": "flat leads? nonspecific normal ot pt rhythm",
}.items())

# "ST elevation", "ST-T changes"
_ECG = r"[ \t-]*(?:segments?|elevat\w*|depress\w*|chang\w*|abnormal\w*|deviat\w*|waves?|t[ \t-])"


# ── Town, state and ZIP ─────────────────────────────────────

# The first digit of a ZIP limits the states it can be in. That separates
# "DUNMORE PA 18512" from "CHEST CT 71250", a scan and its billing code.
_STATES_BY_ZIP_DIGIT = {
    "0": "CT Connecticut, MA Massachusetts, ME Maine, NH New Hampshire, NJ New Jersey, "
         "NY New York, PR Puerto Rico, RI Rhode Island, VT Vermont, VI Virgin Islands, AE",
    "1": "DE Delaware, NY New York, PA Pennsylvania",
    "2": "DC District of Columbia, MD Maryland, NC North Carolina, SC South Carolina, "
         "VA Virginia, WV West Virginia",
    "3": "AL Alabama, FL Florida, GA Georgia, MS Mississippi, TN Tennessee, AA",
    "4": "IN Indiana, KY Kentucky, MI Michigan, OH Ohio",
    "5": "IA Iowa, MN Minnesota, MT Montana, ND North Dakota, SD South Dakota, WI Wisconsin",
    "6": "IL Illinois, KS Kansas, MO Missouri, NE Nebraska",
    "7": "AR Arkansas, LA Louisiana, OK Oklahoma, TX Texas",
    "8": "AZ Arizona, CO Colorado, ID Idaho, NM New Mexico, NV Nevada, TX Texas, UT Utah, "
         "WY Wyoming",
    "9": "AK Alaska, CA California, GU Guam, HI Hawaii, OR Oregon, WA Washington, AP",
}


def _state_names(states: str) -> str:
    """'PA Pennsylvania' matches PA, P.A., Pennsylvania and Penna."""
    names = []
    for state in states.split(", "):
        code, _, name = state.partition(" ")
        names.append(rf"{code[0]}\.?{code[1]}\b\.?")
        if name:
            names.append(rf"(?i:{name.replace(' ', '[ \t]+')}\b|{name[:3]}[a-z]{{0,2}}\.)")
    return "|".join(names)


# "*+" and "}+" never give characters back. Without them, the wide gaps between
# printed columns and long unbroken strings take minutes instead of milliseconds.
_COMMA = r"\s*+(?:[,|]\s*+)?"                       # comma, table column or just a space
_PLUS_FOUR = r"(?:[ \t]?[-–—][ \t]?\d{4}|\d{4})?(?![\w-])"
_ZIP = rf"\b\d{{5}}{_PLUS_FOUR}"
_STATE = rf"\b(?:{_state_names(', '.join(_STATES_BY_ZIP_DIGIT.values()))})"
_STATE_AND_ZIP = r"\b(?:" + "|".join(
    rf"(?:{_state_names(states)})(?:\s|[,|]){_COMMA}{digit}\d{{4}}"
    for digit, states in _STATES_BY_ZIP_DIGIT.items()
) + rf"){_PLUS_FOUR}(?![ \t]*(?i:{_any_of('units? iu mg mcg ml')})\b)"
_FIELD_END = r"(?=[ \t]*(?:[,.;)\r\n]|$))"


# ── Street ──────────────────────────────────────────────────

_GAP = r"[ \t]{1,2}"
_BREAK = r"[ \t]*+(?:[,|][ \t]*+)?(?:\r?\n[ \t]*+)?"    # comma, spaces, and at most one new line

# 14   221B   42-17   14 1/2   One. Not the end of a date, a time or a decimal.
# A scanner can read the 1 in 14 as a letter: l4
_NUMBER = (
    r"(?<!\w)(?<!\w-)(?<!\d[.,/:])"
    r"(?:[lI]?\d{1,6}(?:-?[A-Za-z]|-\d{1,5}[A-Za-z]?)?(?:[ \t]1/2|½)?|One|ONE)"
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
_LINKED_WORD = rf"(?:(?:of|the|de|del|du|la|las|los|el)[ \t]){{0,2}}{_WORD}"    # Isle [of Palms]
_ANY_WORD = rf"{_STOP}(?=[\d.]{{0,9}}[^\W\d_])[\w.'’-]{{1,30}}+"

_TOWN = rf"{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,3}}"
_ANY_TOWN = r"[^,;:|\n\d]{2,30}?"                   # only used where a ZIP follows

_UNIT = (
    r"(?i:(?:(?:apartment|apt|unit|suite|ste|room|rm|floor|fl|building|bldg|lot|trailer|trlr|space)"
    r"\b\.?[ \t]*(?:no\.?|\#)?|\#)[ \t]*(?:\d{1,5}[a-z]?|[a-z]\d{0,4})(?:-\w{1,4})?\b"
    r"|\d{1,2}(?:st|nd|rd|th)[ \t]+fl(?:oor)?\b)"
)

# What may follow a street: apartment, then town, state and ZIP
_REST = (
    rf"(?:{_BREAK}{_UNIT}){{0,2}}"
    rf"(?:(?:{_BREAK}|[ \t]+in[ \t]+)(?:"
    rf"{_ANY_TOWN}{_COMMA}(?i:{_STATE}){_COMMA}{_ZIP}"                              # Dunmore, PA 18512
    rf"|{_TOWN}(?:,[ \t]*{_STATE}|[ \t]+{_STATE}{_FIELD_END}|,?[ \t]+{_ZIP})"       # Dunmore, PA
    rf"|[a-z]{{2,30}}+(?:[ \t][a-z]{{2,30}}+){{0,2}},[ \t]*(?i:{_STATE}){_FIELD_END}"   # dunmore, pa
    rf"|{_ZIP})"
    rf"|(?:,|[ \t]+in)[ \t]+(?=[A-Z][a-z]){_TOWN})?"                                # in Dunmore
)

_LONG_SUFFIX = _any_of("""
    Avenue Road Drive Lane Boulevard Court Place Way Circle Terrace Parkway Highway Trail
    Turnpike Pike Alley Square Plaza Cove Crossing
""")
_SHORT_SUFFIX = _any_of("Ave Rd Dr Ln Blvd Ct Pl Cir Ter Pkwy Hwy Trl Tpke Aly Plz")
_END = r"(?![\w'’/-])"
_NEXT_SUFFIX = rf"(?i:{_LONG_SUFFIX}|Street|Extension|(?:{_SHORT_SUFFIX}|St|Ext)\b\.?){_END}"
_SUFFIX = (
    # "2 Left Hip CT": capitals after a small letter are a scan, unless more of an address follows
    rf"(?!(?<=[a-z][ \t])(?:CT|ST|LN)\b(?!{_BREAK}(?:{_UNIT}|{_TOWN},?[ \t]+{_STATE})))"
    rf"(?:(?i:{_LONG_SUFFIX}|(?:{_SHORT_SUFFIX})\b\.?|Street(?![ \t]+drugs?\b))"
    # St is Saint when one more word and a suffix follow: Old St. Clair Road
    rf"|(?i:St)\b(?!(?i:{_ECG}))(?!\.?{_GAP}{_WORD}{_GAP}{_NEXT_SUFFIX})\.?){_END}"
)
_DIRECTION = r"(?:(?i:north|south|east|west)|N|S|E|W|NE|NW|SE|SW)\b\.?(?![/\w])"

# Maple Street   N. 5th Ave   G St NW
_STREET_NAME = (
    rf"(?:{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,4}}?(?:{_GAP}[A-Z])?|[A-Z]){_GAP}{_SUFFIX}"
    rf"(?:{_GAP}{_NEXT_SUFFIX})?(?:{_GAP}{_DIRECTION})?"
)
_STREET = (
    rf"(?:{_STREET_NAME}"
    # maple street
    rf"|(?:{_STOP}(?!(?:blocks?|different|lane|of|the|way)\b){_LETTERS}{{1,30}}+{_GAP}){{1,2}}"
    r"(?:street(?![ \t]+drugs?\b)|avenue|ave|road|rd|lane|boulevard|blvd|parkway|pkwy|highway|hwy|terrace)"
    rf"\b\.?{_END}"
    # State Route 307
    r"|(?i:(?:(?:state|us|u\.s\.|county|old|north|south|east|west|[nsew])\.?[ \t]+){0,2}"
    r"(?:route|rte|highway|hwy|road|rd)\.?|(?:state|us|u\.s\.|county)[ \t]+rt\.?)[ \t]+\d{1,4}[A-Za-z]?\b)"
)
_BOX = (
    r"(?i:\b(?:P\.?[ \t]?[O0]\.?[ \t]?Box|P\.?O\.?B\.?|Post[ \t]+Office[ \t]+Box"
    r"|(?:R\.?R\.?|R\.?D\.?|H\.?C\.?|Rural[ \t]+Route)[ \t]*\#?\d{1,3},?[ \t]+Box)"
    r"[ \t]*(?:no\.?|\#)?[ \t]*\d{1,6}[a-z]?\b)"
)


# ── Rules ───────────────────────────────────────────────────

_RULES = [re.compile(rule) for rule in (
    # 14 Maple Street and what follows it. A labeled number is matched first, so it is passed over.
    rf"{_LABELED_NUMBER}|(?P<address>(?:{_NUMBER}{_GAP}{_STREET}|{_BOX}){_REST})",
    # Anything between a number and a ZIP: 1200 Broadway, Scranton, PA 18503
    rf"(?P<address>(?:{_NUMBER}{_GAP}(?!(?i:high|low|normal|abnormal)\b){_ANY_WORD}"
    rf"(?:{_GAP}(?:{_ANY_WORD}|\d{{1,4}}\b)){{0,6}}?|(?i:\bbox)[ \t]*\#?\d{{1,6}})"
    rf"(?:{_BREAK}{_UNIT}){{0,2}}{_BREAK}{_ANY_TOWN}{_COMMA}(?i:{_STATE_AND_ZIP}))",
    # An apartment number: 1200 Broadway, Apt 3
    rf"(?P<address>{_NUMBER}{_GAP}{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,3}}?"
    rf"(?={_BREAK}(?i:apartment|apt)\b){_REST})",
    # The text says it is an address. Address: 14 Fox Run
    rf"(?i:\baddr(?:ess)?\b[^\n:\d]{{0,20}}:)\s*"
    rf"(?P<address>{_NUMBER}{_GAP}(?:{_STREET}|{_ANY_WORD}(?:{_GAP}{_ANY_WORD}){{0,4}})"
    rf"{_REST}(?:,[ \t]+{_TOWN})?)",
    # Lives at 1200 Broadway
    rf"(?i:\b(?:liv(?:es?|ed|ing)|resid(?:es?|ed|ing)|address)[ \t]+(?:at|is)\b)\s*"
    rf"(?P<address>{_NUMBER}{_GAP}(?:{_STREET}|(?:{_ANY_WORD}{_GAP}){{1,4}}?{_NEXT_SUFFIX}"
    rf"|{_WORD}(?:{_GAP}{_LINKED_WORD}){{0,4}}){_REST})",
    # Lives on Maple Street
    rf"(?i:\b(?:liv(?:es?|ed|ing)|resid(?:es?|ed|ing))[ \t]+(?:on|off)[ \t]+)"
    rf"(?P<address>{_STREET_NAME}{_REST})",
    # A town on its own line or away from its street: Dunmore, PA 18512
    rf"(?<![\w'’-])(?P<address>{_TOWN}(?:\s*+[,|]\s*+(?i:{_STATE_AND_ZIP})|\s++{_STATE_AND_ZIP}))",
    rf"\b(?P<address>[a-z]{{2,30}}+(?:[ \t][a-z]{{2,30}}+)?,[ \t]*(?i:{_STATE_AND_ZIP}))",
    # Form and FHIR fields. City: Dunmore   "postalCode": "18512"
    rf"(?i:\b(?:city|town|county|district)(?:[ \t]*[,/&][ \t]*(?:state|zip(?:[ \t]*code)?))*[\"']?[ \t]*:)"
    rf"[ \t]*[\"']?(?P<address>{_ANY_WORD}(?:[ \t]{_ANY_WORD}){{0,3}}(?:,[ \t]*{_STATE})?)",
    rf"(?i:\b(?:zip|postal)(?:[ \t]*code)?[\"']?[ \t]*[:\#]?[ \t]*[\"']?)(?P<address>{_ZIP})",
)]


def find_addresses(text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of every postal address, in order and without overlaps."""
    spans = sorted(
        match.span("address")
        for rule in _RULES
        for match in rule.finditer(text)
        if match["address"]
    )

    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged
