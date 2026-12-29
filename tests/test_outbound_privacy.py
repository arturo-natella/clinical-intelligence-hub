"""
What goes to outside services must not say who the person is or where they live.
"Sweep Now" on the Alerts page asks PubMed and Gemini, the daily check asks six
services, "Sync Data" looks up the location typed in Settings, and the analysis asks
Gemini.

Every name, address and number in this file is invented.
"""

import calendar
import importlib.util
import io
import json
import logging
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pytest

import src.analysis.gemini_config as gemini_config
import src.monitoring.api_monitors.pubmed_monitor as pubmed_monitor
import src.privacy.redactor as redactor_module
import src.ui.app as app_module
from src.analysis.environmental_sync import EnvironmentalDataSync
from src.database import Database
from src.encryption import EncryptedVault
from src.models import Diagnosis, GeneticVariant, Medication, PatientProfile
from src.monitoring import scheduler
from src.monitoring.api_monitors.clinical_trials_monitor import ClinicalTrialsMonitor
from src.monitoring.api_monitors.clinvar_monitor import ClinVarMonitor
from src.monitoring.api_monitors.openfda_monitor import OpenFDAMonitor
from src.monitoring.api_monitors.pharmgkb_monitor import PharmGKBMonitor
from src.monitoring.api_monitors.rxnorm_monitor import RxNormMonitor
from src.ui.pipeline import Pipeline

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


# ── The page ────────────────────────────────────────────────


def run_page(action: str, replies: dict) -> dict:
    """Run one of the page's own functions. Returns what it changed, by element id."""
    if not shutil.which("node"):
        pytest.skip("Node unavailable")
    static = Path(__file__).parents[1] / "src" / "ui" / "static"
    # In the order index.html loads them: app.js reads dates with the helpers of dates.js.
    scripts = [str(static / "js" / "dates.js"), str(static / "app.js")]
    script = f"""
        const vm = require('vm'), fs = require('fs');
        const element = () => ({{
            style: {{}}, textContent: '', appendChild() {{}}, addEventListener() {{}},
            get innerHTML() {{ return this.html ?? this.textContent.replace(/</g, '&lt;'); }},
            set innerHTML(html) {{ this.html = html; }},
        }});
        const page = {{}};
        const context = vm.createContext({{
            console, setTimeout, clearTimeout, performance, window: {{ addEventListener() {{}} }},
            document: {{
                addEventListener() {{}}, createElement: element,
                getElementById: (id) => page[id] = page[id] || element(),
            }},
        }});
        {json.dumps(scripts)}.forEach((file) => vm.runInContext(fs.readFileSync(file, 'utf8'), context));
        const replies = {json.dumps(replies)};
        context.api = async (path) => replies[path];
        vm.runInContext({json.dumps(action)}, context).then(
            () => process.stdout.write(JSON.stringify(page)));
    """
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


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


@pytest.fixture
def press_sweep_now(network, monkeypatch):
    def press_sweep_now(profile) -> dict:
        monkeypatch.setattr(app_module, "_passphrase", "invented")
        monkeypatch.setattr(app_module, "_demo_mode", False)
        monkeypatch.setattr(
            app_module, "_profile_data", {**profile, "settings": {"gemini_api_key": "invented-key"}}
        )
        response = app_module.app.test_client().post("/api/sweep-now")
        assert response.status_code == 200
        return response.get_json()

    return press_sweep_now


@pytest.fixture
def articles(network, monkeypatch):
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


@pytest.fixture(params=["the button", "the scheduler"])
def sweep(request, articles, press_sweep_now, tmp_path):
    """Run a sweep from each place that starts one. Returns the article titles shown."""
    def press_the_button(profile):
        return [alert["title"] for alert in press_sweep_now(profile)["alerts"]]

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
            {"name": "Levothyroxine (from Dr. Whitcombe)", "status": "active"},
            {"name": "Meclizine, prescribed to Margaret Whitcombe, DOB 03/15/1962", "status": "active"},
        ],
        "symptoms": [{
            "symptom_name": "Dizziness since moving to 14 Maple Street, Dunmore, PA 18512",
            "episodes": [{}, {}, {}],
            "counter_definitions": [{"doctor_claim": "stress, says Dr. Renée Muñoz"}],
        }],
        "genetics": [{
            "gene": "CYP2C19 (Alan Whitcombe)", "variant": "*2/*2, per Dr. Renée Muñoz",
            "phenotype": "Poor metabolizer",
            "clinical_significance": "Actionable",
        }],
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


def as_stored(**timeline) -> PatientProfile:
    page = {"provenance": {"source_file": "invented.pdf"}}
    return PatientProfile.model_validate({"clinical_timeline": {
        kind: [{**entry, **page} for entry in entries] for kind, entries in timeline.items()
    }})


def asked_of_pubmed(network) -> str:
    return "\n".join(request.text for request in network.sent_to(NCBI))


def test_sweep_asks_pubmed_what_is_wrong_but_not_who_or_where(sweep, network, with_presidio):
    sweep(PROFILE)

    asked = asked_of_pubmed(network)
    assert [secret for secret in WHO_AND_WHERE if secret in asked] == []
    for name in ("Hashimoto thyroiditis", "Levothyroxine", "Meclizine", "Dizziness", "stress",
                 "CYP2C19", "*2/*2"):
        assert f'"{name}"[' in asked


def test_the_daily_check_asks_pubmed_what_is_wrong_but_not_who_or_where(network, with_presidio):
    network.replies[NCBI] = 200, {"esearchresult": {"idlist": []}}
    timeline = PROFILE["clinical_timeline"]

    pubmed_monitor.PubMedMonitor().check(as_stored(
        **{kind: timeline[kind] for kind in ("diagnoses", "medications", "genetics")}
    ))

    asked = asked_of_pubmed(network)
    assert [secret for secret in WHO_AND_WHERE if secret in asked] == []
    for name in ("Hashimoto thyroiditis", "Levothyroxine", "Meclizine", "CYP2C19"):
        assert f'"{name}"[' in asked


def test_without_presidio_pubmed_is_asked_only_about_single_words_and_known_names(
    sweep, network, without_presidio
):
    """Nothing else can tell a person from an illness."""
    timeline = PROFILE["clinical_timeline"]
    known = {"name": "Atrial fibrillation, seen by Dr. Alan Whitcombe", "status": "Active"}

    sweep({"clinical_timeline": {**timeline, "diagnoses": [*timeline["diagnoses"], known]}})

    asked = asked_of_pubmed(network)
    assert [secret for secret in WHO_AND_WHERE if secret in asked] == []
    for name in ("Levothyroxine", "CYP2C19", "Atrial fibrillation"):
        assert f'"{name}"[' in asked
    assert "Hashimoto" not in asked


def test_sweep_tries_once_to_start_the_redactor(sweep, monkeypatch):
    """Without the language model every try is a download that fails, and someone is waiting."""
    tries = []

    def engine():
        tries.append(1)
        raise SystemExit(1)

    monkeypatch.setattr(redactor_module, "_shared_redactor", None)
    monkeypatch.setattr("presidio_analyzer.AnalyzerEngine", engine)

    sweep(PROFILE)

    assert len(tries) == 1


@pytest.fixture
def searched(network, with_presidio):
    """What PubMed is asked about when this is typed as a diagnosis. None if it isn't asked."""
    network.replies[NCBI] = 200, {"esearchresult": {"idlist": []}}

    def searched(typed: str) -> str | None:
        network.requests.clear()
        pubmed_monitor.PubMedMonitor().check_from_dict(
            {"clinical_timeline": {"diagnoses": [{"name": typed, "status": "Active"}]}}
        )
        if not network.requests:
            return None
        [request] = network.sent_to(NCBI)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.url).query)["term"][0]
        return re.match(r'"(.*?)"\[MeSH Terms\]', query)[1]

    return searched


@pytest.mark.parametrize("name", [
    "Essential hypertension", "Type 2 diabetes mellitus with hyperglycemia", "Crohn's disease",
    "Diabetes mellitus, type 2", "Sensitivity to light", "Pain at rest", "Pain At Rest",
    "Hospital-acquired pneumonia", "Newly diagnosed type 2 diabetes", "Proliferative DR",
    "Vitamin D3 2,000 units", "long COVID", "CHRONIC KIDNEY DISEASE, STAGE 3", "rs1799853",
    "H. Pylori Gastritis", "Tylenol #3", "HLA-B*57:01", "Humalog Mix 75/25", "Timolol 0.5%",
    "Vitamin D 50,000 units weekly", "Symbicort 160-4.5 mcg", "Prolonged PT",
    "Nausea & Vomiting", "Calcium + Vitamin D", "Super B Complex", "Stage 2 decubitus ulcer",
    "Palmar 4th finger nodule", "Mometasone", "Sonata", "Janumet 50-1000",
    "Estradiol 0.0375 patch", "Vitamin D3 2000 IU", "Vitamin C 1000 mg", "Vitamin D 2000 units",
    "Vitamin D3 5000 unit capsule", "Vitamin B12 5000 mcg", "Normal saline 1000 mL",
    "Guillain–Barré Syndrome", "Hepatitis B Virus", "Factor V Leiden", "VITAMIN K ANTAGONIST",
    "Type A Influenza", "Group A Strep", "Protein S Deficiency", "Influenza A Virus",
    "Class I Obesity", "Grade I Diastolic Dysfunction", "Stage I Melanoma",
    # The redactor takes these for a person or a place
    "Rivaroxaban", "Plavix", "Hypercholesterolemia", "COVID-19", "MUTYH",
    "Deep Vein Thrombosis", "Lung carcinoma", "Hep C", "Insulin Lispro", "ferrous sulfate",
    "Amlodipine/Valsartan", "Sacubitril/Valsartan", "BCR/ABL", "Toujeo Max",
    "STATUS POST CHOLECYSTECTOMY",
    # Names turned around, as old problem lists print them
    "Arthritis, rheumatoid", "Cancer, breast", "STENOSIS, SPINAL", "Hernia - inguinal",
    "Vertigo, benign positional", "Prothrombin G20210A", "MTHFR 677C>T", "One A Day",
    "BRCA1 5382insC", "BRCA1 c.68_69delAG", "Factor V Leiden rs6025", "HLA-B*1502", "*5701",
    "Blood in Urine", "Screening for Colorectal Cancer", "LEVOTHYROXINE 50 MCG",
    "Leg cramps at night", "Pain in my left eye", "Carcinoma in situ", "OMEPRAZOLE DR 20 MG",
    # What follows is never part of a person's name
    "Montelukast sodium", "MONTELUKAST 10 MG ORAL TABLET", "Cartia XT", "MUCINEX DM",
    "Humalog KwikPen", "Ventolin HFA 90 mcg", "Losartan Potassium 50 MG Oral Tablet",
    "Advair Diskus", "Trelegy Ellipta", "SPIRIVA RESPIMAT", "Pulmicort Flexhaler",
    "Asmanex Twisthaler", "PROAIR RESPICLICK", "Novolog FlexPen", "Levemir FlexTouch",
    "Albuterol 0.09 MG/ACTUAT Metered Dose Inhaler",
    *(f"Mobic 15 {unit}" for unit in ("g", "IU", "mcg", "mg", "mL", "unit", "units", "%")),
    *(f"Mobic 1.5 mg/{per}" for per in ("actuat", "day", "dose", "hr", "mL")),
    "ALBUTEROL INHALER", "SORE THROAT", "Frozen shoulder", "Polymyalgia rheumatica",
    "Monoclonal gammopathy of undetermined significance", "HALLUX VALGUS", "FLU SHOT", "Prevnar 20",
    "Low vit. D", "Augmentin 875-125", "Pain that may come and go", "polycythemia vera",
    "Graves' disease", "Burkitt's lymphoma", "Fanconi's anemia", "Poor mental health",
    "Children's Tylenol", "rib fracture", "shin splints", "preservision areds 2",
    # A medicine's form in full, and the kind of a condition behind a comma
    "Glipizide extended release", "Glipizide XR 24 hour", "Omeprazole delayed release",
    "Ipratropium bromide nebulizer solution", "Rx Lisinopril 10 mg", "Mallory-Weiss tear",
    "Verapamil SR 240 mg", "Morphine SR", "Narcan Nasal Spray", "Novolog Mix 70/30",
    "Breo Ellipta 100-25", "Qvar RediHaler", "Pepto Bismol", "Telmisartan injection",
    "Leukemia, acute myeloid", "Vancomycin, oral", "Spiriva HandiHaler daily",
    "Morphine, extended release", "Oxycodone, immediate release", "Dexamethasone, ophthalmic",
    "Nitroglycerin, sublingual", "Cardiomyopathy, hypertrophic", "Melanoma, metastatic",
    "Stroke, hemorrhagic", "Cirrhosis, primary biliary", "Colon cancer, stage III",
    "Multiple sclerosis, relapsing-remitting",
    # Two genes that grew together. "BCR" alone is another search
    "BCR::ABL1",
    # Two words of each look like a person to the redactor
    "St. John's Wort", "Von Hippel Lindau syndrome", "Moderna COVID-19 vaccine",
    # The doubt is part of these names, so it is searched with them
    "Family history of breast cancer", "Suspected sleep apnea",
    "Encounter for screening for malignant neoplasm of colon",
])
def test_an_ordinary_name_is_searched_as_typed(searched, name):
    assert searched(name) == name


def test_a_claim_that_was_set_aside_is_not_searched():
    queries = pubmed_monitor.PubMedMonitor()._build_queries_from_dict({"clinical_timeline": {
        "symptoms": [{
            "symptom_name": "Dizziness", "episodes": [{}, {}],
            "counter_definitions": [{"doctor_claim": "stress", "archived": True}],
        }],
    }})

    assert [query for query in queries if "stress" in query["query"]] == []
    assert len(queries) == 1


@pytest.mark.parametrize("entry, sent", [
    (250, "250"),
    ("Gout (\ud83d) flare", "Gout flare"),  # half an emoji
])
def test_an_odd_entry_does_not_stop_the_sweep(searched, entry, sent):
    assert searched(entry) == sent


@pytest.mark.parametrize("pasted", [
    pytest.param("Asthma, " + "Mild Case " * 3000, id="a long side note"),
    pytest.param("mild pain/bad day " * 3000, id="a long name for the redactor"),
])
def test_a_pasted_page_does_not_hold_up_the_sweep(with_presidio, pasted):
    monitor = pubmed_monitor.PubMedMonitor()
    monitor._search_term("two words")  # starts everything that is started once
    start = time.perf_counter()
    monitor._search_term(pasted)

    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("typed, sent", [
    ("Hypertension, followed by Dr. Alan Whitcombe", "Hypertension"),
    ("Hypertension followed by Dr. Alan Whitcombe", "Hypertension"),
    ("Dizziness since moving to 14 Maple Street, Dunmore, PA 18512", "Dizziness"),
    ("stress, says Dr. Renée Muñoz", "stress"),
    ("stress, dr munoz thinks", "stress"),
    # The redactor misses the private part of these
    ("Type 2 diabetes per Joyce Contreras NP", "Type 2 diabetes"),
    ("Asthma born March fifteenth 1962", "Asthma"),
    ("Diabetes mellitus, type 2, DOB March 15, 1962", "Diabetes mellitus, type 2"),
    ("Asthma 3/15/62", "Asthma"),
    ("Asthma 3-15-62", "Asthma"),
    ("Asthma 3 / 14 / 1962", "Asthma"),
    ("tremor dob 9.9.56", "tremor"),
    ("Asthma, SSN 123456789", "Asthma"),
    ("Asthma, member ABC12345678", "Asthma"),
    ("Diabetes H1234-007 plan member 8812", "Diabetes"),
    ("Diabetes XEH482A7139", "Diabetes"),
    ("Hypertension 4829", "Hypertension"),
    ("Hypertension W4829", "Hypertension"),
    ("Hypertension W482913", "Hypertension"),
    ("Asthma patient of Mendez", "Asthma"),
    ("Asthma pt of Mendez", "Asthma"),
    ("Asthma Dr. Graham", "Asthma"),
    ("Asthma w/ Dr. Graham", "Asthma"),
    ("Asthma via Dr Tran", "Asthma"),
    ("asthma patient: opal", "asthma"),
    ("Asthma, monitored by Joyce Contreras NP", "Asthma"),
    ("asthma d.o.b. 15 mar 1962", "asthma"),
    ("Asthma birthday March 15", "Asthma"),
    ("Asthma birthdate 9-Aug-1958", "Asthma"),
    ("Asthma date of birth 15 March 1962", "Asthma"),
    ("Hypertension 14-MAR-1962", "Hypertension"),
    ("Asthma March 14 1962", "Asthma"),
    ("asthma 3rd of may", "asthma"),
    ("Asthma Mar. 14", "Asthma"),
    ("Asthma 14MAR62", "Asthma"),
    ("asthma bday 3/14", "asthma"),
    ("asthma b-day 3/14", "asthma"),
    ("Asthma birth date 9/58", "Asthma"),
    ("Diabetes Medicare 1EG4-TE5-MK73", "Diabetes"),
    ("Diabetes Medicaid ZX 4471 K", "Diabetes"),
    ("Diabetes 1EG4-TE5-MK73", "Diabetes"),
    ("Diabetes 1EG4TE5MK73", "Diabetes"),
    ("Asthma MRN447", "Asthma"),
    ("Asthma SSN ending 6789", "Asthma"),
    *((f"Gout 401{sign}87{sign}2643", "Gout") for sign in "-–‑ ."),
    *((f"Gout, call 215{sign}836{sign}2356", "Gout") for sign in "-–‑ ."),
    ("Asthma 555-0142", "Asthma"),
    ("Asthma 570 555-0142", "Asthma"),
    ("Asthma -- Robert Scott NP", "Asthma"),
    ("Asthma--Robert Scott NP", "Asthma"),
    ("stress from Boyd Steel", "stress"),
    ("Migraine, Cox Medical Center", "Migraine"),
    ("Migraine Cox Medical Center", "Migraine"),
    ("Migraine - Cox Medical Center", "Migraine"),
    ("Migraine; Cox Medical Center", "Migraine"),
    ("Migraine: Cox Medical Center", "Migraine"),
    *((f"Migraine Cox {place}", "Migraine") for place in (
        "Clinic", "Hospital", "School", "Pharmacy", "Family Practice", "Associates", "Institute",
        "University", "Cardiology", "Dermatology", "Neurology", "Oncology", "Radiology", "Urology",
        "County", "Township", "Health", "Medical Group", "Family Medicine", "Internal Medicine",
        "Primary Care", "Urgent Care", "Nursing Home", "Drug Store", "Physicians", "Orthopedics",
        "Pediatrics", "Psychiatry", "Endocrinology", "Gastroenterology", "Hematology",
        "Nephrology", "Ophthalmology", "Pulmonology", "Rheumatology",
    )),
    ("migraine cox urgent care", "migraine"),
    # The condition's own words in front of a clinic stay
    ("Chronic Kidney Disease Cox Clinic", "Chronic Kidney Disease"),
    ("type 2 diabetes cox clinic", "type 2 diabetes"),
    ("Folic Acid Cox Medical Center", "Folic Acid"),
    ("Vitamin D3 Dunmore Regional Hospital", "Vitamin D3"),
    ("Migraine Heart Clinic", "Migraine"),
    ("Migraine / Dr. Alan Whitcombe", "Migraine"),
    ("Lisinopril rx Whitcombe", "Lisinopril"),
    ("Gout (王秀英)", "Gout"),
    ("Factor V Leiden Rx Margaret Whitcombe, warfarin", "Factor V Leiden"),
    ("Migraine Mary Cox Family Practice", "Migraine"),
    ("Migraine/Thomas Clinic", "Migraine"),
    ("Migraine--Thomas Cardiology", "Migraine"),
    ("chest pain cox medical center", "chest pain"),
    # The app's own lists lack these
    ("hashimoto thyroiditis novak medical center", "hashimoto thyroiditis"),
    ("Sialadenitis, Cox Medical Center", "Sialadenitis"),
    ("Meclizine prescribed to George", "Meclizine"),
    ("Meclizine, prescribed by Dr. Cox for vertigo", "Meclizine"),
    ("Hashimoto thyroiditis per Dr Harrison", "Hashimoto thyroiditis"),
    ("Migraine treated at Dunmore Regional Hospital", "Migraine"),
    ("Tremor at Young Elementary School", "Tremor"),
    ("Tremor at Boyd Steel", "Tremor"),
    ("Asthma:Thomas Cardiology", "Asthma"),
    # Side notes, however they are typed
    ("CHEST PAIN AT WORK AT HICKS STEEL", "CHEST PAIN AT WORK"),
    ("tremor in dunmore", "tremor"),
    ("levothyroxine for siobhan", "levothyroxine"),
    ("asthma after leaving dunmore", "asthma"),
    ("asthma because of george", "asthma"),
    ("asthma when tomasz visits", "asthma"),
    ("ASTHMA DR PRICE", "ASTHMA"),
    ("asthma doctor king", "asthma"),
    ("Type 2 diabetes c/o Tomasz Black", "Type 2 diabetes"),
    # After a comma or a dash, only medical words are searched
    ("Migraine, Cox Neurology Associates", "Migraine"),
    ("Migraine, cox neurology", "Migraine"),
    ("Migraine - Boyd Family Medicine", "Migraine"),
    ("Migraine -Margaret Whitcombe", "Migraine"),
    ("Back pain. Hector Field", "Back pain"),
    ("Asthma.Keisha Fox", "Asthma"),
    ("Migraine- Margaret Whitcombe", "Migraine"),
    ("Asthma, Margaret Whitcombe", "Asthma"),
    ("asthma, keisha fox", "asthma"),
    ("ASTHMA, K FOX", "ASTHMA"),
    ("Asthma, date of birth March 15, 1962", "Asthma"),
    ("Asthma, MRN 563 150 557", "Asthma"),
    ("Asthma, policy 88-412-A", "Asthma"),
    ("Asthma, 62", "Asthma"),
    ("Asthma, my 60th", "Asthma"),
    ("Asthma, 14 Maple", "Asthma"),
    ("Hypertension: Opal", "Hypertension"),
    ("Asthma: Opal, diabetes", "Asthma"),
    ("Asthma,14 Maple", "Asthma"),
    ("Asthma, Dunmore PA", "Asthma"),
    ("Asthma, Margaret\u200bWhitcombe", "Asthma"),
    ("Sarcoidosis, works at Rosenthal Foods", "Sarcoidosis"),
    ("T2DM – controlled", "T2DM"),
    ("TIA in 2019", "TIA"),
    ("Arthritis, rheumatoid, Cox Neurology", "Arthritis, rheumatoid"),
    ("Diabetes mellitus, type 2, sees Black", "Diabetes mellitus, type 2"),
    ("Arthritis, rheumatoid since 2019", "Arthritis, rheumatoid"),
    ("Metformin 1,000 mg per day", "Metformin 1,000 mg"),
    ("Migraine, unspecified, not intractable, without status migrainosus", "Migraine"),
    ("Breast cancer, HER2 negative", "Breast cancer"),
    ("Breast cancer, HER2-negative", "Breast cancer"),
    # Brackets hold a remark or a second name
    ("Essential (primary) hypertension", "Essential hypertension"),
    ("Rivaroxaban (Xarelto)", "Rivaroxaban"),
    ("Deep Vein Thrombosis, followed by Dr. Alan Whitcombe", "Deep Vein Thrombosis"),
    ("Migraine (Thomas Cardiology)", "Migraine"),
    ("Migraine [Thomas\nCardiology", "Migraine"),
    ("Essential [primary] hypertension", "Essential hypertension"),
    # Half a phone number is left once the brackets are gone
    ("Asthma, call (570) 555-0142", "Asthma"),
    # A sign next to a name can hide it from the redactor
    ("Asthma_Margaret_Whitcombe", "Asthma"),
    ("Asthma|Carlos Gutierrez", "Asthma"),
    ("Asthma #James Hill", "Asthma"),
    ("Asthma • Priya Nguyen", "Asthma"),
    ('Asthma "Priya Nguyen"', "Asthma"),
    ("HTN 'Kline'", "HTN"),
    ("Asthma **Priya Nguyen**", "Asthma"),
    ("Asthma—Priya Nguyen", "Asthma"),
    ("Asthma\\nMargaret Whitcombe", "Asthma"),
    ("Type 2 diabetes M. Whitcombe", "Type 2 diabetes"),
    ("Asthma M.Whitcombe", "Asthma"),
    ("Type 2 diabetes M Whitcombe", "Type 2 diabetes"),
    ("CHEST PAIN K SMITH", "CHEST PAIN"),
    ("Asthma margaret.whitcombe@example.com", "Asthma"),
    *((f"Migraine mychart.dunmore.{end}", "Migraine") for end in ("edu", "gov", "net", "org")),
    ("asthma facebook.com/keisha.fox.9", "asthma"),
    ("Headache triggered by light", "Headache"),
    # Signs and list numbers around the name
    ("• Gout", "Gout"), ("* Gout", "Gout"), ("1) Gout", "Gout"), ("a) Gout", "Gout"), ("2. Gout", "Gout"),
    ("<b>Gout</b>", "Gout"),
    ('"Bad nerves"', "Bad nerves"), ("Eliquis®", "Eliquis"), ("Gout*", "Gout"),
    ("Type 2\ndiabetes", "Type 2 diabetes"), ("Deep Vein Thrombosis,", "Deep Vein Thrombosis"),
    ("Migraine –", "Migraine"), ("Asthma.", "Asthma"),
    # Other kinds of apostrophe and hyphen
    ("Crohn’s disease", "Crohn's disease"), ("Crohn´s disease", "Crohn's disease"),
    ("Crohn`s disease", "Crohn's disease"), ("Rh− disease", "Rh- disease"),
    *((f"Guillain{hyphen}Barré Syndrome", "Guillain-Barré Syndrome") for hyphen in "‑‐"),
    # A hidden space or hyphen, and an accent stored as a character of its own
    ("Asthma\u200bper\u200bJoyce Contreras NP", "Asthma"),
    ("Hyper\u00adtension", "Hypertension"), ("Sjo\u0308gren's syndrome", "Sjögren's syndrome"),
    # Half an emoji, which cannot be sent at all
    ("Headache \ud83d", "Headache"),
])
def test_a_remark_about_the_person_is_not_searched(searched, typed, sent):
    assert searched(typed) == sent


@pytest.mark.parametrize("month", [
    *calendar.month_name[1:], *calendar.month_abbr[1:], "Sept",
])
def test_no_day_of_the_year_is_searched(searched, month):
    assert searched(f"Asthma {month} 14") == "Asthma"
    assert searched(f"asthma 14{month.lower()}62") == "asthma"


@pytest.mark.parametrize("verb", [
    "diagnosed", "followed", "given", "managed", "ordered", "prescribed", "referred", "seen",
    "started", "taken", "treated", "moved", "told",
])
def test_what_was_done_and_where_is_not_searched(searched, verb):
    for word in ("at", "by", "to"):
        assert searched(f"Migraine {verb} {word} dunmore infirmary") == "Migraine"


@pytest.mark.parametrize("typed", [
    "Margaret Whitcombe",
    "Whitcombe, Margaret",
    # The redactor finds only the first name
    "Hill, Ingrid DOB 3/15/62",
    "Fox, Keisha - Hypertension",
    "Fox, Keisha, hypertension",
    "Simpson, George",
    "FOX, KEISHA M",
    "HYPERTENSION MAY SCOTT",
    # Printed the way scanned pages do, which the redactor often misses
    "FOX, KEISHA",
    "Hypertension FOX, KEISHA",
    "FOX, KEISHA - HYPERTENSION",
    "FOX,PRIYA",
    "Hypertension PRIYA MUÑOZ",
    "Hypertension PRIYA GUTIERREZ",
    "Hypertension PRIYA O'BRIEN",
    "ATRIAL FIBRILLATION MARGARET WHITCOMBE",
    "HYPERTENSION UNDER CARE OF VIKRAM SCOTT",
    # This one it finds only in capitals
    "CHEST PAIN MARGARET",
    "Margaret's asthma",
    "VIKRAM'S ASTHMA",
    "Margaret inhaler",
    "Margaret injection",
    "Margaret nebulizer solution",
    "Dunmore Hospital",
    "Dunmore Regional Hospital - tremor",
    "Whitcombe / Cox Clinic",
    # What comes first may be anything, and it misses these names
    "Scott - Hypertension",
    "Scott: metoprolol 25 mg",
    "Scott, CKD stage 3",
    "Scott, heart failure",
    "Opal - hypertension follow-up",
    "Scott's diabetes checkup",
    "SCOTT'S DIABETES CHECKUP",
    "Opal; hypertension",
    "Scott--hypertension",
    "Opal | Type 2 diabetes",
    "Opal 3/15/62 heart failure, stable",
    "OPAL 3/15/62 HEART FAILURE",
    "Opal MRN 447 - gout",
    "PCP: Kline, HTN visit",
    "PCP: Scott, HTN",
    "Scott, May - asthma",
    "Opal's asthma",
    "Banks' asthma",
    "Diagnosis: Hypertension",
    "Smith-Jones Clinic",
    "Tomasz 62",
    "Asthma Margaret Whitcombe",
    "Meclizine for Margaret Whitcombe",
    # Beside a gene or an abbreviation it misses a name that it knows by itself
    "Factor V Leiden Margaret Whitcombe",
    "HLA-B*57:01 PCP Margaret Whitcombe",
    "type 2 diabetes mellitus cc priya raghunathan",
    "apoe keisha fox",
    "Priya Raghunathan: CYP2C19",
    # And one that is glued on
    "Lisinopril-Margaret Whitcombe",
    "Lisinopril 10 mg-Keisha Fox",
    "BRCA1-Margaret Whitcombe",
    "HLA-B*57:01-Margaret Whitcombe",
    "Gout-14 Maple Street",
    # It reads no other alphabet
    "Gout Ольга Петрова",
    "Gout 王秀英",
    "王秀英",
    "Gout محمد علي",
    # What stands between or inside the words hides these from it
    "Meclizine for <b>Margaret</b> Whitcombe",
    "Asthma & Margaret Whitcombe",
    "ASTHMA/PRIYA NGUYEN",
    "Asthma + Priya Nguyen",
    "Rodriguez (Richard) type 2 diabetes",
    "fox, keisha",
    "fox, oluwaseun",
    "hill, oluwaseun",
    "fox, an",
    "smith-jones, priya",
    "asthma keisha fox",
    "@keishafox asthma",
    "PATIENT: fox, priya",
    "chest pain&beatriz fox",
    "Gout+Yuki McDonald",
    "Meclizine:Priya Nguyen",
    "stress from my wife priya's death",
    "Asthma Kei\u00adsha Fox",
    "Patient: Margaret Whitcombe",
    "Margaret Whitcombe, born March fifteenth 1962",
    "14 Maple Street, Dunmore, PA 18512",
    "M12345678",
])
def test_an_entry_is_left_out_when_the_person_is_part_of_the_name(searched, typed):
    assert searched(typed) is None


@pytest.mark.parametrize("verb", [
    "are", "had", "has", "have", "is", "said", "says", "sees", "thinks", "wants", "was", "were",
])
def test_a_sentence_is_not_searched(searched, verb):
    assert searched(f"Opal {verb} chest pain") is None
    assert searched(f"OPAL {verb.upper()} CHEST PAIN") is None


@pytest.mark.parametrize("relative", [
    "aunt", "brother", "cousin", "dad", "daughter", "father", "grandma", "grandmother",
    "grandpa", "husband", "mom", "mother", "nephew", "niece", "sister", "sisters", "son",
    "stepson", "uncle", "wife",
])
def test_a_condition_of_a_relative_is_not_searched(searched, relative):
    """Without the remark, Gemini would take it for the patient's own."""
    assert searched(f"Breast cancer ({relative})") is None
    assert searched(f"BREAST CANCER ({relative.upper()})") is None
    assert searched(f"{relative} opal breast cancer") is None


@pytest.mark.parametrize("remark", [
    "ruled out", "rule out", "r/o", "possible", "probable", "suspected", "unlikely", "denied",
    "denies", "negative", "neg", "family history", "family hx",
])
def test_a_condition_the_patient_may_not_have_is_not_searched(searched, remark):
    for entry in ("Stroke, {}", "Stroke ({})", "Stroke ({}", "Stroke [{}]", "Stroke - {}", "Stroke – {}"):
        assert searched(entry.format(remark)) is None
    assert searched(f"STROKE, {remark.upper()}") is None


def test_a_common_name_is_never_taken_for_a_medical_word(searched):
    """Some are also a medicine, a condition or an abbreviation on the app's own lists."""
    names = """
        Allegra Bayer Cal Fe Gad Graves Head Ida Mag Tia
        James Robert John Michael David William Richard Joseph Thomas Charles Daniel Mark Paul
        George Edward Frank Raymond Jack Dennis Jerry Henry Walter Harold Carl Arthur Roger Bill
        Mary Patricia Linda Barbara Susan Karen Nancy Betty Margaret Sandra Carol Ruth Sharon Donna
        Anna Ruby Rose Grace Hope Faith Joy Iris Pearl Opal Violet Lily Dawn April May June Amber
        Smith Johnson Williams Brown Jones Garcia Miller Davis Rodriguez Martinez Wilson Moore Lee
        White Harris Clark Lewis Young Walker Hall Allen King Wright Hill Scott Green Baker Adams
        Nelson Carter Mitchell Roberts Turner Phillips Campbell Parker Evans Edwards Collins Stewart
        Morris Rogers Reed Cook Morgan Bell Murphy Bailey Cooper Cox Ward Price Bennett Wood Barnes
        Ross Long Foster Sanders Butler Fisher Stone Rice Black Fox Day Banks Payne Burns Love Short
        Toledo Mobile Reading Flint Bath Phoenix Buffalo Orlando Cleveland Columbus Boston Salem
    """.split()

    assert [name for name in names if searched(f"Asthma, {name}") != "Asthma"] == []


# Each of these could name a person as a part of the condition, medicine or gene itself
LEFT_OUT = {
    "diagnoses": [{"name": "Margaret's asthma", "status": "Active"}],
    "medications": [{"name": "Meclizine for Margaret Whitcombe", "status": "active"}],
    "symptoms": [{"symptom_name": "Margaret's headache", "episodes": [{}, {}]}],
    "genetics": [{"gene": "Alan Whitcombe CYP2C19", "variant": "*2/*2",
                  "clinical_significance": "Actionable"}],
}


def test_no_search_is_made_for_an_entry_that_is_left_out(sweep, network, with_presidio):
    sweep({"clinical_timeline": LEFT_OUT})

    assert network.requests == []


def test_the_daily_check_makes_no_search_for_an_entry_that_is_left_out(network, with_presidio):
    pubmed_monitor.PubMedMonitor().check(as_stored(
        **{kind: LEFT_OUT[kind] for kind in ("diagnoses", "medications", "genetics")}
    ))

    assert network.requests == []


def test_a_claim_or_allele_that_is_left_out_adds_no_search(sweep, network, with_presidio):
    sweep({"clinical_timeline": {
        "symptoms": [{"symptom_name": "Dizziness", "episodes": [{}, {}],
                      "counter_definitions": [{"doctor_claim": "Margaret's nerves"}]}],
        "genetics": [
            {"gene": "CYP2C19", "variant": "*2 like Margaret Whitcombe"},
            {"gene": "HFE", "variant": "C282Y"},  # not an allele, which has a "*"
        ],
    }})

    searches = [request for request in network.sent_to(NCBI) if "esearch" in request.url]
    assert len(searches) == 3


def test_the_button_names_the_entries_it_left_out(press_sweep_now, articles, with_presidio):
    summary = press_sweep_now({"clinical_timeline": {
        "diagnoses": [
            {"name": "Margaret's asthma", "status": "Active"},
            {"name": "Margaret's asthma", "status": "Chronic"},
            {"name": "Gout, followed by Dr. Alan Whitcombe", "status": "Active"},
            {"name": "", "status": "Active"},
            {"name": "M12345678", "status": "Active"},
        ],
        "medications": [{"name": "Meclizine for Margaret Whitcombe", "status": "active"}],
        # Noted once, so it would not have been searched anyway
        "symptoms": [{"symptom_name": "Margaret's headache", "episodes": [{}]}],
    }})["query_summary"]

    assert sorted(summary["not_searched"]) == [
        "M12345678", "Margaret's asthma", "Meclizine for Margaret Whitcombe"
    ]
    assert summary["total_queries"] == 1


def test_the_page_shows_every_entry_as_typed(press_sweep_now, articles, with_presidio):
    """Only what is sent gets shortened: "Breast cancer" is not "Breast cancer (in remission)"."""
    alerts = press_sweep_now(PROFILE)["alerts"]

    reasons = " ".join(alert["relevance"] for alert in alerts)
    for name, typed in {
        "Hashimoto": "Hashimoto thyroiditis, followed by Dr. Alan Whitcombe",
        "Levothyroxine": "Levothyroxine (from Dr. Whitcombe)",
        "Meclizine": "Meclizine, prescribed to Margaret Whitcombe, DOB 03/15/1962",
        "Dizziness": "Dizziness since moving to 14 Maple Street, Dunmore, PA 18512",
        "stress": "stress, says Dr. Renée Muñoz",
        "CYP2C19": "CYP2C19 (Alan Whitcombe)",
        "*2/*2": "*2/*2, per Dr. Renée Muñoz",
    }.items():
        assert reasons.count(name) == reasons.count(typed) > 0


@pytest.fixture
def run_daily_check(articles, tmp_path):
    """Run the daily check. Returns the alerts it saved."""
    from src.monitoring.scheduler import MonitoringScheduler

    def run_daily_check(**timeline) -> list[dict]:
        scheduler = MonitoringScheduler(tmp_path, "invented")
        scheduler._profile = as_stored(**timeline)
        scheduler.run_api_monitors()
        db = Database(tmp_path / "cih.db")
        saved = db.get_unaddressed_alerts()
        db.close()
        return saved

    return run_daily_check


@pytest.fixture
def daily_check(run_daily_check, with_presidio):
    """Run the daily check. Returns the reasons it saved with PubMed's articles."""
    def daily_check(**timeline) -> list:
        saved = run_daily_check(**timeline)
        return sorted(a["relevance_explanation"] for a in saved if a["source"] == "PubMed")

    return daily_check


def test_the_daily_check_keeps_what_it_finds_for_an_entry_with_a_remark(daily_check):
    """It drops an article when the reason doesn't hold the entry as it is stored."""
    assert daily_check(
        diagnoses=[{"name": "Gout (since 2019)", "status": "Active"}],
        medications=[{"name": "Meclizine per Dr. Cox", "status": "active"}],
        genetics=[{"gene": "CYP2C19 (blood test)", "variant": "*2/*2",
                   "phenotype": "Poor metabolizer", "clinical_significance": "Actionable"}],
    ) == [
        "Patient has CYP2C19 (blood test) *2/*2 variant (Poor metabolizer).",
        "Patient has active diagnosis: Gout (since 2019).",
        "Patient is currently taking Meclizine per Dr. Cox.",
    ]


def test_an_entry_that_was_cut_short_does_not_cost_the_daily_check_the_others(daily_check):
    """Half an emoji can't be saved."""
    assert daily_check(diagnoses=[
        {"name": "Gout (\ud83d)", "status": "Active"}, {"name": "Asthma", "status": "Active"},
    ]) == ["Patient has active diagnosis: Asthma."]


def test_the_log_does_not_say_what_was_left_out(sweep, with_presidio, caplog):
    caplog.set_level(logging.DEBUG)

    sweep({"clinical_timeline": {"diagnoses": [
        {"name": "Gout", "status": "Active"}, {"name": "Margaret's asthma", "status": "Active"},
    ]}})

    assert "1 entries not searched" in caplog.text
    assert "Margaret" not in caplog.text


@pytest.mark.parametrize("not_searched, shown", [
    (["Margaret's asthma", "<b>Whitcombe</b>, Margaret"],
     "Found 0 results. Not searched, in case they include a name or address, "
     "or don't apply to you: Margaret's asthma; &lt;b>Whitcombe&lt;/b>, Margaret.</div>"),
    ([], "Found 0 results.</div>"),
    (None, "Found 0 results.</div>"),
])
def test_the_page_names_the_entries_that_were_left_out(not_searched, shown):
    page = run_page("App.sweepNow()", {"/api/sweep-now": {
        "alerts": [], "query_summary": {"total_queries": 1, "not_searched": not_searched},
    }})

    assert shown in page["sweep-status"]["innerHTML"]


@pytest.mark.parametrize("searches, good_news", [(2, True), (0, False)])
def test_the_page_calls_it_good_news_only_after_a_search(searches, good_news):
    page = run_page("App.sweepNow()", {"/api/sweep-now": {
        "alerts": [], "query_summary": {"total_queries": searches, "not_searched": ["Bad nerves"]},
    }})

    assert ("This is good" in page["alerts-list"]["innerHTML"]) is good_news


def test_sweep_tells_gemini_no_remark_that_the_redactor_misses(sweep, network, with_presidio):
    sweep({"clinical_timeline": {
        "diagnoses": [
            {"name": "Type 2 diabetes per Joyce Contreras NP", "status": "Active"},
            {"name": "Hypertension FOX, KEISHA", "status": "Active"},
        ],
        "medications": [{"name": "Metformin, patient of White Family Medicine", "status": "active"}],
        "symptoms": [{"symptom_name": "Tremor treated at Dunmore Regional Hospital",
                      "episodes": [{}, {}]}],
        "genetics": [{"gene": "CYP2C19 (Cox Medical Center)", "variant": "*2/*2"}],
    }})

    [request] = network.sent_to(GEMINI)
    private = ("Joyce", "Contreras", "FOX", "KEISHA", "White Family", "Dunmore", "Cox")
    assert [word for word in private if word in request.text] == []
    for name in ("Type 2 diabetes", "Metformin", "Tremor", "CYP2C19"):
        assert name in request.text


def test_a_name_in_a_genetic_finding_does_not_reach_gemini(sweep, network, with_presidio):
    """This field is not shortened for a search, so only the redactor stands in the way."""
    sweep({"clinical_timeline": {"genetics": [{
        "gene": "CYP2C19", "variant": "*2/*2", "phenotype": "Reduced, says Dr. Alan Whitcombe",
    }]}})

    [request] = network.sent_to(GEMINI)
    assert "Whitcombe" not in request.text
    assert "CYP2C19 (Reduced" in request.text


def test_a_finding_that_looks_like_a_name_stays_in_the_reason_shown(with_presidio):
    """The redactor takes "Poor Metabolizer" for a person, but PubMed is never asked about it."""
    monitor = pubmed_monitor.PubMedMonitor()

    queries = monitor._build_queries_from_dict({"clinical_timeline": {"genetics": [
        {"gene": "CYP2C19", "variant": "*2/*2", "phenotype": "Poor Metabolizer"},
    ]}})

    assert "Poor Metabolizer" in queries[0]["relevance"]
    assert monitor.not_searched == []


def test_sweep_tells_gemini_what_is_wrong_but_not_who_or_where(sweep, network, with_presidio):
    sweep(PROFILE)

    [request] = network.sent_to(GEMINI)
    assert [secret for secret in WHO_AND_WHERE if secret in request.text] == []
    for fact in ("Hashimoto thyroiditis", "Levothyroxine", "Meclizine", "Dizziness", "stress",
                 "CYP2C19", "Poor metabolizer", "Article 1", "Dizziness to stress",
                 "Meclizine for Hashimoto thyroiditis"):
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


def test_a_remark_does_not_save_an_article_from_a_low_score(sweep, network, with_presidio):
    network.replies[GEMINI] = scores({0: 0.1})

    assert sweep({"clinical_timeline": {"diagnoses": [
        {"name": "Gout, followed by Dr. Alan Whitcombe", "status": "Active"},
    ]}}) == []


def test_sweep_keeps_an_article_when_gemini_could_not_see_why_it_matters(
    sweep, network, with_presidio
):
    """The redactor takes some drug names for people's names, rivaroxaban among them.
    Gemini then sees no reason for that article, and a low score must not hide it."""
    network.replies[GEMINI] = scores({0: 0.1, 1: 0.1, 2: 0.9})

    assert sweep({"clinical_timeline": {"medications": [
        {"name": "Metformin", "status": "active"},
        {"name": "Rivaroxaban", "status": "active"},
    ]}}) == ["Article 3", "Article 2"]


# ── The daily check's other lookups ─────────────────────────


# Where each request holds the name that is looked up
LOOKUPS = {
    "openFDA recalls": r'api\.fda\.gov/drug/enforcement\.json\?search=product_description:"(.*?)"&',
    "openFDA reactions": (
        r'api\.fda\.gov/drug/event\.json\?search=patient\.drug\.medicinalproduct:"(.*?)"&'
    ),
    "RxNorm": r"rxnav\.nlm\.nih\.gov/REST/approximateTerm\.json\?\w+=(.*?)&maxEntries",
    "PharmGKB medicines": (
        r"api\.clinpgx\.org/v1/data/guidelineAnnotation\?relatedChemicals\.name=(.*)"
    ),
    "PharmGKB genes": (
        r"api\.clinpgx\.org/v1/data/summaryAnnotation\?view=min&location\.genes\.symbol=(.*)"
    ),
    "ClinVar": r"eutils\.ncbi\.nlm\.nih\.gov/.*/esearch\.fcgi\?db=clinvar&term=(.*?)\[gene\]",
    "ClinicalTrials.gov": r"clinicaltrials\.gov/api/v2/studies\?query\.cond=(.*?)&filter",
}


def lookup_in(url: str) -> tuple:
    """Which lookup a request is, and the name it asks about."""
    readable = urllib.parse.unquote_plus(url)
    for lookup, pattern in LOOKUPS.items():
        if found := re.search(pattern, readable):
            return lookup, found[1]
    return None, None


def looked_up(network) -> dict:
    """The names each service was asked about."""
    names = {lookup: [] for lookup in LOOKUPS}
    for request in network.requests:
        lookup, name = lookup_in(request.url)
        if lookup:
            names[lookup].append(name)
    return names


def every_service_asked(medicine: str, condition: str, gene: str) -> dict:
    return {
        "openFDA recalls": [medicine], "openFDA reactions": [medicine],
        "RxNorm": [medicine],
        "PharmGKB medicines": [medicine.lower()],  # it knows them in small letters only
        "PharmGKB genes": [gene], "ClinVar": [gene],
        "ClinicalTrials.gov": [condition],
    }


@pytest.fixture
def services(network, articles):
    """The daily check's other services. Each knows a name only without a remark."""
    known = ("Meclizine", "meclizine", "Gout", "CYP2C19")
    answers = {
        "openFDA recalls": {"results": [{
            "reason_for_recall": "Invented reason", "classification": "Class II",
            "status": "Ongoing", "report_date": date.today().strftime("%Y%m%d"),
            "product_description": "Invented product",
        }]},
        "openFDA reactions": {"results": [{"term": "NAUSEA", "count": 5000}]},
        "RxNorm": {"approximateGroup": {"candidate": [{"rxcui": "6676", "score": "100"}]}},
        "PharmGKB medicines": {"data": [{"id": "PA1", "name": "Invented", "source": "CPIC"}]},
        "PharmGKB genes": {"data": [{
            "id": 1, "name": "Invented", "relatedChemicals": [{"name": "clopidogrel"}],
        }]},
        "ClinVar": {"esearchresult": {"idlist": ["7"]}},
        "ClinicalTrials.gov": {"studies": [{"protocolSection": {
            "identificationModule": {"briefTitle": "Invented trial", "nctId": "NCT00000000"},
        }}]},
    }
    about_a_number = {  # what comes after a name was found
        "esummary.fcgi?db=clinvar": {"result": {"7": {
            "title": "Invented variant", "clinical_significance": {"description": "Pathogenic"},
        }}},
        "/rxcui/6676/properties.json": {"properties": {"name": "meclizine", "tty": "IN"}},
    }
    pubmed = network.replies[NCBI]

    def reply(url):
        lookup, name = lookup_in(url)
        if name in known:
            return 200, answers[lookup]
        for part, answer in about_a_number.items():
            if part in url:
                return 200, answer
        return pubmed(url) if "db=pubmed" in url else (404, {})

    for host in (
        NCBI, "api.fda.gov", "rxnav.nlm.nih.gov", "clinicaltrials.gov", "api.clinpgx.org"
    ):
        network.replies[host] = reply


def names_anyone(request) -> bool:
    """Also in small letters, as PharmGKB wants its names."""
    return any(who.casefold() in request.text.casefold() for who in WHO_AND_WHERE)


@pytest.mark.parametrize("remark", [
    pytest.param(", prescribed to Margaret Whitcombe", id="the person"),
    pytest.param(", followed by Dr. Alan Whitcombe", id="a doctor"),
    pytest.param(", DOB 03/15/1962", id="a birth date"),
    pytest.param(" since moving to 14 Maple Street, Dunmore, PA 18512", id="an address"),
    pytest.param(" (Dunmore Regional Hospital)", id="a clinic"),
])
def test_the_daily_check_tells_no_service_who_or_where(
    run_daily_check, services, network, with_presidio, remark
):
    run_daily_check(
        medications=[{"name": f"Meclizine{remark}", "status": "active"}],
        diagnoses=[{"name": f"Gout{remark}", "status": "Active"}],
        genetics=[{"gene": f"CYP2C19{remark}"}],
    )

    assert looked_up(network) == every_service_asked("Meclizine", "Gout", "CYP2C19")
    assert [r.url for r in network.requests if names_anyone(r)] == []


@pytest.mark.parametrize("medicine, condition, gene", [
    ("Meclizine", "Gout", "CYP2C19"),
    ("Metformin 500 mg", "Type 2 diabetes mellitus", "HLA-B*57:01"),
    ("Amlodipine/Valsartan", "Crohn's disease", "MTHFR 677C>T"),
    ("Timolol 0.5%", "Nausea & Vomiting", "BRCA1/2"),
    ("Vitamin D3 2,000 units", "Diabetes mellitus, type 2", "Factor V Leiden"),
    ("Calcium + Vitamin D", "Guillain–Barré Syndrome", "APOE ε4"),
    ("Tylenol #3", "COVID-19", "HLA-DQ2/DQ8"),
    # The redactor takes these for people
    ("Rivaroxaban", "Hypercholesterolemia", "MUTYH"),
    ("Montelukast sodium", "Deep Vein Thrombosis", "BCR/ABL"),
])
def test_the_daily_check_looks_up_an_ordinary_name_as_typed(
    run_daily_check, services, network, with_presidio, medicine, condition, gene
):
    run_daily_check(
        medications=[{"name": medicine, "status": "active"}],
        diagnoses=[{"name": condition, "status": "Active"}],
        genetics=[{"gene": gene}],
    )

    assert looked_up(network) == every_service_asked(medicine, condition, gene)


def test_the_daily_check_tells_no_service_what_else_is_stored(
    run_daily_check, services, network, with_presidio
):
    """Who prescribed the medicine, for example, or which lab tested the gene."""
    def filled_in(kind, **entry):
        fields = kind.model_fields.items()
        others = [name for name, field in fields if field.annotation == str | None]
        assert len(others) > 3
        return {**dict.fromkeys(others, "Margaret Whitcombe"), **entry}

    run_daily_check(
        medications=[filled_in(Medication, name="Meclizine", status="active")],
        diagnoses=[filled_in(Diagnosis, name="Gout", status="Active")],
        genetics=[filled_in(GeneticVariant, gene="CYP2C19", clinical_significance="Actionable")],
    )

    assert looked_up(network) == every_service_asked("Meclizine", "Gout", "CYP2C19")
    assert [r.url for r in network.requests if names_anyone(r)] == []


def test_the_daily_check_asks_no_service_about_an_entry_that_is_left_out(
    run_daily_check, services, network, with_presidio
):
    run_daily_check(**{kind: LEFT_OUT[kind] for kind in ("diagnoses", "medications", "genetics")})

    assert network.requests == []


def test_without_presidio_the_daily_check_looks_up_only_single_words_and_known_names(
    run_daily_check, services, network, without_presidio
):
    run_daily_check(
        medications=[{"name": "Levothyroxine per Dr. Alan Whitcombe", "status": "active"}],
        diagnoses=[
            {"name": "Hashimoto thyroiditis", "status": "Active"},  # not on the app's own list
            {"name": "Atrial fibrillation (Dunmore Hospital)", "status": "Active"},
        ],
        genetics=[{"gene": "CYP2C19"}],
    )

    assert looked_up(network) == every_service_asked(
        "Levothyroxine", "Atrial fibrillation", "CYP2C19"
    )


def test_a_monitor_used_by_itself_tells_its_service_no_more(network, services, with_presidio):
    profile = as_stored(
        medications=[*LEFT_OUT["medications"],
                     {"name": "Meclizine per Dr. Alan Whitcombe", "status": "active"}],
        diagnoses=[*LEFT_OUT["diagnoses"],
                   {"name": "Gout per Dr. Alan Whitcombe", "status": "Active"}],
        genetics=[*LEFT_OUT["genetics"], {"gene": "CYP2C19 per Dr. Alan Whitcombe"}],
    )

    for monitor in (OpenFDAMonitor(), RxNormMonitor(), PharmGKBMonitor(), ClinVarMonitor(),
                    ClinicalTrialsMonitor()):
        monitor.check(profile)

    assert looked_up(network) == every_service_asked("Meclizine", "Gout", "CYP2C19")


def test_the_daily_check_keeps_every_alert_about_an_entry_with_a_remark(
    run_daily_check, services, with_presidio
):
    """A service doesn't know the name with the remark. The check drops an alert without it."""
    saved = run_daily_check(
        medications=[{"name": "Meclizine per Dr. Cox", "status": "active"},
                     {"name": "Clopidogrel", "status": "active"}],
        diagnoses=[{"name": "Gout (since 2019)", "status": "Active"}],
        genetics=[{"gene": "CYP2C19 (blood test)", "variant": "*2/*2"}],
    )

    others = [alert for alert in saved if alert["source"] != "PubMed"]
    assert sorted(alert["title"] for alert in others) == [
        "Adverse event signal: Meclizine per Dr. Cox",
        "Clinical trial: Gout (since 2019)",
        "Drug recall: Meclizine per Dr. Cox",
        "PGx guideline: Meclizine per Dr. Cox",
        "PGx update: CYP2C19 (blood test) + clopidogrel",
        "Some sources could not be checked",  # about Clopidogrel
        "Variant update: CYP2C19 (blood test)",
    ]
    for alert in others:
        stored = alert["title"].partition(": ")[2].partition(" + ")[0]
        assert stored in alert["relevance_explanation"]


def test_a_medicine_that_was_cut_short_keeps_its_recall_and_costs_no_other(
    run_daily_check, services, with_presidio
):
    """Half an emoji can't be saved. The first alert that fails stops the saving of the rest."""
    saved = run_daily_check(medications=[
        {"name": "Meclizine (\ud83d)", "status": "active"}, {"name": "Meclizine", "status": "active"},
    ])

    assert sorted(alert["title"] for alert in saved if alert["source"] != "PubMed") == [
        "Adverse event signal: Meclizine", "Adverse event signal: Meclizine ()",
        "Drug recall: Meclizine", "Drug recall: Meclizine ()",
        "PGx guideline: Meclizine", "PGx guideline: Meclizine ()",
    ]


def test_the_daily_check_tries_once_to_start_the_redactor(run_daily_check, services, monkeypatch):
    """Without the language model every try is a download that fails."""
    tries = []

    def engine():
        tries.append(1)
        raise SystemExit(1)

    monkeypatch.setattr(redactor_module, "_shared_redactor", None)
    monkeypatch.setattr("presidio_analyzer.AnalyzerEngine", engine)

    # None of these is on the app's lists, so that every monitor has to ask the redactor
    run_daily_check(
        medications=[{"name": "Inventol Quickmelt", "status": "active"}],
        diagnoses=[{"name": "Hashimoto thyroiditis", "status": "Active"}],
        genetics=[{"gene": "Factor V Leiden"}],
    )

    assert len(tries) == 1


def test_the_daily_check_logs_how_many_entries_it_left_out_but_not_which(
    run_daily_check, services, with_presidio, caplog
):
    caplog.set_level(logging.DEBUG)

    run_daily_check(
        medications=[*LEFT_OUT["medications"], {"name": "Meclizine", "status": "active"}],
        diagnoses=LEFT_OUT["diagnoses"],
    )

    assert "2 entries not looked up" in caplog.text
    assert "Margaret" not in caplog.text


def test_the_alerts_page_names_the_entries_that_the_daily_check_left_out(
    run_daily_check, services, with_presidio, tmp_path, monkeypatch
):
    """A recall for one of these goes unnoticed, so the person has to know."""
    run_daily_check(
        medications=[*LEFT_OUT["medications"], {"name": "Meclizine", "status": "active"}],
        diagnoses=[*LEFT_OUT["diagnoses"], {"name": "Gout", "status": "Active"}],
        genetics=[*LEFT_OUT["genetics"], {"gene": "CYP2C19"}],
    )
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "_passphrase", "invented")
    alerts = app_module.app.test_client().get("/api/alerts").get_json()

    shown = run_page("App.loadAlerts()", {"/api/alerts?profile=": alerts})["alerts-list"]["innerHTML"]

    assert shown.count("INFO</span><strong>Some entries were not checked</strong>") == 1
    assert (
        "The daily check looks up your medicines, conditions and genes online. It left these out, "
        "in case they include a name or address, or don't apply to you: Alan Whitcombe CYP2C19; "
        "Margaret's asthma; Meclizine for Margaret Whitcombe.</div>"
    ) in shown
    assert (
        "Why this matters: The daily check can't tell you about a recall or other news for these. "
        "Your pharmacist or doctor can look them up.</div>"
    ) in shown


@pytest.fixture
def named_as_left_out(run_daily_check, services, with_presidio):
    """Run the daily check on these medicines. Returns the lists of left-out ones it shows."""
    def named_as_left_out(*medicines) -> list[str]:
        saved = run_daily_check(
            medications=[{"name": name, "status": "active"} for name in medicines]
        )
        return [
            alert["description"].partition("don't apply to you: ")[2]
            for alert in saved if alert["source"] == "Daily check"
        ]

    return named_as_left_out


def test_the_list_of_entries_left_out_is_not_repeated_every_day(named_as_left_out):
    first = named_as_left_out("Margaret's pills", "Alan's drops")
    # In another order, as after a new analysis
    second = named_as_left_out("Alan's drops", "Margaret's pills")

    assert first == second == ["Alan's drops; Margaret's pills."]


def test_only_the_last_list_of_entries_left_out_is_shown(named_as_left_out):
    named_as_left_out("Margaret's pills", "Alan's drops")

    assert named_as_left_out("Margaret's pills", "Meclizine") == ["Margaret's pills."]
    assert named_as_left_out("Meclizine") == []
    assert named_as_left_out("Margaret's pills") == ["Margaret's pills."]


def test_a_dismissed_list_of_entries_left_out_comes_back_when_it_changes(
    named_as_left_out, tmp_path
):
    named_as_left_out("Margaret's pills")
    db = Database(tmp_path / "cih.db")
    for alert in db.get_unaddressed_alerts():
        db.mark_alert_addressed(alert["alert_id"])
    db.close()

    assert named_as_left_out("Margaret's pills") == []
    assert named_as_left_out("Margaret's pills", "Alan's drops") == [
        "Alan's drops; Margaret's pills."
    ]


def test_an_entry_that_was_cut_short_is_still_named_as_left_out(named_as_left_out):
    """Half an emoji can't be saved."""
    assert named_as_left_out("Margaret's pills\ud83d", "Alan's drops") == [
        "Alan's drops; Margaret's pills."
    ]


def test_a_list_of_entries_left_out_that_cannot_be_saved_costs_no_alert(
    run_daily_check, services, with_presidio, monkeypatch, caplog
):
    def fail(self, **alert):
        raise ValueError(alert["description"])

    monkeypatch.setattr(Database, "replace_alert", fail)

    saved = run_daily_check(
        medications=[*LEFT_OUT["medications"], {"name": "Meclizine", "status": "active"}],
    )

    assert "Drug recall: Meclizine" in [alert["title"] for alert in saved]
    assert "Failed to store which entries were not looked up" in caplog.text
    assert "Margaret" not in caplog.text


def test_an_entry_that_the_redactor_fails_on_costs_the_daily_check_no_other(
    run_daily_check, services, network, with_presidio, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    redact = redactor_module.redact_for_cloud

    def fail(text, source):
        if "Whitcombe" in text:
            raise ValueError(text)
        return redact(text, source)

    monkeypatch.setattr(redactor_module, "redact_for_cloud", fail)

    run_daily_check(
        medications=[{"name": "Meclizine Whitcombe", "status": "active"},
                     {"name": "Meclizine", "status": "active"}],
        diagnoses=[{"name": "Gout Whitcombe", "status": "Active"},
                   {"name": "Gout", "status": "Active"}],
        genetics=[{"gene": "CYP2C19 Whitcombe"}, {"gene": "CYP2C19"}],
    )

    assert looked_up(network) == every_service_asked("Meclizine", "Gout", "CYP2C19")
    assert "3 entries not looked up" in caplog.text
    assert "Whitcombe" not in caplog.text


def test_the_daily_check_prints_how_many_alerts_it_found_but_names_nobody(
    services, with_presidio, tmp_path, monkeypatch, capsys
):
    """launchd keeps what it prints in a file that "Delete my data" leaves on the Mac."""
    EncryptedVault(tmp_path, "invented").save_profile(as_stored(medications=[
        {"name": "Meclizine, prescribed to Margaret Whitcombe, DOB 03/15/1962", "status": "active"},
    ]).model_dump(mode="json"))
    monkeypatch.setattr(sys, "argv", [
        "scheduler", "--data-dir", str(tmp_path), "--passphrase", "invented",
    ])

    scheduler.main()

    printed = capsys.readouterr().out
    assert "Found 4 relevant alerts" in printed
    assert printed.count("OpenFDA") == 2
    assert [who for who in WHO_AND_WHERE if who in printed] == []


# ── The analysis ────────────────────────────────────────────


def test_the_analysis_prepares_nothing_for_gemini_without_presidio(without_presidio, tmp_path):
    """The rules that are left when Presidio is missing can't find names."""
    pipeline = Pipeline(tmp_path, "invented")
    pipeline._profile = PatientProfile.model_validate({"clinical_timeline": {"diagnoses": [{
        "name": "Hypertension, followed by Dr. Alan Whitcombe",
        "provenance": {"source_file": "invented.pdf"},
    }]}})

    redacted = pipeline._pass_1_5_redaction()

    assert pipeline._redacted_profile_dict is None
    assert redacted is False
    assert not pipeline._local_processing_ready([{}], 1, redacted)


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
    page = run_page("App.syncEnvironmentalData()", {
        "/api/environmental/sync": {"message": message, "summary": {"skipped": 2}, "results": []},
        "/api/environmental": {"sync_settings": {"last_run_at": "2026-12-22T12:00:00"}, "risks": []},
    })

    status = page["env-sync-status"]
    assert (status["textContent"], status["style"]["display"]) == (shown, "block")
