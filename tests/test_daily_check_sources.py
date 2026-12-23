"""
The daily check asks six services. One that it can't reach or can't read must not look like
one that found nothing: the person would take that for good news.

The answers here have the shape of the real ones of 2026-12-23. The person and the findings
are invented.
"""

import io
import itertools
import logging
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from src.database import Database
from src.monitoring import scheduler
from src.monitoring.api_monitors.rxnorm_monitor import RxNormMonitor
from src.validation import _http
from src.validation.clinvar import ClinVarClient
from src.validation.openfda import OpenFDAClient
from src.validation.pubmed import PubMedClient
from src.validation.rxnorm import RxNormClient
from test_alerts_page import client, page  # noqa: F401
from test_monitoring_alerts import answers, from_source  # noqa: F401
from test_outbound_privacy import (  # noqa: F401
    GEMINI, NCBI, Clock, articles, network, presidio, press_sweep_now, run_daily_check, run_page,
    services, with_presidio,
)

HAS_CYP2C19 = {"genetics": [{"gene": "CYP2C19", "variant": "*2/*2"}]}


# ── ClinVar ─────────────────────────────────────────────────


def classified_as(text: str, review: str = "", *conditions: str) -> dict:
    return {
        "description": text, "last_evaluated": "2026/11/30 00:00", "review_status": review,
        "fda_recognized_database": "",
        "trait_set": [{"trait_xrefs": [], "trait_name": name} for name in conditions],
    }


def variants(*classifications: dict) -> dict:
    """ClinVar's records 1, 2, 3 and so on. Each has three classifications."""
    records = {str(number): {
        "uid": str(number), "obj_type": "single nucleotide variant",
        "accession": f"VCV00000000{number}", "title": f"NM_000769.4(CYP2C19):c.{number}A>G",
        "germline_classification": classification,
        "clinical_impact_classification": classified_as(""),
        "oncogenicity_classification": classified_as(""),
        "genes": [{"symbol": "CYP2C19", "geneid": "1557", "strand": "+", "source": "submitted"}],
        "molecular_consequence_list": ["missense variant", "initiator_codon_variant"],
        "protein_change": "M1V",
    } for number, classification in enumerate(classifications, 1)}
    return {"result": {"uids": [*records], **records}}


@pytest.fixture
def clinvar_has(answers):  # noqa: F811
    def clinvar_has(*classifications: dict):
        answers["esummary.fcgi?db=clinvar"] = found = variants(*classifications)
        answers["esearch.fcgi?db=clinvar"] = {"esearchresult": {"idlist": found["result"]["uids"]}}

    return clinvar_has


def test_the_daily_check_tells_how_clinvar_classifies_a_variant(run_daily_check, clinvar_has):
    clinvar_has(
        classified_as("Pathogenic"), classified_as("Uncertain significance"),
        classified_as("Conflicting classifications of pathogenicity"),
    )

    found = from_source(run_daily_check(**HAS_CYP2C19), "ClinVar")
    assert sorted((alert["severity"], alert["description"]) for alert in found) == [
        ("high", "ClinVar updated classification for CYP2C19: NM_000769.4(CYP2C19):c.1A>G. "
                 "Current significance: Pathogenic."),
        ("low", "New ClinVar entry for CYP2C19: NM_000769.4(CYP2C19):c.2A>G. "
                "Significance: Uncertain significance."),
        ("low", "New ClinVar entry for CYP2C19: NM_000769.4(CYP2C19):c.3A>G. "
                "Significance: Conflicting classifications of pathogenicity."),
    ]


def test_a_variant_that_nobody_classified_yet_is_no_news(run_daily_check, clinvar_has):
    """Most of the records that ClinVar changes for some genes are like this."""
    clinvar_has(classified_as(""))

    assert from_source(run_daily_check(**HAS_CYP2C19), "ClinVar") == []


def test_the_analysis_reads_the_same_classification(clinvar_has):
    clinvar_has(classified_as("Pathogenic", "practice guideline", "Invented condition", "Another"))

    [variant] = ClinVarClient().search_gene_variants("CYP2C19")
    assert variant == {
        "uid": "1", "title": "NM_000769.4(CYP2C19):c.1A>G", "gene": "CYP2C19",
        "clinical_significance": "Pathogenic", "review_status": "practice guideline",
        "condition": "Invented condition; Another", "variation_type": "single nucleotide variant",
        "accession": "VCV000000001", "url": "https://www.ncbi.nlm.nih.gov/clinvar/variation/1/",
        "source": "ClinVar (NCBI)",
    }


def test_the_analysis_reads_the_details_of_a_variant(clinvar_has):
    clinvar_has(classified_as("Pathogenic", "practice guideline", "Invented condition", "Another"))

    variant = ClinVarClient().get_variant("1")
    assert variant["condition_names"] == ["Invented condition", "Another"]
    assert variant["molecular_consequence"] == "missense variant; initiator_codon_variant"


# ── RxNorm ──────────────────────────────────────────────────


@pytest.fixture
def rxnorm_has(answers):  # noqa: F811
    """The name that RxNorm finds closest to any medicine, and what it says about it."""
    def rxnorm_has(name: str, kind: str, status: str):
        answers["approximateTerm.json"] = {"approximateGroup": {"candidate": [
            {"rxcui": "1", "score": "9.32", "rank": "1", "name": name, "source": "RXNORM"},
        ]}}
        listed = {"properties": {"rxcui": "1", "name": name, "synonym": "", "tty": kind}}
        answers["rxcui/1/properties.json"] = listed if status == "Active" else {}
        answers["rxcui/1/historystatus.json"] = {"rxcuiStatusHistory": {
            "metaData": {"status": status, "source": "RXNORM", "activeEndDate": "092018"},
            "attributes": {"rxcui": "1", "name": name, "tty": kind},
        }}

    return rxnorm_has


@pytest.mark.parametrize("kind, status", [
    pytest.param("BN", "Obsolete", id="a brand"),
    pytest.param("IN", "Remapped", id="an ingredient"),
    pytest.param("PIN", "Obsolete", id="a salt of one"),
    pytest.param("MIN", "Obsolete", id="several ingredients"),
])
def test_the_daily_check_tells_of_a_name_that_rxnorm_retired(
    run_daily_check, rxnorm_has, kind, status
):
    rxnorm_has("Vioxx", kind, status)

    found = run_daily_check(medications=[{"name": "Vioxx", "status": "active"}])
    [alert] = from_source(found, "RxNorm")
    assert (alert["severity"], alert["title"], alert["description"]) == (
        "high", "Medication status change: Vioxx",
        f"Vioxx has been marked as '{status}' in RxNorm. "
        "This may indicate the medication has been discontinued or renamed.",
    )


@pytest.mark.parametrize("typed, closest, kind, status", [
    pytest.param("Metformin 500 mg", "metformin 500 MG", "SCDC", "Obsolete", id="a strength"),
    pytest.param(
        "Metformin ER", "metformin Extended Release Suspension", "SCDF", "Obsolete", id="a form",
    ),
    pytest.param("Baby aspirin", "Baby Gas", "BN", "Obsolete", id="another medicine"),
    pytest.param("Toprol XL", "Toprol XL", "BN", "NotCurrent", id="a name RxNorm never had"),
    pytest.param("Warfarin", "warfarin", "IN", "Active", id="a medicine that is listed"),
])
def test_rxnorm_raises_no_false_alarm(
    run_daily_check, rxnorm_has, network, with_presidio, typed, closest, kind, status  # noqa: F811
):
    """What RxNorm answers for these names, all of them in everyday use."""
    rxnorm_has(closest, kind, status)

    found = run_daily_check(medications=[{"name": typed, "status": "active"}])
    assert from_source(found, "RxNorm") == []

    asked = [request.url for request in network.sent_to("rxnav.nlm.nih.gov")]
    assert "approximateTerm" in asked[0]
    assert ("historystatus" in asked[-1]) == (status != "Active")


# ── PharmGKB, which is called ClinPGx now ───────────────────

PHARMGKB = "api.clinpgx.org"


@pytest.mark.parametrize("stored", ["Clopidogrel", "Clopidogrel (blood thinner)"])
def test_the_daily_check_tells_what_pharmgkb_has_on_a_gene_and_a_medicine(
    run_daily_check, answers, stored  # noqa: F811
):
    answers["/v1/data/summaryAnnotation?view=min&location.genes.symbol=CYP2C19"] = {"data": [{
        "id": 1000000001, "accessionId": "PA100000001",
        "name": "CYP2C19*1, CYP2C19*2; clopidogrel; Invented Disease (level 1A Efficacy)",
        "levelOfEvidence": {"term": "1A"}, "types": ["Efficacy"],
        "relatedChemicals": [{"objCls": "Chemical", "id": "PA100001", "name": "clopidogrel"}],
    }]}
    # It knows medicines in small letters only
    answers["/v1/data/guidelineAnnotation?relatedChemicals.name=clopidogrel"] = {"data": [{
        "objCls": "Guideline Annotation", "id": "PA100000002", "source": "CPIC",
        "name": "Annotation of CPIC Clinical Guideline for clopidogrel and CYP2C19",
    }]}

    found = run_daily_check(medications=[{"name": stored, "status": "active"}], **HAS_CYP2C19)
    assert {
        (alert["severity"], alert["title"], alert["description"], alert["url"])
        for alert in from_source(found, "PharmGKB")
    } == {(
        "high", "PGx update: CYP2C19 + clopidogrel",
        "PharmGKB clinical annotation for CYP2C19 and clopidogrel: "
        "CYP2C19*1, CYP2C19*2; clopidogrel; Invented Disease (level 1A Efficacy).",
        "https://www.clinpgx.org/summaryAnnotation/1000000001",
    ), (
        "moderate", f"PGx guideline: {stored}",
        f"Pharmacogenomic guideline for {stored}: "
        "Annotation of CPIC Clinical Guideline for clopidogrel and CYP2C19. Source: CPIC.",
        "https://www.clinpgx.org/guidelineAnnotation/PA100000002",
    )}


# ── Why an alert matters ────────────────────────────────────


@pytest.mark.parametrize("medicine, gene, takes, has, studied", [
    pytest.param({}, {}, "Meclizine", "CYP2C19", "CYP2C19 variant", id="names only"),
    pytest.param(
        {"dosage": "25 mg"}, {"phenotype": "Poor Metabolizer"},
        "Meclizine (25 mg)", "CYP2C19 (Poor Metabolizer)", "CYP2C19 variant (Poor Metabolizer)",
        id="some details",
    ),
    pytest.param(
        {"dosage": "25 mg", "frequency": "daily"},
        {"variant": "*2/*2", "phenotype": "Poor Metabolizer"},
        "Meclizine (25 mg daily)", "CYP2C19 *2/*2 (Poor Metabolizer)",
        "CYP2C19 *2/*2 variant (Poor Metabolizer)", id="every detail",
    ),
])
def test_an_alert_tells_only_what_the_record_says(
    run_daily_check, answers, clinvar_has, rxnorm_has, medicine, gene, takes, has, studied  # noqa: F811
):
    """The page shows it as "Why this matters". Nobody takes "Meclizine (None None)"."""
    rxnorm_has("Meclizine", "BN", "Obsolete")
    clinvar_has(classified_as("Pathogenic"), classified_as("Benign"))
    answers["data/summaryAnnotation"] = {"data": [
        {"id": 1, "name": "Invented", "relatedChemicals": [{"name": "meclizine"}]},
    ]}

    found = run_daily_check(
        medications=[{"name": "Meclizine", "status": "active", **medicine}],
        genetics=[{"gene": "CYP2C19", "clinical_significance": "Actionable", **gene}],
    )
    why = {(alert["source"], alert["relevance_explanation"]) for alert in found}
    assert why >= {
        ("RxNorm", f"Patient is currently prescribed {takes}."),
        ("OpenFDA", f"Patient is currently taking {takes}."),
        ("ClinVar", f"Patient has {has}. Updated classification may affect clinical guidance."),
        ("PharmGKB", f"Patient has {has} and takes meclizine."),
        ("PubMed", f"Patient has {studied}."),
    }
    assert [text for _, text in why if "None" in text] == []


# ── Services that refuse fast callers ───────────────────────


@pytest.fixture
def clock(monkeypatch):
    """Time that only passes when the check waits. The services answer at once."""
    clock = Clock()
    monkeypatch.setattr(_http, "time", clock)
    monkeypatch.setattr(_http, "_answered", {})
    return clock


@pytest.fixture
def refused(network, answers, clock):  # noqa: F811
    """The requests that are refused because they come too fast."""
    refused = []

    def limit(host: str, a_second: int):
        times, reply = [], network.replies[host]
        seconds = itertools.cycle([0.5, 0, 0, 0])  # until a request arrives

        def count(url):
            clock.now += next(seconds)
            times.append(clock.now)
            if sum(time > clock.now - 1 for time in times) > a_second:
                refused.append(url)
                return 429, {}
            return reply(url)

        network.replies[host] = count

    limit(NCBI, 3)  # for all its databases together
    limit(PHARMGKB, 2)
    return refused


def test_the_daily_check_asks_no_faster_than_allowed(run_daily_check, refused, network):  # noqa: F811
    run_daily_check(
        medications=[{"name": "Clopidogrel", "status": "active"}],
        diagnoses=[{"name": "Gout", "status": "Active"}],
        genetics=[{"gene": gene, "variant": "*2/*2"} for gene in ("CYP2C19", "CYP2C9")],
    )

    asked = " ".join(request.url for request in network.requests)
    assert "db=pubmed" in asked and "db=clinvar" in asked and asked.count(PHARMGKB) == 3
    assert refused == []


@pytest.mark.parametrize("database, source", [("pubmed", "PubMed"), ("clinvar", "ClinVar")])
def test_a_lookup_that_ncbi_refuses_is_made_again(
    run_daily_check, answers, network, clock, database, source  # noqa: F811
):
    """Another program on the same network can use up the limit."""
    refused_at = []
    reply = network.replies[NCBI]

    def busy_at_first(url):
        if f"db={database}" in url and not refused_at:
            refused_at.append(clock.now)
            return 429, {"error": "API rate limit exceeded"}
        return reply(url)

    network.replies[NCBI] = busy_at_first
    person = {**HAS_CYP2C19, "diagnoses": [{"name": "Gout", "status": "Active"}]}
    assert from_source(run_daily_check(**person), source) != []

    asked = [request for request in network.sent_to(NCBI) if f"db={database}" in request.url]
    assert asked[0].url == asked[1].url
    assert clock.now >= refused_at[0] + 2  # what NCBI asks for


def test_two_threads_take_turns(monkeypatch):
    """In the app an analysis and "Sweep Now" can ask at the same time."""
    asking, overlaps = threading.Lock(), []

    def slow_answer(request, timeout):
        if not asking.acquire(blocking=False):
            overlaps.append(request.host)
            return
        time.sleep(0.05)  # Long enough for the other one to ask as well
        asking.release()

    monkeypatch.setattr(urllib.request, "urlopen", slow_answer)
    question = urllib.request.Request(f"https://{NCBI}/")
    with ThreadPoolExecutor(2) as threads:
        [*threads.map(_http.urlopen_in_turn, [question, question])]

    assert overlaps == []


# ── Nothing found, or no answer? ────────────────────────────

PERSON = {
    "medications": [{"name": "Meclizine", "status": "active"}],
    "diagnoses": [{"name": "Gout", "status": "Active"}],
    "genetics": [{"gene": "CYP2C19", "variant": "*2/*2"}],
}
# What the services are asked about this person, and how many lookups fail without an answer.
# Some are asked a second time, about what they found
QUESTIONS = [
    ("PubMed", "esearch.fcgi?db=pubmed", 2),  # the medicine and the condition
    ("PubMed", "efetch.fcgi", 2),
    ("OpenFDA", "drug/enforcement.json", 1),
    ("OpenFDA", "drug/event.json", 1),
    ("ClinVar", "esearch.fcgi?db=clinvar", 1),
    ("ClinVar", "esummary.fcgi?db=clinvar", 1),
    ("RxNorm", "approximateTerm.json", 1),
    ("RxNorm", "properties.json", 1),
    ("RxNorm", "historystatus.json", 1),
    ("ClinicalTrials.gov", "clinicaltrials.gov", 1),
    ("PharmGKB", PHARMGKB, 2),  # the gene and the medicine
]


def refusal(status: int, body: str = "") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("", status, "refused", {}, io.BytesIO(body.encode()))


NO_ANSWER = {
    "it is down": lambda: refusal(503),
    "it refuses": lambda: refusal(429),
    "it does not know the question any more": lambda: refusal(400),
    "the address is gone": lambda: refusal(404, "<html>Cannot GET /drug/event.json</html>"),
    "there is no connection": lambda: urllib.error.URLError("no route to host"),
    "it takes too long": lambda: TimeoutError("timed out"),
    "a sign-in page answers instead": (200, "<html>Sign in to use the Wi-Fi</html>"),
    "it answers in another way": (200, {"message": "Welcome to version 2"}),
}
# What the services say when they have nothing. Two of them do it with an error
NOTHING_FOUND = {
    "db=": (200, {"esearchresult": {"count": "0", "idlist": []}}),
    "rxnav.nlm.nih.gov": (200, {"approximateGroup": {"inputTerm": None}}),
    "clinicaltrials.gov": (200, {"studies": []}),
    "api.fda.gov": lambda: refusal(
        404, '{"error": {"code": "NOT_FOUND", "message": "No matches found!"}}'
    ),
    PHARMGKB: lambda: refusal(
        404, '{"status": "fail", "data": {"errors": [{"message": "No results matching criteria."}]}}'
    ),
}


@pytest.fixture
def last_line(run_daily_check, answers, caplog):  # noqa: F811
    """Run the daily check. Returns the last line of its log."""
    def last_line(**person) -> str:
        caplog.set_level(logging.DEBUG)
        run_daily_check(**person)
        return [r.getMessage() for r in caplog.records if r.name == "CIH-Scheduler"][-1]

    return last_line


@pytest.fixture
def instead(network, answers):  # noqa: F811
    """Let every request with this in its address have another answer, or an error."""
    def instead(part: str, answer):
        for host in network.replies.keys() - {GEMINI}:
            def other(url, reply=network.replies[host]):
                if part not in url:
                    return reply(url)
                if callable(answer):
                    raise answer()
                return answer

            network.replies[host] = other

    return instead


@pytest.mark.parametrize("answer", NO_ANSWER.values(), ids=NO_ANSWER)
@pytest.mark.parametrize("service, question, lookups", QUESTIONS)
def test_the_log_counts_the_lookups_that_a_service_did_not_answer(
    last_line, rxnorm_has, instead, service, question, lookups, answer
):
    rxnorm_has("Meclizine", "IN", "Obsolete")  # Only then it is asked for the status
    instead(question, answer)

    assert last_line(**PERSON).endswith(f"{lookups} failed lookups ({service} {lookups})")


@pytest.mark.parametrize("service, question, lookups", [
    asked for asked in QUESTIONS if asked[1] != "properties.json"
])
def test_an_empty_answer_is_a_failed_lookup(
    last_line, rxnorm_has, instead, service, question, lookups
):
    """Only RxNorm gives one, when asked for the properties of a medicine that it retired."""
    rxnorm_has("Meclizine", "IN", "Obsolete")
    instead(question, (200, {}))

    assert last_line(**PERSON).endswith(f"{lookups} failed lookups ({service} {lookups})")


@pytest.mark.parametrize("service, question, answer", [
    ("ClinVar", "esummary.fcgi?db=clinvar", {"result": {"uids": ["7"], "7": {
        "uid": "7", "title": "Invented variant", "classification": classified_as("Pathogenic"),
    }}}),
    ("OpenFDA", "drug/enforcement.json", {"results": [{
        "reported": date.today().strftime("%Y%m%d"), "classification": "Class I",
    }]}),
    ("OpenFDA", "drug/event.json", {"results": [{"reaction": "NAUSEA", "reports": 5000}]}),
    ("RxNorm", "approximateTerm.json", {"approximateGroup": {"candidate": [{"number": "1"}]}}),
    ("ClinicalTrials.gov", "clinicaltrials.gov", {"studies": [{"protocolSection": {
        "identification": {"nctId": "NCT00000001", "briefTitle": "Invented trial"},
    }}]}),
    ("PharmGKB", "data/summaryAnnotation", {"data": [
        {"id": 1, "name": "Invented", "chemicals": [{"name": "meclizine"}]},
    ]}),
    ("PharmGKB", "data/guidelineAnnotation", {"data": [{"number": "PA1", "title": "Invented"}]}),
])
def test_an_answer_whose_fields_have_new_names_is_a_failed_lookup(
    last_line, answers, service, question, answer  # noqa: F811
):
    """ClinVar gave one of its fields another name in 2024. The check found nothing for years."""
    answers[question] = answer

    assert last_line(**PERSON).endswith(f"1 failed lookups ({service} 1)")


@pytest.mark.parametrize("found, failed", [
    pytest.param("<PubmedArticle><Citation/></PubmedArticle>", "1 failed lookups (PubMed 1)",
                 id="a part with a new name"),
    pytest.param("<Article/>", "1 failed lookups (PubMed 1)", id="all with a new name"),
    pytest.param("<PubmedBookArticle/>", "0 failed lookups", id="a chapter of a book"),
])
def test_an_article_that_cannot_be_read_is_a_failed_lookup(last_line, answers, found, failed):  # noqa: F811
    """The daily check tells of articles only, so a book is nothing found."""
    answers["efetch.fcgi"] = f"<PubmedArticleSet>{found}</PubmedArticleSet>"

    assert last_line(diagnoses=PERSON["diagnoses"]).endswith(f" {failed}")


@pytest.mark.parametrize("record", [
    {"uid": "1", "error": "cannot get document summary"},
    {"uid": "1", "title": "Invented variant", "classification": classified_as("Pathogenic")},
    {},
], ids=["withdrawn", "a field with a new name", "missing"])
def test_a_variant_that_cannot_be_read_costs_no_other(last_line, clinvar_has, answers, record):  # noqa: F811
    clinvar_has(classified_as("Pathogenic"), classified_as("Pathogenic"))
    answers["esummary.fcgi?db=clinvar"]["result"]["1"] = record

    assert last_line(**HAS_CYP2C19).endswith(
        " 1 raw, 1 new relevant alerts, 0 entries not looked up, 1 failed lookups (ClinVar 1)"
    )


@pytest.mark.parametrize("answer", NO_ANSWER.values(), ids=NO_ANSWER)
def test_the_log_names_nobody_when_lookups_fail(
    last_line, instead, with_presidio, caplog, answer  # noqa: F811
):
    """Not the medicine either. The questions hold it, and an error can hold the question."""
    remark = ", prescribed to Margaret Whitcombe"
    instead("", answer)

    assert "0 entries not looked up, 9 failed lookups" in last_line(
        medications=[{"name": f"Meclizine{remark}", "status": "active"}],
        diagnoses=[{"name": f"Gout{remark}", "status": "Active"}],
        genetics=[{"gene": f"CYP2C19{remark}", "variant": "*2/*2"}],
    )
    private = ("Margaret", "Whitcombe", "Meclizine", "Gout", "CYP2C19")
    assert [name for name in private if name.lower() in caplog.text.lower()] == []


def test_the_log_counts_each_service_by_itself(last_line, instead):
    instead("db=clinvar", (503, {}))
    instead("api.fda.gov", (503, {}))

    assert last_line(**PERSON).endswith("3 failed lookups (OpenFDA 2, ClinVar 1)")


def test_nothing_found_is_not_a_failed_lookup(last_line, instead):
    for service, answer in NOTHING_FOUND.items():
        instead(service, answer)

    assert last_line(**PERSON).endswith(" 0 raw, 0 new relevant alerts, "
                                        "0 entries not looked up, 0 failed lookups")


@pytest.mark.parametrize("service, client, lookups", [
    # Sweep Now says how many of PubMed's searches failed
    ("PubMed", PubMedClient, 2), ("OpenFDA", OpenFDAClient, 1), ("RxNorm", RxNormClient, 1),
])
def test_a_client_that_does_not_start_counts_as_a_failed_lookup(
    last_line, monkeypatch, service, client, lookups
):
    def broken(self, **settings):
        raise RuntimeError("invented")

    monkeypatch.setattr(client, "__init__", broken)

    assert last_line(**PERSON).endswith(f"{lookups} failed lookups ({service} {lookups})")


def test_a_check_that_breaks_off_counts_as_a_failed_lookup(last_line, monkeypatch):
    def broken(self, profile):
        raise RuntimeError("invented")

    monkeypatch.setattr(RxNormMonitor, "check", broken)

    assert last_line(**PERSON).endswith("1 failed lookups (RxNorm 1)")


# ── What the person sees ────────────────────────────────────

NOT_CHECKED = "Some sources could not be checked"


@pytest.mark.parametrize("question, source", [
    ("db=pubmed", "PubMed (new research)"),
    ("api.fda.gov", "OpenFDA (recalls and side effects)"),
    ("db=clinvar", "ClinVar (gene variants)"),
    ("rxnav.nlm.nih.gov", "RxNorm (discontinued medicines)"),
    ("clinicaltrials.gov", "ClinicalTrials.gov (clinical trials)"),
    (PHARMGKB, "PharmGKB (how genes affect medicines)"),
])
def test_the_page_says_which_source_could_not_be_checked(
    run_daily_check, instead, page, question, source  # noqa: F811
):
    instead(question, (503, {}))
    run_daily_check(**PERSON)

    shown = page.open()
    assert shown[:2] == [NOT_CHECKED, "Set aside"] and len(shown) > 2
    assert f"the daily check could not look up everything at: {source}.</div>" in page.html
    assert (
        "Why this matters: There may be news that isn't shown here yet. The next daily check "
        "tries again. If you see this for several days in a row, something needs fixing.</div>"
    ) in page.html


def test_no_alerts_is_not_all_the_page_says_when_nothing_could_be_checked(
    run_daily_check, instead, page  # noqa: F811
):
    instead("", lambda: urllib.error.URLError("no route to host"))
    run_daily_check(**PERSON)

    assert page.open() == [NOT_CHECKED, "Set aside"]
    assert (
        "could not look up everything at: PubMed (new research), OpenFDA (recalls and side "
        "effects), ClinVar (gene variants), RxNorm (discontinued medicines), ClinicalTrials.gov "
        "(clinical trials), PharmGKB (how genes affect medicines).</div>"
    ) in page.html
    assert "No alerts" not in page.html


def test_the_page_says_no_alerts_when_every_source_has_nothing(
    run_daily_check, instead, page  # noqa: F811
):
    for service, answer in NOTHING_FOUND.items():
        instead(service, answer)
    run_daily_check(**PERSON)

    assert page.open() == []
    assert "No alerts." in page.html


def test_the_notice_comes_back_every_day_until_the_source_answers(
    run_daily_check, answers, page, monkeypatch  # noqa: F811
):
    """A source that stays silent has to be repaired. Set aside for good, nobody would know."""
    def check_on(day: int) -> list[str]:
        class Today(date):
            @classmethod
            def today(cls):
                return cls(2026, 12, day)

        monkeypatch.setattr(scheduler, "date", Today)
        run_daily_check(**PERSON)
        return page.open()

    answers["db=clinvar"] = "<html>Sign in to use the Wi-Fi</html>"
    assert check_on(3)[0] == NOT_CHECKED
    assert ">On December 3, the daily check " in page.html
    assert page.press("Set aside")[0] == "1 set aside — show"
    assert check_on(3)[0] == "1 set aside — show"

    assert check_on(4)[0] == NOT_CHECKED
    assert ">On December 4, the daily check " in page.html
    assert page.press("Set aside")[0] == "1 set aside — show"

    del answers["db=clinvar"]
    assert check_on(5)[0] not in (NOT_CHECKED, "1 set aside — show")


def test_a_notice_that_cannot_be_saved_costs_no_alert(
    run_daily_check, instead, monkeypatch, caplog
):
    def fail(self, **notice):
        raise ValueError("invented")

    monkeypatch.setattr(Database, "replace_alert", fail)
    instead("db=clinvar", (503, {}))

    assert from_source(run_daily_check(**PERSON), "ClinicalTrials.gov") != []
    assert "Failed to store which sources could not be checked" in caplog.text


# ── "Sweep Now", which asks PubMed only ─────────────────────


@pytest.mark.parametrize("question, failed", [
    pytest.param("a part of no search", 0, id="every search was answered"),
    pytest.param("safety", 1, id="one was not"),
    pytest.param("db=pubmed", 3, id="none was"),
])
def test_sweep_now_says_how_many_searches_failed(
    press_sweep_now, instead, with_presidio, question, failed  # noqa: F811
):
    instead(question, (503, {}))
    replies = {
        "/api/alerts?profile=": [{"title": "A recall", "severity": "high"}],
        "/api/sweep-now": press_sweep_now({"clinical_timeline": PERSON | {"genetics": []}}),
    }

    after = run_page("App.loadAlerts().then(() => App.sweepNow())", replies)

    told = after["sweep-status"]["innerHTML"]
    assert (
        f">{failed} of 3 searches failed, so there may be news that isn't shown here. "
        "Please try again later.</div>" in told
    ) is (failed > 0)
    assert ("searches failed" in told) is (failed > 0)
    assert ("border-left:3px solid var(--accent-amber)" in told) is (failed > 0)
    # With nothing found, the alerts stay. It isn't good news either
    shown = after["alerts-list"]["innerHTML"]
    assert ("A recall" in shown, "Article 1" in shown) == (failed == 3, failed < 3)
    assert "This is good" not in shown
