/**
 * Pharmacogenomic Collision Map
 *
 * Genes on the left, medicines on the right, joined by a line where they
 * collide (drawLinkMap). The line's color is the severity:
 * red = critical (avoid the drug or change its dose a lot),
 * orange = high, yellow = moderate.
 * A gray dot without a line = tested or taken, but no collision.
 *
 * Pressing a gene or a medicine shows its collisions and what to do.
 */

var PgxMap = {
    _overlay: null,
    _isOpen: false,
    _data: null,

    open: function() {
        if (this._isOpen) return;

        fetch("/api/pgx-collisions", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
        })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            PgxMap._data = data;
            PgxMap._buildOverlay(data);
        })
        .catch(function(err) {
            console.error("PGx fetch failed:", err);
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

        var overlay = document.createElement("div");
        overlay.className = "pgx-overlay";
        this._overlay = overlay;
        this._isOpen = true;

        // Header
        var header = document.createElement("div");
        header.className = "pgx-header";

        var titleWrap = document.createElement("div");
        var title = document.createElement("div");
        title.className = "pgx-title";
        title.textContent = "Pharmacogenomic Collision Map";
        titleWrap.appendChild(title);

        var subtitle = document.createElement("div");
        subtitle.className = "pgx-subtitle";
        subtitle.textContent = "How your genes affect the way your body processes medications";
        titleWrap.appendChild(subtitle);

        var closeBtn = document.createElement("button");
        closeBtn.className = "pgx-close";
        closeBtn.textContent = "\u00d7";
        closeBtn.setAttribute("aria-label", "Close");
        closeBtn.addEventListener("click", function() { self.close(); });

        header.appendChild(titleWrap);
        header.appendChild(closeBtn);
        overlay.appendChild(header);

        // Summary bar
        var summary = data.summary || {};
        if (summary.total_genes_tested > 0 || summary.total_collisions > 0) {
            var summaryBar = document.createElement("div");
            summaryBar.className = "pgx-summary-bar";

            var genesStat = document.createElement("span");
            genesStat.className = "pgx-summary-stat";
            var geneCount = summary.total_genes_tested || 0;
            genesStat.textContent = geneCount + " gene" + (geneCount === 1 ? "" : "s") + " on this map";
            summaryBar.appendChild(genesStat);

            if (summary.total_collisions > 0) {
                var collStat = document.createElement("span");
                collStat.className = "pgx-summary-stat pgx-stat-warn";
                collStat.textContent = summary.total_collisions + " collision" + (summary.total_collisions > 1 ? "s" : "") + " found";
                summaryBar.appendChild(collStat);

                if (summary.critical_count > 0) {
                    var critStat = document.createElement("span");
                    critStat.className = "pgx-summary-badge pgx-badge-critical";
                    critStat.textContent = summary.critical_count + " critical";
                    summaryBar.appendChild(critStat);
                }
                if (summary.high_count > 0) {
                    var highStat = document.createElement("span");
                    highStat.className = "pgx-summary-badge pgx-badge-high";
                    highStat.textContent = summary.high_count + " high";
                    summaryBar.appendChild(highStat);
                }
            } else {
                var safeStat = document.createElement("span");
                safeStat.className = "pgx-summary-stat";
                safeStat.textContent = "Nothing on this app's list";
                summaryBar.appendChild(safeStat);
            }

            overlay.appendChild(summaryBar);
        }

        // Main content
        var content = document.createElement("div");
        content.className = "pgx-content";

        var hasGenes = data.gene_nodes && data.gene_nodes.length > 0;
        var hasDrugs = data.drug_nodes && data.drug_nodes.length > 0;

        if (!hasGenes && !hasDrugs) {
            var empty = document.createElement("div");
            empty.className = "pgx-empty";
            empty.textContent = "No genetic data or medications found in your records. This map will show gene-drug interactions when both are present.";
            content.appendChild(empty);
            overlay.appendChild(content);
            document.body.appendChild(overlay);
            return;
        }

        // Graph panel
        var graphPanel = document.createElement("div");
        graphPanel.className = "pgx-graph-panel";
        graphPanel.id = "pgx-graph";
        content.appendChild(graphPanel);

        // Detail panel (bottom)
        var detailPanel = document.createElement("div");
        detailPanel.className = "pgx-detail-panel";
        detailPanel.id = "pgx-detail";

        var detailEmpty = document.createElement("div");
        detailEmpty.className = "pgx-detail-empty";
        detailEmpty.textContent = "Press a gene or a medicine to see what they do to each other.";
        detailPanel.appendChild(detailEmpty);

        content.appendChild(detailPanel);
        overlay.appendChild(content);

        // Partner note
        var partnerNote = document.createElement("div");
        partnerNote.className = "pgx-partner-note";

        var headline = document.createElement("div");
        headline.className = "pgx-partner-headline";
        headline.textContent = "Your genes are part of the picture.";
        partnerNote.appendChild(headline);

        var body = document.createElement("div");
        body.className = "pgx-partner-body";
        body.textContent = "This map shows where your genetic makeup may change how medications work in your body. Red connections mean a medication may be dangerous or ineffective based on your genes. Your doctor visit printout will include these findings so you can discuss them together.";
        partnerNote.appendChild(body);

        overlay.appendChild(partnerNote);
        document.body.appendChild(overlay);

        this._renderGraph(data);
    },

    _renderGraph: function(data) {
        var self = this;
        var edges = data.edges || [];
        var nodeLookup = {};
        (data.gene_nodes || []).concat(data.drug_nodes || []).forEach(function(node) {
            nodeLookup[node.id] = node;
        });
        function item(node, note, color, show) {
            return {
                id: node.id,
                name: node.label,
                note: note,
                color: node.no_collisions ? "#6b6b6b" : color,
                size: 18,
                press: function() { show.call(self, node, edges, nodeLookup); },
            };
        }

        drawLinkMap(document.getElementById("pgx-graph"), {
            leftTitle: "Your genes",
            rightTitle: "Your medicines",
            left: (data.gene_nodes || []).map(function(gene) {
                return item(gene, gene.phenotype, "#a07aff", self._showGeneDetail);
            }),
            right: (data.drug_nodes || []).map(function(drug) {
                return item(drug, drug.is_active ? "active" : "", "#5a8ffc", self._showDrugDetail);
            }),
            links: edges.filter(function(e) { return nodeLookup[e.source] && nodeLookup[e.target]; })
                .map(function(e) {
                    return { from: e.source, to: e.target, className: "pgx-line--" + e.severity };
                }),
            settle: "right",
        });

        // Start with the finding the map is highlighting instead of leaving
        // an unrelated medication detail visible by default.
        if (edges.length > 0) {
            self._showEdgeDetail(edges[0], nodeLookup);
        }
    },

    _showEdgeDetail: function(edge, nodeLookup) {
        var panel = document.getElementById("pgx-detail");
        if (!panel) return;
        while (panel.firstChild) panel.removeChild(panel.firstChild);

        var src = nodeLookup[edge.source] || {};
        var tgt = nodeLookup[edge.target] || {};

        // Header
        var header = document.createElement("div");
        header.className = "pgx-detail-header";

        var sevBadge = document.createElement("span");
        sevBadge.className = "pgx-sev-badge pgx-sev-" + edge.severity;
        sevBadge.textContent = edge.severity.toUpperCase();
        header.appendChild(sevBadge);

        var titleEl = document.createElement("strong");
        titleEl.textContent = (src.label || "?") + " \u00d7 " + (tgt.label || "?");
        header.appendChild(titleEl);

        panel.appendChild(header);

        // Phenotype
        if (src.phenotype) {
            var phenoEl = document.createElement("div");
            phenoEl.className = "pgx-detail-pheno";
            phenoEl.textContent = "Your genetic profile: " + src.label + " \u2014 " + src.phenotype;
            panel.appendChild(phenoEl);
        }

        // Risk
        var riskEl = document.createElement("div");
        riskEl.className = "pgx-detail-section";
        riskEl.textContent = "Risk: " + edge.risk;
        panel.appendChild(riskEl);

        // Action
        var actionEl = document.createElement("div");
        actionEl.className = "pgx-detail-action";
        actionEl.textContent = "To talk about with your doctor: " + edge.action;
        panel.appendChild(actionEl);

        if (edge.question) {
            var ask = document.createElement("div");
            ask.className = "pgx-reassure";
            ask.textContent = "Ask your doctor: “" + edge.question + "” It's in your printout too.";
            panel.appendChild(ask);
        }
    },

    _showGeneDetail: function(gene, edges, nodeLookup) {
        var panel = document.getElementById("pgx-detail");
        if (!panel) return;
        while (panel.firstChild) panel.removeChild(panel.firstChild);

        var header = document.createElement("div");
        header.className = "pgx-detail-header";

        var iconSpan = document.createElement("span");
        iconSpan.className = "pgx-gene-icon";
        iconSpan.textContent = "\u29EC";
        header.appendChild(iconSpan);

        var nameEl = document.createElement("strong");
        nameEl.textContent = gene.label;
        header.appendChild(nameEl);

        if (gene.phenotype) {
            var phenoSpan = document.createElement("span");
            phenoSpan.className = "pgx-detail-pheno-inline";
            phenoSpan.textContent = " \u2014 " + gene.phenotype;
            header.appendChild(phenoSpan);
        }

        panel.appendChild(header);

        // Find edges for this gene
        var geneEdges = [];
        for (var i = 0; i < edges.length; i++) {
            if (edges[i].source === gene.id) {
                geneEdges.push(edges[i]);
            }
        }

        if (geneEdges.length === 0) {
            var safeMsg = document.createElement("div");
            safeMsg.className = "pgx-detail-safe";
            safeMsg.textContent = "This app's list has nothing about this gene and the medicines you take. That doesn't mean it can't matter for them: ask your doctor or pharmacist.";
            panel.appendChild(safeMsg);
        } else {
            var collTitle = document.createElement("div");
            collTitle.className = "pgx-detail-section-title";
            collTitle.textContent = "Affected medications:";
            panel.appendChild(collTitle);

            for (var j = 0; j < geneEdges.length; j++) {
                var e = geneEdges[j];
                var drugNode = nodeLookup[e.target] || {};
                var item = document.createElement("div");
                item.className = "pgx-detail-collision-item";

                var badge = document.createElement("span");
                badge.className = "pgx-sev-badge pgx-sev-" + e.severity;
                badge.textContent = e.severity.toUpperCase();
                item.appendChild(badge);

                var drugName = document.createElement("span");
                drugName.textContent = " " + (drugNode.label || "?") + " \u2014 " + e.risk;
                item.appendChild(drugName);

                panel.appendChild(item);
            }
        }
    },

    _showDrugDetail: function(drug, edges, nodeLookup) {
        var panel = document.getElementById("pgx-detail");
        if (!panel) return;
        while (panel.firstChild) panel.removeChild(panel.firstChild);

        var header = document.createElement("div");
        header.className = "pgx-detail-header";

        var nameEl = document.createElement("strong");
        nameEl.textContent = drug.label;
        header.appendChild(nameEl);

        if (drug.is_active) {
            var activeTag = document.createElement("span");
            activeTag.className = "pgx-active-tag";
            activeTag.textContent = "Active Medication";
            header.appendChild(activeTag);
        }

        panel.appendChild(header);

        // Find edges targeting this drug
        var drugEdges = [];
        for (var i = 0; i < edges.length; i++) {
            if (edges[i].target === drug.id) {
                drugEdges.push(edges[i]);
            }
        }

        if (drugEdges.length === 0) {
            var safeMsg = document.createElement("div");
            safeMsg.className = "pgx-detail-safe";
            safeMsg.textContent = "This app's list has nothing about this medicine and your gene results. That doesn't mean they can't matter for it: ask your doctor or pharmacist.";
            panel.appendChild(safeMsg);
        } else {
            var collTitle = document.createElement("div");
            collTitle.className = "pgx-detail-section-title";
            collTitle.textContent = "Genetic interactions:";
            panel.appendChild(collTitle);

            for (var j = 0; j < drugEdges.length; j++) {
                var e = drugEdges[j];
                var geneNode = nodeLookup[e.source] || {};
                var item = document.createElement("div");
                item.className = "pgx-detail-collision-item";

                var badge = document.createElement("span");
                badge.className = "pgx-sev-badge pgx-sev-" + e.severity;
                badge.textContent = e.severity.toUpperCase();
                item.appendChild(badge);

                var geneName = document.createElement("span");
                geneName.textContent = " " + (geneNode.label || "?");
                if (geneNode.phenotype) {
                    geneName.textContent += " (" + geneNode.phenotype + ")";
                }
                geneName.textContent += " \u2014 " + e.action;
                item.appendChild(geneName);

                panel.appendChild(item);
            }
        }
    },
};
