"""A page whose data could not be loaded says so (December 30, 2026).

Left as it was, it read "No flags detected yet", "No symptoms tracked yet" or "None of the
results ... is outside its range", or it kept showing what the page held before.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[1] / "src/ui/static"
SCRIPTS = ["tables", "dates", "link_map", "snowball", "cascades", "pgx_map", "trajectories", "symptom_analytics", "symptoms",
           "conditions", "crossdisc_graph", "one_axis", "symptom_landscape"]
BROWSER = r"""
const vm = require('vm'), fs = require('fs');
class Place {
    constructor(tag) { this.tagName = tag.toUpperCase(); this.style = {}; this.dataset = {}; this.html = this.own = ''; this.children = []; }
    get classList() { return {add() {}, remove() {}, toggle() {}, contains: () => false}; }
    get childNodes() { return this.children; }
    get firstChild() { return this.children[0] || null; }
    appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
    append(...all) { all.forEach(one => this.appendChild(typeof one === 'string' ? Object.assign(new Place('i'), {own: one}) : one)); }
    removeChild(child) { this.children = this.children.filter(one => one !== child); }
    replaceChildren(...all) { this.textContent = ''; all.forEach(one => this.appendChild(one)); }
    setAttribute() {} getAttribute() { return null; } removeAttribute() {} addEventListener() {} cloneNode() { return this; }
    closest() { return null; } querySelector() { return null; } querySelectorAll() { return []; } focus() {} remove() {}
    set innerHTML(html) { this.html = html; this.own = ''; this.children = []; }
    get innerHTML() { return this.html || this.own; }
    set textContent(text) { this.own = String(text); this.html = ''; this.children = []; }
    get textContent() { return this.own + this.html.replace(/<[^>]*>/g, ' ') + this.children.map(one => one.textContent).join(' '); }
}
const [folder, scripts, answers, steps] = JSON.parse(fs.readFileSync(0, 'utf8')), places = {};
const document = {
    body: new Place('body'), documentElement: new Place('html'), createElement: tag => new Place(tag), addEventListener() {},
    createTextNode: text => Object.assign(new Place('i'), {own: text}), querySelectorAll: () => [], querySelector: () => null,
    createElementNS: (_, tag) => new Place(tag),
    getElementById: id => places[id] || (places[id] = Object.assign(new Place('div'), {own: 'before'})),
};
const page = vm.createContext({
    document, setTimeout, clearTimeout, console: {error() {}, warn() {}, log() {}}, performance: {now: () => 0}, location: {},
    window: {addEventListener() {}, scrollTo() {}}, localStorage: {getItem: () => null, setItem() {}}, ResizeObserver: class { observe() {} },
    fetch: async path => {
        const known = Object.keys(answers).find(start => path.startsWith(start));
        return known ? {ok: true, status: 200, json: async () => answers[known]}
                     : {ok: false, status: 500, json: async () => ({error: 'Vault not unlocked'})};
    },
});
for (const name of scripts) vm.runInContext(fs.readFileSync(`${folder}/${name}.js`, 'utf8'), page);
(async () => {
    for (const step of steps) {
        try { await vm.runInContext(step, page); } catch (error) { process.stderr.write(String(error.stack)); }
        for (let i = 0; i < 20; i++) await new Promise(setImmediate);
    }
    const shown = Object.fromEntries(Object.entries(places).map(([id, place]) => [id, {
        text: place.textContent.replace(/\s+/g, ' ').trim(), hidden: place.hidden === true || place.style.display === 'none'}]));
    process.stdout.write(JSON.stringify({...shown, body: {text: document.body.textContent.replace(/\s+/g, ' ')}}));
})();
"""
ALL_CLEAR = re.compile(r"\bno(ne|thing)?\b(?! longer)|not flagged|before", re.I)


def shown(*steps, **answers):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    scripts = [f"js/{name}" for name in SCRIPTS if (STATIC / f"js/{name}.js").exists()] + ["app"]
    done = subprocess.run(["node", "-e", BROWSER], capture_output=True, text=True, check=True, timeout=30, input=json.dumps(
        [str(STATIC), scripts, {f"/api/{path.replace('_', '-')}": data for path, data in answers.items()}, steps]))
    assert not done.stderr, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("step, place", [
    ("App.loadMedications()", "meds-active-body"), ("App.loadLabs()", "labs-body"), ("App.loadImaging()", "imaging-list"),
    ("App.loadGenetics()", "genetics-body"), ("App.loadFlags()", "flags-list"), ("App.loadCrossDisciplinary()", "crossdisc-list"),
    ("App.loadCommunity()", "community-list"), ("App.loadQuestions()", "questions-list"), ("App.loadDashboard()", "dash-ai-narrative"),
    ("App.loadDashboard()", "dash-blood-panel"), ("App.loadDashboard()", "dash-lab-trends"), ("App.loadEnvironmental()", "env-empty"),
    ("Symptoms.load()", "symptoms-list"), ("SnowballDx.open()", "snowball-graph"),
    ("BiomarkerCascades.open()", "body"), ("Trajectories.open()", "body"), ("PgxMap.open()", "body"),
    ("SymptomAnalytics.load('analytics')", "analytics"),
])
def test_a_page_that_could_not_be_loaded_says_so(step, place):
    text = shown(step)[place]["text"]
    assert "could not be loaded" in text, text
    assert not ALL_CLEAR.search(text), text


def test_notes_that_could_not_be_made_are_no_reason_to_log_more():
    text = shown("SymptomAnalytics._renderInsightsSection(document.getElementById('notes'))")["notes"]["text"]
    assert "could not be made" in text and "Log more" not in text


def test_the_next_person_never_sees_the_warnings_and_questions_of_the_last_one():
    warning = {"drug_a": "Warfarin", "drug_b": "Ibuprofen", "severity": "high", "description": "Bleeding"}
    medicine = {"name": "Warfarin", "status": "active"}
    pages = ["tidyTable = function() {}", "App.loadMedications()", "App.loadQuestions()"]  # the columns are tested elsewhere
    first = shown(*pages, medications=[medicine], interactions=[warning], questions=["Why?"])
    assert not first["interactions-card"]["hidden"] and "Bleeding" in first["interactions-list"]["text"]
    assert not first["questions-card"]["hidden"]
    for medicines in ([], [medicine]):
        after = shown(*pages, medications=medicines, interactions=[], questions=[])
        assert after["interactions-card"]["hidden"] and after["questions-card"]["hidden"]
