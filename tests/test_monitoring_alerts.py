"""
The daily check finds the same things every day. Each one is on the Alerts page once, and
one that was dismissed stays away until what it says changes. A finding that is new always
appears, also when it reads the same as one that was dismissed.

Every person and finding in this file is invented.
"""

import functools
import sqlite3
import sys
from datetime import date

import pytest

import src.ui.app as app_module
from src.database import Database
from src.encryption import EncryptedVault
from src.models import MonitoringAlert
from src.monitoring import scheduler
from src.monitoring.playwright_monitors.guideline_monitor import GuidelineMonitor
from src.monitoring.scheduler import MonitoringScheduler
from src.report.addendum import AddendumBuilder
from test_outbound_privacy import (  # noqa: F401
    GEMINI, NCBI, articles, as_stored, network, run_daily_check, services,
)

# The services here don't answer about Clopidogrel, and the check says so in an alert of its own
PERSON = {
    "medications": [
        {"name": "Meclizine", "status": "active"}, {"name": "Clopidogrel", "status": "active"},
    ],
    "diagnoses": [{"name": "Gout", "status": "Active"}],
    "genetics": [{"gene": "CYP2C19", "variant": "*2/*2", "clinical_significance": "Actionable"}],
}
TAKES_MECLIZINE = {"medications": [{"name": "Meclizine", "status": "active"}]}

# Parts of the addresses that the daily check asks
RECALLS = "drug/enforcement.json?search=product_description%3A%22Meclizine"
REACTIONS = "drug/event.json?search=patient.drug.medicinalproduct%3A%22Meclizine"
GUIDELINES = "data/guidelineAnnotation?relatedChemicals.name=meclizine"
ANNOTATIONS = "data/summaryAnnotation?view=min&location.genes.symbol=CYP2C19"
TRIALS = "studies?query.cond=Gout"
VARIANTS, ARTICLES = "esummary.fcgi?db=clinvar", "efetch.fcgi"


# ── What the services answer ────────────────────────────────


def recalls(*products: dict) -> dict:
    """As openFDA lists them: one record for each strength or pack size."""
    return {"results": [{
        "event_id": "90001", "recall_number": "D-0001-2027",
        "classification": "Class II", "status": "Ongoing",
        "reason_for_recall": "Lack of Assurance of Sterility",
        "product_description": "Meclizine HCl Tablets, 25 mg",
        "report_date": date.today().strftime("%Y%m%d"),
        **product,
    } for product in products]}


def reactions(**reports: int) -> dict:
    return {"results": [{"term": term, "count": count} for term, count in reports.items()]}


def variant(significance: str, title: str = "NM_000769.4(CYP2C19):c.1A>G", uid: str = "7") -> dict:
    return {"result": {uid: {
        "uid": uid, "title": title, "clinical_significance": {"description": significance},
    }}}


def trials(**summaries: str) -> dict:
    return {"studies": [{"protocolSection": {
        "identificationModule": {"nctId": number, "briefTitle": f"Trial {number}"},
        "descriptionModule": {"briefSummary": summary},
    }} for number, summary in summaries.items()]}


def annotations(*medicines: str, **summaries: str) -> dict:
    return {"data": [{
        "id": number, "name": summary,
        "relatedChemicals": [{"name": name} for name in medicines or ["clopidogrel"]],
    } for number, summary in summaries.items()]}


def guideline(name: str, number: str = "PA1") -> dict:
    return {"data": [{"id": number, "name": name, "source": "CPIC"}]}


def article(title: str, journal: str = "") -> str:
    """PubMed adds the journal, and may correct the title, days after an article appears."""
    return (
        "<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article>"
        f"<ArticleTitle>{title}</ArticleTitle><Journal><Title>{journal}</Title></Journal>"
        "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
    )


@pytest.fixture
def answers(network, services):
    """The services give the same answers every day, until a test puts another one in here."""
    changed = {}
    same_every_day = functools.cache(network.replies[NCBI])

    def reply(url):
        for part, answer in changed.items():
            if part in url:
                return 200, answer
        return same_every_day(url)

    for host in network.replies.keys() - {GEMINI}:
        network.replies[host] = reply
    return changed


# ── The Alerts page ─────────────────────────────────────────


@pytest.fixture
def shown(tmp_path):
    """The alerts on the page, newest first."""
    def shown() -> list[dict]:
        db = Database(tmp_path / "cih.db")
        alerts = db.get_unaddressed_alerts()
        db.close()
        return alerts

    return shown


@pytest.fixture
def dismiss(tmp_path):
    def dismiss(*alerts: dict):
        db = Database(tmp_path / "cih.db")
        for alert in alerts:
            db.mark_alert_addressed(alert["alert_id"])
        db.close()

    return dismiss


def texts(alerts: list[dict]) -> list[tuple]:
    return sorted((alert["source"], alert["title"], alert["description"]) for alert in alerts)


def from_source(alerts: list[dict], source: str) -> list[dict]:
    return [alert for alert in alerts if alert["source"] == source]


# ── The same finding, day after day ─────────────────────────


def test_two_checks_leave_each_alert_once(run_daily_check, answers):
    first = run_daily_check(**PERSON)
    second = run_daily_check(**PERSON)

    assert sorted(alert["source"] for alert in first) == [
        "ClinVar", "ClinicalTrials.gov", "Daily check", "OpenFDA", "OpenFDA FAERS", "PharmGKB",
        "PharmGKB", "PubMed", "PubMed", "PubMed", "PubMed",
    ]
    assert texts(second) == texts(first)


@pytest.mark.parametrize("source", [
    "ClinVar", "ClinicalTrials.gov", "OpenFDA", "OpenFDA FAERS", "PharmGKB", "PubMed",
])
def test_a_dismissed_alert_stays_away_and_the_others_stay(run_daily_check, answers, dismiss, source):
    first = run_daily_check(**PERSON)
    dismissed = from_source(first, source)[0]
    dismiss(dismissed)

    for _ in range(2):
        assert texts(run_daily_check(**PERSON)) == texts([a for a in first if a is not dismissed])


# What an answer says the second time, where the change is no news to the person
DETAILS = {
    "more reports of a reaction": (
        "OpenFDA FAERS", REACTIONS, reactions(NAUSEA=5000), reactions(NAUSEA=5200),
    ),
    "a trial described in other words": (
        "ClinicalTrials.gov", TRIALS, trials(NCT1="Invented"), trials(NCT1="Invented, revised"),
    ),
    "a variant's record under another title": (
        "ClinVar", VARIANTS, variant("Benign"), variant("Benign", "NM_000769.5(CYP2C19):c.1A>G"),
    ),
    "an article whose journal was added and title corrected": (
        "PubMed", ARTICLES, article("Invented Findings"), article("Invented findings.", "J Invent"),
    ),
    "one more pack size in a recall": (
        "OpenFDA", RECALLS, recalls({}), recalls({"recall_number": "D-0002-2027"}, {}),
    ),
}


@pytest.mark.parametrize("source, asked, before, after", DETAILS.values(), ids=DETAILS)
def test_a_detail_does_not_bring_a_dismissed_alert_back(
    run_daily_check, answers, dismiss, source, asked, before, after
):
    answers[asked] = before
    dismiss(*from_source(run_daily_check(**PERSON), source))

    answers[asked] = after
    assert from_source(run_daily_check(**PERSON), source) == []


@pytest.mark.parametrize("source, asked, before, after", DETAILS.values(), ids=DETAILS)
def test_an_alert_that_was_not_dismissed_shows_the_latest_details(
    run_daily_check, answers, shown, tmp_path, source, asked, before, after
):
    answers[asked] = before
    run_daily_check(**PERSON)

    answers[asked] = after
    second = from_source(run_daily_check(**PERSON), source)

    # As if the first check had never run
    (tmp_path / "cih.db").unlink()
    assert texts(second) == texts(from_source(run_daily_check(**PERSON), source)) != []


def test_an_article_found_for_another_reason_is_the_same_article(run_daily_check, answers, dismiss):
    """The first of the person's entries that finds an article gives its reason."""
    answers["esearch.fcgi?db=pubmed"] = {"esearchresult": {"idlist": ["1"]}}
    entries = {
        "medications": [{"name": "Meclizine", "status": "active"}],
        "diagnoses": [{"name": "Gout", "status": "Active"}],
    }
    dismiss(*from_source(run_daily_check(**entries), "PubMed"))

    del entries["medications"]
    assert from_source(run_daily_check(**entries), "PubMed") == []


# ── What makes a finding new again ──────────────────────────


NEWS = {
    "a recall that ended": (
        "OpenFDA", RECALLS, recalls({}), recalls({"status": "Terminated"}),
        "FDA Class II recall: Lack of Assurance of Sterility. Status: Terminated.",
    ),
    "a variant in another class": (
        "ClinVar", VARIANTS, variant("Benign"), variant("Pathogenic"),
        "ClinVar updated classification for CYP2C19: NM_000769.4(CYP2C19):c.1A>G. "
        "Current significance: Pathogenic.",
    ),
    "other advice on a gene and a medicine": (
        "PharmGKB", ANNOTATIONS, annotations(a1="Usual dose"), annotations(a1="Lower dose"),
        "PharmGKB clinical annotation for CYP2C19 and clopidogrel: Lower dose.",
    ),
    "a guideline that was revised": (
        "PharmGKB", GUIDELINES, guideline("Invented"), guideline("Invented, revised"),
        "Pharmacogenomic guideline for Meclizine: Invented, revised. Source: CPIC.",
    ),
}


@pytest.mark.parametrize("source, asked, before, after, news", NEWS.values(), ids=NEWS)
def test_news_brings_a_dismissed_alert_back_until_it_is_dismissed_again(
    run_daily_check, answers, dismiss, source, asked, before, after, news
):
    answers[asked] = before
    dismiss(*run_daily_check(**PERSON))

    answers[asked] = after
    second = run_daily_check(**PERSON)
    assert [alert["description"] for alert in second] == [news]

    dismiss(*second)
    assert run_daily_check(**PERSON) == []


@pytest.mark.parametrize("source, asked, before, after, news", NEWS.values(), ids=NEWS)
def test_news_takes_the_place_of_what_the_alert_said_before(
    run_daily_check, answers, source, asked, before, after, news
):
    answers[asked] = before
    first = run_daily_check(**PERSON)

    answers[asked] = after
    second = run_daily_check(**PERSON)

    assert len(second) == len(first)
    assert news in [alert["description"] for alert in second]


def test_what_is_new_comes_first(run_daily_check, answers, tmp_path):
    """An alert keeps the day it was found. With a new one every day, all would look new."""
    run_daily_check(**PERSON)
    yesterday = sqlite3.connect(tmp_path / "cih.db")
    yesterday.execute("UPDATE monitoring_alerts SET date_detected = '2026-12-01 06:00:00'")
    yesterday.commit()
    yesterday.close()

    answers[TRIALS] = trials(NCT2="Invented")

    assert run_daily_check(**PERSON)[0]["url"] == "https://clinicaltrials.gov/study/NCT2"


# ── What is new although it looks the same ──────────────────


ANOTHER = {
    # 27 of 409 recalls of common medicines read the same as an earlier one (openFDA, 2023 to 2026)
    "recall that reads the same": (
        RECALLS, recalls({}), recalls({"event_id": "90002", "recall_number": "D-0002-2027"}),
    ),
    # openFDA has no number for these yet
    "recall that is not classified yet": (
        RECALLS,
        recalls({"recall_number": "N/A", "classification": "Not Yet Classified"}),
        recalls({"recall_number": "N/A", "classification": "Not Yet Classified", "event_id": "90002"}),
    ),
    "class for the same recall": (RECALLS, recalls({}), recalls({"classification": "Class I"})),
    "reason for the same recall": (
        RECALLS, recalls({}), recalls({"reason_for_recall": "Subpotent Drug"}),
    ),
    "reaction to the same medicine": (REACTIONS, reactions(NAUSEA=5000), reactions(RASH=5000)),
    "trial for the same condition": (TRIALS, trials(NCT1="Invented"), trials(NCT2="Invented")),
    "advice on the same gene and medicine": (
        ANNOTATIONS, annotations(a1="Usual dose"), annotations(a2="Usual dose"),
    ),
    "guideline for the same medicine": (
        GUIDELINES, guideline("Invented"), guideline("Invented", "PA2"),
    ),
}


@pytest.mark.parametrize("asked, before, after", ANOTHER.values(), ids=ANOTHER)
def test_another_finding_appears_after_the_first_was_dismissed(
    run_daily_check, answers, dismiss, asked, before, after
):
    answers[asked] = before
    dismiss(*run_daily_check(**PERSON))

    answers[asked] = after
    assert len(run_daily_check(**PERSON)) == 1


def test_another_variant_of_the_same_gene_appears_after_the_first_was_dismissed(
    run_daily_check, answers, dismiss
):
    for uid in ("7", "8"):
        answers["esearch.fcgi?db=clinvar"] = {"esearchresult": {"idlist": [uid]}}
        answers[VARIANTS] = variant("Benign", uid=uid)

        found = run_daily_check(**PERSON)
        assert len(from_source(found, "ClinVar")) == 1
        dismiss(*found)


def test_two_reactions_are_two_alerts_and_are_dismissed_one_by_one(
    run_daily_check, answers, dismiss
):
    """They have the same title and no link."""
    answers[REACTIONS] = reactions(NAUSEA=5000, RASH=4000)
    found = from_source(run_daily_check(**TAKES_MECLIZINE), "OpenFDA FAERS")
    nausea, rash = sorted(found, key=lambda alert: alert["description"])
    dismiss(nausea)

    again = from_source(run_daily_check(**TAKES_MECLIZINE), "OpenFDA FAERS")
    assert texts(again) == texts([rash])


SHARED = {
    "recall": (
        "drug/enforcement.json", recalls({}),
        {"Drug recall: Meclizine", "Drug recall: Clopidogrel"},
    ),
    "reaction": (
        "drug/event.json", reactions(NAUSEA=5000),
        {"Adverse event signal: Meclizine", "Adverse event signal: Clopidogrel"},
    ),
    "variant": (
        "esearch.fcgi?db=clinvar", {"esearchresult": {"idlist": ["7"]}},
        {"Variant update: CYP2C19", "Variant update: CYP2C9"},
    ),
    "trial": (
        "clinicaltrials.gov", trials(NCT1="Invented"),
        {"Clinical trial: Gout", "Clinical trial: Psoriasis"},
    ),
    "annotation": (
        "data/summaryAnnotation", annotations("meclizine", "clopidogrel", a1="Invented"),
        {f"PGx update: {gene} + {medicine}"
         for gene in ("CYP2C19", "CYP2C9") for medicine in ("meclizine", "clopidogrel")},
    ),
    "guideline": (
        "data/guideline", guideline("Invented"),
        {"PGx guideline: Meclizine", "PGx guideline: Clopidogrel"},
    ),
}


@pytest.mark.parametrize("asked, answer, titles", SHARED.values(), ids=SHARED)
def test_what_is_about_two_of_the_persons_entries_is_an_alert_for_each(
    run_daily_check, answers, asked, answer, titles
):
    """A recall can cover products with either medicine, for example."""
    answers[asked] = answer
    found = run_daily_check(
        medications=PERSON["medications"],
        diagnoses=[{"name": name, "status": "Active"} for name in ("Gout", "Psoriasis")],
        genetics=[{"gene": "CYP2C19"}, {"gene": "CYP2C9"}],
    )

    assert titles <= {alert["title"] for alert in found}


def test_two_sources_can_use_the_same_number(tmp_path, shown):
    MonitoringScheduler(tmp_path, "invented")._store_alerts([
        MonitoringAlert(
            source=source, title="Invented", description="Invented", relevance_explanation="",
            severity="info", finding_id="7",
        ) for source in ("ClinVar", "PubMed")
    ])

    assert len(shown()) == 2


# ── One recall, many products ───────────────────────────────


def test_a_recall_is_one_alert_however_many_products_it_covers(run_daily_check, answers):
    answers[RECALLS] = recalls(
        {"recall_number": "D-0001-2027"}, {"recall_number": "D-0002-2027"},
        {"recall_number": "D-0003-2027", "classification": "Class I"},
    )

    found = from_source(run_daily_check(**TAKES_MECLIZINE), "OpenFDA")
    assert sorted(alert["description"] for alert in found) == [
        "FDA Class I recall: Lack of Assurance of Sterility. Status: Ongoing.",
        "FDA Class II recall: Lack of Assurance of Sterility. Status: Ongoing.",
    ]


def test_products_with_different_statuses_do_not_bring_a_recall_back_every_day(
    run_daily_check, answers, dismiss
):
    """Rare: one of 5,541 recalls at openFDA has such products."""
    answers[RECALLS] = recalls(
        {"status": "Ongoing"}, {"recall_number": "D-0002-2027", "status": "Terminated"},
    )
    dismiss(*run_daily_check(**TAKES_MECLIZINE))

    assert run_daily_check(**TAKES_MECLIZINE) == []


def test_a_medicine_that_is_stored_twice_has_each_alert_once(run_daily_check, answers):
    """Two records can list the same medicine with different doses."""
    once = run_daily_check(**TAKES_MECLIZINE)
    twice = run_daily_check(medications=[
        {"name": "Meclizine", "status": "active", "dosage": dose} for dose in ("12.5 mg", "25 mg")
    ])

    assert texts(twice) == texts(once)


def test_half_an_emoji_in_an_answer_costs_no_alert(run_daily_check, answers):
    """A text that was cut short can end in one. It can't be saved."""
    answers[ANNOTATIONS] = annotations(a1="Invented \ud83d")

    assert len(run_daily_check(**PERSON)) == 11


# ── The weekly check of guidelines ──────────────────────────


class Page:
    """A stand-in for the browser. Every site lists the same cards."""

    def __init__(self, cards: list[str]):
        self.cards = cards

    def goto(self, url, timeout):
        pass

    def wait_for_load_state(self, state):
        pass

    def query_selector_all(self, selector):
        return [Card(text) for text in self.cards]


class Card(str):
    def text_content(self):
        return self


def test_guidelines_with_one_title_and_link_are_kept_apart_and_saved_once(
    monkeypatch, tmp_path, shown, dismiss
):
    """Every guideline of the American Heart Association has the same title and link."""
    cards = ["Hypertension in adults", "Hypertension and sleep"]

    def weekly_check():
        monkeypatch.setattr(
            GuidelineMonitor, "_init_browser", lambda self: setattr(self, "_page", Page(cards))
        )
        check = MonitoringScheduler(tmp_path, "invented")
        check._profile = as_stored(diagnoses=[{"name": "Hypertension", "status": "Active"}])
        check.run_playwright_monitors()
        return [alert["description"] for alert in shown()]

    both = ["AHA update: Hypertension and sleep", "AHA update: Hypertension in adults"]
    assert sorted(weekly_check()) == both
    assert sorted(weekly_check()) == both

    dismiss(*shown())
    cards.append("Hypertension and salt")
    assert weekly_check() == ["AHA update: Hypertension and salt"]


# ── Whose alert it is, and what the check reports ───────────


@pytest.fixture
def check_as(answers, tmp_path, monkeypatch, capsys):
    """Run the daily check for a person the way macOS does. Returns what it prints."""
    vault = EncryptedVault(tmp_path, "invented")
    monkeypatch.setattr(sys, "argv", [
        "scheduler", "--data-dir", str(tmp_path), "--passphrase", "invented",
    ])

    def check_as(name: str) -> str:
        for profile in vault.list_profiles():
            if profile["name"] == name:
                break
            vault.delete_profile(profile["id"])
        else:
            vault.save_profile(
                as_stored(**PERSON).model_dump(mode="json"), vault.create_profile(name)
            )
        scheduler.main()
        return capsys.readouterr().out

    return check_as


@pytest.fixture
def after_unlock(tmp_path, monkeypatch):
    """Start the app again and unlock it. Returns the alerts on its page."""
    client = app_module.app.test_client()

    def after_unlock() -> list[dict]:
        for setting, value in {
            "DATA_DIR": tmp_path, "_passphrase": None, "_active_profile_id": None,
            "_profile_data": None, "_demo_mode": False,
        }.items():
            monkeypatch.setattr(app_module, setting, value)
        assert client.post("/api/unlock", json={"passphrase": "invented"}).status_code == 200
        return client.get("/api/alerts").get_json()

    return after_unlock


def test_what_one_person_dismissed_is_not_hidden_from_the_next(check_as, shown, dismiss):
    """Alerts stay in the database when a profile is deleted and another one is made."""
    check_as("Invented First")
    first = shown()
    dismiss(*first)

    check_as("Invented Second")
    assert texts(shown()) == texts(first)


def test_the_app_shows_the_alerts_of_the_open_profile(check_as, after_unlock):
    """What was found for a person stays in the database when their profile is deleted."""
    check_as("Invented First")
    first = after_unlock()
    check_as("Invented Second")
    second = after_unlock()

    assert len(first) == 11 and texts(second) == texts(first)
    assert not {alert["alert_id"] for alert in first} & {alert["alert_id"] for alert in second}


def test_alerts_move_with_a_profile_that_the_app_adds_to_another(
    check_as, after_unlock, dismiss, tmp_path
):
    """Unlocking adds a leftover "My Records" to the profile with the same person's records."""
    vault = EncryptedVault(tmp_path, "invented")
    records = as_stored(medications=[
        *PERSON["medications"], {"name": "Meclizine for Margaret Whitcombe", "status": "active"},
    ]).model_dump(mode="json")
    vault.save_profile(records, vault.create_profile("My Records"))
    check_as("My Records")
    before = after_unlock()
    dismissed = from_source(before, "Daily check") + from_source(before, "OpenFDA")
    dismiss(*dismissed)

    vault.save_profile(records, vault.create_profile("Invented Person"))
    after = after_unlock()

    assert [profile["name"] for profile in vault.list_profiles()] == ["Invented Person"]
    assert texts(after) == texts(before)
    assert texts(alert for alert in after if alert["addressed"]) == texts(dismissed)
    assert len(dismissed) == 3 < len(before)

    # The next check knows them all
    assert "No new relevant alerts found" in check_as("Invented Person")
    assert after_unlock() == after


@pytest.mark.parametrize("store, title", [
    (lambda check: check._store_left_out(), "Some entries were not checked"),
    (lambda check: check._store_not_checked(["ClinVar"]), "Some sources could not be checked"),
], ids=["entries", "sources"])
def test_each_person_has_their_own_notices(tmp_path, store, title):
    """What one person set aside is not hidden from the next, though it reads the same."""
    def notices_for(person):
        check = MonitoringScheduler(tmp_path, "invented")
        check._profile_id = person
        check._search_terms.not_searched.append("An invented entry")
        store(check)
        db = Database(tmp_path / "cih.db")
        notices = db.get_alerts(person)
        for alert in notices:
            db.mark_alert_addressed(alert["alert_id"])
        db.close()
        return [(alert["title"], alert["addressed"]) for alert in notices]

    assert notices_for("first") == notices_for("second") == [(title, 0)]
    assert notices_for("first") == [(title, 1)]


def test_the_check_reports_only_what_is_new(check_as, answers, dismiss, shown):
    """What it prints says that the Alerts page shows these in full."""
    assert "Found 10 relevant alerts" in check_as("Invented First")
    assert "No new relevant alerts found" in check_as("Invented First")

    dismiss(*shown())
    answers[RECALLS] = recalls({"status": "Terminated"})
    assert "Found 1 relevant alerts" in check_as("Invented First")


def test_alerts_that_cannot_be_saved_are_not_reported_as_no_alerts(check_as, tmp_path):
    (tmp_path / "cih.db").write_text("not a database")

    assert "Found 10 relevant alerts" in check_as("Invented First")


def test_an_addendum_is_written_once(run_daily_check, answers, monkeypatch):
    """It is the document about a new finding."""
    written = []
    monkeypatch.setattr(
        AddendumBuilder, "generate", lambda self, alert, *rest: written.append(alert.title)
    )

    run_daily_check(**PERSON)
    once = sorted(written)
    run_daily_check(**PERSON)

    assert "Drug recall: Meclizine" in once
    assert sorted(written) == once


# ── The database ────────────────────────────────────────────


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "cih.db")
    yield db
    db.close()


def test_an_alert_with_an_id_of_its_own_comes_back_when_its_text_changes(db):
    def save(description: str, severity: str = "info"):
        db.save_alert("invented-id", "Daily check", "Invented list", description, "", severity)
        return [alert["description"] for alert in db.get_unaddressed_alerts()]

    assert save("One entry") == ["One entry"]
    db.mark_alert_addressed("invented-id")
    assert save("One entry") == []

    assert save("One entry; another entry") == ["One entry; another entry"]
    db.mark_alert_addressed("invented-id")
    assert save("One entry; another entry", "high") == ["One entry; another entry"]


def test_only_the_alerts_of_one_profile_move_to_another(tmp_path):
    db = Database(tmp_path / "cih.db")
    for profile_id, finding in [
        ("first", "a trial"), ("first", "a recall"), ("second", "a recall"), ("third", "a study"),
    ]:
        db.save_alert(
            f"{profile_id}-{finding}", "Invented", finding, "", "", "info", profile_id=profile_id,
        )
    db.mark_alert_addressed("second-a recall")

    db.move_alerts("first", "second")

    def alerts_of(profile_id):
        return sorted((alert["alert_id"], alert["addressed"]) for alert in db.get_alerts(profile_id))

    # The second one had the recall already, and has set it aside
    assert alerts_of("second") == [("second-a recall", 1), ("second-a trial", 0)]
    assert alerts_of("third") == [("third-a study", 0)]
    db.close()


def test_a_database_from_an_older_version_keeps_its_alerts(tmp_path):
    older = sqlite3.connect(tmp_path / "cih.db")
    older.execute("""
        CREATE TABLE monitoring_alerts (
            alert_id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL,
            description TEXT NOT NULL, relevance_explanation TEXT NOT NULL, severity TEXT NOT NULL,
            url TEXT, date_detected TEXT NOT NULL, addressed INTEGER DEFAULT 0
        )
    """)
    older.execute(
        "INSERT INTO monitoring_alerts VALUES "
        "('older', 'OpenFDA', 'Invented', 'Invented', '', 'high', NULL, '2026-11-01 06:00:00', 0)"
    )
    older.commit()
    older.close()

    db = Database(tmp_path / "cih.db")
    db.save_alert("newer", "OpenFDA", "Invented", "Invented", "", "high", profile_id="first")
    # Nobody knows whose the older ones are, so everyone still sees them
    assert [alert["alert_id"] for alert in db.get_alerts("first")] == ["newer", "older"]
    assert [alert["alert_id"] for alert in db.get_alerts("second")] == ["older"]

    db.mark_alert_addressed("older")
    assert [alert["alert_id"] for alert in db.get_unaddressed_alerts()] == ["newer"]
    db.close()
