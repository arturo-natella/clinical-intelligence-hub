"""The Community page: Reddit's own search to open, and nothing sent by the app itself."""

import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from src.analysis.community_insights import CommunityInsights
from src.monitoring.search_terms import SearchTerms
from src.ui import app as ui

STATIC = Path(__file__).resolve().parents[1] / "src/ui/static"


def _searches(monkeypatch, conditions=(), medicines=()):
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {
        "diagnoses": [{"name": name, "status": status} for name, status in conditions],
        "medications": [{"name": name, "status": status} for name, status in medicines]}})
    return ui.app.test_client().get("/api/community/searches").get_json()


def test_the_analysis_sends_reddit_nothing_while_it_has_not_approved_the_app(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("Reddit was asked")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(CommunityInsights, "_search_reddit", refuse)
    assert CommunityInsights().search([{"name": "Metformin"}], [{"name": "Type 2 Diabetes"}]) == []


def test_each_current_condition_and_medicine_gets_reddits_own_search(monkeypatch):
    found = _searches(monkeypatch,
                      [("Type 2 Diabetes", "active"), ("Hypertension", ""), ("Asthma", "resolved"), ("Lupus", "ruled out")],
                      [("Metformin", "active"), ("Metformin", "active"), ("Glipizide", "discontinued")])
    assert [(link["kind"], link["name"]) for link in found["links"]] == [
        ("condition", "Type 2 Diabetes"), ("condition", "Hypertension"), ("medicine", "Metformin")]
    url = urlparse(found["links"][2]["url"])
    assert (url.scheme, url.netloc, parse_qs(url.query)) == (
        "https", "www.reddit.com", {"q": ["Metformin side effects"]})
    assert found["left_out"] == 0


def test_a_persons_name_never_gets_into_a_link(monkeypatch):
    monkeypatch.setattr(SearchTerms, "finds_names", False)  # as where the redactor can't start
    found = _searches(monkeypatch, [("Hypertension, followed by Dr. Alan Whitcombe", "active"),
                                    ("Keisha Fox", "active")])
    assert [link["name"] for link in found["links"]] == ["Hypertension"]
    assert found["left_out"] == 1 and "Whitcombe" not in str(found)


def test_the_page_says_what_reddit_sees_and_labels_the_reports():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    start = page.index('id="view-community"')
    view = page[start:page.index('id="view-environmental"', start)]
    assert "Unverified Community Reports" in view and "Reddit then sees the words" in view
    assert "Analyze your records to find" not in view  # the analysis can't find any
    assert 'a.rel = "noopener noreferrer"' in script
