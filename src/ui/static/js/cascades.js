/**
 * Biomarker Cascades
 *
 * What can go along with a lab result outside its range, in general. A chain starts
 * from a result in the patient's records, on top; what can go along with it stands
 * below, joined by arrows. One chain at a time.
 * Red = in the records and outside its range. Gray = general knowledge, with the
 * patient's result where the test was done.
 * Pressing a step shows its value and why doctors look at it.
 */

var BiomarkerCascades = {
    _overlay: null,
    _isOpen: false,
    _data: null,

    open: function() {
        if (this._isOpen) return;

        // Fetch cascade data
        fetch("/api/biomarker-cascades", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
        })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            BiomarkerCascades._data = data;
            BiomarkerCascades._buildOverlay(data);
        })
        .catch(function(err) {
            console.error("Cascade fetch failed:", err);
        });
    },

    close: function() {
        if (this._overlay && this._overlay.parentNode) {
            this._overlay.parentNode.removeChild(this._overlay);
        }
        this._overlay = null;
        this._isOpen = false;
    },

    _buildOverlay: function(data) {
        var self = this;

        // Create overlay
        var overlay = document.createElement("div");
        overlay.className = "cascade-overlay";
        this._overlay = overlay;
        this._isOpen = true;

        // Header
        var header = document.createElement("div");
        header.className = "cascade-header";

        var titleWrap = document.createElement("div");
        var title = document.createElement("div");
        title.className = "cascade-title";
        title.textContent = "Biomarker Cascades";
        titleWrap.appendChild(title);

        var subtitle = document.createElement("div");
        subtitle.className = "cascade-subtitle";
        subtitle.textContent = "What can go along with a lab result outside its range, in general. It doesn\u2019t say that you have it.";
        titleWrap.appendChild(subtitle);

        var closeBtn = document.createElement("button");
        closeBtn.className = "cascade-close";
        closeBtn.textContent = "\u00d7";
        closeBtn.setAttribute("aria-label", "Close");
        closeBtn.addEventListener("click", function() { self.close(); });

        header.appendChild(titleWrap);
        header.appendChild(closeBtn);
        overlay.appendChild(header);

        // Main content area
        var content = document.createElement("div");
        content.className = "cascade-content";

        if (!data.active_cascades || data.active_cascades.length === 0) {
            var empty = document.createElement("div");
            empty.className = "cascade-empty";
            empty.textContent = (data.left_out || []).length
                ? "No chain starts from your lab results."
                : "None of the results these chains start from is outside its range in your records.";
            this._addLeftOut(empty, data);
            content.appendChild(empty);
            overlay.appendChild(content);
            document.body.appendChild(overlay);
            return;
        }

        // Left panel: cascade list
        var leftPanel = document.createElement("div");
        leftPanel.className = "cascade-left-panel";

        var listTitle = document.createElement("div");
        listTitle.className = "cascade-list-title";
        listTitle.textContent = "Starting from your lab results";
        leftPanel.appendChild(listTitle);

        for (var i = 0; i < data.active_cascades.length; i++) {
            var cascade = data.active_cascades[i];
            var item = document.createElement("button");
            item.type = "button";
            item.className = "cascade-list-item";
            item.setAttribute("data-cascade", cascade.name);

            var itemName = document.createElement("div");
            itemName.className = "cascade-item-name";
            itemName.textContent = cascade.title;
            item.appendChild(itemName);

            var itemMeta = document.createElement("div");
            itemMeta.className = "cascade-item-meta";
            itemMeta.textContent = this._startsOf(cascade.name).map(function(d) { return self._valueText(d); }).join("; ")
                + " \u2014 " + cascade.category;
            item.appendChild(itemMeta);

            (function(cascadeName) {
                item.addEventListener("click", function() { self._showCascade(cascadeName); });
            })(cascade.name);

            leftPanel.appendChild(item);
        }
        this._addLeftOut(leftPanel, data);

        content.appendChild(leftPanel);

        // Right panel: the chosen cascade
        var graphPanel = document.createElement("div");
        graphPanel.className = "cascade-graph-panel";
        graphPanel.id = "cascade-graph";
        content.appendChild(graphPanel);

        // Detail panel (bottom)
        var detailPanel = document.createElement("div");
        detailPanel.className = "cascade-detail-panel";
        detailPanel.id = "cascade-detail";

        content.appendChild(detailPanel);

        overlay.appendChild(content);

        // Partner note
        var partnerNote = document.createElement("div");
        partnerNote.className = "cascade-partner-note";

        var headline = document.createElement("div");
        headline.className = "cascade-partner-headline";
        headline.textContent = "Understanding connections helps you ask better questions.";
        partnerNote.appendChild(headline);

        var body = document.createElement("div");
        body.className = "cascade-partner-body";
        body.textContent = "Red: a result in your records that\u2019s outside its range. Gray: what can go along with it, in general, mostly when a result is far outside its range. If you had the test, your result is in the box. An arrow doesn\u2019t say that this is what happened to you. It\u2019s a conversation starter for your doctor, not a diagnosis. Your doctor visit printout includes these chains.";
        partnerNote.appendChild(body);

        overlay.appendChild(partnerNote);

        document.body.appendChild(overlay);

        this._showCascade(data.active_cascades[0].name);
    },

    /** Results outside their range that no chain starts from, each with the reason. */
    _addLeftOut: function(parent, data) {
        if (!(data.left_out || []).length) return;
        var box = mapPart("div", "cascade-left-out", "Also outside the range in your records, but no chain starts from it:");
        var list = mapPart("ul", "");
        data.left_out.forEach(function(text) { list.appendChild(mapPart("li", "", text)); });
        box.appendChild(list);
        parent.appendChild(box);
    },

    _part: function(name) {
        function ofChain(d) { return d.cascade === name; }
        return { nodes: this._data.nodes.filter(ofChain), edges: this._data.edges.filter(ofChain) };
    },

    /** The patient's own results that a chain starts from. */
    _startsOf: function(name) {
        var part = this._part(name);
        return this._levels(part.nodes, part.edges)[0];
    },

    _showCascade: function(name) {
        var self = this;
        this._overlay.querySelectorAll(".cascade-list-item").forEach(function(item) {
            var chosen = item.getAttribute("data-cascade") === name;
            item.classList.toggle("active", chosen);
            item.setAttribute("aria-pressed", chosen ? "true" : "false");
        });

        var nodes = this._part(name).nodes, edges = this._part(name).edges;
        var panel = document.getElementById("cascade-graph");
        panel.textContent = "";
        var stage = mapPart("div", "map-stage cascade-steps");
        var boxes = {};
        this._levels(nodes, edges).forEach(function(level) {
            var row = mapPart("div", "cascade-level");
            level.forEach(function(d) {
                var box = boxes[d.id] = mapPart("button",
                    "cascade-step" + (d.patient_has ? " is-present" : ""), d.label);
                var value = self._valueText(d) || (d.measured ? "Yours: " + d.measured : "");
                if (value) box.appendChild(mapPart("span", "cascade-step-value", value));
                box.setAttribute("aria-pressed", "false");
                box.addEventListener("click", function() {
                    Object.keys(boxes).forEach(function(id) {
                        boxes[id].setAttribute("aria-pressed", id === d.id ? "true" : "false");
                    });
                    self._showNodeDetail(d, self._data);
                });
                row.appendChild(box);
            });
            stage.appendChild(row);
        });
        panel.appendChild(stage);
        var ask = mapPart("p", "cascade-ask");
        ask.appendChild(mapPart("strong", "", "Ask your doctor: "));
        ask.appendChild(document.createTextNode(
            this._data.active_cascades.find(function(c) { return c.name === name; }).question));
        panel.appendChild(ask);
        drawLinks(stage, edges.filter(function(e) { return boxes[e.source] && boxes[e.target]; })
            .map(function(e) { return { from: boxes[e.source], to: boxes[e.target] }; }), true);

        var detail = document.getElementById("cascade-detail");
        detail.textContent = "";
        detail.appendChild(mapPart("div", "cascade-detail-empty",
            "Press a step to read why doctors look at it."));
    },

    /** The steps in rows: each one below everything it can go along with. */
    _levels: function(nodes, edges) {
        var depth = {};
        nodes.forEach(function(n) { depth[n.id] = 0; });
        for (var round = 0; round < nodes.length; round++) {
            edges.forEach(function(e) {
                if (depth[e.source] + 1 > depth[e.target]) depth[e.target] = depth[e.source] + 1;
            });
        }
        var levels = [];
        nodes.forEach(function(n) {
            (levels[depth[n.id]] = levels[depth[n.id]] || []).push(n);
        });
        // Side by side in the order of the steps above them, so that fewer arrows cross.
        levels = levels.filter(Boolean);
        levels.forEach(function(level, i) {
            if (!i) return;
            var place = {};
            level.forEach(function(n) {
                var above = edges.filter(function(e) { return e.target === n.id; })
                    .map(function(e) { return levels[i - 1].findIndex(function(c) { return c.id === e.source; }); })
                    .filter(function(at) { return at >= 0; });
                place[n.id] = above.reduce(function(a, b) { return a + b; }, 0) / (above.length || 1);
            });
            level.sort(function(a, b) { return place[a.id] - place[b.id]; });
        });
        return levels;
    },

    /** The patient's result for a step, by the test's own name. For an interpretation: the result doctors look at. */
    _valueText: function(d) {
        var test = d.patient_test || d.related_test;
        if (!test) return "";
        var flag = LabResults.flagText(d.patient_flag || d.related_flag, false).toLowerCase();
        return test + ": " + (d.patient_value || d.related_value) + (flag ? ", " + flag : "");
    },

    _showNodeDetail: function(d, data) {
        var panel = document.getElementById("cascade-detail");
        if (!panel) return;

        while (panel.firstChild) panel.removeChild(panel.firstChild);

        // Node name + status
        var header = document.createElement("div");
        header.className = "cascade-detail-header";

        var statusDot = document.createElement("span");
        statusDot.className = d.patient_has ? "cascade-dot-active" : "cascade-dot-inactive";
        header.appendChild(statusDot);

        var nameEl = document.createElement("strong");
        nameEl.textContent = d.label;
        header.appendChild(nameEl);

        if (d.patient_has && d.patient_value) {
            var valEl = document.createElement("span");
            valEl.className = "cascade-detail-value";
            valEl.textContent = this._valueText(d) + (d.date ? " (" + d.date + ")" : "");
            header.appendChild(valEl);
        }

        panel.appendChild(header);

        // Find incoming and outgoing edges
        var incoming = [];
        var outgoing = [];
        for (var i = 0; i < data.edges.length; i++) {
            var e = data.edges[i];
            var srcId = (typeof e.source === "string") ? e.source : e.source.id;
            var tgtId = (typeof e.target === "string") ? e.target : e.target.id;
            if (tgtId === d.id) incoming.push(e);
            if (srcId === d.id) outgoing.push(e);
        }

        if (incoming.length > 0) {
            var inTitle = document.createElement("div");
            inTitle.className = "cascade-detail-section";
            inTitle.textContent = "Why doctors look at it, in general:";
            panel.appendChild(inTitle);

            for (var j = 0; j < incoming.length; j++) {
                var srcNode = this._findNode(data.nodes, incoming[j].source);
                var mech = document.createElement("div");
                mech.className = "cascade-detail-mech";
                mech.textContent = (srcNode ? srcNode.label : "?") + " \u2014 " + incoming[j].mechanism;
                panel.appendChild(mech);
            }
        }

        if (outgoing.length > 0) {
            var outTitle = document.createElement("div");
            outTitle.className = "cascade-detail-section";
            outTitle.textContent = "What can go along with it, in general:";
            panel.appendChild(outTitle);

            for (var k = 0; k < outgoing.length; k++) {
                var tgtNode = this._findNode(data.nodes, outgoing[k].target);
                var mechOut = document.createElement("div");
                mechOut.className = "cascade-detail-mech";
                mechOut.textContent = (tgtNode ? tgtNode.label : "?") + " \u2014 " + outgoing[k].mechanism;
                panel.appendChild(mechOut);
            }
        }

        // What it means for the visit
        var reassure = document.createElement("div");
        reassure.className = "cascade-reassure";
        if (d.patient_has) {
            reassure.textContent = "This result is outside its range in your records. Your doctor visit printout names it, with the question above.";
        } else if (d.related_test) {
            reassure.textContent = "Doctors look at this result for it: " + this._valueText(d) + (d.date ? " (" + d.date + ")" : "") + ". That alone doesn\u2019t mean that you have it.";
        } else if (d.measured) {
            reassure.textContent = "In your records: " + d.measured + ".";
        } else {
            reassure.textContent = "None of your lab results is about this, and this page looks at lab results only. Whether it matters for you is a question for your doctor.";
        }
        panel.appendChild(reassure);
    },

    _findNode: function(nodes, ref) {
        var id = (typeof ref === "string") ? ref : ref.id;
        for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].id === id) return nodes[i];
        }
        return null;
    },
};
