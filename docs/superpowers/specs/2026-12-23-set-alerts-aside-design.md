# Set an Alert Aside — Design

**Date:** 2026-12-23 · **Approved** the same day, from a mock-up with invented alerts.

The daily check saves each alert once, and a dismissed one stays away until it has
news (`0b185fb`). Nothing on the Alerts page could dismiss one. The reader is about
60 and not technical, and some alerts are drug recalls, so one wrong click must
never cost them a recall.

## What they see

- Every alert has a **Set aside** button. One press, no "Are you sure?".
- When something is set aside, **2 set aside — show** stands above the list. It
  opens those alerts, each with **Bring back**, and then reads **Back to the alerts**.
- The words are the ones the cross-disciplinary map uses: "Setting aside…" while
  saving, "Couldn't save — try again" when that fails.

## Approaches

- **A list to bring alerts back from, one by one (chosen).** A wrong click costs nothing.
- A plain "Dismiss" with no way back: one wrong click hides a recall for good.
- Bringing all back at once, as the map does: undoes months of sorting to get one back.
- A question before each: tiring with many alerts, and soon nobody reads it.

## What can go wrong (decided while building)

One rule covers most of it: **a press only does what the person saw at that spot.** So
nothing else on the page changes with it, the list never changes by itself, and presses
don't count while it is about to move, nor for a second after it has.

| What happens | What the app does |
|---|---|
| A double-click, quick or slow. By the second click the next alert is under the pointer. | The second click does nothing. |
| The page stayed open, and the daily check found news on the alert since. | It stays where it is and shows the news. Its button says **This has changed — set aside**. |
| The daily check found something else since. | It appears when the page is opened again, after **Back to the alerts**, or when the last alert is set aside. |
| An analysis is running. It reloads the open page whenever a part is done. | Not this page: an analysis finds no alerts. |
| The alert was removed since. | It is gone from the page. |
| Saving fails. | The alert stays, and its button can be pressed again. |
| The alerts can't be read. Or a window is still open from before: the app was started again since, or another window opened somebody else. | **Could not load the alerts. Reload this page to try again.** Until now it said "No alerts", or showed the other person's. |
| Sweep Now shows its results while an alert is still being saved. | They stay. They are saved nowhere else. |
| Two people use the app. | Each sees only their own alerts. Until now everyone saw everyone's, so one could have set aside a recall that the other never read. |
| Unlocking adds a leftover "My Records" profile to the one with the same records. | Its alerts go along, and the ones set aside stay so. |
| The sample patient is open. | It has no alerts. Until now its page showed the real person's, so this button would have changed them. |

The mock-up didn't have "This has changed — set aside" and "Could not load the alerts…",
nor "Loading alerts…" in the moment before the answer (it was "No alerts" until now).

## Code

- `Database.mark_alert_addressed(alert_id, date_detected=None, addressed=True)`: with
  a date, only if the alert still has that date. The date changes when an alert is
  new again, not when only its wording does.
- `monitoring_alerts` has a new column, `profile_id`: whose alert it is. The daily check
  fills it in. `Database.get_alerts(profile_id)` returns that person's alerts in one
  query. Alerts from before don't say whose they are, so everyone still sees those.
- Every `alert_id` starts with the profile's id, so `Database.move_alerts` can give them to
  another profile, and the daily check knows them there. `fold_stray_copies` does that
  before it removes the leftover profile.
- `GET /api/alerts` answers with all alerts of the open profile. `addressed` marks the
  ones set aside.
- `POST /api/alerts/set-aside` takes `alert_id`, `date_detected` and `set_aside`
  (true or false), and answers with all alerts as they are then. The page takes only its
  own from it, and all of them once none is left.
- With both, the page says whose alerts it shows (`profile`: the id, or "sample"). They
  refuse while the app is locked (401) and when somebody else is open (409). Only the app
  decides who is open; letting the page choose would be a second answer to that question.
- `app.js`: `App.showAlerts` draws either list, `App.setAlertAside` saves, and
  `App._alertsReadyAt` is when a press counts again. `App._alertsProfile` is whose list is
  on the page, so a press is always for that person. The buttons are inside
  `#alerts-list`, which Sweep Now replaces: its results aren't saved, so they get none.
- An alert's title is never logged, since it can name the person.

## Tests

`tests/test_alerts_page.py` presses the page's own buttons in Node, with the real
server and database behind them, and covers each row of the table. The clock is the
test's, so "a slow double-click" is exact. The merged profile is in
`tests/test_monitoring_alerts.py`, with the real daily check and the real unlocking. How it
looks, and real clicks, are checked in a browser with invented alerts.
