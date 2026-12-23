"""
Two buttons reach outside services on their own, outside the analysis pipeline:
"Sweep Now" on the Alerts page asks Gemini, and "Sync Data" looks up the location
typed in Settings. What they send must not say who the person is or where they live.

Every name, address and number in this file is invented.
"""

import importlib.util
import io
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import src.analysis.gemini_config as gemini_config
import src.monitoring.api_monitors.pubmed_monitor as pubmed_monitor
import src.privacy.redactor as redactor_module
import src.ui.app as app_module
from src.analysis.environmental_sync import EnvironmentalDataSync
from src.encryption import EncryptedVault

GEMINI = "generativelanguage.googleapis.com"
NCBI = "eutils.ncbi.nlm.nih.gov"
OPENSTREETMAP = "nominatim.openstreetmap.org"
CENSUS = "geocoding.geo.census.gov"
WEATHER = "api.weather.gov"


# ── A stand-in for the internet ─────────────────────────────

# The Gemini client sends through one of these. Which one depends on its version.
HTTP_LIBRARIES = [
    importlib.import_module(name) for name in ("httpx", "httpx2") if importlib.util.find_spec(name)
]


@dataclass
class Request:
    url: str
    headers: dict
    body: str
    seconds_allowed: float | None

    @property
    def text(self) -> str:
        """The whole request as a person would read it, so no encoding can hide a name."""
        whole = "\n".join([urllib.parse.unquote_plus(self.url), str(self.headers), self.body])
        return re.sub(r"\\+u([0-9a-fA-F]{4})", lambda code: chr(int(code[1], 16)), whole)


@dataclass
class Network:
    """Keeps every request and answers from `replies`. Nothing reaches the internet."""

    replies: dict = field(default_factory=dict)
    requests: list = field(default_factory=list)

    def sent_to(self, host: str) -> list:
        return [r for r in self.requests if urllib.parse.urlsplit(r.url).hostname == host]

    def answer(self, url, headers, body, seconds_allowed) -> tuple[int, bytes]:
        self.requests.append(Request(url, dict(headers), (body or b"").decode(), seconds_allowed))
        reply = self.replies[urllib.parse.urlsplit(url).hostname]
        status, content = reply(url) if callable(reply) else reply
        return status, (content if isinstance(content, str) else json.dumps(content)).encode()


@pytest.fixture
def network(monkeypatch):
    network = Network()

    def urlopen(request, data=None, timeout=None, *, context=None):
        if isinstance(request, str):
            request = urllib.request.Request(request)
        status, content = network.answer(
            request.full_url, request.header_items(), data or request.data, timeout
        )
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "refused", {}, None)
        return io.BytesIO(content)

    def recorder(library):
        def handle_request(transport, request):
            try:
                status, content = network.answer(
                    str(request.url), request.headers.items(), request.read(),
                    request.extensions["timeout"]["read"],
                )
            except TimeoutError as error:
                raise library.ReadTimeout(str(error)) from error
            return library.Response(
                status, content=content, headers={"content-type": "application/json"}
            )

        return handle_request

    went_around = []

    def refuse(*args, **kwargs):
        went_around.append(args)
        raise OSError("a request went around the recorder")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    for library in HTTP_LIBRARIES:
        monkeypatch.setattr(library.HTTPTransport, "handle_request", recorder(library))
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    yield network
    # The sweep carries on after that error, so a test could pass with a request missing
    assert went_around == []


# ── Sweep Now ───────────────────────────────────────────────


@pytest.fixture(scope="module")
def presidio():
    """The real redactor. Module scope builds it before the network goes away:
    a new machine downloads the language model the first time."""
    redactor = redactor_module.Redactor()
    assert redactor._presidio_available
    return redactor


@pytest.fixture
def with_presidio(presidio, monkeypatch):
    monkeypatch.setattr(redactor_module, "_shared_redactor", presidio)


@pytest.fixture(params=["not installed", "no language model"])
def without_presidio(request, monkeypatch):
    monkeypatch.setattr(redactor_module, "_shared_redactor", None)
    if request.param == "not installed":
        monkeypatch.setitem(sys.modules, "presidio_analyzer", None)
    else:
        def engine():
            raise SystemExit(1)  # what spaCy does when it cannot install the model

        monkeypatch.setattr("presidio_analyzer.AnalyzerEngine", engine)


@pytest.fixture(params=["the button", "the scheduler"])
def sweep(request, network, monkeypatch, tmp_path):
    """Run a sweep from each place that starts one. Returns the article titles shown."""
    found = []

    def pubmed(url):
        """Every search finds one new article: Article 1, Article 2, and so on."""
        if "esearch" in url:
            found.append(str(len(found) + 1))
            return 200, {"esearchresult": {"idlist": found[-1:]}}
        number = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["id"][0]
        return 200, (
            f"<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>{number}</PMID>"
            f"<Article><ArticleTitle>Article {number}</ArticleTitle></Article>"
            f"</MedlineCitation></PubmedArticle></PubmedArticleSet>"
        )

    network.replies[NCBI] = pubmed
    network.replies[GEMINI] = scores({})
    monkeypatch.setenv("MEDPREP_GEMINI_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("MEDPREP_GEMINI_RETRY_BACKOFF_SECONDS", "0")

    def press_the_button(profile):
        monkeypatch.setattr(app_module, "_passphrase", "invented")
        monkeypatch.setattr(app_module, "_demo_mode", False)
        monkeypatch.setattr(
            app_module, "_profile_data", {**profile, "settings": {"gemini_api_key": "invented-key"}}
        )
        response = app_module.app.test_client().post("/api/sweep-now")
        assert response.status_code == 200
        return [alert["title"] for alert in response.get_json()["alerts"]]

    def run_the_scheduler(profile):
        from src.monitoring.scheduler import MonitoringScheduler

        scheduler = MonitoringScheduler(tmp_path, "invented")
        return [a["title"] for a in scheduler.sweep_pubmed(profile, gemini_api_key="invented-key")]

    return press_the_button if request.param == "the button" else run_the_scheduler


def gemini_says(text: str) -> tuple:
    content = {"role": "model", "parts": [{"text": text}]}
    return 200, {"candidates": [{"content": content, "finishReason": "STOP"}]}


def scores(by_index: dict) -> tuple:
    return gemini_says(json.dumps([{"index": i, "score": s} for i, s in by_index.items()]))


# People type into all of these, and records are copied into them.
PROFILE = {
    "clinical_timeline": {
        "diagnoses": [
            {"name": "Hashimoto thyroiditis, followed by Dr. Alan Whitcombe", "status": "Active"},
        ],
        "medications": [
            {"name": "Levothyroxine", "status": "active"},
            {"name": "Meclizine, prescribed to Margaret Whitcombe, DOB 03/15/1962", "status": "active"},
        ],
        "symptoms": [{
            "symptom_name": "Dizziness since moving to 14 Maple Street, Dunmore, PA 18512",
            "episodes": [{}, {}, {}],
            "counter_definitions": [{"doctor_claim": "stress, says Dr. Renée Muñoz"}],
        }],
        "genetics": [{"gene": "CYP2C19", "variant": "*2/*2", "phenotype": "Poor metabolizer"}],
    },
}
WHO_AND_WHERE = [
    "Whitcombe", "Margaret", "Alan", "Muñoz", "Renée", "03/15/1962", "Maple", "Dunmore", "18512",
]
THREE_ARTICLES = {
    "clinical_timeline": {
        "diagnoses": [
            {"name": name, "status": "Active"} for name in ("Hypertension", "Asthma", "Gout")
        ],
    },
}


def test_sweep_tells_gemini_what_is_wrong_but_not_who_or_where(sweep, network, with_presidio):
    sweep(PROFILE)

    [request] = network.sent_to(GEMINI)
    assert [secret for secret in WHO_AND_WHERE if secret in request.text] == []
    for fact in ("Hashimoto thyroiditis", "Levothyroxine", "Meclizine", "Dizziness", "stress",
                 "CYP2C19", "Poor metabolizer", "Article 1"):
        assert fact in request.text


def test_sweep_uses_the_projects_gemini_model_and_keeps_the_key_out_of_the_address(
    sweep, network, with_presidio
):
    sweep(THREE_ARTICLES)

    assert [request.url for request in network.sent_to(GEMINI)] == [
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent"
    ]


def test_sweep_without_presidio_sends_gemini_nothing_and_shows_every_article(
    sweep, network, without_presidio
):
    assert sweep(THREE_ARTICLES) == ["Article 1", "Article 2", "Article 3"]
    assert network.sent_to(GEMINI) == []


@pytest.mark.parametrize("reply", [
    pytest.param((503, {"error": {"message": "overloaded"}}), id="service down"),
    pytest.param(gemini_says("Sorry, I can't score these."), id="not a list of scores"),
    pytest.param(gemini_says('[{"index": 0, "sco'), id="cut short"),
    pytest.param((200, {"candidates": []}), id="empty"),
])
def test_sweep_shows_every_article_when_scoring_fails(sweep, network, with_presidio, reply):
    network.replies[GEMINI] = reply

    assert sweep(THREE_ARTICLES) == ["Article 1", "Article 2", "Article 3"]


class Clock:
    """Time that only passes when somebody waits."""

    def __init__(self):
        self.now = 0  # The real clock's fractions can turn 60 seconds into 60.00000000000006

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.mark.parametrize("first_error_after, tries", [
    pytest.param(None, 1, id="no answer at all"),
    pytest.param(30, 2, id="an error after 30 seconds, then no answer"),
    pytest.param(55, 1, id="an error with 5 seconds left"),
])
def test_sweep_gives_up_on_gemini_within_a_minute(
    sweep, network, with_presidio, monkeypatch, first_error_after, tries
):
    """Someone is waiting at the button. Without a limit the shared client waits for ever."""
    clock = Clock()
    monkeypatch.setattr(gemini_config, "time", clock)
    monkeypatch.setattr(gemini_config, "_LAST_REQUEST_AT", 0.0)

    def reply(url):
        if first_error_after and len(network.sent_to(GEMINI)) == 1:
            clock.sleep(first_error_after)
            return 503, {"error": {"message": "overloaded"}}
        clock.sleep(network.requests[-1].seconds_allowed or float("inf"))
        raise TimeoutError("no answer")

    network.replies[GEMINI] = reply

    assert sweep(THREE_ARTICLES) == ["Article 1", "Article 2", "Article 3"]
    assert len(network.sent_to(GEMINI)) == tries
    assert clock.now <= 60


@pytest.fixture
def analysis_answered(sweep, network):
    """An analysis is waiting for Gemini until this event is set. Calls to Gemini take turns."""
    asked, answered = threading.Event(), threading.Event()

    def reply(url):
        if threading.current_thread() is analysis:
            asked.set()
            answered.wait(3)
        return scores({0: 0.2, 1: 0.6, 2: 0.9})

    def analyze():
        gemini_config.generate_content(
            gemini_config.create_client("invented-key"), "an analysis",
            temperature=0.1, max_output_tokens=10,
        )

    network.replies[GEMINI] = reply
    analysis = threading.Thread(target=analyze)
    analysis.start()
    assert asked.wait(3)
    yield answered
    answered.set()
    analysis.join()


def test_sweep_does_not_hang_behind_an_analysis(
    sweep, network, with_presidio, analysis_answered, monkeypatch
):
    limit = gemini_config.SHORTEST_ATTEMPT_SECONDS + 0.2
    monkeypatch.setattr(pubmed_monitor, "SCORING_SECONDS", limit)

    assert sweep(THREE_ARTICLES) == ["Article 1", "Article 2", "Article 3"]
    assert len(network.sent_to(GEMINI)) == 1  # only the analysis


def test_sweep_takes_its_turn_after_an_analysis(sweep, with_presidio, analysis_answered):
    threading.Timer(0.3, analysis_answered.set).start()

    assert sweep(THREE_ARTICLES) == ["Article 3", "Article 2"]


def test_sweep_still_drops_poor_matches_and_puts_the_best_first(sweep, network, with_presidio):
    network.replies[GEMINI] = scores({0: 0.2, 1: 0.6, 2: 0.9})

    assert sweep(THREE_ARTICLES) == ["Article 3", "Article 2"]


def test_sweep_keeps_an_article_when_gemini_could_not_see_why_it_matters(
    sweep, network, with_presidio
):
    """The redactor takes some drug names for people's names, rivaroxaban among them.
    Gemini then sees no reason for that article, and a low score must not hide it."""
    network.replies[GEMINI] = scores({0: 0.1, 1: 0.1, 2: 0.9})

    assert sweep({"clinical_timeline": {"diagnoses": [
        {"name": "Hypertension", "status": "Active"},
        {"name": "Gout, followed by Dr. Alan Whitcombe", "status": "Active"},
        {"name": "Asthma", "status": "Active"},
    ]}}) == ["Article 3", "Article 2"]


# ── The location typed in Settings ──────────────────────────


GEOCODERS = ["nominatim_geocoder", "census_geocoder"]
DUNMORE = [{
    "lat": "41.4198", "lon": "-75.6324",
    "display_name": "Dunmore, Lackawanna County, Pennsylvania, United States",
    "address": {"town": "Dunmore", "county": "Lackawanna County", "state": "Pennsylvania"},
}]


@pytest.fixture
def look_up(network, tmp_path):
    """Look a typed location up. Returns what each service was asked for.

    OpenStreetMap finds nothing, so the Census Bureau is asked for the text too.
    """
    network.replies[OPENSTREETMAP] = 200, []
    network.replies[CENSUS] = 200, {}

    def look_up(typed: str) -> dict:
        network.requests.clear()
        EnvironmentalDataSync(tmp_path).sync_profile(
            {"demographics": {"location": typed}}, source_ids=GEOCODERS
        )
        asked = {}
        for host, name in ((OPENSTREETMAP, "q"), (CENSUS, "address")):
            for request in network.sent_to(host):
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.url).query)
                asked[host] = query[name][0]
        return asked

    return look_up


@pytest.mark.parametrize("typed, sent", [
    # What the field asks for
    ("Maricopa County, AZ", "Maricopa County, AZ"),
    ("Dunmore, PA", "Dunmore, PA"),
    ("Arizona", "Arizona"),
    # A whole address, however it is typed
    ("14 Maple Street, Dunmore, PA 18512", "Dunmore, PA"),
    ("14 Maple Street, Apt 3, Dunmore, PA 18512-4417", "Dunmore, PA"),
    ("14 Maple Street, Dunmore PA", "Dunmore, PA"),
    ("14 maple st, dunmore, pa, 18512", "dunmore, PA"),
    ("Maple Street, Dunmore, PA", "Dunmore, PA"),
    ("P.O. Box 118, Dunmore, PA 18512", "Dunmore, PA"),
    ("14 Maple Street\nDunmore, PA 18512", "Dunmore, PA"),
    ("Margaret Whitcombe, 14 Maple Street, Dunmore, PA 18512", "Dunmore, PA"),
    # Other ways to write a town or county and its state
    ("Dunmore, PA 18512", "Dunmore, PA"),
    ("Dunmore, PA, 18512, USA", "Dunmore, PA"),
    ("dunmore pa 18512", "dunmore, PA"),
    ("Dunmore, Pa.", "Dunmore, PA"),
    ("Dunmore, Pennsylvania, United States", "Dunmore, PA"),
    ("Dunmore, Lackawanna County, PA", "Lackawanna County, PA"),
    ("Charleston, West Virginia", "Charleston, WV"),
    ("Kansas City Kansas", "Kansas City, KS"),
    ("New York, New York", "New York, NY"),
    ("Washington, D.C.", "Washington, DC"),
    ("Hartford CT", "Hartford, CT"),
    ("Hartford, Ct", "Hartford, CT"),
    ("Denver, Co", "Denver, CO"),
    ("San Juan, PR 00926", "San Juan, PR"),
    # Real places that look like a street or a box
    ("Lane County, OR", "Lane County, OR"),
    ("Pike Road, AL", "Pike Road, AL"),
    ("Willow Street, PA", "Willow Street, PA"),
    ("Birch Run, MI", "Birch Run, MI"),
    ("Loop, TX", "Loop, TX"),
    ("Box Elder County, UT", "Box Elder County, UT"),
    ("Federal Way, WA", "Federal Way, WA"),
    ("Temple Terrace, FL", "Temple Terrace, FL"),
    ("St. Louis County, MO", "St. Louis County, MO"),
    ("Port St. Lucie, FL", "Port St. Lucie, FL"),
    ("Sault Ste. Marie, MI", "Sault Ste. Marie, MI"),
    ("Ste. Genevieve County, MO", "Ste. Genevieve County, MO"),
    ("N. Little Rock, AR", "N. Little Rock, AR"),
    ("Appomattox Court House, VA", "Appomattox Court House, VA"),
    # Real places with more than plain letters
    ("Coeur d'Alene, ID", "Coeur d'Alene, ID"),
    ("Prince George’s County, MD", "Prince George’s County, MD"),
    ("Winston-Salem, NC", "Winston-Salem, NC"),
    ("Doña Ana County, NM", "Doña Ana County, NM"),
    ("St. John the Baptist Parish, LA", "St. John the Baptist Parish, LA"),
])
def test_only_the_county_or_town_and_state_are_looked_up(look_up, typed, sent):
    assert look_up(typed) == {OPENSTREETMAP: sent, CENSUS: sent}


@pytest.mark.parametrize("typed, sent", [
    ("Charleston, W. Virginia", "Charleston, WV"),
    ("Charleston W Virginia", "Charleston, WV"),
    ("Charleston, W.Va.", "Charleston, WV"),
    ("Charleston W. Va. 25301", "Charleston, WV"),
    ("Charleston, W Va", "Charleston, WV"),
    ("Charleston WVa", "Charleston, WV"),
    ("St. Thomas, U.S. Virgin Islands", "St. Thomas, VI"),
    ("St. Thomas, US Virgin Islands", "St. Thomas, VI"),
])
def test_a_state_is_not_mistaken_for_another(look_up, typed, sent):
    """West Virginia was read as a place called W in Virginia."""
    assert look_up(typed) == {OPENSTREETMAP: sent, CENSUS: sent}


@pytest.mark.parametrize("typed", [
    # The street and the town can't be told apart
    "14 Maple Street Dunmore PA 18512",
    "14 Maple Street Dunmore, PA 18512",
    "14 Maple Dunmore, PA",
    "Maple St Dunmore, PA",
    "PO Box 118 Dunmore, PA 18512",
    "Apt B Dunmore, PA",
    "14 Maple Street, B Dunmore, PA 18512",
    "Fox Run Dunmore, PA",
    # No town
    "14 Maple Street, PA 18512",
    "Maple Street, PA",
    "Maple Terrace, PA",
    "Broadway, NY",
    "Pike Road, OH",
    "Apt B, PA",
    "14 Maple Street, Dunmore, B, PA 18512",
    "14 Maple Street, Dunmore, E, PA 18512",
    "PA 18512",
    # No state
    "18512",
    "14 Maple Street",
    "14 Maple Street, Dunmore",
    "Dunmore",
    # A court, a county, a mountain and a floor, not the states Ct, Co, Mt and Fl
    "Oak Ct",
    "Maricopa Co.",
    "Stone Mt",
    "14 Maple Street, Dunmore, Second Fl",
    # Not a place name
    "Dunmore, c/o Alan Whitcombe, PA",
    "the yellow house behind the old mill in Dunmore, PA",
])
def test_nothing_is_looked_up_when_only_an_address_is_left(look_up, typed):
    assert look_up(typed) == {}


STREETS = """
    Street Str St Avenue Aven Ave Av Road Rd Drive Dr Boulevard Blvd Lane Ln Court Ct Place Pl
    Plaza Plz Terrace Terr Ter Circle Cir Square Sq Parkway Pkway Pkwy Pky Highway Hiway Hwy
    Freeway Frwy Fwy Expressway Expy Turnpike Tpke Tpk Causeway Cswy Bypass Byp Interstate
    Route Rte Rt RR Trail Trl Crescent Cres Crossing Xing Alley Aly Pike Way Broadway Loop Row
    Walk Path Pass Cove Trace Mews Hollow Landing Run Spur Calle Avenida Carretera
""".split()
UNITS = """
    Apartment Apartments Apt Apts Unit Suite Ste Room Rm Floor Fl Building Bldg Lot Trailer
    Trlr Space Spc Basement Bsmt Penthouse Lobby Hangar Office Ofc Rear Upstairs Downstairs
    Box Drawer
""".split()


def test_no_kind_of_street_or_unit_is_taken_for_part_of_the_town(look_up):
    typed = [f"Maple {street} Dunmore, PA" for street in STREETS]
    # E can be a direction (E. Dunmore), so here only the word gives the unit away
    typed += [f"14 Maple Street, {unit} E Dunmore, PA 18512" for unit in UNITS]
    typed += [f"14 Maple Street, Dunmore, {unit} E, PA 18512" for unit in UNITS]

    assert [text for text in typed if look_up(text)] == []


def test_real_towns_are_not_taken_for_streets():
    """Every street word added to the rule can shut out a real town, so try them all."""
    from src.analysis.environmental_sync import STATES_AND_TERRITORIES, public_area

    geodata = pytest.importorskip("phonenumbers.geodata")  # comes with Presidio
    towns = {
        name for prefix, names in geodata.GEOCODE_DATA.items() if prefix.startswith("1")
        for name in [names.get("en", "")]
        if name.count(",") == 1 and name.rpartition(", ")[2] in STATES_AND_TERRITORIES.values()
    }

    refused = sorted(town for town in towns if public_area(town) != town)

    assert len(towns) > 9000
    assert len(refused) < 10, refused


FULL_ADDRESS = "Margaret Whitcombe, 14 Maple Street, Apt 3, Dunmore, PA 18512"


@pytest.fixture
def press_sync_data(network, monkeypatch, tmp_path):
    """Press "Sync Data" with this location saved in Settings."""
    vault = EncryptedVault(tmp_path, "invented")
    vault.save_api_keys({"nws_contact": "margaret.whitcombe@example.com"})
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "_passphrase", "invented")
    monkeypatch.setattr(app_module, "_demo_mode", False)

    def press(typed: str) -> dict:
        monkeypatch.setattr(app_module, "_profile_data", {"demographics": {"location": typed}})
        response = app_module.app.test_client().post("/api/environmental/sync", json={})
        assert response.status_code == 200
        return response.get_json()

    return press


def saved_files_holding(folder, secrets) -> list:
    return [
        path.relative_to(folder).as_posix() for path in sorted(folder.rglob("*"))
        if path.is_file() and any(s.lower() in path.read_text().lower() for s in secrets)
    ]


@pytest.mark.parametrize("found", [DUNMORE, []], ids=["found", "not found"])
def test_a_full_address_is_neither_sent_nor_saved(press_sync_data, network, tmp_path, found):
    network.replies[OPENSTREETMAP] = 200, found
    network.replies[CENSUS] = 200, {"result": {"geographies": {
        "Counties": [{"NAME": "Lackawanna County", "GEOID": "42069"}],
    }}}
    secrets = ["Whitcombe", "Margaret", "Maple", "14 ", "Apt 3", "18512"]

    result = press_sync_data(FULL_ADDRESS)

    assert network.sent_to(OPENSTREETMAP) and network.sent_to(CENSUS)
    # The weather service asks for a contact, and Settings says it gets this one
    others = [r for r in network.requests if r not in network.sent_to(WEATHER)]
    assert [r.text for r in others if any(s.lower() in r.text.lower() for s in secrets)] == []
    assert result["location"] == "Dunmore, PA"
    assert saved_files_holding(tmp_path / "environmental", secrets) == []


def test_a_location_with_nothing_safe_in_it_is_skipped_with_a_reason(
    press_sync_data, network, tmp_path
):
    result = press_sync_data("14 Maple Street Dunmore PA 18512")

    reason = (
        "Your location was not looked up. To protect your privacy, only a county or town and its "
        "state are ever sent. In Settings, type it like this: Maricopa County, AZ"
    )
    assert result["message"] == reason
    assert [(r["source_id"], r["status"], r["message"]) for r in result["results"][:2]] == [
        ("nominatim_geocoder", "skipped", reason), ("census_geocoder", "skipped", reason),
    ]
    assert network.sent_to(OPENSTREETMAP) == network.sent_to(CENSUS) == []
    assert saved_files_holding(tmp_path / "environmental", ["Maple", "18512"]) == []


@pytest.mark.parametrize("typed", [
    pytest.param("14 Maple Street, Dunmore, PA 18512", id="same address"),
    pytest.param("14 Maple Street Dunmore PA 18512", id="nothing safe to send"),
    pytest.param("", id="no location"),
])
def test_the_exact_spot_saved_by_an_older_version_is_never_sent(network, tmp_path, typed):
    """An address looked up before this rule left the coordinates of the house on disk."""
    folder = tmp_path / "environmental" / "normalized" / "census_geocoder"
    folder.mkdir(parents=True)
    (folder / "location_context.json").write_text(json.dumps({
        "original_location": typed or "14 Maple Street, Dunmore, PA 18512",
        "latitude": 41.4198765, "longitude": -75.6324321, "state_abbr": "PA",
    }))
    network.replies[OPENSTREETMAP] = 200, []
    network.replies[CENSUS] = network.replies[WEATHER] = 200, {}

    EnvironmentalDataSync(tmp_path).sync_profile(
        {"demographics": {"location": typed}}, source_ids=[*GEOCODERS, "nws"]
    )

    assert [r.url for r in network.requests if "41.4198765" in r.url] == []


def test_the_last_town_is_not_used_in_place_of_a_location_that_was_refused(network, tmp_path):
    network.replies[OPENSTREETMAP] = 200, DUNMORE
    network.replies[WEATHER] = 200, {}
    sources = ["nominatim_geocoder", "nws"]
    EnvironmentalDataSync(tmp_path).sync_profile(
        {"demographics": {"location": "Dunmore, PA"}}, source_ids=sources
    )
    assert network.sent_to(WEATHER)
    network.requests.clear()

    moved = {"demographics": {"location": "9 Elm Road Scranton PA 18503"}}
    EnvironmentalDataSync(tmp_path).sync_profile(moved, source_ids=sources, force=True)

    assert network.requests == []


def test_a_county_and_state_are_looked_up_as_before(press_sync_data, network, tmp_path):
    network.replies[OPENSTREETMAP] = 200, [{
        "lat": "33.3484", "lon": "-112.4910",
        "display_name": "Maricopa County, Arizona, United States",
        "address": {"county": "Maricopa County", "state": "Arizona"},
    }]
    network.replies[CENSUS] = 200, {"result": {"geographies": {
        "Counties": [{"NAME": "Maricopa County", "GEOID": "04013"}],
        "Census Tracts": [{"GEOID": "04013723308"}],
        "States": [{"NAME": "Arizona", "STUSAB": "AZ"}],
    }}}

    result = press_sync_data("Maricopa County, AZ")

    assert [r.url for r in network.sent_to(OPENSTREETMAP) + network.sent_to(CENSUS)] == [
        "https://nominatim.openstreetmap.org/search"
        "?q=Maricopa+County%2C+AZ&format=jsonv2&limit=1&addressdetails=1",
        "https://geocoding.geo.census.gov/geocoder/geographies/coordinates"
        "?x=-112.491&y=33.3484&benchmark=Public_AR_Current&vintage=Current_Current&format=json",
    ]
    assert result["location_context"] == {
        "original_location": "Maricopa County, AZ",
        "matched_address": "Maricopa County, Arizona, United States",
        "latitude": 33.3484, "longitude": -112.491,
        "county_name": "Maricopa County", "county_fips": "04013", "tract_geoid": "04013723308",
        "state_name": "Arizona", "state_abbr": "AZ",
    }
    assert not result.get("message")

    press_sync_data("Maricopa County, AZ")
    assert len(network.sent_to(OPENSTREETMAP)) == len(network.sent_to(CENSUS)) == 1  # saved copy reused


@pytest.mark.parametrize("message, shown", [
    ("Your location was not looked up.", "Your location was not looked up."),
    ("", "Last sync: Dec 22, 2026"),
])
def test_the_page_says_why_nothing_was_looked_up(message, shown):
    """Reloading the page data after a sync rewrites the status line, which hid the reason."""
    if not shutil.which("node"):
        pytest.skip("Node unavailable")
    app_js = Path(__file__).parents[1] / "src" / "ui" / "static" / "app.js"
    replies = {
        "/api/environmental/sync": {"message": message, "summary": {"skipped": 2}, "results": []},
        "/api/environmental": {"sync_settings": {"last_run_at": "2026-12-22T12:00:00"}, "risks": []},
    }
    script = f"""
        const vm = require('vm'), fs = require('fs');
        const element = () => ({{ style: {{}}, appendChild() {{}}, addEventListener() {{}} }});
        const page = {{}};
        const context = vm.createContext({{
            console, setTimeout, clearTimeout, window: {{ addEventListener() {{}} }},
            document: {{
                addEventListener() {{}}, createElement: element,
                getElementById: (id) => page[id] = page[id] || element(),
            }},
        }});
        vm.runInContext(fs.readFileSync({json.dumps(str(app_js))}, 'utf8'), context);
        const replies = {json.dumps(replies)};
        context.api = async (path) => replies[path];
        vm.runInContext('App.syncEnvironmentalData()', context).then(
            () => process.stdout.write(JSON.stringify(page['env-sync-status'])));
    """
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)

    status = json.loads(done.stdout)
    assert (status["textContent"], status["style"]["display"]) == (shown, "block")
