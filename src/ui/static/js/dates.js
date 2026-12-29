/* ══════════════════════════════════════════════════════════
   Dates — the one place where text becomes a day and a day text

   "2025-12-01" is a day on the calendar, not a moment. JavaScript
   reads it as midnight in London, which is still November 30 in
   America, and toISOString() writes today as London's day, which
   from the evening on is tomorrow there. Both helpers stay with
   the calendar of the person in front of the screen.
   ══════════════════════════════════════════════════════════ */

/** The day as a date field and the server write it, "2026-12-28". Without a day: today. */
function localDateText(day) {
    var d = day || new Date();
    return d.getFullYear() + "-"
        + String(d.getMonth() + 1).padStart(2, "0") + "-"
        + String(d.getDate()).padStart(2, "0");
}

/**
 * A plain date ("2025-12-01", "2025-12", "2025") as that day here. Text with a
 * time is the moment it names. What is no date comes back as an invalid Date,
 * also "2025-02-30", which the constructor would turn into March 2.
 */
function parseLocalDate(value) {
    if (value instanceof Date) return value;
    var plain = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(String(value == null ? "" : value).trim());
    if (!plain) return new Date(value == null ? NaN : value);
    var month = plain[2] ? +plain[2] - 1 : 0, dayOfMonth = plain[3] ? +plain[3] : 1;
    var day = new Date(+plain[1], month, dayOfMonth);
    return day.getMonth() === month && day.getDate() === dayOfMonth ? day : new Date(NaN);
}

/** The time in a symptom entry as people say it: "21:30" is "9:30 PM". Words like "morning" stay. */
function clockText(value) {
    var clock = /^([01]?\d|2[0-3]):([0-5]\d)$/.exec(value || "");
    if (!clock) return value || "";
    return (clock[1] % 12 || 12) + ":" + clock[2] + (clock[1] < 12 ? " AM" : " PM");
}
