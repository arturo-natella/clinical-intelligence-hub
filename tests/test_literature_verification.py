"""
Pass 4 asks a model which papers support a finding, and a model can make papers up.
Only a paper PubMed has may reach the Word report or /api/literature.

The stand-in for PubMed holds real papers, copied from their PubMed records, and answers the
way PubMed did on December 23, 2026. Every other paper here is made up.
"""

import io
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from itertools import chain, repeat
from types import SimpleNamespace
from xml.sax.saxutils import escape

import docx
import pytest

import src.analysis.community_insights as community_insights
import src.analysis.deep_research as deep_research
import src.ui.app as app_module
import src.validation.pubmed as pubmed_module
from src.models import PatientProfile
from src.report.builder import ReportBuilder
from src.ui.pipeline import Pipeline

# ── A stand-in for PubMed ───────────────────────────────────


@dataclass
class Record:
    pmid: str
    title: str
    date: str
    authors: list  # (last name, initials), or the name of a group
    journal: str
    doi: str = ""
    kind: str = "Journal Article"
    doi_only_at_the_end: bool = False  # the way many older records have it
    cites: str = ""  # the DOI of a paper it cites

    @property
    def xml(self) -> str:
        date = "Year" if self.date.isdigit() else "MedlineDate"
        authors = "".join(
            f"<Author><CollectiveName>{who}</CollectiveName></Author>" if isinstance(who, str)
            else f"<Author><LastName>{who[0]}</LastName><Initials>{who[1]}</Initials></Author>"
            for who in self.authors
        )
        own, cited = (
            f'<ArticleId IdType="doi">{escape(doi)}</ArticleId>' if doi else ""
            for doi in (self.doi, self.cites)
        )
        front = "" if self.doi_only_at_the_end else f'<ELocationID EIdType="doi">{self.doi}</ELocationID>'
        return (
            f'<PubmedArticle><MedlineCitation><PMID Version="1">{self.pmid}</PMID><Article><Journal>'
            f"<JournalIssue><PubDate><{date}>{self.date}</{date}></PubDate></JournalIssue>"
            f"<Title>{escape(self.journal)}</Title></Journal>"
            f"<ArticleTitle>{escape(self.title)}</ArticleTitle>{front if self.doi else ''}"
            f"<AuthorList>{authors}</AuthorList></Article></MedlineCitation><PubmedData><ArticleIdList>"
            f'<ArticleId IdType="pubmed">{self.pmid}</ArticleId>{own}</ArticleIdList><ReferenceList>'
            f"<Reference><ArticleIdList>{cited}</ArticleIdList></Reference></ReferenceList></PubmedData>"
            f"</PubmedArticle>"
        )


NEJM = "The New England journal of medicine"
LANCET = "Lancet (London, England)"

RECORDS = [
    Record("26378978", "Empagliflozin, Cardiovascular Outcomes, and Mortality in Type 2 Diabetes.", "2015",
           [("Zinman", "B"), ("Wanner", "C")], NEJM, "10.1056/NEJMoa1504720"),
    Record("33503361", "Dapagliflozin in Patients with Chronic Kidney Disease.", "2021",
           [("Yasuda", "H"), ("Isobe", "S")], NEJM, "10.1056/NEJMc2032809", kind="Letter"),
    Record("32970396", "Dapagliflozin in Patients with Chronic Kidney Disease.", "2020",
           [("Heerspink", "HJL"), ("Stefánsson", "BV")], NEJM, "10.1056/NEJMoa2024816"),
    Record("26551272", "A Randomized Trial of Intensive versus Standard Blood-Pressure Control.", "2015",
           ["SPRINT Research Group", ("Wright", "JT")], NEJM, "10.1056/NEJMoa1511939"),
    Record("38519239", "Executive summary of the KDIGO 2024 Clinical Practice Guideline for the Evaluation and "
           "Management of Chronic Kidney Disease: known knowns and known unknowns.", "2024",
           [("Levin", "A"), ("Ahmed", "SB")], "Kidney international", "10.1016/j.kint.2023.10.016"),
    Record("38490803", "KDIGO 2024 Clinical Practice Guideline for the Evaluation and Management of Chronic "
           "Kidney Disease.", "2024", ["Kidney Disease: Improving Global Outcomes (KDIGO) CKD Work Group"],
           "Kidney international", "10.1016/j.kint.2023.10.018"),
    Record("15781100", "Long-term cardiovascular outcomes in men with obstructive sleep apnoea-hypopnoea with or "
           "without treatment with continuous positive airway pressure: an observational study.",
           "2005 Mar 19-25", [("Marin", "JM"), ("Carrizo", "SJ")], LANCET, "10.1016/S0140-6736(05)71141-7",
           doi_only_at_the_end=True),
    Record("24790396", "Alogliptin (nesina) for adults with type-2 diabetes.", "2014",
           [("Dineen", "L"), ("Law", "C")], "P & T : a peer-reviewed journal for formulary management",
           cites="10.1111/dom.12102"),
    Record("30586774", "2018 AHA/ACC/AACVPR/AAPA/ABC/ACPM/ADA/AGS/APhA/ASPC/NLA/PCNA Guideline on the Management "
           "of Blood Cholesterol: A Report of the American College of Cardiology/American Heart Association "
           "Task Force on Clinical Practice Guidelines.", "2019", [("Grundy", "SM"), ("Stone", "NJ")],
           "Circulation", "10.1161/CIR.0000000000000625"),
    Record("23301732", "Clinical practice. Vitamin B12 deficiency.", "2013", [("Stabler", "SP")], NEJM,
           "10.1056/NEJMcp1113996"),
    Record("26731604", "Can Continuous Positive Airway Pressure Reduce the Risk of Stroke in Obstructive Sleep "
           "Apnea Patients? A Systematic Review and Meta-Analysis.", "2016", [("Kim", "Y"), ("Koo", "YS")],
           "PloS one", "10.1371/journal.pone.0146317"),
    Record("18650507", "SLCO1B1 variants and statin-induced myopathy--a genomewide study.", "2008",
           ["SEARCH Collaborative Group", ("Link", "E")], NEJM, "10.1056/NEJMoa0801936"),
    Record("20488910", "Long term treatment with metformin in patients with type 2 diabetes and risk of vitamin "
           "B-12 deficiency: randomised placebo controlled trial.", "2010", [("de Jager", "J"), ("Kooy", "A")],
           "BMJ (Clinical research ed.)", "10.1136/bmj.c2181"),
    Record("25193873", "Efficacy of β blockers in patients with heart failure plus atrial fibrillation: an "
           "individual-patient data meta-analysis.", "2014", [("Kotecha", "D"), ("Holmes", "J")], LANCET,
           "10.1016/S0140-6736(14)61373-8"),
    Record("27785888", "2016 American College of Rheumatology/European League Against Rheumatism Classification "
           "Criteria for Primary Sjögren's Syndrome: A Consensus and Data-Driven Methodology Involving Three "
           "International Patient Cohorts.", "2017", [("Shiboski", "CH"), ("Shiboski", "SC")],
           "Arthritis & rheumatology (Hoboken, N.J.)", "10.1002/art.39859"),
    Record("10838651", "Effect of calcium carbonate on the absorption of levothyroxine.", "2000",
           [("Singh", "N"), ("Singh", "PN")], "JAMA", "10.1001/jama.283.21.2822", doi_only_at_the_end=True),
    Record("9921605", "Sample size review in a head injury trial with ordered categorical responses.", "1998",
           [("Bolland", "K"), ("Sooriyarachchi", "MR")], "Statistics in medicine",
           "10.1002/(sici)1097-0258(19981230)17:24<2835::aid-sim933>3.0.co;2-8", doi_only_at_the_end=True),
]


def as_pubmed_reads(text: str) -> str:
    """Its search ignores case, accents and punctuation, and takes β for beta."""
    return " ".join(re.findall(r"\w+", text.lower().replace("β", "beta").replace("ö", "o")))


class PubMed:
    """Keeps every request and its time. Anything put in `instead` is answered first."""

    def __init__(self):
        self.instead = iter([])
        self.requests, self.times, self.now = [], [], 0.0

    def sleep(self, seconds):
        self.now += seconds

    def urlopen(self, request, timeout=None):
        address = urllib.parse.urlsplit(request.full_url)
        asked = dict(urllib.parse.parse_qsl(address.query, keep_blank_values=True))
        self.requests.append(asked)
        self.times.append(self.now)
        answer = next(self.instead, None)
        if answer is None and len(request.full_url) > 8000:
            answer = urllib.error.HTTPError("", 414, "URI Too Long", {}, None)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer or self.answer(address.path, asked))

    def answer(self, path, asked) -> bytes:
        if path.endswith("/efetch.fcgi"):
            found = "".join(r.xml for r in RECORDS if r.pmid in asked["id"].split(","))
            return f"<PubmedArticleSet>{found}</PubmedArticleSet>".encode()
        if len(asked["term"].split()) > 100:
            return b'{"esearchresult": {"ERROR": "Search Backend failed"}}'
        found = [r.pmid for r in RECORDS if self.finds(r, asked["term"])]
        return json.dumps({"esearchresult": {"idlist": found}}).encode()

    @staticmethod
    def finds(record, term) -> bool:
        if by_doi := re.fullmatch(r'("?)(10\.[^\s"]+)\1\[doi\]', term):
            quoted, doi = by_doi.groups()
            return record.doi.lower() == doi.lower() and bool(quoted or "<" not in doi)
        by_title = re.fullmatch(r'"(.+)"\[ti:~0\] AND (\d{4})\[dp\](.*)', term)
        return bool(
            by_title
            and f" {as_pubmed_reads(by_title[1])} " in f" {as_pubmed_reads(record.title)} "
            and by_title[2] in record.date
            and f"{record.kind.lower()}[pt]" not in by_title[3].partition("NOT")[2]
        )


@pytest.fixture
def pubmed(monkeypatch):
    pubmed = PubMed()
    monkeypatch.setattr(urllib.request, "urlopen", pubmed.urlopen)
    monkeypatch.setattr(pubmed_module, "time", SimpleNamespace(sleep=pubmed.sleep))
    return pubmed


# ── A stand-in for Gemini ───────────────────────────────────

FINDING = "Blood sugar control and heart risk"
QUESTION = "Would a different diabetes medicine also protect my heart?"


def listed(title, *, doi=None, year=None, **details) -> dict:
    """A paper the way the model lists one, with details PubMed would not give."""
    return {
        "title": title, "doi": doi, "year": year, "authors": "Smith J et al.",
        "journal": "Journal of the Model's Memory", "relevance_summary": "Fits the patient.",
        "connection_title": FINDING, **details,
    }


EMPA_REG = "Empagliflozin, Cardiovascular Outcomes, and Mortality in Type 2 Diabetes"
DAPA_CKD = "Dapagliflozin in Patients with Chronic Kidney Disease"
KDIGO = "KDIGO 2024 Clinical Practice Guideline for the Evaluation and Management of Chronic Kidney Disease"
MADE_UP = "Thyroid Dose Timing and Winter Fatigue: An Invented Trial"


@pytest.fixture
def gemini(monkeypatch):
    """Lists the papers put in `gemini.papers`."""
    gemini = SimpleNamespace(papers=[])

    def generate_content(model, contents, config):
        if "CONNECTIONS TO VALIDATE" in contents:
            answer = {"literature": gemini.papers, "questions": [QUESTION]}
        else:
            answer = [{
                "connection": FINDING, "specialties": ["Endocrinology", "Cardiology"],
                "evidence": "HbA1c 8.1", "significance": "high", "question_for_doctor": "",
            }]
        return SimpleNamespace(text=json.dumps(answer))

    gemini.models = SimpleNamespace(generate_content=generate_content)
    monkeypatch.setattr(deep_research, "create_client", lambda key: gemini)
    monkeypatch.setenv("MEDPREP_GEMINI_MIN_INTERVAL_SECONDS", "0")
    return gemini


@pytest.fixture
def analyze(gemini, pubmed):
    def run(*papers) -> dict:
        gemini.papers = list(papers)
        return deep_research.DeepResearch("invented-key").analyze("{}", [])

    return run


def kept(results) -> list:
    """The PubMed IDs that got through: the same ones in the flat list and under the finding."""
    [finding] = results["connections"]
    flat = [paper.pubmed_id for paper in results["literature"]]
    assert [paper.pubmed_id for paper in finding.supporting_literature] == flat
    return flat


# ── Papers PubMed has ───────────────────────────────────────


def test_a_paper_is_kept_with_pubmeds_details_instead_of_the_models(analyze):
    results = analyze(listed(EMPA_REG.lower(), doi="10.1056/NEJMoa1504720", year=2019))

    [paper] = results["literature"]
    assert paper.model_dump() == {
        "title": "Empagliflozin, Cardiovascular Outcomes, and Mortality in Type 2 Diabetes.",
        "authors": "Zinman B et al.",
        "journal": "The New England journal of medicine",
        "year": 2015,
        "doi": "10.1056/NEJMoa1504720",
        "pubmed_id": "26378978",
        "relevance_summary": "Fits the patient.",
    }
    assert kept(results) == ["26378978"]


@pytest.mark.parametrize("title, year, authors, doi", [
    pytest.param("A Randomized Trial of Intensive versus Standard Blood-Pressure Control", 2015,
                 "SPRINT Research Group et al.", "10.1056/NEJMoa1511939", id="a group listed first"),
    pytest.param(KDIGO, 2024, "Kidney Disease: Improving Global Outcomes (KDIGO) CKD Work Group",
                 "10.1016/j.kint.2023.10.018", id="a group alone"),
    pytest.param("Long-term cardiovascular outcomes in men with obstructive sleep apnoea-hypopnoea with or "
                 "without treatment with continuous positive airway pressure: an observational study", 2005,
                 "Marin JM et al.", "10.1016/S0140-6736(05)71141-7", id="an older record"),
    pytest.param("Alogliptin (nesina) for adults with type-2 diabetes", 2014, "Dineen L et al.", None,
                 id="no DOI, only the DOI of a paper it cites"),
])
def test_details_are_read_wherever_pubmed_keeps_them(analyze, title, year, authors, doi):
    [paper] = analyze(listed(title, year=year))["literature"]

    assert (paper.authors, paper.year, paper.doi) == (authors, year, doi)


@pytest.mark.parametrize("details", [
    {"doi": "10.1056/nejmoa1504720"},
    {"doi": "https://doi.org/10.1056/NEJMoa1504720"},
    {"doi": "doi: 10.1056/NEJMoa1504720."},
    {"doi": '"10.1056/NEJMoa1504720"'},
    {"doi": "10.1056/NEJMoa1504720\u200b"},
    {"year": "2015"},
    {"year": "November 2015"},
    {"year": 2015, "doi": ""},
    {"year": 2015, "doi": "N/A"},
], ids=str)
def test_a_doi_or_year_is_read_however_the_model_writes_it(analyze, details):
    assert kept(analyze(listed(EMPA_REG, **details))) == ["26378978"]


def test_an_old_doi_full_of_symbols_is_found(analyze):
    paper = listed("Sample size review in a head injury trial with ordered categorical responses",
                   doi="10.1002/(SICI)1097-0258(19981230)17:24<2835::AID-SIM933>3.0.CO;2-8")

    assert kept(analyze(paper)) == ["9921605"]


@pytest.mark.parametrize("pmid, doi, year, title", [
    pytest.param("25193873", "10.1016/S0140-6736(14)61373-8", 2014,
                 "Efficacy of Beta-Blockers in Patients with Heart Failure plus Atrial Fibrillation: An "
                 "Individual-Patient Data Meta-Analysis", id="beta for β"),
    pytest.param("27785888", "10.1002/art.39859", 2017,
                 "2016 American College of Rheumatology/European League Against Rheumatism Classification "
                 "Criteria for Primary Sjogren’s Syndrome: A Consensus and Data-Driven Methodology Involving "
                 "Three International Patient Cohorts", id="no accent, curly apostrophe"),
    pytest.param("27785888", "10.1002/art.39859", 2017,
                 "2016 American College of Rheumatology/European League Against Rheumatism classification "
                 "criteria for primary Sjögren's syndrome: a consensus and data-driven methodology involving "
                 "three international patient cohorts", id="accent, no capitals"),
    pytest.param("10838651", "10.1001/jama.283.21.2822", 2000,
                 "The Effect of Calcium Carbonate on the Absorption of Levothyroxine",
                 id="the The that PubMed leaves off"),
])
def test_the_same_title_in_other_characters_is_recognized(analyze, pmid, doi, year, title):
    assert kept(analyze(listed(title, doi=doi), listed(title, year=year))) == [pmid, pmid]


@pytest.mark.parametrize("pmid, doi, year, title", [
    pytest.param("30586774", "10.1161/CIR.0000000000000625", 2019,
                 "2018 AHA/ACC/AACVPR/AAPA/ABC/ACPM/ADA/AGS/APhA/ASPC/NLA/PCNA Guideline on the Management of "
                 "Blood Cholesterol", id="subtitle left off"),
    pytest.param("26731604", "10.1371/journal.pone.0146317", 2016,
                 "Can Continuous Positive Airway Pressure Reduce the Risk of Stroke in Obstructive Sleep Apnea "
                 "Patients?", id="subtitle after a question left off"),
    pytest.param("18650507", "10.1056/NEJMoa0801936", 2008, "SLCO1B1 Variants and Statin-Induced Myopathy",
                 id="subtitle after a dash left off"),
    pytest.param("23301732", "10.1056/NEJMcp1113996", 2013, "Vitamin B12 Deficiency", id="series name left off"),
    pytest.param("20488910", "10.1136/bmj.c2181", 2010,
                 "Long-term treatment with metformin in patients with type 2 diabetes and risk of vitamin B12 "
                 "deficiency: randomised placebo controlled trial", id="B12 for B-12"),
])
def test_a_title_that_is_not_quite_whole_needs_the_right_doi(analyze, pmid, doi, year, title):
    assert kept(analyze(listed(title, doi=doi))) == [pmid]
    assert kept(analyze(listed(title, year=year))) == []


# ── Papers it does not have ─────────────────────────────────


@pytest.mark.parametrize("paper", [
    pytest.param(listed(MADE_UP, year=2021), id="made up"),
    pytest.param(listed(MADE_UP, year=2021, doi="10.9999/invented.2021.1"), id="made up, DOI too"),
    pytest.param(listed(MADE_UP, year=2015, doi="10.1056/NEJMoa1504720"), id="real DOI, made-up title"),
    pytest.param(listed(DAPA_CKD, year=2020, doi="10.1056/NEJMoa1504720"), id="real DOI, another paper's title"),
    pytest.param(listed(KDIGO, year=2024, doi="10.1016/j.kint.2023.10.016"), id="the DOI of a summary of it"),
    pytest.param(listed("Type 2 Diabetes", doi="10.1056/NEJMoa1504720"), id="real DOI, a few words of its title"),
    pytest.param(listed("Cardiovascular Outcomes", year=2015), id="a few words of a real title"),
    pytest.param(listed(DAPA_CKD, year=2021), id="only letters about it that year"),
])
def test_a_paper_pubmed_does_not_confirm_is_dropped(analyze, paper):
    assert kept(analyze(paper)) == []


def test_pubmed_is_not_asked_when_there_is_too_little_to_look_up(analyze, pubmed):
    results = analyze(
        listed(EMPA_REG), listed("", year=2015), listed("—", doi="10.1056/NEJMoa1504720"),
    )

    assert kept(results) == []
    assert pubmed.requests == []


@pytest.mark.parametrize("odd", [
    pytest.param("A sentence, not a paper", id="not a paper"),
    pytest.param({"doi": "10.1056/NEJMoa1504720"}, id="no title"),
    pytest.param(listed(["A", "list"], year=2015), id="a title that is not text"),
    pytest.param(listed("and so on " * 50, year=2015), id="a title that goes on and on"),
    pytest.param(listed(MADE_UP, doi="10.9999/" + "0" * 9000), id="a DOI that goes on and on"),
    pytest.param(listed(MADE_UP, doi="10.9999/\ud800"), id="half a character in the DOI"),
])
def test_an_odd_entry_does_not_cost_the_papers_after_it(analyze, odd):
    assert kept(analyze(odd, listed(DAPA_CKD, year=2020))) == ["32970396"]


def test_a_relevance_note_that_is_not_text_is_left_out(analyze):
    paper = listed(DAPA_CKD, year=2020, relevance_summary={"note": "Fits the patient."})

    assert [p.relevance_summary for p in analyze(paper)["literature"]] == [None]


# ── When PubMed does not answer ─────────────────────────────

OUTAGES = [
    pytest.param(urllib.error.URLError("no route to host"), id="no connection"),
    pytest.param(TimeoutError("timed out"), id="no answer in time"),
    pytest.param(urllib.error.HTTPError("", 503, "down", {}, None), id="down"),
    pytest.param(b"<html>Sign in to use the Wi-Fi</html>", id="a sign-in page answers instead"),
    pytest.param(b'{"esearchresult": {"ERROR": "Search Backend failed"}}', id="its search is broken"),
]


@pytest.mark.parametrize("outage", OUTAGES)
def test_without_pubmed_no_paper_is_kept_and_the_analysis_carries_on(analyze, pubmed, outage):
    pubmed.instead = repeat(outage)

    results = analyze(*[listed(DAPA_CKD, year=2020)] * 20)

    assert kept(results) == []
    assert [flag.title for flag in results["flags"]] == [FINDING]
    assert results["questions"] == [QUESTION]
    assert len(pubmed.requests) < 10, "it must not wait for an answer 20 times over"


@pytest.mark.parametrize("outage", OUTAGES)
def test_an_ordinary_search_still_comes_back_empty_without_pubmed(pubmed, outage):
    pubmed.instead = repeat(outage)

    assert pubmed_module.PubMedClient().search("metformin") == []


def test_papers_confirmed_before_pubmed_stops_answering_are_kept(analyze, pubmed):
    pubmed.instead = chain([None, None], repeat(TimeoutError("timed out")))

    results = analyze(listed(EMPA_REG, doi="10.1056/NEJMoa1504720"), listed(DAPA_CKD, year=2020))

    assert kept(results) == ["26378978"]


def test_a_busy_pubmed_is_asked_again(analyze, pubmed):
    busy = urllib.error.HTTPError("", 429, "Too Many Requests", {}, None)
    pubmed.instead = iter([busy, busy])

    assert kept(analyze(listed(DAPA_CKD, year=2020))) == ["32970396"]


# ── What PubMed and the log get to see ──────────────────────


def test_pubmed_gets_only_titles_dois_and_years(analyze, pubmed):
    analyze(listed(EMPA_REG, doi="10.1056/NEJMoa1504720", year=2015), listed(DAPA_CKD, year=2020))

    search = {"db": "pubmed", "retmax": "10", "sort": "relevance", "retmode": "json"}
    assert pubmed.requests == [
        {**search, "term": '"10.1056/NEJMoa1504720"[doi]'},
        {"db": "pubmed", "id": "26378978", "retmode": "xml"},
        {**search, "term": '"dapagliflozin in patients with chronic kidney disease"[ti:~0] AND 2020[dp] '
                           "NOT (letter[pt] OR comment[pt])"},
        {"db": "pubmed", "id": "32970396", "retmode": "xml"},
    ]


def test_pubmed_is_asked_at_most_three_times_a_second(analyze, pubmed):
    analyze(*[listed(DAPA_CKD, year=2020)] * 5)

    assert len(pubmed.times) == 10
    assert min(after - before for before, after in zip(pubmed.times, pubmed.times[1:])) >= 1 / 3


def test_the_log_counts_papers_without_naming_them(analyze, pubmed, caplog):
    caplog.set_level(logging.DEBUG)
    made_up = listed(MADE_UP, year=2021, doi="10.9999/invented.2021.1")
    pubmed.instead = chain([None] * 3, repeat(urllib.error.URLError(f"cannot look up {MADE_UP}")))

    analyze(listed(EMPA_REG, doi="10.1056/NEJMoa1504720"), made_up, made_up)

    assert "1 of 3" in caplog.text
    for text in ("empagliflozin", "invented", "10.1056", "10.9999", "smith", "fits the patient", FINDING.lower()):
        assert text not in caplog.text.lower()


# ── What the reader sees ────────────────────────────────────


def test_the_word_report_and_the_api_show_only_confirmed_papers(gemini, pubmed, monkeypatch, tmp_path):
    gemini.papers = [
        listed(EMPA_REG, doi="10.1056/NEJMoa1504720", year=2015),
        listed(DAPA_CKD, year=2020),
        listed(MADE_UP, year=2021, doi="10.9999/invented.2021.1"),
        listed("Another Invented Trial", year=2015, doi="10.1056/NEJMoa1504720"),
    ]
    monkeypatch.setattr(
        community_insights, "CommunityInsights",
        lambda api_key: SimpleNamespace(search=lambda *a: []),
    )
    pipeline = Pipeline(tmp_path, "invented")
    pipeline._vault = SimpleNamespace(get_api_key=lambda name: "invented-key")
    pipeline._profile = PatientProfile()
    pipeline._redacted_profile_dict = {}

    pipeline._pass_2_4_cloud_analysis()
    ReportBuilder().generate(profile=pipeline._profile, output_path=tmp_path / "report.docx")
    monkeypatch.setattr(app_module, "_profile_data", pipeline._profile.model_dump(mode="json"))
    api = app_module.app.test_client().get("/api/literature").get_json()

    assert [paper["pubmed_id"] for paper in api] == ["26378978", "32970396"]
    report = [p.text for p in docx.Document(str(tmp_path / "report.docx")).paragraphs]
    assert not [line for line in report if "Invented" in line or "10.9999" in line]
    [under_the_finding] = [line for line in report if "Supporting literature:" in line]
    assert "Empagliflozin" in under_the_finding and "Dapagliflozin" in under_the_finding
    first, second = report[report.index("Literature Citations") + 1:]
    assert "PMID: 26378978" in first and "PMID: 32970396" in second
