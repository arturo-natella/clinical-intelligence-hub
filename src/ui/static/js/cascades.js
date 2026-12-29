/**
 * Biomarker Cascades
 *
 * Shows how one abnormal value can lead to the next: the causes on top,
 * what they can lead to below, joined by arrows. One cascade at a time.
 * Red = abnormal in the patient's records. Gray = not in the records.
 * Pressing a step shows its value and how it is connected.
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
        subtitle.textContent = "How your lab results connect — and what they could lead to";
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
            empty.textContent = "No active biomarker cascades detected in your lab results. This view will show connections when abnormal lab values are present.";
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
        listTitle.textContent = "Matching your lab results";
        leftPanel.appendChild(listTitle);

        for (var i = 0; i < data.active_cascades.length; i++) {
            var cascade = data.active_cascades[i];
            var item = document.createElement("button");
            item.type = "button";
            item.className = "cascade-list-item";
            item.setAttribute("data-cascade", cascade.name);

            var itemName = document.createElement("div");
            itemName.className = "cascade-item-name";
            itemName.textContent = cascade.name;
            item.appendChild(itemName);

            var itemMeta = document.createElement("div");
            itemMeta.className = "cascade-item-meta";
            itemMeta.textContent = cascade.active_nodes + " of " + cascade.total_nodes + " steps match your lab results \u2014 " + cascade.category;
            item.appendChild(itemMeta);

            (function(cascadeName) {
                item.addEventListener("click", function() { self._showCascade(cascadeName); });
            })(cascade.name);

            leftPanel.appendChild(item);
        }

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
        body.textContent = "These cascades show how one lab result can affect others over time. Red steps match an abnormal value in your lab results. Gray steps are effects to watch for. Your doctor visit printout will include these connections.";
        partnerNote.appendChild(body);

        overlay.appendChild(partnerNote);

        document.body.appendChild(overlay);

        this._showCascade(data.active_cascades[0].name);
    },

    _showCascade: function(name) {
        var self = this;
        this._overlay.querySelectorAll(".cascade-list-item").forEach(function(item) {
            var chosen = item.getAttribute("data-cascade") === name;
            item.classList.toggle("active", chosen);
            item.setAttribute("aria-pressed", chosen ? "true" : "false");
        });

        var nodes = this._data.nodes.filter(function(n) { return n.cascade === name; });
        var edges = this._data.edges.filter(function(e) { return e.cascade === name; });
        var panel = document.getElementById("cascade-graph");
        panel.textContent = "";
        var stage = mapPart("div", "map-stage cascade-steps");
        var boxes = {};
        this._levels(nodes, edges).forEach(function(level) {
            var row = mapPart("div", "cascade-level");
            level.forEach(function(d) {
                var box = boxes[d.id] = mapPart("button",
                    "cascade-step" + (d.patient_has ? " is-present" : ""), d.label);
                if (d.patient_has && d.patient_value) {
                    box.appendChild(mapPart("span", "cascade-step-value", self._valueText(d)));
                }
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
        drawLinks(stage, edges.filter(function(e) { return boxes[e.source] && boxes[e.target]; })
            .map(function(e) { return { from: boxes[e.source], to: boxes[e.target] }; }), true);

        var detail = document.getElementById("cascade-detail");
        detail.textContent = "";
        detail.appendChild(mapPart("div", "cascade-detail-empty",
            "Press a step to see what it can lead to and why."));
    },

    /** The steps in rows: each one below everything that leads to it. */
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
        // Side by side in the order of what leads to them, so that fewer arrows cross.
        levels = levels.filter(Boolean);
        levels.forEach(function(level, i) {
            if (!i) return;
            var place = {};
            level.forEach(function(n) {
                var causes = edges.filter(function(e) { return e.target === n.id; })
                    .map(function(e) { return levels[i - 1].findIndex(function(c) { return c.id === e.source; }); })
                    .filter(function(at) { return at >= 0; });
                place[n.id] = causes.reduce(function(a, b) { return a + b; }, 0) / (causes.length || 1);
            });
            level.sort(function(a, b) { return place[a.id] - place[b.id]; });
        });
        return levels;
    },

    _valueText: function(d) {
        var flag = LabResults.flagText(d.patient_flag, false).toLowerCase();
        return d.patient_value + (flag ? ", " + flag : "");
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
            valEl.textContent = this._valueText(d);
            header.appendChild(valEl);
        }

        panel.appendChild(header);

        // Cascade name
        var cascadeLabel = document.createElement("div");
        cascadeLabel.className = "cascade-detail-cascade";
        cascadeLabel.textContent = "Part of: " + d.cascade;
        panel.appendChild(cascadeLabel);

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
            inTitle.textContent = "Caused by:";
            panel.appendChild(inTitle);

            for (var j = 0; j < incoming.length; j++) {
                var srcNode = this._findNode(data.nodes, incoming[j].source);
                var mech = document.createElement("div");
                mech.className = "cascade-detail-mech";
                mech.textContent = (srcNode ? srcNode.label : "?") + " \u2192 " + incoming[j].mechanism;
                panel.appendChild(mech);
            }
        }

        if (outgoing.length > 0) {
            var outTitle = document.createElement("div");
            outTitle.className = "cascade-detail-section";
            outTitle.textContent = "Can lead to:";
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
            reassure.textContent = "This value is flagged in your records. I\u2019ll include the downstream connections in your doctor visit printout.";
        } else {
            reassure.textContent = "This hasn\u2019t shown up in your records yet \u2014 it\u2019s something your doctor may want to monitor.";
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
