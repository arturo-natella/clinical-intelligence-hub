"""
The Alerts page. "Set aside" puts an alert away until it has news, "Bring back" undoes that.

These tests press the page's own buttons in Node, with the real server and database behind
them. Every alert in this file is invented.
"""

import itertools
import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

import src.ui.app as app_module
from src.database import Database
from src.monitoring.api_monitors.pubmed_monitor import PubMedMonitor

# As much of a browser as one list needs. Every line it reads is a step, and it answers with
# what the page shows then and what it has asked the server for.
BROWSER = r"""
const vm = require('vm'), fs = require('fs');
let clock = 0, requests = [];
const answers = [];
const element = () => ({
    drawn: 0,
    style: {},
    textContent: '',
    get innerHTML() { return this.html ?? this.textContent.replace(/&/g, '&amp;').replace(/</g, '&lt;'); },
    set innerHTML(html) { this.html = html; this.drawn += 1; },
});
const list = element(), card = element();
const page = vm.createContext({
    console: {error() {}}, window: {addEventListener() {}, scrollTo() {}}, performance: {now: () => clock},
    EventSource: class { close() {} },
    document: {
        addEventListener() {}, createElement: element, querySelectorAll: () => [],
        getElementById: (id) =>
            id === 'alerts-list' ? list : /-card$|^sweep-/.test(id) ? card : null,
    },
    fetch: (path, options) => new Promise((answer) => {
        requests.push({path, ...options});
        answers.push(({status, text}) => answer({
            ok: status < 400, status, json: async () => JSON.parse(text),
        }));
    }),
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), page);

const press = (place) => {
    const {drawn} = list;
    let [html] = [...list.html.matchAll(/<(strong|button)( disabled)?[^>]*>(.*?)<\/\1>/g)][place];
    const change = (from, to) => {
        const changed = html.replace(from, to);
        list.html = list.html.replace(html, changed);
        html = changed;
    };
    const button = {
        set textContent(text) { change(/>[^<]*</, `>${text}<`); },
        set disabled(yes) { yes ? change('<button', '<button disabled') : change(' disabled', ''); },
        get isConnected() { return list.drawn === drawn; },
    };
    vm.runInContext(`(function() { ${/onclick="([^"]*)"/.exec(html)[1]} })`, page).call(button);
};

require('readline').createInterface({input: process.stdin}).on('line', async (line) => {
    const step = JSON.parse(line);
    clock += step.seconds * 1000;
    if (step.answer) answers.splice(step.which, 1)[0](step.answer);
    else if (step.run) vm.runInContext(step.run, page);
    else press(step.press);
    await new Promise(setImmediate);
    process.stdout.write(JSON.stringify({html: list.innerHTML, requests}) + '\n');
    requests = [];
});
"""


class AlertsPage:
    """The list of alerts, the way a person uses it.

    Each step returns the titles and buttons from top to bottom, (in brackets) when switched
    off. With answered=False the server is slow: `answer` is when its answer arrives.
    """

    def __init__(self, node, client):
        self.node, self.client, self.requests = node, client, []
        self.learn_who_is_open()

    def learn_who_is_open(self):
        """The page learns who is open, as it does when somebody else is chosen on it."""
        profile = self.client.get("/api/profiles").get_json()["active_profile_id"]
        sample = self.client.get("/api/session/status").get_json()["demo_mode"]
        self.step(run=f"App._activeProfileId = {json.dumps(profile)}; "
                      f"App._demoMode = {json.dumps(sample)}")

    def open(self, view: str = "alerts", **step) -> list[str]:
        return self.step(run=f"App.navigateTo('{view}')", **step)

    def press(self, label: str, of: str = None, after: float = 1.1, **step) -> list[str]:
        """The first button with this label, or the one of the alert `of`, `after` seconds."""
        place = self.shown.index(label, self.shown.index(of) if of else 0)
        return self.step(press=place, seconds=after, **step)

    def hear(self, news: str, **step) -> list[str]:
        """An analysis is running and tells the page this."""
        message = json.dumps({"data": json.dumps({"pass": news})})
        return self.step(run=f"App.listenProgress(); App._evtSource.onmessage({message})", **step)

    def answer(self, which: int = 0, after: float = 0, **step) -> list[str]:
        request = self.requests.pop(which)
        reply = self.client.open(
            request["path"], method=request.get("method", "GET"),
            headers=request.get("headers"), data=request.get("body"),
        )
        answer = {"status": reply.status_code, "text": reply.text}
        return self.step(answer=answer, which=which, seconds=after, **step)

    def step(self, seconds: float = 0, answered: bool = True, **what) -> list[str]:
        self.node.stdin.write(json.dumps({"seconds": seconds, **what}) + "\n")
        self.node.stdin.flush()
        now = json.loads(self.node.stdout.readline())
        self.html = now["html"]
        self.requests += now["requests"]
        found = re.findall(r"<(strong|button)( disabled)?[^>]*>(.*?)</\1>", self.html)
        self.shown = [f"({text})" if disabled else text for _, disabled, text in found]
        while self.requests and answered:
            self.answer()
        return self.shown


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "_passphrase", "invented")
    monkeypatch.setattr(app_module, "_active_profile_id", "this person")
    monkeypatch.setattr(app_module, "_demo_mode", False)
    return app_module.app.test_client()


@pytest.fixture
def page(client):
    if not shutil.which("node"):
        pytest.skip("Node unavailable")
    app_js = Path(app_module.__file__).parent / "static" / "app.js"
    with subprocess.Popen(
        ["node", "-e", BROWSER, str(app_js)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as node:
        yield AlertsPage(node, client)
        node.kill()


@pytest.fixture
def daily_check(tmp_path):
    """Save alerts as the daily check does. What is new each time is a day newer."""
    days = itertools.count(1)

    def daily_check(*titles, description="Invented.", state="", person="this person"):
        day = f"2026-12-{next(days):02} 06:00:00"
        db = Database(tmp_path / "cih.db")
        new = [title for title in titles if db.save_alert(
            title, "Invented", title, description, "", "info", state=state, profile_id=person,
        )]
        db.close()
        with sqlite3.connect(tmp_path / "cih.db") as changes:
            changes.executemany(
                "UPDATE monitoring_alerts SET date_detected = ? WHERE alert_id = ?",
                [(day, title) for title in new],
            )

    return daily_check


# ── Setting aside, and bringing back ────────────────────────


def test_an_alert_is_set_aside_and_brought_back(page, daily_check):
    daily_check("A trial")
    daily_check("A recall")

    assert page.open() == ["A recall", "Set aside", "A trial", "Set aside"]
    assert page.press("Set aside") == ["1 set aside — show", "A trial", "Set aside"]
    assert page.press("1 set aside — show") == ["Back to the alerts", "A recall", "Bring back"]
    assert page.press("Back to the alerts") == ["1 set aside — show", "A trial", "Set aside"]

    page.press("1 set aside — show")
    assert page.press("Bring back") == ["A recall", "Set aside", "A trial", "Set aside"]


def test_what_was_set_aside_stays_away_when_the_page_is_opened_again(page, daily_check):
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.press("Set aside")

    daily_check("A recall", "A trial")

    assert page.open() == ["1 set aside — show", "A trial", "Set aside"]


def test_the_ones_set_aside_stay_open_while_there_are_more_to_bring_back(page, daily_check):
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.press("Set aside")

    assert page.press("Set aside") == ["2 set aside — show"]
    assert "No alerts." in page.html

    assert page.press("2 set aside — show") == [
        "Back to the alerts", "A recall", "Bring back", "A trial", "Bring back",
    ]
    assert page.press("Bring back") == ["Back to the alerts", "A trial", "Bring back"]
    assert page.press("Back to the alerts") == ["1 set aside — show", "A recall", "Set aside"]


def test_what_an_alert_says_is_shown_as_text(page, tmp_path):
    parts = [f"<img src=x onerror={part}>" for part in ("source", "title", "text", "relevance")]
    db = Database(tmp_path / "cih.db")
    db.save_alert("invented", *parts, severity="<img src=x onerror=severity>")
    db.close()

    page.open()
    page.press("Set aside")
    for button in ("1 set aside — show", "Bring back"):
        page.press(button)
        assert "<img" not in page.html
        for part in parts:
            assert part.replace("<", "&lt;") in page.html


def test_an_alert_is_shown_only_to_the_person_it_is_about(page, daily_check, monkeypatch):
    """Nobody else can set it aside, before that person has seen it."""
    daily_check("An older alert", person=None)  # From before the alerts were kept apart
    daily_check("A recall", person="another person")
    daily_check("A trial")

    assert page.open() == ["A trial", "Set aside", "An older alert", "Set aside"]
    page.press("Set aside")
    assert page.press("Set aside") == ["2 set aside — show"]

    monkeypatch.setattr(app_module, "_active_profile_id", "another person")
    page.learn_who_is_open()
    assert page.open() == ["1 set aside — show", "A recall", "Set aside"]


# ── Nothing is set aside that the person didn't mean, or hasn't seen ──


@pytest.mark.parametrize("after", [0.2, 0.9])
def test_a_double_click_sets_one_alert_aside(page, daily_check, after):
    """The next alert has moved up to where the first one was."""
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.press("Set aside")

    assert page.press("Set aside", after=after) == ["1 set aside — show", "A trial", "Set aside"]


@pytest.mark.parametrize("after", [0.2, 0.9])
def test_a_double_click_opens_the_ones_set_aside(page, daily_check, after):
    """The way back is in the same place as the way in."""
    daily_check("A recall")
    page.open()
    page.press("Set aside")
    page.press("1 set aside — show")

    assert page.press("Back to the alerts", after=after) == [
        "Back to the alerts", "A recall", "Bring back",
    ]


def test_an_impatient_press_does_not_hit_the_next_alert(page, daily_check):
    """It was aimed at "Setting aside…", and the list moved just before it."""
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.press("Set aside", answered=False)
    page.answer(after=5)

    assert page.press("Set aside", after=0.2) == ["1 set aside — show", "A trial", "Set aside"]


def test_nothing_else_can_be_pressed_until_an_alert_is_saved(page, daily_check):
    """The answer redraws the list, so the person must not have opened the other one."""
    daily_check("A trial")
    daily_check("A reaction")
    daily_check("A recall")
    page.open()
    page.press("Set aside")

    saving = ["1 set aside — show", "A reaction", "(Setting aside…)", "A trial", "Set aside"]
    assert page.press("Set aside", answered=False) == saving
    assert page.press("1 set aside — show", answered=False) == saving
    assert page.press("Set aside", answered=False) == saving
    assert page.answer() == ["2 set aside — show", "A trial", "Set aside"]


def test_an_alert_that_has_just_appeared_is_not_set_aside_unseen(page, daily_check):
    daily_check("A trial")
    page.open()
    daily_check("A recall")

    page.open(answered=False)  # Until the answer is there, it shows what it did before
    assert page.press("Set aside", answered=False) == ["A trial", "Set aside"]
    both = ["A recall", "Set aside", "A trial", "Set aside"]
    assert page.answer() == both
    assert page.press("Set aside", after=0.9) == both


def test_the_end_of_a_sweep_does_not_put_another_alert_under_a_press(
    page, daily_check, monkeypatch
):
    """What it says above the list isn't as high as what stood there while it searched."""
    monkeypatch.setattr(PubMedMonitor, "check_from_dict", fail)
    daily_check("A trial")
    daily_check("A recall")
    both = page.open()
    page.step(run="App.sweepNow()", answered=False)
    page.answer(after=5)

    assert page.press("Set aside", after=0.9) == both
    assert page.press("Set aside") == ["1 set aside — show", "A trial", "Set aside"]


def test_nothing_else_can_be_pressed_until_an_alert_is_saved_when_a_sweep_ends_meanwhile(
    page, daily_check, monkeypatch
):
    monkeypatch.setattr(PubMedMonitor, "check_from_dict", fail)
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.step(run="App.sweepNow()", answered=False)
    saving = page.press("Set aside", answered=False)
    page.answer(answered=False)

    assert page.press("Set aside", answered=False) == saving == [
        "A recall", "(Setting aside…)", "A trial", "Set aside",
    ]
    assert page.answer() == ["1 set aside — show", "A trial", "Set aside"]


def test_a_save_that_fails_right_after_a_sweep_does_not_make_the_moved_list_ready(
    page, daily_check, monkeypatch
):
    monkeypatch.setattr(PubMedMonitor, "check_from_dict", fail)
    monkeypatch.setattr(Database, "mark_alert_addressed", fail)
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.step(run="App.sweepNow()", answered=False)
    page.press("Set aside", answered=False)
    page.answer(answered=False)
    failed = page.answer()

    assert page.press("Set aside", after=0.9, answered=False) == failed == [
        "A recall", "Couldn't save — try again", "A trial", "Set aside",
    ]


def test_an_older_save_that_fails_does_not_make_a_new_list_ready_too_early(
    page, daily_check, monkeypatch
):
    daily_check("A trial")
    page.open()
    page.press("Set aside", answered=False)
    daily_check("A recall")
    page.open(answered=False)
    both = page.answer(1, answered=False)
    with monkeypatch.context() as broken:
        broken.setattr(Database, "mark_alert_addressed", fail)
        page.answer()

    assert page.press("Set aside", after=0.9) == both == [
        "A recall", "Set aside", "A trial", "Set aside",
    ]


@pytest.mark.parametrize("news", ["profile_updated", "complete"])
def test_an_analysis_leaves_the_alerts_as_they_are(page, daily_check, news):
    """It finds none. The list must not turn into the other one under the person's hand."""
    daily_check("A trial")
    daily_check("A recall")
    page.open()
    page.press("Set aside")
    set_aside = page.press("1 set aside — show")

    assert page.hear(news) == set_aside == ["Back to the alerts", "A recall", "Bring back"]


@pytest.mark.parametrize("news", ["profile_updated", "complete"])
def test_an_analysis_brings_every_other_page_up_to_date(page, news):
    page.open("community")

    page.hear(news, answered=False)

    assert [request["path"] for request in page.requests] == ["/api/community"]


def test_news_since_the_page_was_opened_is_not_set_aside_unread(page, daily_check):
    """The alert says so, and keeps its place: the next press is for the same one."""
    daily_check("A trial")
    daily_check("A recall", description="Status: Ongoing.", state="Ongoing")
    daily_check("A reaction")
    page.open()

    daily_check("A recall", description="Status: Terminated.", state="Terminated")

    assert page.press("Set aside", of="A recall") == [
        "A reaction", "Set aside",
        "A recall", "This has changed — set aside",
        "A trial", "Set aside",
    ]
    assert "Status: Terminated." in page.html
    assert page.press("This has changed — set aside") == [
        "1 set aside — show", "A reaction", "Set aside", "A trial", "Set aside",
    ]


def test_what_is_brought_back_says_that_it_has_changed(page, daily_check):
    daily_check("A recall", state="Ongoing")
    page.open()
    page.press("Set aside")
    page.press("1 set aside — show")

    daily_check("A recall", state="Terminated")

    assert page.press("Bring back") == ["A recall", "This has changed — set aside"]


def test_a_press_changes_nothing_else_on_the_page(page, daily_check):
    daily_check("A reaction")
    daily_check("A trial")
    daily_check("A recall", description="Status: Ongoing.", state="Ongoing")
    page.open()

    daily_check("Another recall")
    daily_check("A recall", description="Status: Terminated.", state="Terminated")

    assert page.press("Set aside", of="A trial") == [
        "1 set aside — show", "A recall", "Set aside", "A reaction", "Set aside",
    ]
    assert "Status: Ongoing." in page.html
    assert page.open() == [
        "1 set aside — show",
        "A recall", "Set aside", "Another recall", "Set aside", "A reaction", "Set aside",
    ]


def test_an_alert_that_is_gone_by_now_takes_no_other_with_it(page, daily_check, tmp_path):
    for title in ("A trial", "A reaction", "A recall"):
        daily_check(title)
    page.open()
    with sqlite3.connect(tmp_path / "cih.db") as changes:
        changes.execute("DELETE FROM monitoring_alerts WHERE title = 'A reaction'")

    assert page.press("Set aside", of="A reaction") == [
        "A recall", "Set aside", "A trial", "Set aside",
    ]


def test_other_words_since_the_page_was_opened_are_no_news(page, daily_check):
    daily_check("A reaction", description="5000 reports.")
    page.open()

    daily_check("A reaction", description="5200 reports.")

    assert page.press("Set aside") == ["1 set aside — show"]


def test_the_list_of_entries_left_out_is_set_aside_until_it_changes(page, tmp_path):
    """The daily check keeps this one alert in its own way."""
    def leave_out(names):
        db = Database(tmp_path / "cih.db")
        db.replace_alert("entries-not-checked", "Daily check", "Not checked", names, "", "info")
        db.close()

    leave_out("An invented entry.")
    page.open()
    assert page.press("Set aside") == ["1 set aside — show"]

    leave_out("An invented entry.")
    assert page.open() == ["1 set aside — show"]

    leave_out("Another invented entry.")
    assert page.open() == ["Not checked", "Set aside"]

    # Everything is checked again, while the page still shows the list
    leave_out("")
    assert page.press("Set aside") == []
    assert "No alerts." in page.html


def test_what_the_daily_check_missed_stands_above_the_alerts(page, daily_check, tmp_path):
    """It says what the list can't show. Below dozens of alerts nobody would read it."""
    daily_check("A trial")
    db = Database(tmp_path / "cih.db")
    db.replace_alert("invented-id", "Daily check", "Not checked", "Invented.", "", "info")
    db.close()
    with sqlite3.connect(tmp_path / "cih.db") as changes:
        changes.execute(
            "UPDATE monitoring_alerts SET date_detected = '2026-11-30' WHERE alert_id = 'invented-id'"
        )
    daily_check("A recall")

    assert page.open() == [
        "Not checked", "Set aside", "A recall", "Set aside", "A trial", "Set aside",
    ]


def test_the_server_must_be_told_which_news_the_person_saw(client, daily_check):
    daily_check("A recall")

    reply = client.post("/api/alerts/set-aside", json={"alert_id": "A recall", "set_aside": True})

    assert reply.status_code == 500
    assert [alert["addressed"] for alert in client.get("/api/alerts").get_json()] == [0]


# ── "No alerts." is said only when it is true ───────────────


def test_it_does_not_say_no_alerts_before_it_has_asked():
    page = Path(app_module.__file__).parent / "static" / "index.html"

    assert "No alerts" not in page.read_text()


def test_after_the_last_alert_it_shows_what_has_come_in_since(page, daily_check):
    daily_check("A trial")
    page.open()
    daily_check("A recall")

    page.press("Set aside", answered=False)
    assert page.answer(answered=False) == ["1 set aside — show", "A recall", "Set aside"]
    assert page.requests == []  # A second answer could come late, and replace something newer

    assert page.press("Set aside") == ["2 set aside — show"]
    assert "No alerts." in page.html


def test_back_at_the_alerts_it_shows_what_has_come_in_since(page, daily_check):
    daily_check("A trial")
    page.open()
    page.press("Set aside")
    page.press("1 set aside — show")
    daily_check("A recall")

    assert page.press("Back to the alerts") == ["1 set aside — show", "A recall", "Set aside"]


def test_it_does_not_say_no_alerts_when_it_could_not_read_them(
    page, daily_check, monkeypatch, caplog
):
    daily_check("A recall")

    with monkeypatch.context() as broken:
        broken.setattr(Database, "get_alerts", fail)
        assert page.open() == []
    assert "Could not load the alerts." in page.html and "No alerts" not in page.html
    assert "OperationalError" in caplog.text
    assert "A recall" not in caplog.text

    assert page.open() == ["A recall", "Set aside"]


# ── When it takes long, or goes wrong ───────────────────────


def test_a_button_says_that_it_is_saving(page, daily_check):
    daily_check("A recall")
    page.open()

    assert page.press("Set aside", answered=False) == ["A recall", "(Setting aside…)"]
    page.answer()
    page.press("1 set aside — show")
    assert page.press("Bring back", answered=False) == [
        "Back to the alerts", "A recall", "(Bringing back…)",
    ]


def test_a_late_answer_does_not_replace_what_sweep_now_found(page, daily_check):
    """Its results take the place of the list, and are saved nowhere."""
    daily_check("A recall")
    page.open()
    page.press("Set aside", answered=False)
    page.step(run="safeSetHtml('alerts-list', '<strong>A new study</strong>')", answered=False)

    assert page.answer() == ["A new study"]
    assert page.open() == ["1 set aside — show"]


def fail(self, *args, **kwargs):
    raise sqlite3.OperationalError("invented error about A recall")


def test_what_could_not_be_saved_stays_and_can_be_tried_again(
    page, daily_check, monkeypatch, caplog
):
    daily_check("A recall")
    page.open()

    with monkeypatch.context() as broken:
        broken.setattr(Database, "mark_alert_addressed", fail)
        assert page.press("Set aside") == ["A recall", "Couldn't save — try again"]
    assert "OperationalError" in caplog.text
    assert "A recall" not in caplog.text  # A title can name the person

    assert page.press("Couldn't save — try again", after=0.2) == ["1 set aside — show"]


# ── A window that stays open while the app goes on without it ──

SINCE = pytest.mark.parametrize("name, value", [
    ("_passphrase", None), ("_active_profile_id", None),
    ("_active_profile_id", "another person"), ("_demo_mode", True),
], ids=[
    "the app was started again", "it was, and there are several profiles",
    "another window opened somebody else", "another window opened the sample patient",
])


@SINCE
def test_an_old_window_does_not_say_no_alerts(page, daily_check, monkeypatch, name, value):
    """It still shows the name of the person who has one."""
    daily_check("A recall")

    with monkeypatch.context() as since:
        since.setattr(app_module, name, value)
        assert page.open() == []
    assert "Reload this page" in page.html and "No alerts." not in page.html

    assert page.open() == ["A recall", "Set aside"]


@SINCE
def test_a_press_in_an_old_window_says_what_to_do(page, daily_check, monkeypatch, name, value):
    """Trying again doesn't help there. The alert must not be gone, or somebody else's shown."""
    daily_check("A trial", person="another person")
    daily_check("A recall")
    page.open()

    with monkeypatch.context() as since:
        since.setattr(app_module, name, value)
        assert page.press("Set aside") == []
    assert "Reload this page" in page.html

    assert page.open() == ["A recall", "Set aside"]


def test_a_press_is_for_the_person_whose_list_it_is(page, daily_check, monkeypatch):
    """Somebody else was chosen on the page, and their alerts are still on the way."""
    daily_check("A recall")
    page.open()

    with monkeypatch.context() as since:
        since.setattr(app_module, "_active_profile_id", "another person")
        page.learn_who_is_open()
        assert page.press("Set aside") == []
    assert "Reload this page" in page.html

    page.learn_who_is_open()
    assert page.open() == ["A recall", "Set aside"]


def test_an_old_window_with_the_sample_patient_shows_no_real_alerts(
    page, daily_check, monkeypatch
):
    daily_check("A recall")
    with monkeypatch.context() as sample:
        sample.setattr(app_module, "_demo_mode", True)
        page.learn_who_is_open()
        assert page.open() == []
        assert "No alerts." in page.html

    assert page.open() == []
    assert "Reload this page" in page.html


def test_a_late_refusal_does_not_replace_what_sweep_now_found(page, daily_check, monkeypatch):
    daily_check("A recall")
    page.open()
    page.press("Set aside", answered=False)
    page.step(run="safeSetHtml('alerts-list', '<strong>A new study</strong>')", answered=False)

    monkeypatch.setattr(app_module, "_active_profile_id", None)
    assert page.answer() == ["A new study"]
