"""Forms: every field looks and works like a field, wherever it stands.

The form for logging a symptom had white boxes on the dark page and its
"Save Episode" button lay below the window with no way to scroll there: the
field styles applied inside a grid only, the page never said it was dark, and
a dialog taller than the window couldn't scroll.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "src" / "ui" / "static"


def _read(name):
    return (STATIC / name).read_text(encoding="utf-8")


def _rule(css, selector):
    """The declarations of the first rule whose selector list names ``selector``."""
    css = re.sub(r"/\*.*?\*/|@import url\('[^']*'\);", "", css, flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if selector in [s.strip() for s in selectors.split(",")]:
            return body
    raise AssertionError(f"no rule for {selector}")


def test_the_page_declares_its_dark_color_scheme():
    assert "color-scheme: dark" in _rule(_read("styles.css"), ":root")


def test_fields_are_styled_outside_a_grid_too():
    css = _read("styles.css")
    body = _rule(css, ".form-input")
    for declaration in ("background-color:", "color:", "border:", "width: 100%"):
        assert declaration in body, f".form-input lacks {declaration}"
    assert ".form-grid input" not in css, "field styles belong to the field, not to the grid around it"


def test_a_dialog_taller_than_the_window_can_be_scrolled():
    css = _read("styles.css")
    assert "overflow-y: auto" in _rule(css, ".modal-overlay")
    assert "margin: auto" in _rule(css, ".modal"), "centered without auto margins, its top is cut off"


def test_every_label_in_the_episode_form_leads_to_a_field_that_exists():
    js = _read("js/symptoms.js")
    form = js.split("_buildEpisodeForm: function")[1].split("\n    _formGroup: function")[0]
    # The checkbox sits inside its label; every other label names its field.
    labels = [m for m in re.findall(r'var (\w+) = document\.createElement\("label"\)', form) if m != "ongoingWrap"]
    assert labels
    for label in labels:
        target = re.search(re.escape(label) + r'\.htmlFor = "([^"]+)"', form)
        assert target, f"{label} names no field"
        assert f'.id = "{target.group(1)}"' in form, f"{label} names {target.group(1)}, which doesn't exist"


def _saved_answers(answer):
    """What the episode form stores for a question from 1 to 5: the page's own code, run in node."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    js = _read("js/symptoms.js")
    build = re.search(r"_buildCounterInput: (function\(.*?^    }),", js, re.S | re.M).group(1)
    save = re.search(r"_saveEpisode: (async function\(.*?^    }),", js, re.S | re.M).group(1)
    script = f"""
        const element = tag => ({{ tag, children: [], dataset: {{}}, setAttribute() {{}},
            appendChild(c) {{ this.children.push(c); if (tag === "select" && this.value === undefined) this.value = c.value; }} }});
        const all = e => [e, ...e.children.flatMap(all)];
        let form, stored;
        const document = {{ createElement: element, querySelectorAll: css =>
            all(form).filter(e => (e.className || "").split(" ").includes(css.slice(1))) }};
        const $ = () => null, showToast = () => {{}}, console_ = console;
        const api = async (_, request) => {{ stored = JSON.parse(request.body); throw new Error("nothing is saved in a test"); }};
        form = ({build})({{ counter_id: "pain", measure_type: "scale", measure_label: "Pain level" }});
        const field = document.querySelectorAll(".counter-scale-input")[0], answer = {json.dumps(answer)};
        if (answer !== null) field.value = answer;
        ({save}).call({{ _currentEpisodeSymptom: {{ symptom_id: "s" }} }}).catch(() => {{}})
            .then(() => process.stdout.write(JSON.stringify(stored.counter_values)));
    """
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


def test_a_question_nobody_answered_is_not_saved_as_an_answer():
    """It was a slider standing at 3: untouched, that 3 became "Your data: Average Pain level 3/5"."""
    assert _saved_answers(None) == {}


def test_an_answer_from_one_to_five_is_saved_and_can_be_taken_back():
    assert _saved_answers("3") == {"pain": 3}
    assert _saved_answers("") == {}
