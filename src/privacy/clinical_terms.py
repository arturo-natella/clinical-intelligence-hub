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
    Ambu, Argyll Robertson, Bair Hugger, Bardet-Biedl, Beckwith-Wiedemann, Bing-Neel,
    Birt-Hogg-Dubé, Blalock-Taussig, Brown-Séquard, Budd-Chiari, Carpentier-Edwards,
    Charcot-Marie-Tooth, Chediak-Higashi, Cheyne-Stokes, Child-Pugh, Child-Turcotte-Pugh,
    Churg-Strauss, Cockcroft-Gault, Coffin-Lowry, Cormack-Lehane, Creutzfeldt-Jakob, Crigler-Najjar,
    Cronkhite-Canada, Cullen and Grey Turner, Cullen or Grey Turner, Cushingoid, Dandy-Walker,
    Diamond-Blackfan, Dix-Hallpike, Durie-Salmon, Ehlers-Danlos, Epstein-Barr, Erdheim-Chester,
    Fitz-Hugh-Curtis, Fusiform, Gianotti-Crosti, Guillain-Barré, Hailey-Hailey, Hemovac,
    Hendrich II, Henoch-Schönlein, Hermansky-Pudlak, Hoehn and Yahr, Kearns-Sayre,
    Kellgren-Lawrence, Kleihauer-Betke, Klippel-Feil, Landau-Kleffner, Legg-Calvé-Perthes,
    Lesch-Nyhan, Li-Fraumeni, Loeys-Dietz, Marfanoid, Miami J, MS Contin, Muckle-Wells,
    Niemann-Pick, Nu Gauze, Osgood-Schlatter, Osler-Weber-Rendu, Paget-Schroetter, Passy-Muir,
    Peutz-Jeghers, Plummer-Vinson, Prader-Willi, Rancho Los Amigos, Rosai-Dorfman, Rothmund-Thomson,
    Roux-en-Y, Rubinstein-Taybi, Sertoli-Leydig, Shwachman-Diamond, Sinding-Larsen-Johansson,
    Smith-Lemli-Opitz, Sturge-Weber, Swan-Ganz, Tay-Sachs, Tensilon, TIMI, Tolosa-Hunt,
    Townes-Brocks, Virchow-Robin, Vogt-Koyanagi-Harada, von Hippel-Lindau, von Willebrand,
    Waterhouse-Friderichsen, Wenckebach, Werdnig-Hoffmann, Wernicke-Korsakoff, West Nile,
    Wiskott-Aldrich, Wolff-Parkinson-White, Wright-Giemsa, Ziehl-Neelsen, Zollinger-Ellison"""

# (words that complete the phrase, as a regular expression; the names they follow)
_CONDITIONS = [
    (r"diseases?(?![ -]*free)|dz|syndromes?", """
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
    (r"work-?up", "Cushing"),
    # A severe drug reaction. "Stevens-Johnson to call back" is a person.
    (r"(?:to|from|after)(?= (?-i:[A-Z][a-z]{3}))", "Stevens-Johnson"),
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
    (r"(?:type )?(?-i:I{1,3}V?|1\.5|[1-4])\b", "Chiari"),
    (r"contractures?", "Dupuytren, Volkmann"),
    (r"deformit(?:y|ies)", "Haglund, Madelung, Sprengel"),
    (r"diverticul\w+", "Meckel, Zenker"),
    (r"ring", "Schatzki"),
    (r"neuromas?", "Morton"),
    (r"foot|joint|injur(?:y|ies)|(?:neuro)?arthropathy", "Charcot, Lisfranc"),
    (r"lesions?|tears?|repair", "Bankart, Dieulafoy, Hill-Sachs, Janeway, Mallory-Weiss"),
    (r"lesions?|ulcers?|erosions?", "Cameron, Curling, Cushing, Marjolin"),
    (r"nodes?|nodules?|spots", """
        Bitot, Bouchard, Heberden, Koplik, Osler, Roth, Schmorl, Sister Mary Joseph, Virchow"""),
    (r"cysts?", "Baker, Bartholin, Tarlov"),
    (r"glands?|abscess|patch(?:es)?", "Bartholin, Brunner, Peyer"),
    (r"(?:type )?(?:[IVX]+ )?fractures?", """
        Barton, Bennett, Colles, Galeazzi, Jefferson, Jones, Lisfranc, Maisonneuve, Monteggia, Pott,
        Rolando, Salter-Harris, Schatzker, Segond, Smith"""),
    (r"[A-C] (?:ankle |fibular? )?fractures?", "Weber"),
    (r"tend[io]n\w*|reflex(?:es)?|rupture|repair|intact|tender\w*", "Achilles"),
    (r"lobe", "Riedel"),
    (r"tubercle|triangle|plexus|capsule|hump", "Bowman, Gerdy, Hampton, Hesselbach, Kiesselbach"),
    (r"ligaments?", "Cooper"),
    (r"nev(?:us|i)", "Spitz"),
    (r"cardiomyopathy", "Kansas City, Takotsubo"),
    (r"hereditary|optic", "Leber"),
    (r"phenomenon", "Koebner, Raynaud, Uhthoff"),
    (r"pattern", "Brugada"),

]

_BY_NEXT_WORD = _CONDITIONS + [
    # Exam findings
    # Not "signs", which is what a person does
    (r"sign(?![ -](?:off|out|in)\b)|test(?! (?:results?|(?:neg|pos)\w* for)\b)|maneuver|squeeze"
     r"|reflex(?:es)?", """
        Adson, Allen, Apley, Battle, Carnett, Cullen, Ely, Finkelstein, Fothergill, Froment, Gower,
        Grey Turner, Hawkins, Hoffman, Hoffmann, Hoover, Jobe, Kehr, Kussmaul, Levine, Murphy, Ober,
        O'Brien, Patrick, Schilling, Schirmer, Speed, Stemmer, Stroop, Thomas, Thompson, Wartenberg,
        Weber"""),
    (r"signs?", "Waddell"),
    (r"murmurs?", "Austin Flint, Carey Coombs, Graham Steell, Still"),
    (r"click", "Mulder, Ortolani"),
    (r"reflex|symmetric\w*|intact|present|absent", "Moro"),
    (r"lateraliz\w+|midline(?! (?:catheter|line|incision|scar)\b)", "Weber"),
    (r"pupils?", "Adie, Horner, Hutchinson, Marcus Gunn"),
    (r"respirations?|breathing|sounds?", "Biot, Korotkoff, Kussmaul"),
    (r"point|(?:non-?)?tender\w*", "McBurney"),
    (r"position", "Fowler, semi-Fowler, Sims, Trendelenburg"),
    (r"gait|(?-i:[LR])\b", "Trendelenburg"),

    # Scores, scales and stages
    # Not "scores", which is what a person does: Jones scores 14 on the PHQ-9
    (r"criteri(?:a|on)|classification|guidelines?|categor(?:y|ies)|grade|score|stage|scales?"
     r"|index", """
        Agatston, Aldrete, Alvarado, Amsterdam, Ann Arbor, Apgar, Ashworth, Atlanta, Ballard,
        Balthazar, Barthel, Bayley, Berlin, Bethesda, Binet, Borg, Bosniak, Boston, Centor,
        Charlson, Chicago, Dallas, DeBakey, Dukes, Epworth, Fleischner, Fontaine, Forrest,
        Framingham, Fuhrman, Geneva, Ghent, Gleason, Gustilo, Hachinski, Hinchey, Hunt-Hess,
        Karnofsky, Killip, Lake Louise, Lille, Los Angeles, Lugano, Mallampati, Manchester, Milan,
        Montreal, Naranjo, Neer, Nottingham, Outerbridge, Oxford, Paris, Phoenix, Prague, Rai,
        Ranson, Rockwood, Rome, Rotterdam, Rutherford, Schatzker, Stanford, Tinetti, Tokyo,
        Vancouver, Vineland, Wagner, Wong-Baker"""),
    (r"score|scale|criteria|index|risk (?:score|assessment)", """
        Beers, Berg, Bishop, Braden, Duke, Evans, Jones, Katz, Lawton, Mayo, McDonald, Morse,
        Norton, Reynolds, Wells"""),
    (r"hip score", "Harris, Oxford"),
    (r"(?:low|high)[ -]risk", "Fleischner"),
    (r"\d{1,2}(?:\.\d+)? ?%", "Framingham, Reynolds"),
    (r"(?:grade |scale |score )?[0-5]\b|grade|scale|score", "Hunt and Hess, Hunt & Hess"),
    (r"[0-5] (?:DFU|ulcers?|wounds?)", "Wagner"),
    (r"coma|outcome|Blatchford|prognostic", "Glasgow"),
    (r"stag(?:e|ing)", "Tanner"),
    (r"level [IV\d]+", "Clark"),
    (r"depth|thickness", "Breslow"),
    (r"angle", "Cobb"),
    (r"(?:depression|anxiety|mania) (?:rating|inventory|scale|score)", "Beck, Hamilton, Young"),
    (r"fall (?:risk|scale)|balance(?: (?:scale|test|score))?", "Berg, Morse"),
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
        Billroth, Bosniak, DeBakey, Gustilo, Hinchey, Killip, Mallampati, Mobitz, Salter-Harris"""),
    (r"(?:II|III|IV|VI?)[AB]?\b", "Ann Arbor, Bethesda, Denver, Rome, Schatzker"),
    (r"(?-i:I[ab]|II[abc]|III)\b", "Forrest"),
    (r"(?-i:(?:0-)?(?:I(?:p|s|sp)|II[abc]))\b", "Paris"),
    (r"type [AB]\b", "Stanford"),
    (r"type [1-3]\b", "Modic"),
    (r"class [A-D]\b", "Los Angeles"),
    (r"[A-D]\b", "Dukes"),
    (r"C\d+M\d+", "Prague"),
    (r"classification", "Lauren"),
    (r"(?:class )?[1-4]\b", "Fuhrman, Mallampati"),
    (r"[2-5] ?\+ ?[2-5]", "Gleason"),
    (r"\d{1,3}\b(?!-)(?:,? ?(?:and|&|/) ?\d{1,2}\b)?", "Apgar, Epworth, Karnofsky"),
    # Not an age, a time, a phone number or an address
    (r"\d{1,3}\b(?![-:/%]|[ \t]*(?:y|mo|wk|[ap]\.?m\b)|[ \t]+(?-i:[A-Z]))", "Braden, Morse"),
    (r"charts?|acuity|20/\d+|J\d+", "Jaeger, Snellen"),
    (r"grid|plates?", "Amsler, Ishihara"),
    (r"tonometry|visual|(?:10|24|30)-2(?: MD)?", "Goldmann, Humphrey"),

    # Procedures and devices
    (r"procedure|operation|resection", """
        Bentall, Billroth, Fontan, Hartmann, Kasai, Latarjet, Nissen, Puestow, Ross, Whipple"""),
    (r"fundoplication|wrap", "Nissen, Toupet"),
    (r"maneuver|performed(?! (?:the|an?|his|her)\b)|x ?\d+", "Epley, Heimlich, Kocher, Valsalva"),
    (r"incision", "Kocher, Pfannenstiel"),
    (r"pouch", "Hartmann"),
    (r"myotomy", "Heller"),
    (r"cerclage", "McDonald"),
    (r"surgery|surgeon|micrographic|excision|defect", "Moh, Mohs"),
    (r"exercises?|squeezes?|contractions?", "Kegel"),
    (r"catheters?|cath|bag|balloon|care|draining|in place|intact|output|patent|to gravity"
     r"|\d+ ?Fr(?:ench)?|(?:discontinued|inserted|placed|removed)(?! (?:the|an?|his|her)\b)", """
        Foley"""),
    (r"catheters?|line", "Broviac, Groshong, Hickman, Quinton"),
    (r"drains?", "Blake, Jackson-Pratt, JP, Penrose"),
    (r"filter", "Greenfield"),
    (r"valve", "Heimlich, St. Jude"),
    (r"wires?|pins?", "Kirschner, Steinmann"),
    (r"rods?|frame", "Harrington, Ilizarov"),
    (r"monitor\w*|stud(?:y|ies)|ultrasound|flow", "Doppler, Holter"),
    (r"collar", "Aspen, Miami J, Philadelphia"),
    (r"brace", "Boston, Milwaukee"),
    (r"(?:size )?(?:\d )?blade", "Macintosh, Miller"),
    (r"suction|tip|at bedside", "Yankauer"),
    (r"traction", "Bryant, Buck, Russell"),
    (r"patch|monitor|XT|x ?\d+", "Zio"),
    (r"lift", "Hoyer"),
    (r"boots?", "Prevalon, Unna"),
    (r"lamp", "Wood"),
    (r"clamps?", "Kelly, Kocher"),
    (r"splint", "Thomas"),
    (r"solution|lactate|(?:full|half|quarter)[ -]strength|\d*\.?\d+ ?%", "Burow, Dakin, Hartmann, Ringer"),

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
    (r"(?:virus )?(?:VCA )?(?:virus|VCA|EBNA|titers?|antibod(?:y|ies)|serology|Ig[AGM]|PCR"
     r"|exposure|infection)", """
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
    (r"modified", "Allen, Ashworth, Barthel, Bishop, Borg, Duke, Fisher, Rankin, Westergren"),
    (r"revised", "Amsterdam, Atlanta, Geneva"),
    (r"sonographic", "Murphy"),
    (r"s/p|status[ -]post", """
        Bentall, Billroth, Fontan, Hartmann, Heller, Kasai, Mohs, Nissen, Puestow, Ross, Toupet,
        Whipple"""),
]

# Signs that the result alone completes: Romberg negative, Negative Kernig
_SIGNS = """
    Babinski, Brudzinski, Chvostek, Coombs, Finkelstein, Hawkins and Neer, Hawkins-Kennedy, Homan,
    Kernig, Kussmaul, Lachman, Lasègue, Lhermitte, Mantoux, Marcus Gunn, McMurray, Neer,
    Neer and Hawkins, Nikolsky, Phalen, Rinne, Romberg, Rovsing, Schober, Spurling, Thessaly, Tinel,
    Trendelenburg, Trousseau, Yergason"""

# Often written with nothing after them: PMH: HTN, Barrett's, GERD
_KNOWN_BY_POSSESSIVE = """
    Addison, Alzheimer, Asperger, Barrett, Behçet, Crohn, Cushing, Dupuytren, Graves, Hashimoto,
    Hodgkin, Huntington, Marfan, Ménière, Parkinson, Peyronie, Raynaud, Sjögren, Tourette,
    Waldenström, Wegener, Whipple, Wilson"""


# ── Patterns ────────────────────────────────────────────────

def _spelling(char: str) -> str:
    """Accept é, e or a separate accent mark for é, a space for a hyphen, and ’ for '."""
    if char in " -":
        return r"[ \t–-]"
    if char == "'":
        return "['’]"
    plain = unicodedata.normalize("NFD", char)[0]
    return re.escape(char) if plain == char else rf"(?:{char}|{plain}[\u0300-\u036f]?)"


def _any_name(names: str) -> str:
    return "|".join(
        "".join(map(_spelling, name.strip())) for name in " ".join(names.split()).split(",")
    )


_ALL_NAMES = _any_name(", ".join([_SIGNS, *(names for _, names in _BY_NEXT_WORD)]))
_CONDITION_NAMES = _any_name(", ".join(names for _, names in _CONDITIONS))
_ANY_NEXT_WORD = "|".join(next_word for next_word, _ in _BY_NEXT_WORD)
_START = r"(?<![\w'’-])"
_POSSESSIVE = r"(?:['’]?s['’]?|['’])?"
# A space or a hyphen, or a line that wraps in mid-sentence. A capital starts a new field.
_NEXT = r"(?:[ \t]{1,2}|-|[ \t]*+\r?\n[ \t]*+(?=(?-i:[a-z])))"

_RESULT = (
    r"(?:(?:neg(?:ative)?|pos(?:itive)?|absent|present|normal|abnormal|equivocal|(?:up|down)going)\b"
    r"|[1-4]?\+(?!\w))"
)
# A result or a grade belongs to the phrase, because the model takes in "ALLEN TEST NORMAL" whole
_VALUE = rf"(?:[ \t]+(?:{_RESULT}|[IVX]+[a-f]?\b|[A-D]\b|\d+\b))?"

# "Murphy's negative" is the sign. "Murphy negative" can be a person's result.
_SIGN = rf"(?:(?:{_any_name(_SIGNS)}){_POSSESSIVE}|(?:Murphy|Hoffmann?)['’]s)"
_SIGN_LIST = rf"{_SIGN}(?:[ \t]*(?:[,/&]|\band\b|\bor\b)[ \t]*{_SIGN}){{0,3}}"
# "Romberg negative for influenza" is a person, and so is "Romberg was present and agrees"
_NOT_A_PERSON = r"(?![ \t]+(?:for|during|at(?! \d)|and[ \t]+(?:agree|assist|discuss|supervis)\w*)\b)"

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
    # Kernig and Brudzinski signs   Romberg: negative. "McMurray signs the form" is a person.
    rf"{_START}{_SIGN_LIST}{_NEXT}(?:sign|test|testing|maneuvers?|reflex(?:es)?"
    rf"|(?:signs|tests)(?![ \t]+(?!{_RESULT}|(?:are|both|not|on|were)\b)\w))\b"
    rf"(?! results?\b)(?:[ \t]+{_RESULT})?{_NOT_A_PERSON}",
    rf"{_START}{_SIGN_LIST}[ \t]*+(?:[:-]|\b(?:is|was|were|are)\b)?[ \t]*+{_RESULT}{_NOT_A_PERSON}",
    # Negative Romberg, unless a first name or another word in capitals follows
    rf"{_START}{_RESULT}[ \t]+{_SIGN_LIST}(?!\w)(?![ \t]*+,?+[ \t]*+(?!{_RESULT})(?-i:[A-Z]))",
    # Barrett's, GERD. "Barrett's daughter" is about a person.
    rf"{_START}(?:{_any_name(_KNOWN_BY_POSSESSIVE)})(?:['’]s|s['’]|(?<=s)['’])"
    r"(?=[ \t]*(?:[,.;:)\r\n]|$|(?:and|or|with|without|since|noted)\b))",
    # Abbreviations that are also places: LA 4.2 cm   PA and lateral   0.5 mL IM   V6   NSVT
    r"(?-i:\bLA)(?=[ \t]+(?:\d|append|diam|dilat|enlarg|press|size|vol))",
    r"(?-i:\b(?:AP|PA))(?=[ \t]*(?:and|&|/)[ \t]*lat|[ \t]+(?:chest|film|lateral|pressure|views?)\b)",
    r"(?:(?<=\dmg )|(?<=\dmL )|(?<=\d mg )|(?<=\d mL )|(?<= mcg )|(?<= units ))(?-i:I[DMNV]|P[OR]|S[CLQ])\b",
    r"(?-i:\bV[1-9]R?|\bN?SVT)\b",
    # 1000 mL NS, but not in Halifax, NS B3H 4R2   US abdomen   PHQ-9   2 L NC   22 HU   max 40%   L tibia
    r"(?-i:\b(?:GAD|PHQ)-\d+)\b",
    r"(?-i:\bNS)\b(?![ ]?[A-Z]\d[A-Z])|(?-i:\bUS|\b[EM]RCP)\b|(?<=\d )(?-i:HU|max)\b|(?-i:\bmax)(?= \d)",
    r"\b\d{1,2}(?:\.\d)? ?(?-i:L(?:/min|PM)? NC)\b",
    r"(?-i:\b[LR]) (?:ankle|arm|breast|calf|cheek|ear|elbow|eye|femur|foot|forearm|hand|heel|hip|knee|leg"
    r"|shin|shoulder|thigh|thumb|tibia|toe|wrist)s?\b",
    r"(?<=\()Stevens[ -]Johnson(?=\))",
]

# A title, a field on a form or in a FHIR file, or "seen by". "420 ms" is a time.
_TITLE = r"\b(?:Drs?|Mrs?|(?-i:M[Ss])|Miss|Mx|Prof|Doctor|Professor|Nurse)\b\.?[ \t]*"
# Patient: Bell. Not "Pt: Crohn's flare" or "Pt: Still in pain".
_COLON = (
    r"[ \t]*:[ \t]*(?!\w+['’]s\b"
    r"|(?:battle|brown|down|speed|still|sweet|west|wood|young) (?-i:[a-z\d]))"
)
_LABEL = (
    rf"(?:\b(?:Patient|Guarantor|Subscriber|Provider|Physician|Attending|Surgeon|PCP){_COLON}"
    r"|\"family\"[ \t]*:[ \t]*\""
    r"|\b(?:signed|ordered|seen|referred|reviewed)[ \t]+by:?[ \t]+"
    r"|\b(?:discussed|reviewed|spoke)[ \t]+(?:with\b|w/)[ \t]*)"
)
_BEFORE_A_PERSON = rf"(?:{_TITLE}|{_LABEL})"
# Multiple sclerosis and a scan, not Ms. and Mr.: MS Graves disease   MR Baker cyst
# Patient: Down syndrome. "Patient: Wilson disease: none" is a person.
_BEFORE_A_CONDITION = (
    r"(?:(?-i:M[RS] (?=[A-Z][a-z]|CONTIN))"
    rf"|{_LABEL}(?=[\w'’-]+[ \t](?:disease|syndrome|palsy|thyroiditis|surgeon|cognitive)\b(?![ \t]*:)))"
)

# After the labels below a finding is as likely as a person, so a clinical phrase comes first.
# "Mother:" is not one of them because it starts a family history. Neither are "CC:" and "POA:",
# which are also the chief complaint and "present on admission".
_NAME_LABEL = (
    r"(?:(?:(?<!\w )\b|\b(?:contact|doctor|family|father|first|full|guarantor|insured|last|legal|maiden"
    r"|member|mother|patient|physician|preferred|provider|pt|spouse|subscriber)(?:['’]s)? )name"
    r"|\b(?:surname|contact|spouse|wife|husband|partner|caregiver|guardian|next of kin|insured"
    rf"|responsible party)){_COLON}"
)
_ROLE_OR_VERB = (
    r"\b(?:(?:pt|MD|DO|NP|RN|doctor|nurse|resident|fellow|consultant|referring|interpreter|pharmacist"
    rf"|technologist|\w*therapist|\w+(?:iatrist|ologist)){_COLON}"
    r"|(?:accepted|collected|completed|dictated|documented|drawn|entered|given|interpreted|performed"
    r"|prepared|read|reported|transcribed|verified|witnessed)[ \t]+by:?[ \t]+"
    r"|(?:called|d/w|informed|notified|paged|spoke to)[ \t]+)"
    # Urine collected by Foley
    r"(?!(?:dobhoff|doppler|foley|holter|hoyer|mohs|swan)\b)"
)
_FIRST_NAMES = r"(?:(?-i:[A-Z])(?:\.|[a-z]+)[ \t]+){0,2}"
_AFTER_A_PERSON = r"(?:,?[ \t]+(?-i:MD|RN|NP|PhD)|[ \t]+(?:reports|states|denies))\b"
# "Still reports knee pain", "Pap reports reviewed", "MR Achilles tendon"
_NOT_WHO_REPORTS = r"(?!(?:doppler|gram|pap|still)[ \t]+(?:reports|states|denies)\b)"
_MR_SCAN = re.compile(r"\bMR(?=[ \t]+(?:Achilles|ACHILLES|Lisfranc|LISFRANC)\b)")

_CLINICAL_PHRASES = [re.compile(phrase, re.IGNORECASE) for phrase in _PHRASES]
# Seen by Dr. Romberg
_NAMED_PERSON = re.compile(
    rf"(?:(?!{_BEFORE_A_CONDITION}){_BEFORE_A_PERSON})+[^\W\d]\w*", re.IGNORECASE
)
# Dr. Alan Parkinson   PCP: Parkinson   Parkinson, MD
_PERSON = re.compile(
    rf"(?:{_TITLE}|(?:{_LABEL}|{_NAME_LABEL}|{_ROLE_OR_VERB})(?=(?-i:[A-Z]))){_FIRST_NAMES}"
    rf"(?P<named>{_ALL_NAMES})(?!\w)"
    # Hold the dose per Bell. "Low probability per Wells" is a score.
    rf"|\bper[ \t]+(?P<per>{_CONDITION_NAMES})(?=[ \t]*(?:[,.;)\r\n]|$))"
    rf"|{_START}{_NOT_WHO_REPORTS}(?P<signed>{_ALL_NAMES})(?={_AFTER_A_PERSON})",
    re.IGNORECASE,
)
_SURNAME_BEFORE = re.compile(rf"{_START}(?:{_ALL_NAMES}),?[ \t]+$", re.IGNORECASE)


def clinical_phrases(text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of clinical phrases built on a person's or a place's name."""
    text = _MR_SCAN.sub("  ", text)
    # "Dr. Romberg" is a person, so no phrase may start there
    text = _NAMED_PERSON.sub(lambda match: "\0" * len(match[0]), text)
    return [match.span() for rule in _CLINICAL_PHRASES for match in rule.finditer(text)]


# What the model takes in with a clinical name, and is not a first name: Stop St. John's   Santorini 3
_NOT_A_FIRST_NAME = re.compile(
    r"(?:(?:and|avoid|continue|hold|large|left|likely|mild|no|or|possible|right|severe|small|start|stop|take)"
    r"\s+)*",
    re.IGNORECASE,
)
_NOT_A_SURNAME = re.compile(r"(?:[^\w]|\d+[A-Za-z]?\b|[A-Za-z]\b|O[DSU]\b)*")


def is_clinical(text: str, start: int, end: int, phrases: list[tuple[int, int]]) -> bool:
    """Whether the person or place at (start, end) belongs to one of the clinical phrases."""
    return any(
        start < phrase_end and phrase_start < end
        and _NOT_A_FIRST_NAME.fullmatch(text, start, max(start, phrase_start))
        and _NOT_A_SURNAME.fullmatch(text, min(end, phrase_end), end)
        for phrase_start, phrase_end in phrases
    )


def people_with_clinical_names(text: str) -> list[tuple[int, int]]:
    """
    Return the (start, end) of people who share a clinical name: Dr. Parkinson.

    The language model knows these names as diseases, so it can miss the person.
    """
    text = _MR_SCAN.sub("  ", text)
    return [match.span(match.lastgroup) for match in _PERSON.finditer(text)]


def start_of_full_name(text: str, start: int) -> int:
    """
    Move the start of a first name back over a surname the model missed.

    In "Parkinson, Margaret" the model finds Margaret, and takes Parkinson for
    the disease.
    """
    surname = _SURNAME_BEFORE.search(text, max(0, start - 40), start)
    return surname.start() if surname else start
