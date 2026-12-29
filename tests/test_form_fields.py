"""Forms: every field looks and works like a field, wherever it stands.

The form for logging a symptom had white boxes on the dark page and its
"Save Episode" button lay below the window with no way to scroll there: the
field styles applied inside a grid only, the page never said it was dark, and
a dialog taller than the window couldn't scroll.
"""

import re
from pathlib import Path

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


def test_a_skipped_scale_is_not_saved_as_an_answer():
    """The slider always has a value: untouched it said 3, and 3 was stored."""
    js = _read("js/symptoms.js")
    save = js.split("_saveEpisode: async function")[1].split("\n    },")[0]
    assert "if (scales[i].disabled) continue;" in save
    assert "range.disabled = !range.disabled" in js
