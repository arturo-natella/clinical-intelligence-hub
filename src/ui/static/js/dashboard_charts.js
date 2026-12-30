/* ══════════════════════════════════════════════════════════
   DashboardCharts — the charts on the dashboard

   Names, bars and range markers are plain HTML with positions in
   percent, so they follow every width by themselves and a name is
   written out in full. Only the line of a single test is an SVG
   drawn for a width (js/chart_width.js draws it again).
   Text is in text colors; a color beside it says what it means.
   ══════════════════════════════════════════════════════════ */

var DashboardCharts = {

    // One hue from strong to pale, for parts of a whole
    parts: ["#5a8ffc", "#7eb6e8", "#48c4b0", "#9b8be0", "#8ba8e8", "#6bd4a8", "#68c8d8", "#b8c4d8"],

    // Meaning, not decoration: how serious
    severity: {
        critical: "#e5484d", high: "#e0814f", moderate: "#d6b04a", low: "#58b888",
        outside: "#8f96a3",  // outside its range, rated by nobody
    },

    colors: {
        line: "#5a8ffc", grid: "#2a2a2a", surface: "#171717",
        text: "#a3a3a3", textBright: "#f5f5f5",
        inRange: "#48A878", outRange: "#f05545",
    },

    // More tests than this are behind a button
    MAX_TRENDS: 12,

    _clear: function(el) {
        while (el.firstChild) el.removeChild(el.firstChild);
    },

    // ══════════════════════════════════════════════════════
    //  LAB TRENDS — a small line per test, a large one on request
    // ══════════════════════════════════════════════════════

    /**
     * tests = { "HbA1c": [{ date, value, unit, ref_low, ref_high }, ...], ... }
     *
     * Each test has its own scale: percent, mg/dL and mmHg on one axis would
     * press the small numbers flat against the bottom.
     */
    renderTrends: function(containerId, tests, showAll) {
        var el = document.getElementById(containerId);
        if (!el || typeof d3 === "undefined") return;
        this._clear(el);
        var self = this;
        var names = Object.keys(tests);
        var shown = showAll ? names : names.slice(0, this.MAX_TRENDS);
        var list = d3.select(el).append("div").attr("class", "dash-trends");

        shown.forEach(function(name, i) {
            var points = tests[name];
            var last = points[points.length - 1], first = points[0], newer = last.newer;
            var card = list.append("button").attr("type", "button").attr("class", "dash-trend")
                .on("click", function() { self._renderTrend(containerId, tests, name, showAll); });
            card.append("span").attr("class", "dash-trend-name").text(name);
            card.append("span").attr("class", "dash-trend-value").text(newer ? newer.text : self._withUnit(last));
            card.append("span").attr("class", "dash-trend-since")
                .text("was " + (newer ? last : first).value + " in " + formatDate((newer ? last : first).date.slice(0, 7)));
            card.append("span").attr("class", "dash-trend-line").attr("id", containerId + "-line-" + i);
            Sparkline.render(containerId + "-line-" + i, points, { height: 44, strokeWidth: 2 });
        });

        if (shown.length < names.length) {
            d3.select(el).append("button").attr("type", "button").attr("class", "btn btn-outline btn-sm dash-more")
                .on("click", function() { self.renderTrends(containerId, tests, true); })
                .text("Show all " + names.length + " tests");
        }
    },

    _withUnit: function(point) {
        return point.value + (point.unit ? " " + point.unit : "");
    },

    /** One test, large: every value written at its point, the normal range behind the line. */
    _renderTrend: function(containerId, tests, name, showAll) {
        var el = document.getElementById(containerId);
        this._clear(el);
        var self = this;
        var head = d3.select(el).append("div").attr("class", "dash-trend-head");
        var points = tests[name];
        var last = points[points.length - 1];
        var title = head.append("div");
        title.append("div").attr("class", "dash-trend-name").text(name);
        title.append("div").attr("class", "dash-trend-since").text(
            (last.newer ? "Newest: " + last.newer.text + " on " + formatDate(last.newer.date)
                + ". It isn't an exact number, so the line ends before it, with " : "")
            + self._withUnit(last) + " on " + formatDate(last.date) + (last.marked ? ", marked " + last.marked : "")
            + (last.ref_low != null && last.ref_high != null
                ? (last.typical ? ". Typical range " : ". Reference range ") + last.ref_low + " to " + last.ref_high : ""));
        head.append("button").attr("type", "button").attr("class", "btn btn-outline btn-sm")
            .on("click", function() { self.renderTrends(containerId, tests, showAll); })
            .text("Back to all tests");
        var plot = document.createElement("div");
        el.appendChild(plot);
        drawToWidth(plot, function(width) { self._drawTrend(plot, width, points); });
    },

    _drawTrend: function(plot, W, points) {
        this._clear(plot);
        var c = this.colors, H = 240;
        var margin = { top: 28, right: 28, bottom: 30, left: 46 };
        var w = W - margin.left - margin.right, h = H - margin.top - margin.bottom;
        var data = points.map(function(p) { return { date: parseLocalDate(p.date), value: +p.value, from: p }; });
        var last = points[points.length - 1];
        var low = last.ref_low != null ? +last.ref_low : null, high = last.ref_high != null ? +last.ref_high : null;

        var values = data.map(function(d) { return d.value; }).concat([low, high].filter(function(v) { return v != null; }));
        var room = (d3.max(values) - d3.min(values)) * 0.12 || 1;
        var x = d3.scaleTime().domain(d3.extent(data, function(d) { return d.date; })).range([0, w]);
        var y = d3.scaleLinear().domain([d3.min(values) - room, d3.max(values) + room]).range([h, 0]);

        var g = d3.select(plot).append("svg").attr("width", W).attr("height", H)
            .append("g").attr("transform", "translate(" + margin.left + "," + margin.top + ")");

        if (low != null && high != null) {
            g.append("rect").attr("width", w).attr("y", y(high)).attr("height", y(low) - y(high))
                .attr("fill", "rgba(72,168,120,0.14)");
        }
        g.append("g").selectAll("line").data(y.ticks(4)).enter().append("line")
            .attr("x2", w).attr("y1", y).attr("y2", y).attr("stroke", c.grid);

        var axes = [
            g.append("g").attr("transform", "translate(0," + h + ")").call(this._monthAxis(x, w)),
            g.append("g").call(d3.axisLeft(y).ticks(4).tickSize(0).tickPadding(8)),
        ];
        axes.forEach(function(axis) {
            axis.attr("font-family", "inherit").attr("font-size", "13px");
            axis.selectAll("text").attr("fill", c.text);
            axis.selectAll(".domain, line").attr("stroke", c.grid);
        });

        g.append("path").datum(data).attr("fill", "none").attr("stroke", c.line).attr("stroke-width", 2)
            .attr("d", d3.line().x(function(d) { return x(d.date); }).y(function(d) { return y(d.value); })
                .curve(d3.curveMonotoneX));
        g.append("g").selectAll("circle").data(data).enter().append("circle")
            .attr("cx", function(d) { return x(d.date); }).attr("cy", function(d) { return y(d.value); })
            .attr("r", 5).attr("fill", c.line).attr("stroke", c.surface).attr("stroke-width", 2)
            .append("title").text(function(d) { return formatDate(d.from.date) + ": " + d.from.value; });

        // The newest value first; an older one is written where it has room
        var free = Infinity;
        for (var i = data.length - 1; i >= 0; i--) {
            var at = x(data[i].date);
            if (free - at < 44) continue;
            free = at;
            g.append("text").attr("x", at).attr("y", y(data[i].value) - 11).attr("text-anchor", "middle")
                .attr("font-size", "13px").attr("font-weight", 600).attr("fill", c.textBright)
                .text(data[i].from.value);
        }
    },

    /** Months with their year, as many as fit side by side. */
    _monthAxis: function(x, width) {
        var from = x.domain()[0], to = x.domain()[1];
        var fit = Math.max(1, Math.floor(width / 90));
        var months = d3.timeMonth.count(from, to);
        if (months < 3) return d3.axisBottom(x).ticks(Math.min(fit, 4)).tickSize(0).tickPadding(10).tickFormat(d3.timeFormat("%b %-d"));
        var step = [1, 2, 3, 6, 12, 24, 60, 120].filter(function(n) { return months / n <= fit; })[0] || 240;
        var every = step < 12 ? d3.timeMonth.every(step) : d3.timeYear.every(step / 12);
        return d3.axisBottom(x).ticks(every).tickSize(0).tickPadding(10).tickFormat(d3.timeFormat("%b %Y"));
    },

    // ══════════════════════════════════════════════════════
    //  BARS — one row per name
    // ══════════════════════════════════════════════════════

    renderBars: function(containerId, items) {
        var el = document.getElementById(containerId);
        if (!el || typeof d3 === "undefined" || !items || !items.length) return;
        this._clear(el);
        var most = d3.max(items, function(d) { return d.value; }) || 1;
        var list = d3.select(el).append("div").attr("class", "dash-rows dash-rows--bars");
        items.forEach(function(d) {
            var row = list.append("div").attr("class", "dash-row");
            row.append("div").attr("class", "dash-row-name").text(d.label);
            row.append("div").attr("class", "dash-row-track")
                .append("div").attr("class", "dash-row-bar").attr("style", "width:" + (d.value / most * 100) + "%");
            row.append("div").attr("class", "dash-row-value").text(d.value);
        });
    },

    // ══════════════════════════════════════════════════════
    //  DONUT CHART — ring with center and legend
    // ══════════════════════════════════════════════════════

    renderDonut: function(containerId, segments, opts) {
        if (typeof d3 === "undefined") return;
        var el = document.getElementById(containerId);
        if (!el || !segments || !segments.length) return;
        this._clear(el);

        var self = this, size = opts.size, radius = size / 2 - 2;
        function color(seg, i) { return seg.color || self.parts[i % self.parts.length]; }

        var wrapper = d3.select(el).append("div").attr("class", "dash-donut");
        var g = wrapper.append("svg").attr("width", size).attr("height", size)
            .append("g").attr("transform", "translate(" + size / 2 + "," + size / 2 + ")");
        var arcs = d3.pie().value(function(d) { return d.value; }).sort(null)(segments);
        g.selectAll("path").data(arcs).enter().append("path")
            .attr("d", d3.arc().innerRadius(radius - opts.thickness).outerRadius(radius))
            .attr("fill", function(d, i) { return color(d.data, i); })
            .attr("stroke", this.colors.surface).attr("stroke-width", segments.length > 1 ? 2 : 0);
        g.append("text").attr("text-anchor", "middle").attr("dy", "0.1em")
            .attr("fill", this.colors.textBright).attr("font-size", "26px").attr("font-weight", 700)
            .text(opts.centerText);
        g.append("text").attr("text-anchor", "middle").attr("dy", "1.7em")
            .attr("fill", this.colors.text).attr("font-size", "13px").text(opts.centerLabel);

        var legend = wrapper.append("div").attr("class", "dash-legend");
        segments.forEach(function(seg, i) {
            var row = legend.append("div").attr("class", "dash-legend-row");
            row.append("span").attr("class", "dash-legend-key").attr("style", "background:" + color(seg, i));
            row.append("span").attr("class", "dash-legend-name").text(seg.label);
            row.append("span").attr("class", "dash-row-value").text(seg.value);
        });
    },

    // ══════════════════════════════════════════════════════
    //  RISK GAUGE — half-circle arc
    // ══════════════════════════════════════════════════════

    renderRiskGauge: function(containerId, score, maxScore) {
        if (typeof d3 === "undefined") return;
        var el = document.getElementById(containerId);
        if (!el) return;
        this._clear(el);

        score = Math.min(Math.max(score || 0, 0), maxScore);
        var part = score / maxScore;
        var level = part <= 0.3 ? "low" : part <= 0.6 ? "moderate" : part <= 0.8 ? "high" : "critical";
        var w = 112, h = 62, r = 52;
        // D3 angles: 0 = 12 o'clock, clockwise. Semicircle gauge = 9 → 3 o'clock.
        var start = -Math.PI / 2;
        var arc = d3.arc().innerRadius(r - 11).outerRadius(r).startAngle(start);
        var g = d3.select(el).append("svg").attr("width", w).attr("height", h)
            .append("g").attr("transform", "translate(" + w / 2 + "," + (h - 6) + ")");
        g.append("path").attr("d", arc({ endAngle: -start })).attr("fill", "#3d3d3d");
        g.append("path").attr("d", arc({ endAngle: start + part * Math.PI })).attr("fill", this.severity[level]);
        // Card eyebrow supplies the label — the gauge holds only the number.
        g.append("text").attr("y", -4).attr("text-anchor", "middle").attr("fill", this.colors.textBright)
            .attr("font-size", "24px").attr("font-weight", 700).text(score);
    },

    // ══════════════════════════════════════════════════════
    //  LAB RANGE BARS — value marker on reference range
    // ══════════════════════════════════════════════════════

    renderLabRangeBars: function(containerId, labs, opts) {
        var el = document.getElementById(containerId);
        if (!el || typeof d3 === "undefined" || !labs || !labs.length) return;
        this._clear(el);
        var self = this;
        var list = d3.select(el).append("div").attr("class", "dash-rows");

        labs.slice(0, (opts && opts.maxItems) || 8).forEach(function(lab) {
            // A value printed with "<" or beside other text is never a point on the bar.
            var val = LabResults.trendNumber(lab);
            var lo = lab.reference_low != null ? parseFloat(lab.reference_low) : null;
            var hi = lab.reference_high != null ? parseFloat(lab.reference_high) : null;
            var shown = LabResults.resultText(lab, true);
            var row = list.append("div").attr("class", "dash-row");
            row.append("div").attr("class", "dash-row-name").text(lab.test_name || lab.name || "?");
            var inside = val >= lo && val <= hi, marked = LabResults.isFlagged(LabResults.labFlag(lab));
            var flagShown = LabResults.flagText(lab.flag, true);
            // A flag the result already says ("Non-reactive") is not repeated.
            var withFlag = LabResults.labFlag(lab) && shown.toLowerCase().indexOf(flagShown.toLowerCase()) === -1
                ? shown + " (" + flagShown + ")" : shown;

            // The range says nothing about an INR on warfarin
            if (lo !== null && hi !== null && val !== null && !isNaN(lo) && !isNaN(hi) && hi > lo && !lab.own_goal) {
                // The range is the middle of the track; far outside stays on its end
                var at = Math.min(Math.max(((val - lo) / (hi - lo) + 0.4) / 1.8, 0), 1) * 100;
                var color = inside && !marked ? self.colors.inRange : self.colors.outRange;
                var track = row.append("div").attr("class", "dash-row-track dash-row-range");
                track.append("div").attr("class", "dash-range-band");
                track.append("div").attr("class", "dash-range-dot").attr("style", "left:" + at + "%; background:" + color);
                row.append("div").attr("class", "dash-row-value").text(marked || !inside ? withFlag : shown);
            } else {
                row.append("div").attr("class", "dash-row-value dash-row-words")
                    .text(withFlag + (lab.outside ? " (" + lab.outside.toLowerCase() + ")" : ""));
            }
        });
    },

    // ══════════════════════════════════════════════════════
    //  SEVERITY BAR — shares of the whole; the donut's legend names them
    // ══════════════════════════════════════════════════════

    renderSeverityBar: function(containerId, counts) {
        var el = document.getElementById(containerId);
        if (!el || typeof d3 === "undefined") return;
        this._clear(el);
        var self = this;
        var bar = d3.select(el).append("div").attr("class", "dash-severity-bar").attr("aria-hidden", "true");
        ["critical", "high", "moderate", "low", "outside"].forEach(function(key) {
            if (counts[key]) bar.append("div").attr("style", "flex:" + counts[key] + "; background:" + self.severity[key]);
        });
    },
};
