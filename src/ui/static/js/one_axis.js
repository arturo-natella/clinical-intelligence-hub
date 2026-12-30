/* The symptom tracker's chart, the one a doctor asked for: a card for each lab test with the
   medicines that act on it, every symptom under the medicine it was linked to, the other symptoms
   and what the records say happened, all on the same dates. src/report/one_axis.py works out what
   belongs on a card and also draws the printed ones. */
var OneAxis = (function() {
    var FEW = { cards: 3, symptoms: 5 };
    var RANGES = [[1, "1 year"], [2, "2 years"], [5, "5 years"], [0, "Everything"]];
    var sheet = null, everyCard = false, asked = [];  // asked: the words in the search field
    var open = {};  // open[test]: what the person opened on its card

    function el(tag, cls, text) {
        var node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function button(cls, text, act) {
        var node = el("button", cls, text);
        node.type = "button";
        node.onclick = act;
        return node;
    }

    function put(parent, cls, at, text) {
        var node = el("div", cls, text);
        node.style.left = at + "%";
        parent.appendChild(node);
        return node;
    }

    function unit(card) { return !card.unit ? "" : card.unit === "%" ? " %" : " " + card.unit; }

    /* Where a day lies on a card's time axis, in percent. place() in one_axis.py is the same. */
    function place(card, date) {
        var start = Date.parse(card.start);
        return Math.min(100, Math.max(0, 2 + 96 * (Date.parse(date) - start) / (Date.parse(card.end) - start)));
    }

    /* A card's rows, as rows_of() in one_axis.py: the medicines that act on the test, or all of them
       when others is set or none does, each with the symptoms linked to it; then the other symptoms. */
    function rowsOf(data, card, others) {
        function on(marks) {
            return marks.filter(function(mark) { return mark.date >= card.start && mark.date <= card.end; });
        }
        var medicines = data.medicines.map(function(row) {
            return { name: row.name, color: row.color, seen: on(row.seen), changes: on(row.changes),
                     bars: row.bars.filter(function(bar) { return !bar.to || bar.to > card.start; }) };
        }).filter(function(row) { return row.bars.length || row.seen.length; });
        var acting = medicines.filter(function(row) { return card.medicines.indexOf(row.name) >= 0; });
        var rest = medicines.length - acting.length, shown = others || !acting.length ? medicines : acting;
        if (others) shown = acting.concat(medicines.filter(function(row) { return acting.indexOf(row) < 0; }));
        var symptoms = data.symptoms.map(function(row) {
            return { name: row.name, medicine: row.medicine, checks: row.checks, entries: on(row.entries) };
        }).filter(function(row) { return row.entries.length; });
        symptoms.sort(function(a, b) { return b.entries.length - a.entries.length || (a.name < b.name ? -1 : 1); });
        shown.forEach(function(row) {
            row.felt = symptoms.filter(function(symptom) { return symptom.medicine === row.name; });
        });
        return { medicines: shown, rest: acting.length ? rest : 0, loose: symptoms.filter(function(symptom) {
            return !shown.some(function(row) { return row.name === symptom.medicine; });
        }) };
    }

    /* [{date, at, said: {kind: [words]}}]: every day something was written down on a card */
    function days(card, rows, events) {
        var found = {};
        function add(date, kind, text) {
            var day = found[date] = found[date] || { date: date, at: place(card, date), said: {} };
            (day.said[kind] = day.said[kind] || []).push(text);
        }
        function felt(symptom) {
            symptom.entries.forEach(function(entry) {
                add(entry.date, "Symptoms", symptom.name + (entry.strength ? " (" + entry.strength + ")" : "")
                    + (entry.text ? ": " + entry.text : "") + (symptom.medicine ? " (linked to " + symptom.medicine + ")" : ""));
            });
        }
        card.points.forEach(function(point) {
            add(point.date, "Result", card.name + " " + point.value + unit(card) + (point.outside ? ", outside the range" : ""));
        });
        rows.medicines.forEach(function(medicine) {
            medicine.changes.forEach(function(change) { add(change.date, "Medicines", change.text); });
            medicine.seen.forEach(function(mark) { add(mark.date, "Medicines", medicine.name + " " + mark.text); });
            medicine.felt.forEach(felt);
        });
        rows.loose.forEach(felt);
        events.forEach(function(event) { add(event.date, "Records", event.text); });
        return Object.keys(found).sort().map(function(date) { return found[date]; });
    }

    /* The day nearest to a place on the axis */
    function nearest(list, at) {
        var best = -1;
        list.forEach(function(day, i) {
            if (best < 0 || Math.abs(day.at - at) < Math.abs(list[best].at - at)) best = i;
        });
        return best;
    }

    function holds(text, words) {
        return words.some(function(word) { return text.toLowerCase().indexOf(word) >= 0; });
    }

    /* The cards for the words somebody typed: by the test's name, else by a medicine that acts on it
       or a symptom linked to one, else by any medicine or symptom of the time */
    function matching(data, words) {
        if (!words.length) return data.cards;
        function has(row) { return holds(row.name, words); }
        var ways = [has, function(card) {
            return holds(card.medicines.join(" "), words) || data.symptoms.some(function(row) {
                return has(row) && card.medicines.indexOf(row.medicine) >= 0;
            });
        }, function(card) {
            var rows = rowsOf(data, card, true);
            return rows.medicines.some(has) || rows.loose.some(has);
        }];
        for (var i = 0, found = []; i < ways.length && !found.length; i++) found = data.cards.filter(ways[i]);
        return found;
    }

    function row(name, cls) {
        var node = el("div", "ax-row"), cell = el("div", "ax-name", name), plot = el("div", "ax-plot " + (cls || ""));
        node.appendChild(cell);
        node.appendChild(plot);
        return { node: node, cell: cell, plot: plot };
    }

    /** "Typical range": it may be the app's own (loinc.is_typical_range). */
    function rangeText(card) { return card.range ? (card.typical ? "Typical range " : "Range ") + card.range : ""; }

    function labRow(card, choose) {
        var it = row("", "ax-plot--lab"), inner = el("div", "ax-inner"), newest = card.points[card.points.length - 1];
        it.cell.appendChild(el("span", "ax-now" + (newest.outside ? " ax-now--outside" : ""), newest.value + unit(card)));
        it.cell.appendChild(el("span", "ax-range", "newest result"));
        it.cell.appendChild(el("span", "ax-range", rangeText(card) || card.unfit || "No range in your records"));
        it.plot.appendChild(inner);
        if (card.band) {
            var band = el("div", "ax-band");
            band.style.bottom = card.band[0] + "%";
            band.style.height = (card.band[1] - card.band[0]) + "%";
            inner.appendChild(band);
        }
        card.scale.forEach(function(step) {
            var line = el("div", "ax-step");
            line.style.bottom = step.up + "%";
            line.appendChild(el("span", "", step.text));
            inner.appendChild(line);
        });
        var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        var line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
        svg.setAttribute("viewBox", "0 0 100 100");
        svg.setAttribute("preserveAspectRatio", "none");
        svg.setAttribute("aria-hidden", "true");
        line.setAttribute("points", card.points.map(function(point) {
            return place(card, point.date) + "," + (100 - point.up);
        }).join(" "));
        svg.appendChild(line);
        inner.appendChild(svg);
        card.points.forEach(function(point, i) {
            var at = place(card, point.date), dot = button("ax-dot" + (point.outside ? " ax-dot--outside" : "")
                + (point.away ? " ax-dot--away" : ""), "", function() { choose(i); });
            dot.style.left = at + "%";
            dot.style.bottom = point.up + "%";
            dot.setAttribute("aria-label", point.value + unit(card) + " on " + formatDate(point.date)
                + (point.outside ? ", outside the range" : "") + ". Show what was going on before it.");
            inner.appendChild(dot);
            if (point.label) {
                put(inner, "ax-value" + (point.below ? " ax-value--below" : ""), at, point.value).style.bottom = point.up + "%";
            }
        });
        return it.node;
    }

    function medicineRow(card, medicine) {
        var it = row(medicine.name);
        medicine.bars.forEach(function(bar) {
            var before = bar.from < card.start, from = before ? 0 : place(card, bar.from), to = bar.to ? place(card, bar.to) : 100;
            var node = put(it.plot, "ax-bar" + (before ? " ax-bar--before" : "") + (bar.to ? "" : " ax-bar--after"), from);
            node.style.width = Math.max(to - from, 0.6) + "%";
            node.style.background = medicine.color;
            node.dataset.text = bar.text;
            node.dataset.dose = bar.dose;
            node.appendChild(el("span", "", bar.text));
        });
        var named = medicine.seen[medicine.seen.length - 1];
        if (named && named.dose && !medicine.bars.length) it.cell.appendChild(el("span", "ax-times", " " + named.dose));
        medicine.seen.forEach(function(mark) {
            put(it.plot, "ax-seen", place(card, mark.date)).style.setProperty("--ax-color", medicine.color);
        });
        return it.node;
    }

    function symptomRow(card, symptom, under) {
        var it = row(symptom.name, "ax-plot--symptom"), times = symptom.entries.length;
        if (under) it.node.classList.add("ax-row--linked");
        it.cell.appendChild(el("span", "ax-times", times === 1 ? " once" : " " + times + " times"));
        if (!under && symptom.medicine) it.cell.appendChild(el("span", "ax-range", "you linked it to " + symptom.medicine));
        symptom.entries.forEach(function(entry) {
            put(it.plot, "ax-felt ax-felt--" + entry.size, place(card, entry.date));
            put(it.plot, "ax-when", 0, entry.day).dataset.at = place(card, entry.date);
        });
        return it.node;
    }

    function around(card, mine, draw) {
        var box = el("div", "ax-around"), index = mine.point, i;
        if (index === undefined) for (i = 0; i < card.points.length; i++) if (card.points[i].away && card.points[i].around.groups.length) index = i;
        if (index === undefined || index < 0) {
            box.classList.add("ax-around--closed");
            box.appendChild(button("btn btn-sm btn-outline", "What was going on before the newest result?", function() {
                mine.point = card.points.length - 1;
                draw();
            }));
            return box;
        }
        var point = card.points[index], head = el("div", "ax-around-head"), steps = el("div", "ax-around-steps"), said = point.around;
        head.appendChild(el("h4", "", point.away ? "What happened here?" : "What was going on then?"));
        [["Earlier result", index - 1], ["Later result", index + 1], ["Close", -1]].forEach(function(step) {
            var node = button("btn btn-sm btn-outline", step[0], function() { mine.point = step[1]; draw(); });
            node.disabled = step[0] !== "Close" && !card.points[step[1]];
            steps.appendChild(node);
        });
        head.appendChild(steps);
        box.appendChild(head);
        box.appendChild(el("p", "ax-around-title", said.title + ". This is what was written down in the " + said.days + " days before."));
        var groups = el("div", "ax-around-groups");
        said.groups.forEach(function(group) {
            var part = el("div"), list = el("ul");
            part.appendChild(el("h5", "", group.title));
            group.lines.concat(group.more ? ["and " + group.more + " more"] : [],
                group.title === "Medicines" && said.steady ? [said.steady] : []).forEach(function(text) {
                list.appendChild(el("li", "", text));
            });
            part.appendChild(list);
            groups.appendChild(part);
        });
        box.appendChild(groups);
        if (!said.groups.length) box.appendChild(el("p", "ax-none", "Nothing was written down in that time."));
        if (said.question) {
            var ask = el("p", "ax-ask");
            ask.appendChild(el("strong", "", "To ask your doctor: "));
            ask.appendChild(document.createTextNode("“" + said.question + "”"));
            box.appendChild(ask);
        }
        return box;
    }

    function summary(card, rows) {
        var box = el("div", "ax-sum");
        [["What the lab shows", card.summary.lab], ["What you reported", card.summary.felt]].forEach(function(part, i) {
            if (!part[1].length) return;
            var column = el("div");
            column.appendChild(el("h4", "", part[0]));
            part[1].forEach(function(text) { column.appendChild(el("p", "", text)); });
            if (i) rows.medicines.forEach(function(medicine) {
                medicine.felt.forEach(function(symptom) {
                    var fits = symptom.checks.filter(function(check) { return check.fits; }).length;
                    var more = el("details", "ax-checks"), list = el("ul");
                    more.appendChild(el("summary", "", symptom.name + " and " + medicine.name + ": " + fits + " of "
                        + symptom.checks.length + " checks fit"));
                    symptom.checks.forEach(function(check) {
                        list.appendChild(el("li", check.fits ? "ax-fits" : check.fits === null ? "ax-fits-open" : "ax-fits-not", check.text));
                    });
                    more.appendChild(list);
                    column.appendChild(more);
                });
            });
            box.appendChild(column);
        });
        return box;
    }

    /* Reading a card day by day, with the pointer or the arrow keys */
    function reading(chart, list) {
        var layer = el("div", "ax-over ax-over--top"), above = el("div", "ax-over ax-over--tip"), chosen = -1;
        var cursor = put(layer, "ax-cursor", 0), tip = put(above, "ax-tip", 0);
        tip.setAttribute("role", "status");
        function choose(index) {
            var day = list[chosen = index];
            cursor.style.display = tip.style.display = day ? "block" : "none";
            tip.textContent = "";
            if (!day) return;
            cursor.style.left = day.at + "%";
            tip.style.left = day.at <= 50 ? "calc(" + day.at + "% + 14px)" : "auto";
            tip.style.right = day.at <= 50 ? "auto" : "calc(" + (100 - day.at) + "% + 14px)";
            tip.appendChild(el("strong", "", formatDate(day.date)));
            ["Result", "Medicines", "Symptoms", "Records"].forEach(function(kind) {
                (day.said[kind] || []).forEach(function(text) { tip.appendChild(el("div", "", text)); });
            });
        }
        function follow(event) {
            var plot = layer.getBoundingClientRect();
            if (event.clientX < plot.left || event.clientX > plot.right) return choose(-1);
            var index = nearest(list, 100 * (event.clientX - plot.left) / plot.width);
            if (index !== chosen) choose(index);
        }
        chart.addEventListener("pointermove", follow);
        chart.addEventListener("pointerdown", follow);
        chart.addEventListener("pointerleave", function() { choose(-1); });
        chart.addEventListener("focusout", function() { choose(-1); });
        chart.addEventListener("keydown", function(event) {
            var to = { ArrowLeft: chosen - 1, ArrowRight: chosen + 1, Home: 0, End: list.length - 1, Escape: -1 }[event.key];
            if (to === undefined || !list.length) return;
            event.preventDefault();
            choose(event.key === "Escape" ? -1 : Math.min(list.length - 1, Math.max(0, chosen < 0 && event.key !== "Home" ? list.length - 1 : to)));
        });
        choose(-1);
        chart.appendChild(layer);
        chart.appendChild(above);
    }

    function draw(card) {
        var mine = open[card.name] = open[card.name] || {}, others = mine.others;
        if (others === undefined) others = sheet.medicines.some(function(row) {  // somebody looks for one of them
            return holds(row.name, asked) && card.medicines.indexOf(row.name) < 0;
        });
        var rows = rowsOf(sheet, card, others);
        rows.loose.sort(function(a, b) { return holds(b.name, asked) - holds(a.name, asked); });
        var box = el("section", "ax-card"), head = el("div", "ax-head"), chart = el("div", "ax"), over = el("div", "ax-over");
        var chips = el("div", "ax-chips"), dates = el("div", "ax-dates"), acting = card.medicines.length;
        function again() { box.replaceWith(draw(card)); fit(); }

        head.appendChild(el("h3", "", card.name));
        if (card.state) head.appendChild(el("span", "ax-state ax-state--" + card.state.kind, card.state.text));
        box.appendChild(head);
        var known = getLabGlossaryEntry(card.name);
        if (known) box.appendChild(el("p", "ax-means", known.summary));
        if (card.points.length) {
            var first = card.points[0], last = card.points[card.points.length - 1];
            box.appendChild(el("p", "ax-line", [(first === last ? "" : first.value + " → ") + last.value + unit(card), rangeText(card),
                acting ? acting + (acting === 1 ? " medicine acts on it" : " medicines act on it") : ""].filter(Boolean).join("  ·  ")));
        }

        chart.tabIndex = 0;
        chart.setAttribute("role", "group");
        chart.setAttribute("aria-label", card.name + " with medicines and symptoms from " + formatDate(card.start) + " to "
            + formatDate(card.end) + ". The left and right arrow keys read one day after the other.");
        chart.appendChild(over);
        rows.medicines.forEach(function(medicine) {
            medicine.changes.forEach(function(change) {
                var at = place(card, change.date), line = put(over, "ax-change", at), chip = put(chips, "ax-chip", at, change.short);
                line.style.borderColor = chip.style.borderColor = medicine.color;
                chip.dataset.at = at;
                chip.dataset.date = change.date;
            });
        });
        chart.appendChild(chips);
        if (card.points.length) chart.appendChild(labRow(card, function(i) { mine.point = i; again(); }));
        card.ticks.forEach(function(tick) {
            put(over, "ax-tick", place(card, tick.date));
            put(dates, "ax-date", place(card, tick.date), tick.text);
        });
        chart.appendChild(dates);

        if (rows.medicines.length) chart.appendChild(el("h4", "ax-kind", acting ? "Medicines" : "Medicines at the time"));
        rows.medicines.forEach(function(medicine) {
            chart.appendChild(medicineRow(card, medicine));
            medicine.felt.forEach(function(symptom) { chart.appendChild(symptomRow(card, symptom, true)); });
        });
        card.genes.forEach(function(gene) {
            var it = row("Gene result");
            it.node.classList.add("ax-row--gene");
            it.plot.appendChild(el("div", "ax-gene", gene.text));
            chart.appendChild(it.node);
        });
        if (rows.rest) chart.appendChild(button("btn btn-sm btn-outline ax-more", others ? "Only the medicines that act on " + card.name
            : "Show the " + rows.rest + " other medicine" + (rows.rest === 1 ? "" : "s") + " taken at the time",
            function() { mine.others = !others; again(); }));

        if (rows.loose.length) {
            chart.appendChild(el("h4", "ax-kind", rows.medicines.some(function(row) { return row.felt.length; })
                ? "Other symptoms you logged" : "Symptoms you logged"));
            rows.loose.slice(0, mine.symptoms ? rows.loose.length : FEW.symptoms).forEach(function(symptom) {
                chart.appendChild(symptomRow(card, symptom, false));
            });
            if (rows.loose.length > FEW.symptoms) chart.appendChild(button("btn btn-sm btn-outline ax-more", mine.symptoms
                ? "Show fewer symptoms" : "Show " + (rows.loose.length - FEW.symptoms) + " more symptoms",
                function() { mine.symptoms = !mine.symptoms; again(); }));
        }

        var events = sheet.events.filter(function(event) { return event.date >= card.start && event.date <= card.end; });
        var named = events.filter(function(event) { return event.kind !== "visit"; });
        if (named.length) {
            var order = { hospital: 0, condition: 1, procedure: 2, imaging: 3 }, it = row("From your records", "ax-plot--events");
            chart.appendChild(el("h4", "ax-kind", "What else was going on"));
            named.sort(function(a, b) { return order[a.kind] - order[b.kind]; }).forEach(function(event) {
                var at = place(card, event.date), text = event.text.length > 40 ? event.text.slice(0, 38).trim() + "…" : event.text;
                put(it.plot, "ax-mark", at);
                put(it.plot, "ax-event", at, text).dataset.at = at;
            });
            chart.appendChild(it.node);
        }
        reading(chart, days(card, rows, events));
        box.appendChild(chart);
        if (card.points.length) box.appendChild(around(card, mine, again));
        box.appendChild(summary(card, rows));
        return box;
    }

    /* Texts that would lie on another one give way: the first and the newest stay */
    function thin(nodes) {
        var shown = [];
        nodes.forEach(function(node, i) {
            node.style.visibility = "";
            var box = node.getBoundingClientRect(), last = shown[shown.length - 1];
            var over = last && box.left < last.box.right + 4;
            if (over && i === nodes.length - 1 && shown.length > 1) shown.pop().node.style.visibility = "hidden";
            else if (over) { node.style.visibility = "hidden"; return; }
            shown.push({ node: node, box: box });
        });
    }

    /* Texts go on as few lines as they need to stay apart. Those that find no room are left out:
       the reading box and the lists below have them. Returns the number of lines. */
    function pack(nodes, width, height, top, most) {
        var lines = [];
        nodes.forEach(function(node) {
            var size = node.offsetWidth, left = Math.min(Math.max(node.dataset.at / 100 * width - size / 2, 0), width - size), i = 0;
            while (lines[i] && lines[i].some(function(taken) { return left < taken[1] + 8 && taken[0] < left + size + 8; })) i++;
            node.style.left = left + "px";  // a hidden one too: left at its first place, it can make the page wider than the window
            node.style.visibility = i < most ? "" : "hidden";
            if (i >= most) return;
            (lines[i] = lines[i] || []).push([left, left + size]);
            node.style.top = top + i * height + "px";
        });
        return lines.length;
    }

    /* The day stands right of its dot, or left of it, where there is room. Every day is also in the
       reading box and, for the weeks before a result, in the list below the chart. */
    function daysBeside(plot) {
        var width = plot.offsetWidth, dots = plot.querySelectorAll(".ax-felt"), taken = 0;
        var at = Array.prototype.map.call(plot.querySelectorAll(".ax-when"), function(text) { return text.dataset.at / 100 * width; });
        plot.querySelectorAll(".ax-when").forEach(function(text, i) {
            var half = dots[i].offsetWidth / 2, size = text.offsetWidth, left = at[i] + half + 3;
            var ahead = i + 1 < at.length ? at[i + 1] - dots[i + 1].offsetWidth / 2 - 3 : width;
            if (left + size > ahead) left = at[i] - half - 3 - size;
            text.style.visibility = left >= taken ? "" : "hidden";
            text.style.left = Math.max(left, 0) + "px";
            taken = Math.max(at[i] + half, left >= taken ? left + size : 0) + 4;
        });
    }

    /* A text that doesn't fit into its bar stands beside it. Between two bars there's room
       for the dose at most; the summary below the chart has the rest. */
    function fit() {
        document.querySelectorAll("#one-axis-chart .ax").forEach(function(chart) {
            if (!chart.offsetWidth) return;
            function all(selector) { return Array.prototype.slice.call(chart.querySelectorAll(selector)); }
            var edge = chart.getBoundingClientRect().right, over = chart.querySelector(".ax-over").offsetWidth;
            thin(all(".ax-date"));
            thin(all(".ax-value"));
            var chips = all(".ax-chip").sort(function(a, b) { return a.dataset.date < b.dataset.date ? 1 : -1; });
            chart.querySelector(".ax-chips").style.height = pack(chips, over, 25, 0, 3) * 25 + "px";
            var events = chart.querySelector(".ax-plot--events");
            if (events) events.style.height = 24 + pack(all(".ax-event"), over, 22, 18, 3) * 22 + "px";
            all(".ax-plot--symptom").forEach(daysBeside);
            all(".ax-step span").forEach(function(text) {  // in a narrow window they stand in the plot: a value goes first
                var box = text.getBoundingClientRect();
                text.style.visibility = Array.from(all(".ax-value, .ax-dot")).some(function(node) {
                    var other = node.getBoundingClientRect();
                    return other.left < box.right + 4 && box.left < other.right + 4 && other.top < box.bottom && box.top < other.bottom;
                }) ? "hidden" : "";
            });
            all(".ax-bar").forEach(function(mark) {
                var text = mark.querySelector("span");
                mark.classList.remove("ax-beside", "ax-beside--right", "ax-beside--left", "ax-bare");
                var box = mark.getBoundingClientRect(), several = mark.parentNode.querySelectorAll(".ax-bar").length > 1;
                var fits = function(words) {
                    text.textContent = words;
                    return text.getBoundingClientRect().width + 16 <= box.width;
                };
                if (fits(mark.dataset.text) || (several && mark.dataset.dose && fits(mark.dataset.dose))) return;
                text.textContent = mark.dataset.text;
                if (several) mark.classList.add("ax-bare");
                else mark.classList.add("ax-beside", box.right + text.getBoundingClientRect().width + 16 < edge
                    ? "ax-beside--right" : "ax-beside--left");
            });
        });
    }

    function render() {
        var box = document.getElementById("one-axis-chart"), below = document.getElementById("one-axis-below");
        box.textContent = below.textContent = "";
        document.querySelectorAll("#one-axis-ranges button").forEach(function(node) {
            var on = Number(node.dataset.years) === sheet.years;
            node.classList.toggle("active", on);
            node.setAttribute("aria-pressed", String(on));
        });
        var drawn = { labs: sheet.cards.some(function(card) { return card.points.length; }),
                      bars: sheet.medicines.some(function(row) { return row.bars.length; }),
                      seen: sheet.medicines.some(function(row) { return row.seen.length; }),
                      typical: sheet.cards.some(function(card) { return card.typical; }) };
        document.querySelectorAll("[data-ax-key]").forEach(function(node) { node.hidden = !drawn[node.dataset.axKey]; });
        sheet.left_out.forEach(function(text) { below.appendChild(el("p", "ax-note", text)); });
        if (!sheet.cards.length) {
            box.appendChild(el("p", "ax-none", "There is nothing with a date to compare yet. Lab results and medicines "
                + "come from your records, symptoms from the Tracker tab."));
            return;
        }
        asked = document.getElementById("one-axis-search").value.toLowerCase().split(/\s+/).filter(Boolean);
        var cards = matching(sheet, asked);
        if (!cards.length) box.appendChild(el("p", "ax-none", "No test, medicine or symptom on these cards has that name."));
        cards.slice(0, everyCard ? cards.length : FEW.cards).forEach(function(card) { box.appendChild(draw(card)); });
        if (cards.length > FEW.cards) {
            var more = cards.length - FEW.cards;
            box.appendChild(button("btn btn-outline ax-more", everyCard ? "Show fewer tests" : "Show " + more + " more test" + (more === 1 ? "" : "s"),
                function() { everyCard = !everyCard; render(); }));
        }
        fit();
    }

    async function load(years) {
        if (years === undefined && sheet) years = sheet.years;
        var ranges = document.getElementById("one-axis-ranges"), box = document.getElementById("one-axis-chart");
        if (!ranges.children.length) {
            RANGES.forEach(function(range) {
                var node = button("btn btn-sm btn-outline timeline-filter", range[1], function() { load(range[0]); });
                node.dataset.years = range[0];
                ranges.appendChild(node);
            });
            window.addEventListener("resize", fit);
        }
        try {
            sheet = await api("/api/one-axis" + (years === undefined ? "" : "?years=" + years));
            open = {};
            render();
        } catch (e) {
            box.textContent = "";
            box.appendChild(el("p", "ax-none", "The chart could not be loaded. Your records are untouched."));
            box.appendChild(button("btn btn-sm btn-outline", "Try again", function() { load(years); }));
        }
    }

    return { load: load, search: function() { if (sheet) render(); }, days: days, matching: matching, nearest: nearest, pack: pack,
             place: place, rowsOf: rowsOf, rangeText: rangeText };
})();
