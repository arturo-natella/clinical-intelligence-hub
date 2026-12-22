"""
Clinical names that look like people or places.

The language model takes "Glasgow Coma Scale" for a town and "Romberg negative"
for a person, and removing them loses the finding. It makes the opposite mistake
too: it knows Parkinson as a disease, so it can leave "PCP: Parkinson" in.

The lists below say which names belong to a clinical phrase, and which words
complete it. The whole phrase has to be there: "Bell palsy" is kept, while
"Bell", "Mrs. Bell" and "Margaret Bell" are still people. A name that is not
listed is never kept, because "Ellery's disease" is about a patient.

To add a name, put it with the words that really follow it. For a common
surname, leave out words that could also follow a person: "Murphy sign" is
listed, and "Murphy tests" is not.
"""

import re
import unicodedata

# ── The names ───────────────────────────────────────────────

# Not plausible as a person's name, so they need no other word: Hx: Ehlers-Danlos, POTS.
# Braxton Hicks and Stevens-Johnson are further down, because a person can be called that.
_ALWAYS_CLINICAL = """
    Ambu, Argyll Robertson, Bair Hugger, Bardet-Biedl, Beckwith-Wiedemann, Birt-Hogg-Dubé,
    Blalock-Taussig, Brown-Séquard, Budd-Chiari, Carpentier-Edwards, Charcot-Marie-Tooth,
    Chediak-Higashi, Cheyne-Stokes, Child-Pugh, Child-Turcotte-Pugh, Churg-Strauss, Cockcroft-Gault,
    Coffin-Lowry, Creutzfeldt-Jakob, Crigler-Najjar, Cronkhite-Canada, Cushingoid, Dandy-Walker,
    Diamond-Blackfan, Dix-Hallpike, Durie-Salmon, Ehlers-Danlos, Epstein-Barr, Erdheim-Chester,
    Fitz-Hugh-Curtis, Gianotti-Crosti, Guillain-Barré, Hailey-Hailey, Hemovac, Henoch-Schönlein,
    Hermansky-Pudlak, Hoehn and Yahr, Kearns-Sayre, Kellgren-Lawrence, Kleihauer-Betke,
    Klippel-Feil, Landau-Kleffner, Legg-Calvé-Perthes, Lesch-Nyhan, Li-Fraumeni, Loeys-Dietz,
    Marfanoid, Muckle-Wells, Niemann-Pick, Osgood-Schlatter, Osler-Weber-Rendu, Paget-Schroetter,
    Peutz-Jeghers, Plummer-Vinson, Prader-Willi, Rosai-Dorfman, Rothmund-Thomson, Roux-en-Y,
    Rubinstein-Taybi, Sertoli-Leydig, Shwachman-Diamond, Smith-Lemli-Opitz, Sturge-Weber, Swan-Ganz,
    Tay-Sachs, Tolosa-Hunt, Townes-Brocks, Vogt-Koyanagi-Harada, von Hippel-Lindau, von Willebrand,
    Waterhouse-Friderichsen, Wenckebach, Werdnig-Hoffmann, Wernicke-Korsakoff, West Nile,
    Wiskott-Aldrich, Wolff-Parkinson-White, Wright-Giemsa, Ziehl-Neelsen, Zollinger-Ellison"""

# (words that complete the phrase, as a regular expression; the names they follow)
_BY_NEXT_WORD = [
    # Conditions
    (r"diseases?(?![ -]*free)|syndromes?", """
        Addison, Alexander, Alzheimer, Barrett, Batten, Behçet, Berger, Binswanger, Blount,
        Bornholm, Bowen, Buerger, Canavan, Caroli, Castleman, Chagas, Christmas, Coats, Cori, Crohn,
        Cushing, Danon, Darier, Dent, Dercum, Devic, Dupuytren, Eales, Fabry, Fahr, Farber,
        Freiberg, Gaucher, Gorham, Graves, Hartnup, Hashimoto, Hirschsprung, Hodgkin, Huntington,
        Kawasaki, Kennedy, Kienböck, Kikuchi, Kimura, Köhler, Krabbe, Lewy body, Lou Gehrig, Lyme,
        Machado-Joseph, Marie-Strümpell, McArdle, Menetrier, Ménière, Menkes, Milroy, Mondor,
        Moyamoya, Norrie, Ollier, Paget, Parkinson, Perthes, Peyronie, Pick, Pompe, Pott, Raynaud,
        Refsum, Reiter, Sandhoff, Scheuermann, Sever, Sjögren, Stargardt, Still, Tangier,
        von Recklinghausen, Weber-Christian, Weil, Whipple, Wilson, Wolman"""),
    (r"syndromes?", """
        Adie, Alagille, Alport, Alström, Angelman, Antley-Bixler, Apert, Asherman, Asperger, Barth,
        Bartter, Bernard-Soulier, Blau, Bloom, Boerhaave, Brown, Brugada, Caplan, Cockayne, Cogan,
        Conn, Cornelia de Lange, Cowden, Crouzon, De Morsier, DiGeorge, Down, Dravet, Dressler,
        Duane, Dubin-Johnson, Eagle, Edwards, Eisenmenger, Evans, Fanconi, Felty, Frey, Ganser,
        Gardner, Gerstmann, Gilbert, Gitelman, Goodpasture, Gorlin, Gradenigo, Hamman-Rich,
        Heerfordt, Holt-Oram, Horner, Hunter, Hurler, Isaacs, Joubert, Kallmann, Kartagener,
        Kleine-Levin, Klinefelter, Korsakoff, Lambert-Eaton, Leigh, Lemierre, Lennox-Gastaut,
        Leriche, Liddle, Löffler, Löfgren, Lowe, Lynch, Maffucci, Mallory-Weiss, Marfan,
        May-Thurner, McCune-Albright, Meigs, Mikulicz, Miller Fisher, Mirizzi, Morquio, Muir-Torre,
        Münchausen, Nelson, Netherton, Noonan, Ogilvie, Pancoast, Parinaud, Parry-Romberg,
        Parsonage-Turner, Patau, Pendred, Pierson, Poland, Potter, Ramsay Hunt, Rett, Reye,
        Riley-Day, Romano-Ward, Rotor, Russell-Silver, Sanfilippo, Schnitzler, Sézary, Sheehan,
        Shprintzen, Sotos, Stein-Leventhal, Stevens-Johnson, Stickler, Susac, Sweet, Swyer, Tietze,
        Tourette, Treacher Collins, Turcot, Turner, Usher, Waardenburg, Wallenberg, Werner, West,
        Williams, Wolfram, Zellweger"""),
    (r"triad", "Beck, Charcot, Cushing, Virchow, Whipple"),
    (r"complex|sequence", "Carney, Pierre Robin"),
    (r"proteins?|proteinuria", "Bence Jones"),
    (r"contractions?", "Braxton Hicks"),
    (r"myasthenic", "Lambert-Eaton"),
    (r"pals(?:y|ies)|paralysis", "Bell, Erb, Klumpke, Todd"),
    (r"thyroiditis|encephalopathy|encephalitis|aphasia|tenosynovitis", """
        Broca, de Quervain, Hashimoto, Rasmussen, Riedel, Wernicke"""),
    (r"o?esophagus|mucosa|metaplasia|dysplasia", "Barrett"),
    (r"(?:ileo)?colitis|ileitis", "Crohn"),
    (r"ophthalmopathy|orbitopathy|dermopathy|hyperthyroidism", "Graves"),
    (r"chorea", "Huntington, Sydenham"),
    (r"kyphosis", "Scheuermann"),
    (r"lymphomas?", "Burkitt, Hodgkin, non-Hodgkin"),
    (r"sarcomas?", "Ewing, Kaposi"),
    (r"tumou?rs?", "Brenner, Klatskin, Krukenberg, Pancoast, Warthin, Wilms"),
    (r"cells?(?![ \t]*(?:phone|[:#(\d]))", """
        Hürthle, Kupffer, Langerhans, Leydig, Mantle, Merkel, Purkinje, Reed-Sternberg, Schwann,
        Sertoli"""),
    (r"macroglobulinemia|granulomatosis|arteritis", "Horton, Takayasu, Waldenström, Wegener"),
    (r"ataxia|ana?emia|thrombasthenia|agammaglobulinemia", """
        Bruton, Cooley, Fanconi, Friedreich, Glanzmann"""),
    (r"(?:muscular |corneal |endothelial )?dystrophy", "Becker, Duchenne, Emery-Dreifuss, Fuchs"),
    (r"gangrene|angina", "Fournier, Ludwig, Prinzmetal, Vincent"),
    (r"anomaly|malformations?", "Arnold-Chiari, Chiari, Ebstein"),
    (r"contractures?", "Dupuytren, Volkmann"),
    (r"deformit(?:y|ies)", "Haglund, Madelung, Sprengel"),
    (r"diverticul\w+", "Meckel, Zenker"),
    (r"ring", "Schatzki"),
    (r"neuromas?", "Morton"),
    (r"foot|joint|injur(?:y|ies)|(?:neuro)?arthropathy", "Charcot, Lisfranc"),
    (r"lesions?|tears?|repair", "Bankart, Dieulafoy, Hill-Sachs, Janeway, Mallory-Weiss"),
    (r"lesions?|ulcers?|erosions?", "Cameron, Curling, Cushing, Marjolin"),
    (r"nodes?|nodules?|spots", "Bitot, Bouchard, Heberden, Koplik, Osler, Roth, Schmorl, Virchow"),
    (r"cysts?", "Baker, Bartholin, Tarlov"),
    (r"glands?|abscess|patch(?:es)?", "Bartholin, Brunner, Peyer"),
    (r"(?:type )?(?:[IVX]+ )?fractures?", """
        Barton, Bennett, Colles, Galeazzi, Jefferson, Jones, Lisfranc, Maisonneuve, Monteggia, Pott,
        Rolando, Salter-Harris, Schatzker, Segond, Smith"""),
    (r"[A-C] (?:ankle |fibular? )?fractures?", "Weber"),
    (r"tend[io]n\w*|reflex(?:es)?|rupture|repair", "Achilles"),
    (r"tubercle|triangle|plexus|capsule|hump", "Bowman, Gerdy, Hampton, Hesselbach, Kiesselbach"),
    (r"ligaments?", "Cooper"),
    (r"nev(?:us|i)", "Spitz"),
    (r"cardiomyopathy", "Kansas City, Takotsubo"),
    (r"hereditary|optic", "Leber"),
    (r"phenomenon", "Koebner, Raynaud, Uhthoff"),
    (r"pattern", "Brugada"),

    # Exam findings
    (r"signs?(?![ -](?:off|out|in|the|an?|consents?|for)\b)"
     r"|test(?! (?:results?|(?:neg|pos)\w* for)\b)|maneuver|reflex(?:es)?", """
        Adson, Allen, Apley, Battle, Cullen, Finkelstein, Gower, Grey Turner, Hawkins, Hoffman,
        Hoffmann, Hoover, Kehr, Kussmaul, Levine, Murphy, Ober, Patrick, Schilling, Schirmer, Speed,
        Stroop, Thomas, Thompson, Waddell, Weber"""),
    (r"lateraliz\w+|midline(?! (?:catheter|line|incision|scar)\b)", "Weber"),
    (r"pupils?", "Adie, Horner, Hutchinson, Marcus Gunn"),
    (r"respirations?|breathing|sounds?", "Biot, Korotkoff, Kussmaul"),
    (r"point", "McBurney"),
    (r"position", "Fowler, semi-Fowler, Sims, Trendelenburg"),

    # Scores, scales and stages
    (r"criteri(?:a|on)|classification|guidelines?|categor(?:y|ies)|grade|scores?|stage|scales?"
     r"|index", """
        Agatston, Aldrete, Alvarado, Amsterdam, Ann Arbor, Apgar, Ashworth, Atlanta, Ballard,
        Balthazar, Barthel, Bayley, Berlin, Bethesda, Binet, Borg, Bosniak, Boston, Centor,
        Charlson, Chicago, Cormack-Lehane, Dallas, DeBakey, Dukes, Epworth, Fontaine, Forrest,
        Framingham, Fuhrman, Geneva, Ghent, Gleason, Gustilo, Hachinski, Hinchey, Hunt-Hess,
        Karnofsky, Killip, Lille, Los Angeles, Lugano, Mallampati, Manchester, Milan, Montreal,
        Naranjo, Neer, Nottingham, Outerbridge, Oxford, Paris, Phoenix, Prague, Rai, Ranson,
        Rockwood, Rome, Rotterdam, Rutherford, Schatzker, Stanford, Tinetti, Tokyo, Vancouver,
        Vineland, Wong-Baker"""),
    (r"scores?|scale|criteria|index|risk (?:score|assessment)", """
        Beers, Berg, Bishop, Braden, Duke, Jones, Katz, Lawton, Mayo, McDonald, Morse, Norton,
        Reynolds, Wells"""),
    (r"coma|outcome|Blatchford|prognostic", "Glasgow"),
    (r"stag(?:e|ing)", "Tanner"),
    (r"level [IV\d]+", "Clark"),
    (r"depth|thickness", "Breslow"),
    (r"angle", "Cobb"),
    (r"(?:depression|anxiety|mania) (?:rating|inventory|scale|score)", "Beck, Hamilton, Young"),
    (r"fall (?:risk|scale)|balance (?:scale|test|score)", "Berg, Morse"),
    (r"treadmill|activity status", "Duke"),
    (r"sleepiness|performance", "Epworth, Karnofsky"),
    (r"IADLs?|instrumental", "Lawton"),
    (r"skin (?:photo)?types?|type [IVX]+\b", "Fitzpatrick"),
    (r"adult|intelligence|memory", "Wechsler"),
    (r"obsessive", "Yale-Brown"),
    (r"faces", "Wong-Baker"),
    (r"agitation", "Richmond"),
    (r"ankle|knee|rules?", "Ottawa"),
    (r"bowel|naming", "Boston"),
    (r"cognitive", "Montreal"),
    (r"developmental", "Denver"),
    (r"heart association", "New York"),
    (r"postnatal", "Edinburgh"),
    (r"prehospital", "Cincinnati"),
    (r"stool", "Bristol"),
    (r"suicide", "Columbia"),
    (r"protocol", "Bruce"),
    (r"(?:class |type )?[IVX]+[a-f]?\b", """
        Billroth, Bosniak, DeBakey, Gustilo, Killip, Mallampati, Mobitz, Salter-Harris"""),
    (r"(?:II|III|IV|VI?)[AB]?\b", "Ann Arbor, Bethesda, Denver, Rome, Schatzker"),
    (r"I{1,3}[abc]\b", "Forrest"),
    (r"type [AB]\b", "Stanford"),
    (r"type [1-3]\b", "Modic"),
    (r"class [A-D]\b", "Los Angeles"),
    (r"[A-D]\b", "Dukes"),
    (r"C\d+M\d+", "Prague"),
    (r"classification", "Lauren"),
    (r"(?:class )?[1-4]\b", "Fuhrman, Mallampati"),
    (r"[2-5] ?\+ ?[2-5]", "Gleason"),
    (r"\d{1,3}\b(?!-)(?:,? ?(?:and|&|/) ?\d{1,2}\b)?", "Apgar, Epworth, Karnofsky"),
    (r"charts?|acuity|20/\d+|J\d+", "Jaeger, Snellen"),
    (r"grid|plates?", "Amsler, Ishihara"),
    (r"tonometry|visual", "Goldmann, Humphrey"),

    # Procedures and devices
    (r"procedure|operation|resection", """
        Bentall, Billroth, Fontan, Hartmann, Kasai, Latarjet, Nissen, Puestow, Ross, Whipple"""),
    (r"fundoplication|wrap", "Nissen, Toupet"),
    (r"maneuver", "Epley, Heimlich, Kocher, Valsalva"),
    (r"incision", "Kocher, Pfannenstiel"),
    (r"pouch", "Hartmann"),
    (r"myotomy", "Heller"),
    (r"cerclage", "McDonald"),
    (r"surgery|micrographic|excision|defect", "Moh, Mohs"),
    (r"exercises?", "Kegel"),
    (r"catheters?|cath|bag|balloon|care|discontinued|draining|in place|intact|output|patent"
     r"|to gravity|\d+ ?Fr(?:ench)?|(?:inserted|placed|removed)(?! (?:the|an?|his|her)\b)", """
        Foley"""),
    (r"catheters?|line", "Broviac, Groshong, Hickman, Quinton"),
    (r"drains?", "Blake, Jackson-Pratt, JP, Penrose"),
    (r"filter", "Greenfield"),
    (r"valve", "Heimlich, St. Jude"),
    (r"wires?|pins?", "Kirschner, Steinmann"),
    (r"rods?|frame", "Harrington, Ilizarov"),
    (r"monitor\w*|stud(?:y|ies)|ultrasound|flow", "Doppler, Holter"),
    (r"collar", "Aspen, Miami J, Philadelphia"),
    (r"blade", "Macintosh, Miller"),
    (r"suction", "Yankauer"),
    (r"lift", "Hoyer"),
    (r"boots?", "Unna"),
    (r"lamp", "Wood"),
    (r"clamp", "Kelly"),
    (r"splint", "Thomas"),
    (r"solution|lactate", "Burow, Hartmann, Ringer"),

    # Laboratory, infection and diet
    (r"chromosome", "Philadelphia"),
    (r"units?", "Hounsfield"),
    (r"equation|formula|calculation", "Bazett, Friedewald, Martin-Hopkins, Parkland"),
    (r"rods?|bod(?:y|ies)|hyaline", """
        Auer, Döhle, Heinz, Howell-Jolly, Lewy, Mallory, Negri, Nissl, Russell"""),
    (r"viper(?: venom)?(?: time)?", "Russell"),
    (r"blot", "Western"),
    (r"agar", "Thayer-Martin"),
    (r"method|sed\w*", "Westergren"),
    (r"stain\w*", "Giemsa, Gram, Papanicolaou, Wright"),
    (r"smears?|tests?|cytology|normal|negative|abnormal|(?:19|20)\d\d", "Pap, Papanicolaou"),
    (r"antibod(?:y|ies)|antigens?|A[bg]\b", "Duffy, Kell, Kidd, Lewis, Sjögren, Smith"),
    (r"(?:virus )?(?:VCA )?(?:virus|VCA|EBNA|titers?|antibod(?:y|ies)|serology|Ig[AGM]|PCR)", """
        Coxsackie, Ebola, Lassa, Lyme, Marburg, Norwalk, Zika"""),
    (r"encephalitis", "St. Louis"),
    (r"spotted", "Rocky Mountain"),
    (r"diet|fever", "Familial Mediterranean, Mediterranean"),
    (r"wort", "St John, St. John"),
]

# (words that come before the name; the names)
_BY_WORD_BEFORE = [
    (r"(?:ampulla|papilla) of", "Vater"),
    (r"(?:aqueduct|fissure) of", "Rolando, Sylvius"),
    (r"bundle of", "His"),
    (r"canal of", "Schlemm"),
    (r"circle of", "Willis"),
    (r"duct of", "Santorini, Wirsung"),
    (r"foramen of", "Luschka, Magendie, Monro"),
    (r"islets? of", "Langerhans"),
    (r"ligament of", "Treitz"),
    (r"loop of", "Henle"),
    (r"(?:pouch|cul-de-sac) of", "Douglas"),
    (r"sphincter of", "Oddi"),
    (r"tetralogy of", "Fallot"),
    (r"triangle of", "Calot"),
    (r"colou?r", "Doppler"),
    (r"\d degrees|\d", "Celsius, Fahrenheit"),
    (r"direct|indirect", "Coombs"),
    (r"factor V", "Leiden"),
    (r"\d+ ?Fr(?:ench)?", "Foley"),
    (r"modified", "Westergren"),
]

# Signs that the result alone completes: Romberg negative, Negative Kernig
_SIGNS = """
    Babinski, Brudzinski, Chvostek, Coombs, Hawkins and Neer, Hawkins-Kennedy, Homan, Kernig,
    Lachman, Lasègue, Lhermitte, Mantoux, McMurray, Neer, Neer and Hawkins, Nikolsky, Phalen, Rinne,
    Romberg, Rovsing, Schober, Spurling, Tinel, Trendelenburg, Trousseau, Yergason"""

# Often written with nothing after them: PMH: HTN, Barrett's, GERD
_KNOWN_BY_POSSESSIVE = """
    Addison, Alzheimer, Asperger, Barrett, Behçet, Crohn, Cushing, Dupuytren, Graves, Hashimoto,
    Hodgkin, Huntington, Marfan, Ménière, Parkinson, Peyronie, Raynaud, Sjögren, Tourette,
    Waldenström, Wegener, Whipple, Wilson"""


# ── Patterns ────────────────────────────────────────────────

def _spelling(char: str) -> str:
    """Accept é, e or a separate accent mark for é, and a space for a hyphen."""
    if char in " -":
        return r"[ \t–-]"
    plain = unicodedata.normalize("NFD", char)[0]
    return re.escape(char) if plain == char else rf"(?:{char}|{plain}[\u0300-\u036f]?)"


def _any_name(names: str) -> str:
    return "|".join(
        "".join(map(_spelling, name.strip())) for name in " ".join(names.split()).split(",")
    )


_ALL_NAMES = _any_name(", ".join([_SIGNS, *(names for _, names in _BY_NEXT_WORD)]))
_ANY_NEXT_WORD = "|".join(next_word for next_word, _ in _BY_NEXT_WORD)
_START = r"(?<![\w'’-])"
_POSSESSIVE = r"(?:['’]?s['’]?|['’])?"
# A space or a hyphen, or a line that wraps in mid-sentence. A capital starts a new field.
_NEXT = r"(?:[ \t]{1,2}|-|[ \t]*+\r?\n[ \t]*+(?=(?-i:[a-z])))"

_RESULT = (
    r"(?:neg(?:ative)?|pos(?:itive)?|absent|present|normal|abnormal|equivocal|(?:up|down)going)\b"
)
# A result or a grade belongs to the phrase, because the model takes in "ALLEN TEST NORMAL" whole
_VALUE = rf"(?:[ \t]+(?:{_RESULT}|[IVX]+[a-f]?\b|[A-D]\b|\d+\b))?"

# "Murphy's negative" is the sign. "Murphy negative" can be a person's result.
_SIGN = rf"(?:(?:{_any_name(_SIGNS)}){_POSSESSIVE}|(?:Murphy|Hoffmann?)['’]s)"
_SIGN_LIST = rf"{_SIGN}(?:[ \t]*(?:[,/&]|\band\b|\bor\b)[ \t]*{_SIGN}){{0,3}}"
# "Romberg negative for influenza" is a person
_NOT_A_PERSON = r"(?![ \t]+(?:for|at|during)\b)"

_PHRASES = [
    # Ehlers-Danlos   Epstein-Barr virus
    rf"{_START}(?:{_any_name(_ALWAYS_CLINICAL)}){_POSSESSIVE}"
    rf"(?:{_NEXT}(?:{_ANY_NEXT_WORD}))?(?!\w){_VALUE}",
    # Bell palsy   Parkinson's disease   Glasgow Coma   Negative Murphy sign
    *(
        rf"{_START}(?:{_RESULT}[ \t]+)?(?:{_any_name(names)}){_POSSESSIVE}{_NEXT}"
        rf"(?:{next_word})(?!\w){_VALUE}"
        for next_word, names in _BY_NEXT_WORD
    ),
    # circle of Willis
    *(
        rf"\b(?:{word_before})[ \t]+(?:{_any_name(names)})(?!\w)"
        for word_before, names in _BY_WORD_BEFORE
    ),
    # Kernig and Brudzinski signs   Romberg: negative
    rf"{_START}{_SIGN_LIST}{_NEXT}(?:signs?|tests?|testing|maneuvers?|reflex(?:es)?)\b"
    rf"(?! results?\b)(?:[ \t]+{_RESULT})?{_NOT_A_PERSON}",
    rf"{_START}{_SIGN_LIST}[ \t]*+(?:[:-]|\b(?:is|was|were|are)\b)?[ \t]*+{_RESULT}{_NOT_A_PERSON}",
    # Negative Romberg, unless a first name or another word in capitals follows
    rf"{_START}{_RESULT}[ \t]+{_SIGN_LIST}(?!\w)(?![ \t]*+,?+[ \t]*+(?!{_RESULT})(?-i:[A-Z]))",
    # Barrett's, GERD. "Barrett's daughter" is about a person.
    rf"{_START}(?:{_any_name(_KNOWN_BY_POSSESSIVE)})(?:['’]s|s['’]|(?<=s)['’])"
    r"(?=[ \t]*(?:[,.;:)\r\n]|$|(?:and|or|with|without|since|noted)\b))",
]

# A title, a field on a form or in a FHIR file, or "seen by". "420 ms" is a time.
_BEFORE_A_PERSON = (
    r"(?:\b(?:Drs?|Mrs?|(?-i:M[Ss])|Miss|Mx|Prof|Doctor|Professor|Nurse)\b\.?[ \t]*"
    r"|\b(?:Patient|Provider|Physician|Attending|Surgeon|PCP)[ \t]*:[ \t]*"
    r"|\"family\"[ \t]*:[ \t]*\""
    r"|\b(?:signed|ordered|seen|referred|reviewed)[ \t]+by:?[ \t]+)"
)
_FIRST_NAMES = r"(?:(?-i:[A-Z])(?:\.|[a-z]+)[ \t]+){0,2}"
_AFTER_A_PERSON = r"(?:,?[ \t]+(?-i:MD|RN|NP|PhD)|[ \t]+(?:reports|states|denies))\b"

# "Seen by Dr. Romberg" is matched first, without a phrase, so that it is passed over
_CLINICAL_PHRASES = [
    re.compile(rf"(?:{_BEFORE_A_PERSON})+\w+|(?P<phrase>{phrase})", re.IGNORECASE)
    for phrase in _PHRASES
]
# Dr. Alan Parkinson   PCP: Parkinson   Parkinson, MD
_PERSON = re.compile(
    rf"{_BEFORE_A_PERSON}{_FIRST_NAMES}(?P<named>{_ALL_NAMES})(?!\w)"
    rf"|{_START}(?P<signed>{_ALL_NAMES})(?={_AFTER_A_PERSON})",
    re.IGNORECASE,
)
_SURNAME_BEFORE = re.compile(rf"{_START}(?:{_ALL_NAMES}),?[ \t]+$", re.IGNORECASE)


def clinical_phrases(text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of clinical phrases built on a person's or a place's name."""
    return [
        match.span("phrase")
        for rule in _CLINICAL_PHRASES
        for match in rule.finditer(text)
        if match["phrase"]
    ]


def people_with_clinical_names(text: str) -> list[tuple[int, int]]:
    """
    Return the (start, end) of people who share a clinical name: Dr. Parkinson.

    The language model knows these names as diseases, so it can miss the person.
    """
    return [match.span(match.lastgroup) for match in _PERSON.finditer(text)]


def start_of_full_name(text: str, start: int) -> int:
    """
    Move the start of a first name back over a surname the model missed.

    In "Parkinson, Margaret" the model finds Margaret, and takes Parkinson for
    the disease.
    """
    surname = _SURNAME_BEFORE.search(text, max(0, start - 40), start)
    return surname.start() if surname else start
