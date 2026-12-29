/* Health Timeline: everything with a date, newest first, as lines to read.
   One line per day and kind ("13 lab results, 9 marked outside the range"), which opens
   in place. Years before the newest one are folded to a line that says what they hold. */
var TimelineLines = (function() {
    // In the order a day is told: what happened, what changed, what was measured, how it felt
    var KINDS = [
        { type: "procedure",  label: "Visit",     one: "visit or procedure", many: "visits and procedures" },
        { type: "diagnosis",  label: "Condition", one: "condition",          many: "conditions" },
        { type: "medication", label: "Medicine",  one: "medicine change",    many: "medicine changes" },
        { type: "imaging",    label: "Imaging",   one: "imaging study",      many: "imaging studies" },
        { type: "lab",        label: "Labs",      one: "lab result",         many: "lab results" },
        { type: "symptom",    label: "Symptoms",  one: "symptom entry",      many: "symptom entries" },
    ];
    var FEW = 40;  // lines that may all stand open

    function count(number, kind) {
        return number + " " + (number === 1 ? kind.one : kind.many);
    }

    function named(event) {
        return event.name || event.title || "Entry";
    }

    /* [{year, lines: [{date, kind, events}]}], newest first */
    function byYear(events) {
        var lines = {};
        events.forEach(function(event) {
            var place = KINDS.findIndex(function(kind) { return kind.type === event.type; });
            if (place < 0 || !event.date) return;
            var key = event.date + " " + place;
            (lines[key] = lines[key] || { date: event.date, place: place, kind: KINDS[place], events: [] })
                .events.push(event);
        });
        var years = [];
        Object.keys(lines).map(function(key) { return lines[key]; }).sort(function(a, b) {
            return a.date < b.date ? 1 : a.date > b.date ? -1 : a.place - b.place;
        }).forEach(function(line) {
            var year = line.date.slice(0, 4);
            if (!years.length || years[years.length - 1].year !== year) years.push({ year: year, lines: [] });
            years[years.length - 1].lines.push(line);
        });
        return years;
    }

    function yearText(year) {
        return KINDS.map(function(kind) {
            var number = 0;
            year.lines.forEach(function(line) { if (line.kind === kind) number += line.events.length; });
            return number ? count(number, kind) : "";
        }).filter(Boolean).join(" · ");
    }

    function lineText(line, strength) {
        var events = line.events, single = events.length === 1 ? events[0] : null;
        if (line.kind.type === "lab") {
            var result = function(event) { return named(event) + " " + LabResults.resultText(event, true); };
            var outside = events.filter(function(event) { return LabResults.isFlagged(event.flag); });
            if (single) return result(single) + (outside.length ? ", marked outside the range" : "");
            if (!outside.length) return count(events.length, line.kind) + ", none marked outside the range";
            return count(events.length, line.kind) + ", " + outside.length + " marked outside the range: "
                + outside.slice(0, 3).map(result).join(", ")
                + (outside.length > 3 ? " and " + (outside.length - 3) + " more" : "");
        }
        if (line.kind.type === "symptom") {
            var how = single && strength ? strength(single) : "";
            return events.map(named).filter(function(name, i, all) { return all.indexOf(name) === i; }).join(", ")
                + (how ? " (" + how + ")" : "");
        }
        if (!single) return events.map(function(event) { return event.title || named(event); }).join(", ");
        var title = single.title || named(single);
        if (line.kind.type === "diagnosis") return title + (single.detail ? " (" + single.detail + ")" : "");
        return title + (single.detail ? ". " + single.detail : "");
    }

    function node(tag, className, text) {
        var el = document.createElement(tag);
        el.className = className;
        if (text != null) el.textContent = text;
        return el;
    }

    /* parts: strength(event) for a symptom's words, item(event) for one entry of several,
       details(container, event) for all that is known about one */
    function render(container, events, parts, openAll) {
        var years = byYear(events), total = 0;
        years.forEach(function(year) { total += year.lines.length; });
        container.replaceChildren();
        years.forEach(function(year, index) {
            var section = node("details", "tl-year");
            section.open = openAll || index === 0 || total <= FEW;
            var head = node("summary", "tl-year-head");
            head.appendChild(node("span", "tl-year-name", year.year));
            head.appendChild(node("span", "tl-year-holds", yearText(year)));
            section.appendChild(head);
            var day = null;
            year.lines.forEach(function(line) {
                var row = node("details", "tl-line" + (line.date === day ? " tl-line--same-day" : ""));
                var summary = node("summary", "tl-line-head");
                summary.appendChild(node("span", "tl-day", formatDate(line.date).replace(/,? ?\d{4}$/, "")));
                summary.appendChild(node("span", "timeline-dot " + line.kind.type));
                summary.appendChild(node("span", "tl-kind", line.kind.label));
                summary.appendChild(node("span", "tl-text", lineText(line, parts.strength)));
                row.appendChild(summary);
                row.addEventListener("toggle", function() {  // built when first opened: records can hold thousands
                    if (!row.open || row.childNodes.length > 1) return;
                    var body = node("div", "tl-line-body");
                    if (line.events.length === 1) parts.details(body, line.events[0]);
                    else {
                        body.classList.add("tl-line-body--many");
                        line.events.forEach(function(event) { body.appendChild(parts.item(event)); });
                    }
                    row.appendChild(body);
                });
                section.appendChild(row);
                day = line.date;
            });
            container.appendChild(section);
        });
        return total;
    }

    return { KINDS: KINDS, byYear: byYear, yearText: yearText, lineText: lineText, render: render };
})();
