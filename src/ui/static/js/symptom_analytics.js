/**
 * Symptom Analytics — D3.js Visualizations
 *
 * Renders inside the Symptoms view "Analytics" sub-tab:
 *   1. Entries per month — a table of symptoms by month
 *   2. Time-of-day heatmap — 4×7 grid
 *   3. Correlation matrix — symptom co-occurrence
 *   4. Counter-evidence scorecards — bar/donut + verdict
 *   5. Trigger frequency chart
 *   6. AI Insights cards
 */

/* global d3 */

var SymptomAnalytics = {
    _data: null,
    _insights: null,
    _container: null,

    // ── Public API ──────────────────────────────────────

    load: function(containerId) {
        var self = this;
        self._container = document.getElementById(containerId);
        if (!self._container) return;

        // Clear previous content safely
        while (self._container.firstChild) {
            self._container.removeChild(self._container.firstChild);
        }

        // Loading state
        var loading = document.createElement("div");
        loading.style.cssText = "text-align:center; padding:40px; color:var(--text-muted);";
        loading.textContent = "Loading analytics...";
        self._container.appendChild(loading);

        Promise.all(["/api/symptom-analytics", "/api/symptoms"].map(function(url) {
            return fetch(url).then(function(r) { return r.json(); });
        }))
            .then(function(answers) {
                self._data = answers[0];
                self._symptoms = answers[1];
                self._render();
            })
            .catch(function(err) {
                while (self._container.firstChild) {
                    self._container.removeChild(self._container.firstChild);
                }
                var errEl = document.createElement("div");
                errEl.style.cssText = "text-align:center; padding:40px; color:var(--text-muted);";
                errEl.textContent = "Could not load analytics.";
                self._container.appendChild(errEl);
                console.error("Analytics load error:", err);
            });
    },

    _render: function() {
        var self = this;
        var c = self._container;
        while (c.firstChild) c.removeChild(c.firstChild);

        if (!self._data || self._data.summary.total_episodes === 0) {
            var empty = document.createElement("div");
            empty.style.cssText = "text-align:center; padding:60px; color:var(--text-muted);";
            empty.textContent = "Log a few episodes to see your analytics here.";
            c.appendChild(empty);
            return;
        }

        // Summary bar
        self._renderSummary(c);

        // Counter-evidence scorecards (the most important section)
        self._renderCounterScorecards(c);

        // Entries per month
        self._renderMonths(c);

        // Time-of-day heatmap
        self._renderTimeHeatmap(c);

        // Correlation matrix
        self._renderCorrelationMatrix(c);

        // Trigger chart
        self._renderTriggerChart(c);

        // AI Insights
        self._renderInsightsSection(c);
    },

    // ── Summary ─────────────────────────────────────────

    _renderSummary: function(parent) {
        var s = this._data.summary;
        var card = this._makeCard("Overview", parent);
        var grid = document.createElement("div");
        grid.style.cssText = "display:grid; grid-template-columns:repeat(auto-fit, minmax(140px,1fr)); gap:16px;";

        var stats = [
            { label: "Symptoms tracked", value: s.total_symptoms },
            { label: "Total episodes", value: s.total_episodes },
            { label: "Most active", value: s.most_active || "—" },
            { label: "Avg per symptom", value: s.avg_episodes_per_symptom },
        ];

        stats.forEach(function(stat) {
            var box = document.createElement("div");
            box.style.cssText = "text-align:center; padding:12px; background:var(--bg-inset); border-radius:8px;";
            var val = document.createElement("div");
            val.style.cssText = "font-size:24px; font-weight:700; color:var(--accent-primary);";
            val.textContent = stat.value;
            var lbl = document.createElement("div");
            lbl.style.cssText = "font-size:12px; color:var(--text-muted); margin-top:4px;";
            lbl.textContent = stat.label;
            box.appendChild(val);
            box.appendChild(lbl);
            grid.appendChild(box);
        });

        card.appendChild(grid);
    },

    // ── Counter-Evidence Scorecards ──────────────────────

    _renderCounterScorecards: function(parent) {
        var scorecards = this._data.counter_scorecards || [];
        if (scorecards.length === 0) return;

        var card = this._makeCard("Counter-Evidence Scorecards", parent);
        var sub = document.createElement("div");
        sub.style.cssText = "font-size:13px; color:var(--text-muted); margin-bottom:16px;";
        sub.textContent = "What your data says about your doctor's claims";
        card.appendChild(sub);

        var self = this;
        scorecards.forEach(function(sc) {
            self._renderSingleScorecard(card, sc);
        });
    },

    _renderSingleScorecard: function(parent, sc) {
        var wrapper = document.createElement("div");
        wrapper.style.cssText = "background:var(--bg-inset); border-radius:10px; padding:16px; margin-bottom:12px;";

        // Header: "Headaches — Doctor says: stress"
        var header = document.createElement("div");
        header.style.cssText = "display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;";

        var title = document.createElement("div");
        var nameSpan = document.createElement("span");
        nameSpan.style.cssText = "font-weight:600; color:var(--text-primary);";
        nameSpan.textContent = sc.symptom_name;
        var claimSpan = document.createElement("span");
        claimSpan.style.cssText = "color:var(--text-secondary); margin-left:8px;";
        claimSpan.textContent = "Doctor says: " + sc.doctor_claim;
        title.appendChild(nameSpan);
        title.appendChild(claimSpan);

        // Verdict badge
        var badge = document.createElement("span");
        var verdictColors = {
            "strongly_contradicts": { bg: "#22c55e33", text: "#22c55e", label: "Contradicts" },
            "inconclusive": { bg: "#eab30833", text: "#eab308", label: "Inconclusive" },
            "supports_claim": { bg: "var(--accent-primary-16)", text: "var(--accent-primary-text)", label: "Supports" },
            "insufficient_data": { bg: "#64748b33", text: "#94a3b8", label: "Need more data" },
            "review_text": { bg: "#64748b33", text: "#94a3b8", label: "Review text" },
        };
        var vc = verdictColors[sc.verdict] || verdictColors["insufficient_data"];
        badge.style.cssText = "flex-shrink:0; white-space:nowrap; padding:4px 12px; border-radius:12px; font-size:12px; font-weight:600; background:" + vc.bg + "; color:" + vc.text + ";";
        badge.textContent = vc.label;

        header.appendChild(title);
        header.appendChild(badge);
        wrapper.appendChild(header);

        // Scale distribution bar chart
        if (sc.measure_type === "scale" && sc.distribution) {
            var barContainer = document.createElement("div");
            barContainer.style.cssText = "display:flex; align-items:flex-end; gap:4px; min-height:60px; margin-bottom:8px;";

            var maxCount = Math.max.apply(null, sc.distribution.map(function(d) { return d.count; }));
            sc.distribution.forEach(function(d) {
                var barWrapper = document.createElement("div");
                barWrapper.style.cssText = "flex:1; display:flex; flex-direction:column; align-items:center;";

                var bar = document.createElement("div");
                var h = maxCount > 0 ? (d.count / maxCount * 50) : 0;
                bar.style.cssText = "width:100%; height:" + h + "px; background:var(--accent-primary); border-radius:3px 3px 0 0; min-height:2px;";

                var label = document.createElement("div");
                label.style.cssText = "font-size:13px; color:var(--text-muted); margin-top:4px;";
                label.textContent = d.level;

                var count = document.createElement("div");
                count.style.cssText = "font-size:13px; color:var(--text-secondary);";
                count.textContent = d.count > 0 ? d.count : "";

                barWrapper.appendChild(count);
                barWrapper.appendChild(bar);
                barWrapper.appendChild(label);
                barContainer.appendChild(barWrapper);
            });

            wrapper.appendChild(barContainer);

            // Mean line
            var meanLine = document.createElement("div");
            meanLine.style.cssText = "font-size:12px; color:var(--text-secondary); text-align:center;";
            meanLine.textContent = "Average: " + sc.mean + "/5 across " + sc.episode_count + " episodes";
            wrapper.appendChild(meanLine);
        }

        // Yes/No donut (simple percentage bars)
        if (sc.measure_type === "yes_no") {
            var pctBar = document.createElement("div");
            pctBar.style.cssText = "display:flex; height:24px; border-radius:12px; overflow:hidden; margin-bottom:8px;";

            var yesPart = document.createElement("div");
            yesPart.style.cssText = "width:" + sc.pct_yes + "%; background:var(--accent-primary); display:flex; align-items:center; justify-content:center; font-size:13px; color:#0a0a0a; font-weight:600;";
            if (sc.pct_yes >= 15) yesPart.textContent = "Yes " + sc.pct_yes + "%";

            var noPart = document.createElement("div");
            noPart.style.cssText = "width:" + sc.pct_no + "%; background:var(--border-loud); display:flex; align-items:center; justify-content:center; font-size:13px; color:var(--text-primary); font-weight:600;";
            if (sc.pct_no >= 15) noPart.textContent = "No " + sc.pct_no + "%";

            pctBar.appendChild(yesPart);
            pctBar.appendChild(noPart);
            wrapper.appendChild(pctBar);

            var countLabel = document.createElement("div");
            countLabel.style.cssText = "font-size:12px; color:var(--text-secondary); text-align:center;";
            countLabel.textContent = sc.yes_count + " yes, " + sc.no_count + " no across " + sc.episode_count + " episodes";
            wrapper.appendChild(countLabel);
        }

        // Archived badge
        if (sc.archived) {
            var archived = document.createElement("div");
            archived.style.cssText = "font-size:13px; color:var(--text-muted); font-style:italic; margin-top:8px;";
            archived.textContent = "Archived — data included in analytics";
            wrapper.appendChild(archived);
        }

        parent.appendChild(wrapper);
    },

    // ── Entries per month ───────────────────────────────

    /**
     * The months to show, "2025-09" to "2025-12": they end with the last entry,
     * not with today, so a diary with a pause still shows what is in it.
     */
    _months: function(symptoms) {
        var days = [];
        symptoms.forEach(function(s) {
            (s.episodes || []).forEach(function(ep) {
                if (!isNaN(parseLocalDate(ep.episode_date))) days.push(ep.episode_date.slice(0, 7));
            });
        });
        days.sort();
        var months = [];
        for (var month = days[days.length - 1]; month && month >= days[0] && months.length < 12;) {
            months.unshift(month);
            var before = parseLocalDate(month);
            before.setMonth(before.getMonth() - 1);
            month = localDateText(before).slice(0, 7);
        }
        return months;
    },

    _renderMonths: function(parent) {
        var symptoms = (this._symptoms || []).filter(function(s) { return (s.episodes || []).length; });
        var months = this._months(symptoms);
        if (!months.length) return;

        var card = this._makeCard("Entries per Month", parent);
        var sub = document.createElement("div");
        sub.style.cssText = "font-size:14px; color:var(--text-muted); margin-bottom:16px;";
        sub.textContent = months.length > 1
            ? "How often each symptom was logged, " + formatDate(months[0]) + " to " + formatDate(months[months.length - 1])
            : "How often each symptom was logged in " + formatDate(months[0]);
        card.appendChild(sub);

        function cell(tag, className, text) {
            var el = document.createElement(tag);
            if (className) el.className = className;
            el.textContent = text;
            return el;
        }

        var counts = symptoms.map(function(s) {
            return months.map(function(month) {
                return s.episodes.filter(function(ep) { return (ep.episode_date || "").slice(0, 7) === month; }).length;
            });
        });
        var most = Math.max.apply(null, [].concat.apply([1], counts));

        var table = document.createElement("table");
        table.className = "sa-months";
        var head = table.createTHead().insertRow();
        head.appendChild(cell("th", "", "Symptom"));
        months.forEach(function(month, i) {
            var name = formatDate(month).split(" ");
            var th = cell("th", "", name[0]);
            // The year where it changes
            th.appendChild(cell("span", "sa-year", i === 0 || month.slice(5) === "01" ? name[1] : "\u00a0"));
            head.appendChild(th);
        });
        var body = table.createTBody();
        symptoms.forEach(function(s, row) {
            var tr = body.insertRow();
            tr.appendChild(cell("th", "", s.symptom_name));
            counts[row].forEach(function(count) {
                var td = cell("td", "", count || "");
                if (count) td.style.background = "rgba(90, 143, 252, " + (0.25 + 0.42 * count / most) + ")";
                tr.appendChild(td);
            });
        });
        var scroller = document.createElement("div");
        scroller.style.overflowX = "auto";
        scroller.appendChild(table);
        card.appendChild(scroller);
    },

    // ── Time-of-Day Heatmap ─────────────────────────────

    _renderTimeHeatmap: function(parent) {
        var heatmaps = this._data.time_heatmap || [];
        if (heatmaps.length === 0) return;

        var card = this._makeCard("When Symptoms Cluster", parent);
        var sub = document.createElement("div");
        sub.style.cssText = "font-size:13px; color:var(--text-muted); margin-bottom:16px;";
        sub.textContent = "Time of day × day of week";
        card.appendChild(sub);

        heatmaps.forEach(function(hm) {
            var section = document.createElement("div");
            section.style.cssText = "margin-bottom:20px;";

            var label = document.createElement("div");
            label.style.cssText = "font-size:14px; font-weight:600; color:var(--text-primary); margin-bottom:8px;";
            label.textContent = hm.symptom_name + (hm.peak ? " — peaks " + hm.peak : "");
            section.appendChild(label);

            // Table grid
            var table = document.createElement("div");
            table.style.cssText = "display:grid; grid-template-columns:80px repeat(7, minmax(0, 1fr)); gap:3px;";

            // Header row
            var corner = document.createElement("div");
            table.appendChild(corner);
            hm.day_names.forEach(function(day) {
                var th = document.createElement("div");
                th.style.cssText = "text-align:center; font-size:13px; color:var(--text-muted); padding:4px 0;";
                th.textContent = day;
                table.appendChild(th);
            });

            // Data rows
            var maxVal = hm.max_count || 1;
            hm.time_slots.forEach(function(slot, si) {
                var rowLabel = document.createElement("div");
                rowLabel.style.cssText = "font-size:14px; color:var(--text-secondary); padding:4px 0; display:flex; align-items:center;";
                rowLabel.textContent = slot.charAt(0).toUpperCase() + slot.slice(1);
                table.appendChild(rowLabel);

                for (var di = 0; di < 7; di++) {
                    var cell = document.createElement("div");
                    var val = hm.grid[si][di];
                    var intensity = val / maxVal;
                    var bg = val > 0 ? "rgba(90, 143, 252, " + (0.25 + intensity * 0.42) + ")" : "var(--bg-inset)";
                    cell.style.cssText = "text-align:center; padding:6px 4px; border-radius:4px; font-size:14px; font-weight:600; min-height:32px; background:" + bg + "; color:" + (val > 0 ? "var(--text-primary)" : "var(--text-muted)") + ";";
                    cell.textContent = val > 0 ? val : "";
                    table.appendChild(cell);
                }
            });

            section.appendChild(table);
            card.appendChild(section);
        });
    },

    // ── Correlation Matrix ──────────────────────────────

    _renderCorrelationMatrix: function(parent) {
        var corr = this._data.correlations || {};
        if (!corr.names || corr.names.length < 2) return;

        var card = this._makeCard("Symptom Co-occurrence", parent);
        var sub = document.createElement("div");
        sub.style.cssText = "font-size:13px; color:var(--text-muted); margin-bottom:16px;";
        sub.textContent = "Which symptoms flare together (within 1-2 days)";
        card.appendChild(sub);

        // Pairs list. Two symptoms that never came together are not listed.
        var pairs = (corr.pairs || []).filter(function(pair) { return Math.round(pair.jaccard * 100) > 0; });
        if (!pairs.length) sub.textContent = "No two symptoms were logged within 1-2 days of each other.";
        pairs.forEach(function(pair) {
            var row = document.createElement("div");
            row.style.cssText = "display:flex; flex-wrap:wrap; align-items:center; gap:2px 12px; padding:10px 14px; background:var(--bg-inset); border-radius:8px; margin-bottom:8px;";

            var names = document.createElement("div");
            names.style.cssText = "font-weight:600; color:var(--text-primary); flex:1 1 220px;";
            names.textContent = pair.symptom_a + " ↔ " + pair.symptom_b;

            var score = document.createElement("div");
            var pct = Math.round(pair.jaccard * 100);
            score.style.cssText = "font-weight:600; color:var(--text-primary);";
            score.textContent = pct + "% overlap";

            var lag = document.createElement("div");
            lag.style.cssText = "font-size:14px; color:var(--text-muted);";
            lag.textContent = pair.avg_lag_days !== null ? "avg " + pair.avg_lag_days + " days apart" : "";

            row.appendChild(names);
            row.appendChild(score);
            row.appendChild(lag);
            card.appendChild(row);
        });
    },

    // ── Trigger Chart ───────────────────────────────────

    _renderTriggerChart: function(parent) {
        // "None identified" and "unknown" say that there was no trigger
        var triggers = (this._data.trigger_analysis || []).filter(function(t) {
            return !/^(none|no|unknown|unclear|n\/?a|not sure)\b/i.test(t.trigger);
        });
        if (triggers.length === 0) return;

        var card = this._makeCard("Top Triggers", parent);
        var sub = document.createElement("div");
        sub.style.cssText = "font-size:13px; color:var(--text-muted); margin-bottom:16px;";
        sub.textContent = "Most frequently reported triggers across all episodes";
        card.appendChild(sub);

        var maxCount = triggers[0] ? triggers[0].count : 1;

        triggers.slice(0, 8).forEach(function(t) {
            var row = document.createElement("div");
            row.style.cssText = "display:flex; align-items:center; gap:12px; margin-bottom:8px;";

            var label = document.createElement("div");
            label.style.cssText = "flex:0 0 38%; max-width:240px; font-size:14px; line-height:1.3; color:var(--text-primary);";
            label.textContent = t.trigger;

            var barBg = document.createElement("div");
            barBg.style.cssText = "flex:1; height:12px; background:var(--bg-inset); border-radius:4px; overflow:hidden;";

            var barFill = document.createElement("div");
            var w = Math.max(5, (t.count / maxCount) * 100);
            barFill.style.cssText = "height:100%; width:" + w + "%; background:var(--accent-primary); border-radius:0 4px 4px 0;";

            barBg.appendChild(barFill);

            var count = document.createElement("div");
            count.style.cssText = "width:30px; font-size:14px; color:var(--text-secondary); text-align:right;";
            count.textContent = t.count + "×";

            row.appendChild(label);
            row.appendChild(barBg);
            row.appendChild(count);
            card.appendChild(row);
        });
    },

    // ── AI Insights ─────────────────────────────────────

    _renderInsightsSection: function(parent) {
        var self = this;
        var card = self._makeCard("AI Insights", parent);

        var sub = document.createElement("div");
        sub.style.cssText = "font-size:13px; color:var(--text-muted); margin-bottom:12px;";
        sub.textContent = "Pattern detection across your symptom descriptions";
        card.appendChild(sub);

        // Loading initially
        var insightArea = document.createElement("div");
        insightArea.style.cssText = "min-height:60px;";
        card.appendChild(insightArea);

        // Fetch insights
        fetch("/api/symptom-analytics/insights", { method: "POST" })
            .then(function(r) { return r.json(); })
            .then(function(data) {
                self._insights = data;
                self._renderInsightCards(insightArea, data);
            })
            .catch(function() {
                var msg = document.createElement("div");
                msg.style.cssText = "color:var(--text-muted); font-size:13px;";
                msg.textContent = "Log more episodes for AI pattern detection.";
                insightArea.appendChild(msg);
            });
    },

    _renderInsightCards: function(container, data) {
        while (container.firstChild) container.removeChild(container.firstChild);

        var icons = {
            patterns: "🔍",
            connections: "🔗",
            counter_narratives: "📊",
            suggestions: "💡",
        };

        var sections = ["patterns", "connections", "counter_narratives", "suggestions"];
        var hasContent = false;

        sections.forEach(function(section) {
            var items = data[section] || [];
            if (items.length === 0) return;
            hasContent = true;

            items.forEach(function(item) {
                var card = document.createElement("div");
                card.style.cssText = "display:flex; gap:12px; padding:12px; background:var(--bg-inset); border-radius:8px; margin-bottom:8px; border-left:3px solid var(--accent-primary);";

                var icon = document.createElement("div");
                icon.style.cssText = "font-size:20px; flex-shrink:0;";
                icon.textContent = icons[section] || "•";

                var text = document.createElement("div");
                text.style.cssText = "font-size:13px; color:var(--text-secondary); line-height:1.5;";
                text.textContent = item.message || JSON.stringify(item);

                card.appendChild(icon);
                card.appendChild(text);
                container.appendChild(card);
            });
        });

        if (!hasContent) {
            var msg = document.createElement("div");
            msg.style.cssText = "color:var(--text-muted); font-size:13px; text-align:center; padding:20px;";
            msg.textContent = "Log more episodes for AI pattern detection.";
            container.appendChild(msg);
        }

        // Source badge
        if (data.source) {
            var badge = document.createElement("div");
            badge.style.cssText = "text-align:right; font-size:13px; color:var(--text-muted); margin-top:8px;";
            badge.textContent = data.source === "rule_based"
                ? "Found by fixed rules on this Mac, without an AI model" : "Found by the AI model on this Mac";
            container.appendChild(badge);
        }
    },

    // ── Helpers ──────────────────────────────────────────

    _makeCard: function(title, parent) {
        var card = document.createElement("div");
        card.style.cssText = "background:var(--bg-raised); border:1px solid var(--border-faint); border-radius:12px; padding:20px; margin-bottom:20px;";

        var h = document.createElement("h3");
        h.style.cssText = "font-size:16px; font-weight:600; color:var(--text-primary); margin:0 0 12px 0;";
        h.textContent = title;
        card.appendChild(h);

        parent.appendChild(card);
        return card;
    },
};
