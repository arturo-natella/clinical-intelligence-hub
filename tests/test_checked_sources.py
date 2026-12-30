"""
A source may be shown as evidence only if somebody could check it.

The local model cannot look anything up, so a source it names is only its memory. It may reach
neither the Word report nor the connection map. The sample patient's papers must be real ones.
The patient in the first half is made up, and nothing here touches the network.
"""

import json
import re
import shutil
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace

import docx
import pytest

import src.analysis.deep_insights as deep_insights
import src.analysis.diagnostic_engine.cross_specialty as cross_specialty
import src.ui.app as app_module
from src.analysis.crossdisc_merge import merge_connections
from src.models import LiteratureCitation, PatientProfile
from src.report.builder import ReportBuilder

MAP_JS = Path(__file__).parents[1] / "src/ui/static/js/crossdisc_graph.js"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("these tests stay off the network")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)


# ── What the reader sees ────────────────────────────────────


def report_lines(patient, tmp_path):
    """The lines of the Word report, built the way the app builds it."""
    path = tmp_path / "report.docx"
    profile = PatientProfile.model_validate(app_module._prepare_demo_for_model(patient))
    ReportBuilder().generate(profile, path)
    return [paragraph.text.strip() for paragraph in docx.Document(str(path)).paragraphs]


def under(report, title):
    """The report's lines about one finding, whatever mark stands before its name."""
    start = next(n for n, line in enumerate(report) if line.split(" ", 1)[1:] == [title])
    return report[start:report.index("", start)]


PAGE = r"""
class Element {
    constructor(text = "") { this.own = text; this.children = []; this.style = {}; }
    get firstChild() { return this.children[0]; }
    appendChild(child) { this.children.push(child); return child; }
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); }
    setAttribute() {}
    set textContent(text) { this.own = String(text); this.children = []; }
    get textContent() {
        return [this.own, ...this.children.map((c) => c.textContent)].filter(Boolean).join("\n");
    }
}
const page = new Element();
page.id = "map";
const find = (node, id) => node.id === id ? node : node.children.map((c) => find(c, id)).find(Boolean);
const document = {
    createElement: () => new Element(),
    createTextNode: (text) => new Element(text),
    getElementById: (id) => find(page, id),
};
const fetch = () => new Promise(() => {});
"""


def on_the_map(findings):
    """The words the connection map shows before a click, then for each finding."""
    if not shutil.which("node"):
        pytest.skip("Node unavailable")
    script = PAGE + MAP_JS.read_text() + f"""
function drawLinkMap() {{}}  // js/link_map.js, draws the names and lines
const findings = {json.dumps(findings)};
CrossDiscGraph.render("map", findings);
const shown = {{ "": page.textContent }};
for (const finding of findings) {{
    CrossDiscGraph._showDetail(finding);
    shown[finding.title] = find(page, "crossdisc-detail").textContent;
}}
process.stdout.write(JSON.stringify(shown));
"""
    result = subprocess.run(["node"], input=script, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# ── The local model's suggestions ───────────────────────────

FROM_MEMORY = "KDIGO guideline 2021"
REVIEW = LiteratureCitation(
    title="An Invented Review of Vasculitis", journal="Journal of Examples", year=2020, pubmed_id="1"
)


@pytest.fixture
def local_model(monkeypatch):
    """Suggests two conditions and names a source for both, twice. PubMed has a review on the first."""
    prompts = []

    def answer(prompt, **kwargs):
        prompts.append(prompt)
        return json.dumps([
            {
                "disease": disease, "specialties": ["Rheumatology", "Pulmonology"],
                "evidence": ["Invented condition A", f"{FROM_MEMORY} supports this"],
                "description": "Here's something we found.",
                "sources": [FROM_MEMORY], "evidence_strength": "strong",
            }
            for disease in ("Vasculitis", "Sarcoidosis")
        ])

    pubmed = SimpleNamespace(
        search_cross_disciplinary=lambda condition, specialty: [REVIEW] * (condition == "Vasculitis")
    )
    monkeypatch.setattr(cross_specialty, "call_local_text_model", answer)
    monkeypatch.setattr(cross_specialty.CrossSpecialtyEngine, "_get_pubmed_client", lambda self: pubmed)
    return prompts


def invented_patient(**analysis):
    """Enough findings for the local model to be asked, none of them in the pattern table."""
    names = [f"Invented condition {letter}" for letter in "ABCDE"]
    return {
        "clinical_timeline": {"diagnoses": [{"name": name, "status": "Active"} for name in names]},
        "analysis": analysis,
    }


@pytest.fixture
def shown(local_model, tmp_path):
    patient = invented_patient()
    found, _ = deep_insights.compute_deep_insight(patient, "cross_specialty")
    return SimpleNamespace(
        report=report_lines(patient, tmp_path),
        map=on_the_map(merge_connections([], found["connections"])),
    )


def test_the_local_model_is_not_asked_for_sources(local_model):
    deep_insights.compute_deep_insight(invented_patient(), "cross_specialty")

    [prompt] = local_model
    assert re.findall(r"^- (\w+):", prompt, re.M) == ["disease", "specialties", "evidence", "description"]
    before, told_not_to, after = prompt.partition("do not name guidelines, studies, journals or organizations.")
    assert told_not_to
    assert not re.search(r"source|\bcit(e|able|ation)|guideline|stud(y|ies)|journal|literature", before + after, re.I)
    # The last line used to demand a source. Without a demand there, the small model often answered nothing.
    assert prompt.endswith("Every suggestion MUST include at least one of the patient findings above.")


def test_a_source_the_local_model_names_anyway_is_shown_nowhere(shown):
    for words in ("\n".join(shown.report), "\n".join(shown.map.values())):
        assert "Vasculitis" in words and "Sarcoidosis" in words
        assert FROM_MEMORY not in words


def test_only_what_is_in_the_records_is_shown_as_found_there(shown):
    for finding in (shown.map["Vasculitis"], shown.map["Sarcoidosis"]):
        assert "What we found in your records\nInvented condition A\nWhy this might matter" in finding


IN_THE_RECORDS = ["joint pain", "Pins and needles.", "low Examplin"]  # one shortened, with a full stop


@pytest.mark.parametrize("listed, kept", [
    (IN_THE_RECORDS, IN_THE_RECORDS),
    (["chest pain", "high Examplin", FROM_MEMORY, ""], []),
    ("joint pain", ["joint pain"]),
], ids=["in the records", "not in them", "plain text instead of a list"])
def test_the_models_list_is_compared_with_the_records(monkeypatch, listed, kept):
    patient = {"analysis": {}, "clinical_timeline": {
        "diagnoses": [{"name": "Invented condition A", "status": "Active"}],
        "labs": [{"name": "Examplin", "value": 5, "flag": "Low"}],
        "symptoms": [{"symptom_name": "Joint pain", "episodes": [
            {"description": "Pins and needles in both feet, denies chest pain"},
        ]}],
    }}
    monkeypatch.setattr(cross_specialty, "call_local_text_model", lambda *args, **kwargs: json.dumps([
        {"disease": "Vasculitis", "specialties": ["Rheumatology"], "evidence": listed},
    ]))
    monkeypatch.setattr(cross_specialty.CrossSpecialtyEngine, "_get_pubmed_client", lambda self: None)

    [suggestion] = deep_insights.compute_deep_insight(patient, "cross_specialty")[0]["connections"]

    assert suggestion["matched_symptoms"] == kept


def test_repeating_what_the_pattern_table_found_confirms_nothing(local_model, monkeypatch, tmp_path):
    """The prompt tells the model what the table found, so hearing it back is no second opinion."""
    monkeypatch.setitem(cross_specialty.SYSTEMIC_DISEASE_TRIADS, "VASCULITIS (invented)", {
        "specialties": ["Rheumatology"], "description": "From the table.", "diagnostic_source": "Invented criteria",
        "findings": {
            "a": ("invented condition A", cross_specialty.says("invented condition a")),
            "b": ("invented condition B", cross_specialty.says("invented condition b")),
        },
        "rule": lambda found: len(found) == 2,
        "question": "My records name {found}. Could this be an invented vasculitis?",
    })
    patient = invented_patient()
    deep_insights.compute_deep_insight(patient, "cross_specialty")
    assert "Already identified: VASCULITIS (invented)" in local_model[0]

    finding = under(report_lines(patient, tmp_path), "VASCULITIS (invented)")

    assert "Identified by: Pattern database" in finding
    assert "Source: Invented criteria" in finding


def test_the_report_says_only_what_was_checked(shown):
    with_articles, without = under(shown.report, "Vasculitis"), under(shown.report, "Sarcoidosis")

    assert not [line for line in shown.report if "PubMed-checked" in line or "checked against PubMed" in line]
    for finding in (with_articles, without):
        assert "Identified by: Local AI suggestion (not verified)" in finding
    assert (
        "Related articles, not checked against your records: "
        "An Invented Review of Vasculitis (Journal of Examples, 2020)"
    ) in with_articles
    assert not [line for line in without if "articles" in line or "literature" in line]


def test_the_map_says_only_what_was_checked(shown):
    with_articles, without = shown.map["Vasculitis"], shown.map["Sarcoidosis"]

    assert "verified" not in "\n".join(shown.map.values()).lower()
    for finding in (with_articles, without):
        assert "AI suggested" in finding and "AI suggestion only" in finding
        assert "nobody has checked its suggestion" in finding
    assert "An Invented Review of Vasculitis — Journal of Examples (2020) [PMID:1]" in with_articles
    assert "PubMed search results for this condition" in with_articles
    assert "Nobody has checked whether they apply to you" in with_articles
    assert "Supporting literature" not in with_articles
    assert "PubMed" not in without


CLOUD_FINDING = {
    "title": "Vasculitis", "description": "Found by the cloud analysis.", "severity": "moderate",
    "specialties": ["Rheumatology"], "patient_data_points": [], "connection_type": "cloud_analysis",
}


def test_articles_from_a_search_are_not_called_support_for_a_cloud_finding(local_model, tmp_path):
    patient = invented_patient(cross_disciplinary=[CLOUD_FINDING])
    deep_insights.compute_deep_insight(patient, "cross_specialty")

    finding = under(report_lines(patient, tmp_path), "Vasculitis")

    assert [line for line in finding if REVIEW.title in line]
    assert not [line for line in finding if line.startswith("Supporting literature")]


def test_such_an_article_is_not_written_into_the_saved_finding(local_model, tmp_path):
    """There it would lose its label and be printed as support once the local model is quiet."""
    patient = invented_patient(cross_disciplinary=[{**CLOUD_FINDING, "supporting_literature": []}])
    found, _ = deep_insights.compute_deep_insight(patient, "cross_specialty")
    [shown, _] = merge_connections(patient["analysis"]["cross_disciplinary"], found["connections"])
    assert [article["title"] for article in shown["supporting_literature"]] == [REVIEW.title]

    del patient["analysis"]["cross_specialty_patterns"]
    finding = under(report_lines(patient, tmp_path), "Vasculitis")

    assert not [line for line in finding if REVIEW.title in line]


# Saved while the model still had to name its sources.
SAVED_EARLIER = {
    "type": "ai_discovered_correlation", "connection_type": "local_ai", "disease": "Vasculitis",
    "specialties": ["Rheumatology"], "severity": "moderate", "description": "Here's something we found.",
    "matched_symptoms": ["invented finding"], "evidence_source": FROM_MEMORY, "evidence_strength": "strong",
    "pubmed_verified": False, "pubmed_citations": [],
}


@pytest.mark.parametrize("cloud_findings", [[], [CLOUD_FINDING]], ids=["on its own", "also found by the cloud"])
def test_a_source_saved_earlier_is_not_shown_either(cloud_findings):
    findings = merge_connections(cloud_findings, [SAVED_EARLIER])

    assert [finding["title"] for finding in findings] == ["Vasculitis"]
    assert FROM_MEMORY not in json.dumps(findings)


def test_the_pattern_tables_own_source_is_kept(sample_patient):
    from_the_table = [
        finding for finding in app_module.app.test_client().get("/api/cross-disciplinary").get_json()
        if finding["connection_type"] == "pattern_database"
    ]
    assert from_the_table
    assert all("pattern database" in finding["evidence_source"] for finding in from_the_table)


def test_the_pattern_table_is_not_called_validated(sample_patient, tmp_path):
    """An AI model wrote it, and nobody has compared its lists of symptoms with their sources."""
    findings = app_module.app.test_client().get("/api/cross-disciplinary").get_json()
    report = report_lines(sample_patient, tmp_path)
    start = report.index("8. Cross-Disciplinary Insights")
    section = report[start:report.index("8b. Deep Clinical Insight Maps", start)]

    assert "Identified by: Pattern database" in section
    assert "validated" not in json.dumps(section).lower()
    assert "validated" not in json.dumps(findings).lower()
    assert "validated" not in json.dumps(on_the_map(findings)).lower()


def test_suggestions_saved_earlier_are_computed_again(local_model):
    patient = invented_patient()
    inputs = deep_insights._relevant_inputs(patient, "cross_specialty")
    patient["analysis"]["cross_specialty_patterns"] = {
        "insight_type": "cross_specialty", "generated_at": "2026-12-01T00:00:00", "provenance": [],
        "input_fingerprint": deep_insights._fingerprint({"engine": 2, **inputs}),
        "data": {"connections": [SAVED_EARLIER]},
    }

    found, changed = deep_insights.compute_deep_insight(patient, "cross_specialty")

    assert changed and FROM_MEMORY not in json.dumps(found)


# ── The sample patient ──────────────────────────────────────

# As the report prints them, copied from their PubMed records on December 23, 2026.
PAPERS = [
    "Zinman B et al. Empagliflozin, Cardiovascular Outcomes, and Mortality in Type 2 Diabetes. "
    "The New England journal of medicine, 2015. DOI: 10.1056/NEJMoa1504720. PMID: 26378978",
    "Cooper-DeHoff RM et al. The Clinical Pharmacogenetics Implementation Consortium Guideline for "
    "SLCO1B1, ABCG2, and CYP2C9 genotypes and Statin-Associated Musculoskeletal Symptoms. "
    "Clinical pharmacology and therapeutics, 2022. DOI: 10.1002/cpt.2557. PMID: 35152405",
    "American Diabetes Association Professional Practice Committee. 9. Pharmacologic Approaches to "
    "Glycemic Treatment: Standards of Care in Diabetes-2025. "
    "Diabetes care, 2025. DOI: 10.2337/dc25-S009. PMID: 39651989",
    "Pop-Busui R et al. Diabetic Neuropathy: A Position Statement by the American Diabetes Association. "
    "Diabetes care, 2017. DOI: 10.2337/dc16-2042. PMID: 27999003",
    "Davies M et al. Semaglutide 2·4 mg once a week in adults with overweight or obesity, and type 2 "
    "diabetes (STEP 2): a randomised, double-blind, double-dummy, placebo-controlled, phase 3 trial. "
    "Lancet (London, England), 2021. DOI: 10.1016/S0140-6736(21)00213-0. PMID: 33667417",
]

# What the pattern table and the sample patient cite, with the PubMed ID each was found under on December 23, 2026
# (the table's additions on December 28, 2026). An invented paper reads just like a real one, so look a new one up
# before adding it here.
LOOKED_UP = {
    # The pattern table, in its order
    "Crouser et al., Diagnosis and Detection of Sarcoidosis (Am J Respir Crit Care Med 2020)": "32293205",
    "2019 EULAR/ACR Classification Criteria for SLE (Ann Rheum Dis 2019;78:1151-1159)": "31383717",
    "AASLD Practice Guidelines: Diagnosis and Management of Hemochromatosis "
    "(Hepatology 2011;54:328-343)": "21452290",
    "EASL Clinical Practice Guidelines (J Hepatol 2022)": "35662478",
    "2017 International Classification of EDS (Am J Med Genet Part C 2017;175C:8-26)": "28306229",
    "Hypermobile Ehlers-Danlos Syndromes: Complex Phenotypes, Challenging Diagnoses, and Poorly Understood Causes "
    "(Dev Dyn 2021)": "32629534",
    "2017 Revised McDonald Criteria for Diagnosis of MS (Lancet Neurol 2018;17:162-173)": "29275977",
    "Clinical Presentation and Diagnosis of Multiple Sclerosis (Clin Med (Lond) 2020)": "32675142",
    "Diagnosis of Multiple Sclerosis: 2024 Revisions of the McDonald Criteria (Lancet Neurol 2025)": "40975101",
    "2016 ACR/EULAR Classification Criteria for Primary Sjögren's Syndrome "
    "(Ann Rheum Dis 2017;76:9-16)": "27789466",
    "British Society for Rheumatology Guideline on Management of Adult and Juvenile Onset Sjögren Disease "
    "(Rheumatology (Oxford) 2025)": "38621708",
    "ACG Clinical Guideline: Diagnosis and Management of Celiac Disease "
    "(Am J Gastroenterol 2013;108:656-676)": "23609613",
    "ESPGHAN Guidelines (J Pediatr Gastroenterol Nutr 2020)": "31568151",
    "American College of Gastroenterology Guidelines Update: Diagnosis and Management of Celiac Disease "
    "(Am J Gastroenterol 2023)": "36602836",
    "Valent et al., Proposed Diagnostic Algorithm for MCAS "
    "(J Allergy Clin Immunol Pract 2019;7:1125-1133)": "30737190",
    "Akin et al., Proposed Diagnostic Criteria for MCAS "
    "(J Allergy Clin Immunol 2010;126:1099-1104)": "21035176",
    "Heart Rhythm Society Expert Consensus Statement on POTS (Heart Rhythm 2015;12:e41-e63)": "25980576",
    "EASL Clinical Practice Guidelines: Wilson's Disease (J Hepatol 2012;56:671-685)": "22340672",
    "AASLD Practice Guidance on Wilson Disease (Hepatology 2023)": "36152019",
    "EASL-ERN Clinical Practice Guidelines on Wilson's Disease (J Hepatol 2025)": "40089450",
    "Endocrine Society Clinical Practice Guideline: Diagnosis and Treatment of Primary Adrenal Insufficiency "
    "(J Clin Endocrinol Metab 2016;101:364-389)": "26760044",
    "Endocrine Society Clinical Practice Guideline: Treatment of Cushing's Syndrome "
    "(J Clin Endocrinol Metab 2015;100:2807-2831)": "26222757",
    "Nieman et al., Diagnosis of Cushing's (J Clin Endocrinol Metab 2008;93:1526-1540)": "18334580",
    "2016 Revisions to the 2010/2011 ACR Fibromyalgia Diagnostic Criteria "
    "(Semin Arthritis Rheum 2016;46:319-329)": "27916278",
    "Wolfe et al., 2010 ACR Preliminary Criteria (Arthritis Care Res 2010;62:600-610)": "20461783",
    "AAPT Diagnostic Criteria for Fibromyalgia (J Pain 2019)": "30453109",
    "IOM (NAM) Report: Beyond Myalgic Encephalomyelitis/Chronic Fatigue Syndrome: Redefining an Illness "
    "(National Academies Press, 2015)": "25695122",
    "Fukuda et al., CDC Criteria (Ann Intern Med 1994;121:953-959)": "7978722",
    "2023 ACR/EULAR Antiphospholipid Syndrome Classification Criteria "
    "(Ann Rheum Dis 2023;82:1258-1270); supersedes 2006 Revised Sapporo Criteria": "37640450",
    "International Criteria for Behçet's Disease (ICBD) "
    "(J Eur Acad Dermatol Venereol 2014;28:338-347)": "23441863",
    "ISG Criteria for Behçet's (Lancet 1990;335:1078-1080)": "1970380",
    "Behçet's Disease, Pathogenesis, Clinical Features, and Treatment Approaches: A Comprehensive Review "
    "(Medicina (Kaunas) 2024)": "38674208",
    "NCCN Guidelines for Systemic Light Chain Amyloidosis": "36652935",
    "Gillmore et al., Nonbiopsy Diagnosis of Cardiac Transthyretin Amyloidosis "
    "(Circulation 2016;133:2404-2412)": "27143678",
    "Immunoglobulin Light Chain Amyloidosis Diagnosis and Treatment Algorithm 2021 (Blood Cancer J 2021)": "33993188",
    "American Society of Hematology 2026 Guidelines on Diagnosis of Light Chain Amyloidosis "
    "(Blood Adv 2026)": "41592868",
    "ATA Guidelines for Hyperthyroidism and Thyrotoxicosis (Thyroid 2016;26:1343-1421)": "27521067",
    "ETA/EUGOGO Guidelines for the Management of Graves' Orbitopathy (Eur Thyroid J 2016;5:9-26)": "27099835",
    "Hyperthyroidism (Lancet 2016)": "27038492",
    "The 2021 European Group on Graves' Orbitopathy (EUGOGO) Clinical Practice Guidelines for the Medical "
    "Management of Graves' Orbitopathy (Eur J Endocrinol 2021)": "34297684",
    "ACG Clinical Guidelines: Ulcerative Colitis (Am J Gastroenterol 2019;114:384-413)": "30840605",
    "ACG Clinical Guidelines: Management of Crohn's Disease (Am J Gastroenterol 2018;113:481-517)": "29610508",
    "ACG Clinical Guideline Update: Ulcerative Colitis in Adults (Am J Gastroenterol 2025)": "40701556",
    "ACG Clinical Guideline: Management of Crohn's Disease in Adults (Am J Gastroenterol 2025)": "40701562",
    "2022 ACR/EULAR Classification Criteria for ANCA-Associated Vasculitis: EGPA, GPA, and MPA "
    "(Ann Rheum Dis 2022;81:309-314, 315-320, 321-326)": "35110334, 35110333 and 35110332",
    "Revised Chapel Hill Consensus Conference Nomenclature (Arthritis Rheum 2013;65:1-11)": "23045170",
    "ANCA-Associated Vasculitis: Overview and Practical Issues of Diagnosis and Therapy from a European "
    "Perspective (Porto Biomed J 2023)": "38093794",
    "The 2025 British Society for Rheumatology Management Recommendations for ANCA-Associated Vasculitis "
    "(Rheumatology (Oxford) 2025)": "40499922",
    "Fourth International Workshop on Asymptomatic Primary Hyperparathyroidism "
    "(J Clin Endocrinol Metab 2014;99:3580-3594)": "25162667",
    "AAES Guidelines for Definitive Management of Primary Hyperparathyroidism "
    "(JAMA Surg 2016;151:959-968)": "27532368",
    "Primary Hyperparathyroidism (Nat Rev Endocrinol 2018)": "28885621",
    "Evaluation and Management of Primary Hyperparathyroidism: Summary Statement and Guidelines from the "
    "Fifth International Workshop (J Bone Miner Res 2022)": "36245251",
    "2013 ACR/EULAR Classification Criteria for Systemic Sclerosis "
    "(Ann Rheum Dis 2013;72:1747-1755)": "24092682",
    "Langan RC, Goodbred AJ, Vitamin B12 Deficiency: Recognition and Management "
    "(Am Fam Physician 2017;96:384-389)": "28925645",
    "NICE Guideline NG239: Vitamin B12 Deficiency in Over 16s: Diagnosis and Management (2024)": "38713783",
    "Camaschella C, Iron-Deficiency Anemia (NEJM 2015;372:1832-1843)": "25946282",
    "British Society of Gastroenterology Guidelines for the Management of Iron Deficiency Anaemia in Adults "
    "(Gut 2021)": "34497146",
    # The 2024 guideline it was said to be "updated" by is about preventing disease in healthy people.
    "Endocrine Society Clinical Practice Guideline: Vitamin D Deficiency "
    "(J Clin Endocrinol Metab 2011;96:1911-1930)": "21646368",
    "AASM Clinical Practice Guideline for Diagnostic Testing for OSA "
    "(J Clin Sleep Med 2017;13:479-504)": "28162150",
    "AHA Scientific Statement on Sleep Apnea and CV Disease (Circulation 2021;144:e56-e67)": "34148375",
    "Graus F et al., Updated Diagnostic Criteria for Paraneoplastic Neurologic Syndromes "
    "(Neurol Neuroimmunol Neuroinflamm 2021;8:e1014)": "34006622",
    "Revised Ghent Nosology for Marfan Syndrome (J Med Genet 2010;47:476-485)": "20591885",
    "2022 ACC/AHA Guideline for the Diagnosis and Management of Aortic Disease": "36322642",
    "Hauptman M et al., An Update on Childhood Lead Poisoning (Clin Ped Emerg Med 2017;18:181-192)": "29056870",
    "IDSA/AAN/ACR 2020 Guidelines for Prevention, Diagnosis, and Treatment of Lyme Disease "
    "(Clin Infect Dis 2021;72:e1-e48)": "33417672",
    "ATA Guidelines for Treatment of Hypothyroidism (Thyroid 2014;24:1670-1751)": "25266247",
    "Garber JR et al., Clinical Practice Guidelines for Hypothyroidism in Adults "
    "(Endocr Pract 2012;18:988-1028)": "23246686",
    "Hypothyroidism (Lancet 2017)": "28336049",
    "Endocrine Society Clinical Practice Guideline: Pheochromocytoma and Paraganglioma "
    "(J Clin Endocrinol Metab 2014;99:1915-1942)": "24893135",
    "Genetics, Diagnosis, Management and Future Directions of Research of Phaeochromocytoma and Paraganglioma: "
    "A Position Statement and Consensus of the Working Group on Endocrine Hypertension of the European Society "
    "of Hypertension (J Hypertens 2020)": "32412940",
    "2017 EULAR/ACR Classification Criteria for Idiopathic Inflammatory Myopathies "
    "(Ann Rheum Dis 2017;76:1955-1964)": "29079590",
    "An Update on Dermatomyositis and Related Inflammatory Myopathies: Cutaneous Clues, Skeletal Muscle "
    "Involvement, and Advances in Pathogenesis and Treatment (Muscles 2025)": "41441445",
    "2022 ACR/EULAR Classification Criteria for GPA (Ann Rheum Dis 2022;81:315-320)": "35110333",
    "Revised Chapel Hill Nomenclature (Arthritis Rheum 2013;65:1-11)": "23045170",
    "Budapest Criteria for CRPS (Pain 2010;150:268-274)": "20493633",
    "Complex Regional Pain Syndrome - Autoimmune or Functional Neurologic Syndrome "
    "(J Transl Autoimmun 2021)": "33490941",
    "The Valencia Consensus-Based Adaptation of the IASP Complex Regional Pain Syndrome Diagnostic Criteria "
    "(Pain 2021)": "33729210",
    "What Is Polypharmacy? A Systematic Review of Definitions (BMC Geriatr 2017)": "29017448",
    "Polypharmacy in Older Adults: A Narrative Review of Definitions, Epidemiology and Consequences "
    "(Eur Geriatr Med 2021)": "33694123",
    "European Consensus on Malabsorption-UEG & SIGE, LGA, SPG, SRGH, CGS, ESPCG, EAGEN, ESPEN, and ESPGHAN. "
    "Part 1: Definitions, Clinical Phenotypes, and Diagnostic Testing for Malabsorption "
    "(United European Gastroenterol J 2025)": "40129317",
    "Medical and Surgical Conditions for the Treatment of Malabsorption (Viszeralmedizin 2014)": "26468300",
    "Small and Large Intestine (I): Malabsorption of Nutrients (Nutrients 2021)": "33920345",
    "International Evidence-Based Guideline for PCOS (2023 Update, Monash University/ESHRE)": "37589624",
    "Rotterdam Criteria (Fertil Steril 2004;81:19-25)": "14711538",
    "Polyendocrine Metabolic Ovarian Syndrome, the New Name for Polycystic Ovary Syndrome: A Multistep Global "
    "Consensus Process (Lancet 2026)": "42119588",
    "Curacao Criteria for HHT (Am J Med Genet 2000;91:66-67)": "10751092",
    "Second International Guidelines for HHT (Ann Intern Med 2020;173:989-1001)": "32894695",
    # The sample patient
    "ADA Standards of Care in Diabetes (Diabetes Care 2025)": "39651982",
    "ACC/AHA Guideline for Management of Heart Failure (Circulation 2022)": "35363499",
    "KDIGO Clinical Practice Guideline for CKD (Kidney Int 2024)": "38490803",
    "AHA/NHLBI Scientific Statement on Metabolic Syndrome (Circulation 2005;112:2735-2752)": "16157765",
    "ADA/EASD Consensus Report on T2DM Management (Diabetes Care 2022)": "36148880",
    "AASLD Practice Guidance on NAFLD (Hepatology 2023)": "36727674",
    "ADA Standards of Care: Retinopathy, Neuropathy, and Foot Care (Diabetes Care 2025)": "39651973",
    "AAO Preferred Practice Pattern: Diabetic Retinopathy (Ophthalmology 2020)": "31757498",
    "ADA Position Statement: Diabetic Neuropathy (Diabetes Care 2017;40:136-154)": "27999003",
    # Short names
    "ADA Standards of Care 2025": "39651982",
    "ACC/AHA Heart Failure Guidelines": "35363499",
    "KDIGO CKD Guidelines": "38490803",
    "NCEP ATP III Metabolic Syndrome Criteria": "11368702",
    "ADA/EASD Consensus Report": "36148880",
    "AASLD NAFLD Practice Guidelines": "36727674",
    "AAO Diabetic Retinopathy PPP": "31757498",
    "ADA Diabetic Neuropathy Position Statement": "27999003",
    "CREDENCE/DAPA-CKD trials": "30990260 and 32970396",
    "CPIC Guideline 2022": "35152405",
    # Not in PubMed. Found on their publishers' own sites.
    "BMJ Best Practice: Vitamin B12 Deficiency": "bestpractice.bmj.com/topics/en-gb/822",
    "CDC/ATSDR Toxicological Profile for Lead (2020)": "atsdr.cdc.gov/ToxProfiles/tp13.pdf",
    "NICE Guideline NG220: Multiple Sclerosis in Adults: Management (2022)": "nice.org.uk/guidance/ng220",
    "NICE Guideline NG206: Myalgic Encephalomyelitis (or Encephalopathy)/Chronic Fatigue Syndrome: "
    "Diagnosis and Management (2021)": "nice.org.uk/guidance/ng206",
}


@pytest.fixture
def sample_patient(monkeypatch):
    monkeypatch.setattr(cross_specialty, "call_local_text_model", lambda *args, **kwargs: None)
    monkeypatch.setattr(app_module, "_demo_mode", True)
    monkeypatch.setattr(app_module, "_profile_data", app_module._build_demo_profile())
    return app_module._profile_data


def test_the_sample_patients_papers_match_their_pubmed_records(sample_patient, tmp_path):
    report = report_lines(sample_patient, tmp_path)

    printed = report[report.index("Literature Citations") + 1:]
    assert printed == [f"{number}. {paper}" for number, paper in enumerate(PAPERS, 1)]


def sources(text):
    """One by one. "; supersedes …" is a claim about the source before it, so it stays with that one."""
    return re.split(r"; (?=[A-Z0-9])", text)


def test_every_source_in_the_pattern_table_was_looked_up():
    named = {
        source for condition in cross_specialty.SYSTEMIC_DISEASE_TRIADS.values()
        for cited in (condition["diagnostic_source"], condition.get("newer_edition", ""))
        for source in sources(cited) if source
    }
    assert sorted(named - set(LOOKED_UP)) == [], "look these up in PubMed first"
    assert "AAPT Diagnostic Criteria for Fibromyalgia (J Pain 2019)" in named  # a newer edition is a source too


def test_every_source_named_for_the_sample_patient_was_looked_up(sample_patient):
    findings = app_module.app.test_client().get("/api/cross-disciplinary").get_json()

    assert {finding["connection_type"] for finding in findings} == {"cloud_analysis", "pattern_database"}
    named = {post["source"] for post in sample_patient["analysis"]["community_insights"]}
    for finding in findings:
        named.update(sources(finding["diagnostic_source"]))
        if finding["connection_type"] == "cloud_analysis":
            named.update(finding["evidence_source"].split(", "))
    assert sorted(named - set(LOOKED_UP)) == [], "look these up in PubMed first"


def test_the_sample_patient_names_no_guideline_that_does_not_exist(sample_patient):
    # CPIC's statin guideline is from 2022, and the neurologists' academy (AAN) published
    # no guideline on diabetic neuropathy in 2017.
    everything = json.dumps(sample_patient)
    assert "CPIC Guidelines 2024" not in everything
    assert "AAN" not in everything
