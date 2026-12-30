/**
 * Symptom Landscape — every symptom on one scale of time, by body system
 *
 * Plain HTML: a row per symptom with its name written out, and a mark for each entry
 * at its percentage of the time shown. A row opens the list of its entries, so nothing
 * depends on hitting a mark. Only what the width in pixels decides (which month names
 * have room, which marks would touch) is worked out again when the width changes.
 *
 * XSS: all text from the records goes in through textContent, never innerHTML.
 */

/* global App, clockText, formatDate, parseLocalDate */

var SymptomLandscape = {
    // One color for each body system. No red: in this app red means an alert.
    COLORS: {
        gi: "#e76624",
        musculoskeletal: "#0aac23",
        neurological: "#9887ef",
        mood_energy: "#e24d8b",
        cardiovascular: "#00a888",
        sleep: "#338ced",
        skin: "#d28e05",
        other: "#8f96a3"
    },

    LABELS: {
        gi: "GI / Digestive",
        musculoskeletal: "Musculoskeletal",
        neurological: "Neurological",
        mood_energy: "Mood & Energy",
        cardiovascular: "Cardiovascular",
        sleep: "Sleep",
        skin: "Skin",
        other: "Other"
    },

    // How strong an entry was: in words, and as the size of its mark in pixels
    STRENGTH: { low: "Mild", mid: "Moderate", high: "Strong" },
    SIZE: { low: 10, mid: 15, high: 21 },
    JOINED_SIZE: 28,

    _turn: 0,

    // ── Public API ─────────────────────────────────────────

    open: function() {
        var page = document.getElementById("view-symptom-landscape");
        if (!page) return;

        var self = this, turn = ++this._turn;
        this._say(page, "Loading your symptoms\u2026");

        fetch("/api/symptom-landscape")
            .then(function(answer) {
                if (!answer.ok) throw new Error("HTTP " + answer.status);
                return answer.json();
            })
            .then(function(data) {
                if (turn === self._turn) self._build(page, data);
            })
            .catch(function(err) {
                console.error("Symptom Landscape:", err);
                if (turn !== self._turn) return;
                self._say(page, "Your symptoms could not be loaded.",
                    "Try again", function() { self.open(); });
            });
    },

    /** One plain sentence instead of the page, with a button when there is something to do. */
    _say: function(page, text, buttonText, onClick) {
        var card = this._el("div", "card sl-message");
        var line = this._el("p", "sl-note", text);
        line.setAttribute("role", "status");
        card.appendChild(line);
        if (buttonText) card.appendChild(this._button(buttonText, onClick));
        page.replaceChildren(card);
    },

    // ── The records, made ready ────────────────────────────

    _read: function(data) {
        var self = this, bySystem = data.by_body_system || {};
        this._range = "symptoms";
        this._hidden = {};
        this._medicinesOpen = false;
        this._clusters = data.temporal_clusters || [];

        this._systems = Object.keys(bySystem).filter(function(system) {
            return bySystem[system].length;
        }).sort(function(a, b) {
            return (a === "other") - (b === "other") || bySystem[b].length - bySystem[a].length;
        });

        this._symptoms = [];
        this._systems.forEach(function(system) {
            var symptoms = bySystem[system].map(function(symptom) {
                var entries = (symptom.episodes || []).map(function(record) {
                    return { time: self._time(record.episode_date), record: record };
                });
                // Newest first. An entry without a date stands at the end.
                entries.sort(function(a, b) { return (b.time || 0) - (a.time || 0); });
                return {
                    name: symptom.symptom_name || "Symptom without a name",
                    system: system, entries: entries, open: false,
                    linked: Boolean(symptom.linked_medication)
                };
            });
            symptoms.sort(function(a, b) { return b.entries.length - a.entries.length; });
            self._symptoms = self._symptoms.concat(symptoms);
        });

        this._medicines = (data.medications || []).map(function(medicine) {
            return {
                name: medicine.name || "Medicine without a name", status: medicine.status,
                from: self._time(medicine.start_date), to: self._time(medicine.end_date)
            };
        }).sort(function(a, b) { return (a.from || Infinity) - (b.from || Infinity) || 0; });
    },

    /** A date from the records as milliseconds, or null. */
    _time: function(text) {
        var time = text ? parseLocalDate(text).getTime() : NaN;
        return isNaN(time) ? null : time;
    },

    _shown: function() {
        var hidden = this._hidden;
        return this._symptoms.filter(function(s) { return !hidden[s.system]; });
    },

    /** The time the marks are placed in: { from, to } in milliseconds, or null without dates. */
    _span: function() {
        var times = [];
        // All symptoms count, also hidden ones: hiding a body system must not move the others
        this._symptoms.forEach(function(s) {
            s.entries.forEach(function(e) { if (e.time) times.push(e.time); });
        });
        if (!times.length) return null;

        var last = new Date(Math.max.apply(null, times)), from = new Date(Math.min.apply(null, times));
        if (this._range === "recent") {
            var back = new Date(last.getFullYear(), last.getMonth() - 3, last.getDate());
            // Three months before May 31 is the end of February, not March 3
            if (back.getDate() !== last.getDate()) back.setDate(0);
            return { from: back.getTime(), to: this._monthStart(last, 1) };
        }
        if (this._range === "medicines") {
            this._medicines.forEach(function(m) {
                if (m.from && m.from < from) from = new Date(m.from);
                [m.from, m.to].forEach(function(t) { if (t && t > last) last = new Date(t); });
            });
        }
        return { from: this._monthStart(from, 0), to: this._monthStart(last, 1) };
    },

    _monthStart: function(day, months) {
        return new Date(day.getFullYear(), day.getMonth() + months, 1).getTime();
    },

    // ── The page ───────────────────────────────────────────

    _build: function(page, data) {
        var self = this;
        this._read(data);

        if (!this._symptoms.length) {
            this._say(page, "No symptoms are logged yet. What you log on the page Symptoms appears here.",
                "Go to Symptoms", function() { App.navigateTo("symptoms"); });
            return;
        }

        var body = this._el("div", "sl-page");
        body.appendChild(this._buildHead());

        var layout = this._el("div", "sl-layout");
        layout.appendChild(this._buildSystems());
        this._main = this._el("div", "sl-main");
        layout.appendChild(this._main);
        body.appendChild(layout);
        page.replaceChildren(body);

        this._render();

        // Follows the width only. Opening a row changes the height, and marks replaced under
        // the pointer would swallow a click.
        drawToWidth(this._main, function() { self._place(); });
    },

    _buildHead: function() {
        var self = this, head = this._el("div", "card sl-head");
        head.appendChild(this._el("h1", "sl-title", "Symptom Landscape"));
        head.appendChild(this._el("p", "sl-note", this._summaryText()));

        var controls = this._el("div", "sl-controls");
        var ranges = this._el("div", "sl-ranges");
        ranges.setAttribute("role", "group");
        ranges.setAttribute("aria-label", "Time shown");
        var choices = [["symptoms", "Since the first symptom"], ["recent", "Last 3 months"]];
        if (this._medicines.some(function(m) { return m.from; })) {
            choices.push(["medicines", "With all medicines"]);
        }
        choices.forEach(function(choice) {
            var button = self._button(choice[1], function() {
                self._range = choice[0];
                ranges.querySelectorAll("button").forEach(function(other) {
                    other.setAttribute("aria-pressed", String(other === button));
                });
                self._render();
            });
            button.setAttribute("aria-pressed", String(choice[0] === self._range));
            ranges.appendChild(button);
        });
        if (this._span()) controls.appendChild(ranges);

        this._allButton = this._button("Open all", function() {
            var open = !self._allOpen();
            self._shown().forEach(function(s) { s.open = open; });
            self._render();
        });
        controls.appendChild(this._allButton);
        head.appendChild(controls);
        return head;
    },

    _summaryText: function() {
        var entries = [], unlinked = 0, symptoms = this._symptoms;
        symptoms.forEach(function(s) {
            entries = entries.concat(s.entries);
            if (!s.linked) unlinked += 1;
        });
        var dated = entries.filter(function(e) { return e.time; })
            .sort(function(a, b) { return a.time - b.time; });
        var text = this._count(symptoms.length, "symptom", "symptoms") + " with "
            + this._count(entries.length, "entry", "entries");
        if (dated.length) {
            text += ", " + this._datesText(dated[0].record.episode_date,
                dated[dated.length - 1].record.episode_date);
        }
        text += !unlinked ? ". Each symptom is linked to a medicine."
            : unlinked === symptoms.length ? ". None is linked to a medicine."
            : ". " + unlinked + (unlinked === 1 ? " is" : " are") + " not linked to a medicine.";
        return text + " Choose a symptom to read its entries.";
    },

    _buildSystems: function() {
        var self = this, box = this._el("div", "card sl-systems");
        box.setAttribute("role", "group");
        box.setAttribute("aria-label", "Body systems shown");
        box.appendChild(this._el("p", "sl-legend", "Body systems"));
        this._systems.forEach(function(system) {
            var label = self._el("label", "sl-system");
            var tick = self._el("input");
            tick.type = "checkbox";
            tick.checked = true;
            tick.addEventListener("change", function() {
                self._hidden[system] = !tick.checked;
                self._render();
            });
            label.appendChild(tick);
            label.appendChild(self._swatch(system));
            label.appendChild(self._el("span", "", self._label(system)));
            box.appendChild(label);
        });
        this._systemBox = box;
        return box;
    },

    /** Everything below the head, for the time and the body systems that are chosen. */
    _render: function() {
        var self = this, span = this._span(), shown = this._shown();
        this._scales = [];
        this._tracks = [];

        var chart = this._el("div", "card sl-chart");
        this._systems.forEach(function(system) {
            var symptoms = shown.filter(function(s) { return s.system === system; });
            if (!symptoms.length) return;
            var group = self._el("section", "sl-group");
            group.appendChild(self._scaleLine(self._el("h2", "sl-group-name", self._label(system)), system));
            symptoms.forEach(function(symptom) { group.appendChild(self._buildRow(symptom, span)); });
            chart.appendChild(group);
        });
        if (shown.length) {
            if (span) chart.appendChild(this._buildKey());
        } else {
            chart.appendChild(this._el("p", "sl-note", "No body system is chosen."));
            chart.appendChild(this._button("Show all body systems", function() {
                self._hidden = {};
                self._systemBox.querySelectorAll("input").forEach(function(tick) { tick.checked = true; });
                self._render();
            }));
        }

        var parts = [chart, this._buildTogether(shown, span), this._buildMedicines(span)];
        this._main.replaceChildren.apply(this._main, parts.filter(Boolean));
        this._allButton.textContent = this._allOpen() ? "Close all" : "Open all";
        this._allButton.disabled = !shown.length;
        this._place();
    },

    /** A line with a name on the left and the names of the months above the tracks. */
    _scaleLine: function(name, system) {
        var line = this._el("div", "sl-line sl-scale-line");
        if (system) name.prepend(this._swatch(system));
        line.appendChild(name);
        var scale = this._el("div", "sl-scale");
        scale.setAttribute("aria-hidden", "true");
        line.appendChild(scale);
        this._scales.push(scale);
        return line;
    },

    // ── One symptom ────────────────────────────────────────

    _buildRow: function(symptom, span) {
        var self = this, row = this._el("div", "sl-row");
        // Without entries there is nothing to open
        var line = this._el(symptom.entries.length ? "button" : "div", "sl-line");
        var what = this._el("span", "sl-what");
        what.appendChild(this._el("span", "sl-name", symptom.name));
        what.appendChild(this._el("span", "sl-count", this._countText(symptom, span)));
        line.appendChild(what);
        line.appendChild(this._buildTrack({
            color: this.COLORS[symptom.system] || this.COLORS.other,
            points: !span ? [] : symptom.entries.filter(function(e) {
                return e.time && e.time >= span.from;
            }).reverse().map(function(e) {
                return {
                    at: self._percent(e.time, span), entry: e,
                    size: self.SIZE[e.record.intensity] || self.SIZE.mid
                };
            })
        }));
        row.appendChild(line);
        if (!symptom.entries.length) return row;

        line.type = "button";
        line.classList.add("sl-opens");
        line.appendChild(this._el("span", "sl-arrow"));
        var list = this._el("ul", "sl-entries");
        list.id = "sl-entries-" + this._symptoms.indexOf(symptom);
        line.setAttribute("aria-controls", list.id);
        row.appendChild(list);

        function show() {
            line.setAttribute("aria-expanded", String(symptom.open));
            list.hidden = !symptom.open;
            if (symptom.open && !list.firstChild) {
                symptom.entries.forEach(function(e) { list.appendChild(self._buildEntry(e.record)); });
            }
        }
        line.addEventListener("click", function() {
            symptom.open = !symptom.open;
            show();
            self._allButton.textContent = self._allOpen() ? "Close all" : "Open all";
        });
        show();
        return row;
    },

    _countText: function(symptom, span) {
        var all = symptom.entries.length;
        if (!all) return "No entries yet";
        var newest = symptom.entries[0];
        if (!newest.time) return this._count(all, "entry", "entries") + ", without a date";
        var earlier = symptom.entries.filter(function(e) { return e.time && e.time < span.from; }).length;
        var text = !earlier ? this._count(all, "entry", "entries")
            : earlier === all ? "None in this time" : (all - earlier) + " of " + all + " entries shown";
        return text + (all === 1 && !earlier ? ", on " : ", last on ") + formatDate(newest.record.episode_date);
    },

    /** One entry in words. What the record leaves empty is left out. */
    _buildEntry: function(record) {
        var self = this, item = this._el("li", "sl-entry");
        var when = this._el("p", "sl-entry-when", [
            record.episode_date ? formatDate(record.episode_date) : "Date not noted",
            clockText(record.time_of_day)
        ].filter(Boolean).join(", "));
        if (record.intensity) {
            var strength = this._el("span", "sl-strength", this.STRENGTH[record.intensity] || record.intensity);
            strength.prepend(this._dot(this.SIZE[record.intensity] || this.SIZE.mid));
            when.appendChild(strength);
        }
        item.appendChild(when);
        if (record.description) item.appendChild(this._el("p", "sl-entry-what", record.description));

        var facts = this._el("dl", "sl-facts");
        [
            ["What helped", record.resolution_notes],
            ["Triggers", record.triggers],
            ["How long", record.duration],
            ["Ended", record.end_date ? formatDate(record.end_date) : ""],
            ["Linked medicine", record.linked_medication_id]
        ].forEach(function(fact) {
            if (!fact[1]) return;
            var pair = self._el("div");
            pair.appendChild(self._el("dt", "", fact[0]));
            pair.appendChild(self._el("dd", "", fact[1]));
            facts.appendChild(pair);
        });
        if (facts.firstChild) item.appendChild(facts);
        return item;
    },

    _allOpen: function() {
        var opening = this._shown().filter(function(s) { return s.entries.length; });
        return opening.length > 0 && opening.every(function(s) { return s.open; });
    },

    _buildKey: function() {
        var self = this, key = this._el("p", "sl-key");
        ["low", "mid", "high"].forEach(function(strength) {
            var item = self._el("span", "sl-key-item", self.STRENGTH[strength]);
            item.prepend(self._dot(self.SIZE[strength]));
            key.appendChild(item);
        });
        var joined = this._el("span", "sl-key-item", "3 entries close together");
        var mark = this._dot(this.JOINED_SIZE);
        mark.textContent = "3";
        joined.prepend(mark);
        key.appendChild(joined);
        return key;
    },

    // ── Several symptoms at about the same time ────────────

    _buildTogether: function(shown, span) {
        var self = this, hidden = this._hidden;
        var total = shown.filter(function(s) { return s.entries.length; }).length;
        var list = this._el("ul", "sl-together");
        this._clusters.slice().reverse().forEach(function(cluster) {
            var names = [];
            (cluster.symptoms || []).forEach(function(s) {
                if (!hidden[s.body_system] && names.indexOf(s.symptom_name) < 0) names.push(s.symptom_name);
            });
            if (names.length < 2 || !span || self._time(cluster.window_end) < span.from) return;
            var item = self._el("li");
            item.appendChild(self._el("strong", "", self._datesText(cluster.window_start, cluster.window_end)));
            item.appendChild(self._el("span", "", self._togetherText(names, total)));
            list.appendChild(item);
        });
        if (!list.firstChild) return null;

        var card = this._el("section", "card");
        card.appendChild(this._el("h2", "sl-heading", "Several symptoms at about the same time"));
        card.appendChild(this._el("p", "sl-note", "In each group, every entry was logged within two weeks of another one. "
            + "That they came up together doesn't show why."));
        card.appendChild(list);
        card.appendChild(this._el("p", "sl-note", "Ask your doctor: These came up around the same time. Could any of them belong together?"));
        return card;
    },

    /** A group that holds nearly everything says nothing about which symptoms belong together. */
    _togetherText: function(names, total) {
        if (names.length <= 6 || names.length < total * 0.75) return names.join(", ");
        return (names.length === total ? "All " + total + " symptoms" : names.length + " of the " + total + " symptoms")
            + " came up in this time, so no single group stands out.";
    },

    // ── Medicines ──────────────────────────────────────────

    _buildMedicines: function(span) {
        var self = this, medicines = this._medicines;
        if (!medicines.length) return null;

        var card = this._el("section", "card");
        card.appendChild(this._el("h2", "sl-heading", "Medicines"));
        var list = this._el("div", "sl-medicines");
        list.id = "sl-medicines";
        if (span) list.appendChild(this._scaleLine(this._el("span")));
        medicines.forEach(function(medicine) {
            var line = self._el("div", "sl-line");
            var what = self._el("span", "sl-what");
            what.appendChild(self._el("span", "sl-name", medicine.name));
            what.appendChild(self._el("span", "sl-count", self._takenText(medicine)));
            line.appendChild(what);
            line.appendChild(self._buildTrack({ points: [], medicine: medicine, span: span }));
            list.appendChild(line);
        });

        var button = this._button("", function() {
            self._medicinesOpen = !self._medicinesOpen;
            show();
            self._place();
        });
        button.setAttribute("aria-controls", list.id);
        function show() {
            list.hidden = !self._medicinesOpen;
            button.setAttribute("aria-expanded", String(self._medicinesOpen));
            button.textContent = self._medicinesOpen ? "Hide the medicines"
                : "Show " + self._count(medicines.length, "medicine", "medicines");
        }
        show();
        card.appendChild(button);
        card.appendChild(list);
        return card;
    },

    _takenText: function(medicine) {
        function month(time) {
            return new Date(time).toLocaleDateString("en-US", { month: "long", year: "numeric" });
        }
        var text = medicine.from && medicine.to ? month(medicine.from) + " to " + month(medicine.to)
            : medicine.from ? "since " + month(medicine.from)
            : medicine.to ? "until " + month(medicine.to) : "no dates noted";
        var known = !medicine.status || medicine.status === "active" || medicine.status === "unknown";
        return medicine.to || known ? text : text + ", " + medicine.status;
    },

    // ── Marks and month names ──────────────────────────────

    _buildTrack: function(track) {
        track.el = this._el("span", "sl-track");
        track.el.setAttribute("aria-hidden", "true");
        this._tracks.push(track);
        return track.el;
    },

    _percent: function(time, span) {
        return (time - span.from) / (span.to - span.from) * 100;
    },

    /** Puts month names, lines and marks where they belong at the width there is now. */
    _place: function() {
        var self = this, span = this._span();
        if (!span) return;
        var pen = document.createElement("canvas").getContext("2d");
        var labels = {};
        function labelsAt(el) {
            var width = el.clientWidth;
            if (!labels[width]) {
                pen.font = "14px " + getComputedStyle(el).fontFamily;
                labels[width] = self._monthLabels(span, width, function(text) { return pen.measureText(text).width; });
            }
            return labels[width];
        }
        this._scales.forEach(function(scale) {
            if (!scale.clientWidth) return;  // the medicines are closed
            scale.replaceChildren.apply(scale, labelsAt(scale).map(function(label) {
                return self._at(self._el("span", "sl-month", label.text), label.at);
            }));
        });
        this._tracks.forEach(function(track) {
            if (!track.el.clientWidth) return;
            var parts = labelsAt(track.el).map(function(label) {
                return self._at(self._el("span", "sl-tick"), label.at);
            });
            if (track.medicine) {
                var bar = self._medicineBar(track.medicine, span);
                if (bar) parts.push(bar);
            }
            self._joinMarks(track.points, track.el.clientWidth).forEach(function(mark) {
                parts.push(self._buildMark(mark, track.color));
            });
            track.el.replaceChildren.apply(track.el, parts);
        });
    },

    /**
     * The months that are named: as many as fit beside each other. The first one and each
     * new year carry the year. Over several years only the years are named.
     */
    _monthLabels: function(span, width, widthOf) {
        var self = this, first = new Date(span.from), gap = 14;
        var years = (span.to - span.from) / (365.25 * 86400000);
        var steps = years > 3 ? [12, 24, 60, 120] : [1, 2, 3, 6, 12, 24], labels;
        for (var i = 0; i < steps.length; i++) {
            labels = [];
            var step = steps[i], yearShown = null;
            var month = new Date(first.getFullYear(), step < 12 ? first.getMonth() : 0, 1);
            for (; month < span.to; month = new Date(month.getFullYear(), month.getMonth() + step, 1)) {
                var year = month.getFullYear();
                var name = month.toLocaleDateString("en-US", { month: "short" });
                var text = step >= 12 ? String(year) : year === yearShown ? name : name + " " + year;
                yearShown = year;
                labels.push({
                    text: text, width: widthOf(text),
                    at: Math.max(0, self._percent(month.getTime(), span))
                });
            }
            // The rest of a year at the start, or a last month cut short, may have no room
            if (step >= 12 && labels[1] && !roomFor(0)) labels.shift();
            if (labels.length > 1 && !roomFor(labels.length - 1)) labels.pop();
            if (labels.every(function(label, n) { return roomFor(n); })) break;
        }
        function roomFor(n) {
            var end = labels[n + 1] ? labels[n + 1].at : 100;
            return (end - labels[n].at) / 100 * width >= labels[n].width + (labels[n + 1] ? gap : 0);
        }
        return labels;
    },

    /** Entries whose marks would touch become one mark. The points come oldest first. */
    _joinMarks: function(points, width) {
        var marks = [], joinedSize = this.JOINED_SIZE;
        points.forEach(function(point) {
            var mark = { at: point.at, size: point.size, points: [point] };
            // A joined mark is larger and stands elsewhere, so it can touch the one before it
            while (marks.length) {
                var before = marks[marks.length - 1];
                if ((mark.at - before.at) / 100 * width >= (mark.size + before.size) / 2 + 3) break;
                marks.pop();
                var together = before.points.concat(mark.points);
                mark = {
                    size: together.length > 99 ? joinedSize + 8 : joinedSize, points: together,
                    at: together.reduce(function(sum, p) { return sum + p.at; }, 0) / together.length
                };
            }
            marks.push(mark);
        });
        return marks;
    },

    _buildMark: function(mark, color) {
        var first = mark.points[0].entry.record, count = mark.points.length;
        var last = mark.points[count - 1].entry.record;
        var el = this._at(this._dot(mark.size), mark.at);
        el.style.background = color;
        if (count > 1) el.textContent = String(count);
        // The same as in the list, for whoever points at it. It never says anything the list doesn't.
        el.dataset.tip = count > 1
            ? count + " entries, " + this._datesText(first.episode_date, last.episode_date)
            : [formatDate(first.episode_date), clockText(first.time_of_day),
                (this.STRENGTH[first.intensity] || "").toLowerCase()].filter(Boolean).join(", ");
        el.classList.add(mark.at < 30 ? "sl-tip-right" : mark.at > 70 ? "sl-tip-left" : "sl-tip-middle");
        return el;
    },

    _medicineBar: function(medicine, span) {
        if (!medicine.from || medicine.from >= span.to || (medicine.to && medicine.to < span.from)) return null;
        var start = Math.max(0, this._percent(medicine.from, span));
        var end = medicine.to ? Math.min(100, this._percent(medicine.to, span)) : 100;
        var bar = this._at(this._el("span", "sl-bar"), start);
        bar.style.width = (end - start) + "%";
        // A round end is where it began or ended, a straight one where it goes on
        if (medicine.from >= span.from) bar.classList.add("sl-bar-begins");
        if (medicine.to && medicine.to <= span.to) bar.classList.add("sl-bar-ends");
        return bar;
    },

    // ── Small parts ────────────────────────────────────────

    _el: function(tag, className, text) {
        var el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined) el.textContent = text;
        return el;
    },

    _button: function(text, onClick) {
        var button = this._el("button", "btn btn-outline", text);
        button.type = "button";
        button.addEventListener("click", onClick);
        return button;
    },

    _at: function(el, percent) {
        el.style.left = percent + "%";
        return el;
    },

    _dot: function(size) {
        var dot = this._el("span", "sl-dot");
        dot.style.width = dot.style.height = size + "px";
        return dot;
    },

    _swatch: function(system) {
        var swatch = this._el("span", "sl-swatch");
        swatch.style.background = this.COLORS[system] || this.COLORS.other;
        return swatch;
    },

    _label: function(system) {
        return this.LABELS[system] || system;
    },

    _count: function(number, one, many) {
        return number + " " + (number === 1 ? one : many);
    },

    /** "Sep 10 to Sep 20, 2025", or just the day when both are the same. */
    _datesText: function(from, to) {
        var first = formatDate(from), last = formatDate(to);
        if (first === last) return last;
        var sameYear = first.slice(-4) === last.slice(-4);
        return (sameYear ? first.replace(/, \d{4}$/, "") : first) + " to " + last;
    }
};
