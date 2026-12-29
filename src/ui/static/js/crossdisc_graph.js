/* ══════════════════════════════════════════════════════════
   Cross-Disciplinary Connection Map

     - Header with quick summary + orientation
     - Patterns on the left, the specialties they touch on the right,
       joined by lines (drawLinkMap)
     - Details of the pattern that was pressed beside the map
     - Legend + partner note
   ══════════════════════════════════════════════════════════ */

var CrossDiscGraph = {

    // Specialty color palette — 28 specialties, distinct hues
    _specColors: {
        "Cardiology":            "#C87850",
        "Neurology":             "#9B8BE0",
        "Pulmonology":           "#8BA8E8",
        "Nephrology":            "#5ED4C8",
        "Gastroenterology":      "#7AB0F0",
        "Hepatology":            "#6BD4A8",
        "Endocrinology":         "#6B9BF7",
        "Hematology":            "#C8A848",
        "Rheumatology":          "#68C8D8",
        "Dermatology":           "#E088B0",
        "Ophthalmology":         "#7EC4E8",
        "Allergy/Immunology":    "#D4A06B",
        "Nutrition":             "#8BD470",
        "Psychiatry":            "#C888D8",
        "Sleep Medicine":        "#7070C8",
        "Oncology":              "#D85858",
        "Genetics":              "#A0D0F0",
        "Vascular Medicine":     "#D87080",
        "Infectious Disease":    "#88C888",
        "Toxicology":            "#B8B868",
        "ENT":                   "#B09870",
        "Pain Medicine":         "#D8A088",
        "Geriatrics":            "#A8A8C8",
        "Clinical Pharmacology": "#90B8A0",
        "Orthopedics":           "#C0A080",
        "Obstetrics/Gynecology": "#D898C0",
        "Dentistry":             "#80C0B0",
        "Urology":               "#A0B8D8",
        // Canonical 29-specialty taxonomy names (cross_disciplinary.py)
        "Nutrition/Metabolic Medicine":    "#8BD470",
        "Genetics/Genomics":               "#A0D0F0",
        "Otolaryngology":                  "#B09870",
        "Pharmacology/Pharmacogenomics":   "#90B8A0",
        "Pathology":                       "#B888A8",
        "Radiology":                       "#88A8B8",
        "Surgery":                         "#C89078",
        "Integrative Medicine":            "#98C8A0",
    },

    // Size of a pattern's dot in pixels
    _sevSize: { critical: 32, high: 28, moderate: 22, low: 16, info: 13 },
    _sevColor: {
        critical: "#C84040", high: "#C87850", moderate: "#C8A848",
        low: "#58B888", info: "#7AB0F0",
    },
    // A finding nobody rated. An alert of the pattern table says when to ask, not how serious it is.
    _unrated: { label: "Not rated", color: "#9AA3B2", size: 20 },

    // The severity a finding was given, or "unrated".
    _severityOf: function(connection) {
        var severity = String(connection.severity || "").toLowerCase();
        return this._sevColor[severity] ? severity : "unrated";
    },

    _severityLabel: function(severity) {
        return severity === "unrated"
            ? this._unrated.label
            : severity.charAt(0).toUpperCase() + severity.slice(1);
    },

    render: function(containerId, connections) {
        var self = this;
        this._containerId = containerId;
        this._all = connections || [];
        if (this._sevActive === undefined) this._sevActive = null;
        if (this._specActive === undefined) this._specActive = null;
        if (this._dismissedCount === undefined) this._dismissedCount = 0;
        this._renderView();

        // Dismissed findings are filtered out server-side; fetch the count so
        // the reader can always get them back.
        fetch("/api/findings/dismissed?kind=cross_disciplinary")
            .then(function(r) { return r.ok ? r.json() : null; })
            .then(function(data) {
                if (!data) return;
                var count = (data.dismissed || []).length;
                if (count !== self._dismissedCount) {
                    self._dismissedCount = count;
                    self._renderView();
                }
            })
            .catch(function() { /* count is a convenience, not a requirement */ });
    },

    _visibleConnections: function() {
        var visible = [];
        for (var i = 0; i < this._all.length; i++) {
            var c = this._all[i];
            c.__allIdx = i;
            if (this._sevActive && this._severityOf(c) !== this._sevActive) continue;
            if (this._specActive
                && (c.specialties || []).indexOf(this._specActive) === -1) continue;
            visible.push(c);
        }
        return visible;
    },

    _renderView: function() {
        var self = this;
        var container = document.getElementById(this._containerId);
        if (!container) return;

        while (container.firstChild) container.removeChild(container.firstChild);

        var connections = this._all;
        if (!connections || connections.length === 0) {
            container.appendChild(this._buildEmptyState(
                "No cross-disciplinary connections found.",
                "Analyze your records to discover patterns that span specialties and deserve a closer look."
            ));
            return;
        }

        var all = this._all;
        connections = this._visibleConnections();
        var specialties = this._getUniqueSpecialties(all);
        var shell = document.createElement("div");
        shell.className = "crossdisc-shell";

        var header = document.createElement("div");
        header.className = "crossdisc-header";

        var headerCopy = document.createElement("div");
        var title = document.createElement("h3");
        title.textContent = "Connection Map";
        headerCopy.appendChild(title);

        var subtitle = document.createElement("div");
        subtitle.className = "crossdisc-subtitle";
        subtitle.textContent = "Each line shows who it may help to talk to, and about what. A topic is listed when things in your records line up with it. That is a reason to ask, not a diagnosis. Press a topic to see what lines up and a question for your next visit.";
        headerCopy.appendChild(subtitle);
        header.appendChild(headerCopy);

        var summary = document.createElement("div");
        summary.className = "crossdisc-summary";
        summary.appendChild(this._summaryChip(all.length + " topic" + (all.length === 1 ? "" : "s")));
        summary.appendChild(this._summaryChip(specialties.length + (specialties.length === 1 ? " specialty" : " specialties")));

        var questionsReady = all.filter(function(c) { return !!c.question_for_doctor; }).length;
        if (questionsReady > 0) {
            summary.appendChild(this._summaryChip(questionsReady + " visit question" + (questionsReady === 1 ? "" : "s")));
        }
        header.appendChild(summary);
        shell.appendChild(header);

        shell.appendChild(this._buildFilterBar());

        if (connections.length === 0) {
            var none = document.createElement("div");
            none.className = "crossdisc-filter-empty";
            var noneText = document.createElement("div");
            noneText.textContent = "All topics are hidden by the current filters.";
            none.appendChild(noneText);
            var reset = document.createElement("button");
            reset.type = "button";
            reset.className = "btn btn-sm btn-outline";
            reset.textContent = "Show all topics";
            reset.onclick = function() {
                self._sevActive = null;
                self._specActive = null;
                self._renderView();
            };
            none.appendChild(reset);
            shell.appendChild(none);
            container.appendChild(shell);
            return;
        }

        var body = document.createElement("div");
        body.className = "crossdisc-body";

        var graphPane = document.createElement("div");
        graphPane.className = "crossdisc-graph-pane";

        body.appendChild(graphPane);

        var detailDiv = document.createElement("div");
        detailDiv.id = "crossdisc-detail";
        detailDiv.className = "crossdisc-detail";
        this._renderDetailEmpty(detailDiv);
        body.appendChild(detailDiv);

        shell.appendChild(body);
        shell.appendChild(this._buildLegend(connections));

        var note = document.createElement("div");
        note.className = "crossdisc-partner-note";

        var noteHeadline = document.createElement("div");
        noteHeadline.className = "crossdisc-partner-headline";
        noteHeadline.textContent = "Why this view exists";
        note.appendChild(noteHeadline);

        var noteBody = document.createElement("div");
        noteBody.className = "crossdisc-partner-body";
        noteBody.textContent = "We look across labs, medications, diagnoses, imaging, and symptoms to surface patterns that siloed specialists can miss. These are discussion prompts for your next visit, not diagnoses.";
        note.appendChild(noteBody);
        shell.appendChild(note);

        container.appendChild(shell);

        this._renderMap(graphPane, connections);
    },

    _buildEmptyState: function(titleText, bodyText) {
        var wrapper = document.createElement("div");
        wrapper.className = "crossdisc-empty";

        var title = document.createElement("div");
        title.className = "crossdisc-empty-title";
        title.textContent = titleText;
        wrapper.appendChild(title);

        var body = document.createElement("div");
        body.className = "crossdisc-empty-copy";
        body.textContent = bodyText;
        wrapper.appendChild(body);

        return wrapper;
    },

    _summaryChip: function(text) {
        var chip = document.createElement("div");
        chip.className = "crossdisc-summary-chip";
        chip.textContent = text;
        return chip;
    },

    _buildFilterBar: function() {
        var self = this;
        var bar = document.createElement("div");
        bar.className = "crossdisc-filter-bar";

        var present = {};
        this._all.forEach(function(c) {
            present[self._severityOf(c)] = true;
        });
        ["critical", "high", "moderate", "low", "info", "unrated"].forEach(function(sev) {
            if (!present[sev]) return;
            var chip = document.createElement("button");
            chip.type = "button";
            chip.className = "crossdisc-filter-chip" + (self._sevActive === sev ? " is-active" : "");
            chip.textContent = self._severityLabel(sev);
            chip.setAttribute("aria-pressed", self._sevActive === sev ? "true" : "false");
            chip.onclick = function() {
                self._sevActive = (self._sevActive === sev) ? null : sev;
                self._renderView();
            };
            bar.appendChild(chip);
        });

        var specSelect = document.createElement("select");
        specSelect.className = "crossdisc-filter-select";
        specSelect.setAttribute("aria-label", "Filter patterns by specialty");
        var allOpt = document.createElement("option");
        allOpt.value = "";
        allOpt.textContent = "All specialties";
        specSelect.appendChild(allOpt);
        this._getUniqueSpecialties(this._all).forEach(function(spec) {
            var opt = document.createElement("option");
            opt.value = spec;
            opt.textContent = spec;
            if (self._specActive === spec) opt.selected = true;
            specSelect.appendChild(opt);
        });
        specSelect.onchange = function() {
            self._specActive = specSelect.value || null;
            self._renderView();
        };
        bar.appendChild(specSelect);

        if (this._dismissedCount > 0) {
            var restore = document.createElement("button");
            restore.type = "button";
            restore.className = "crossdisc-filter-chip";
            restore.textContent = this._dismissedCount + " set aside — bring back";
            restore.onclick = function() {
                restore.disabled = true;
                self._restoreAllDismissed();
            };
            bar.appendChild(restore);
        }

        return bar;
    },

    _dismiss: function(connection, button) {
        var self = this;
        var title = connection.title || connection.disease || "";
        if (!title) return;
        if (button) {
            button.disabled = true;
            button.textContent = "Setting aside…";
        }
        fetch("/api/findings/dismiss", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({kind: "cross_disciplinary", title: title}),
        }).then(function(r) {
            if (!r.ok) throw new Error("dismiss failed");
            return r.json();
        }).then(function(data) {
            self._dismissedCount = (data.dismissed || []).length;
            if (typeof App !== "undefined" && App.loadCrossDisciplinary) {
                App.loadCrossDisciplinary();
            }
        }).catch(function() {
            if (button) {
                button.disabled = false;
                button.textContent = "Couldn't save — try again";
            }
        });
    },

    _restoreAllDismissed: function() {
        var self = this;
        fetch("/api/findings/restore", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({kind: "cross_disciplinary", all: true}),
        }).then(function(r) {
            if (!r.ok) throw new Error("restore failed");
            return r.json();
        }).then(function(data) {
            self._dismissedCount = (data.dismissed || []).length;
            if (typeof App !== "undefined" && App.loadCrossDisciplinary) {
                App.loadCrossDisciplinary();
            }
        }).catch(function() { self._renderView(); });
    },

    _getUniqueSpecialties: function(connections) {
        var seen = {};
        for (var i = 0; i < connections.length; i++) {
            var specs = connections[i].specialties || [];
            for (var j = 0; j < specs.length; j++) {
                seen[specs[j]] = true;
            }
        }
        return Object.keys(seen).sort();
    },

    _renderMap: function(pane, connections) {
        var self = this;
        var patterns = [], links = [], count = {};
        connections.forEach(function(c, i) {
            var severity = self._severityOf(c);
            patterns.push({
                id: "pattern-" + i,
                name: c.title || c.disease || "Pattern " + (i + 1),
                color: self._sevColor[severity] || self._unrated.color,
                size: self._sevSize[severity] || self._unrated.size,
                press: function() { self._openDetail(c); },
            });
            (c.specialties || []).forEach(function(name) {
                count[name] = (count[name] || 0) + 1;
                links.push({ from: "pattern-" + i, to: "spec-" + name });
            });
        });
        drawLinkMap(pane, {
            leftTitle: "What to ask about",
            rightTitle: "Who to ask",
            left: patterns,
            right: this._getUniqueSpecialties(connections).map(function(name) {
                return {
                    id: "spec-" + name,
                    name: name,
                    color: self._specColors[name] || "#7AB0F0",
                    size: Math.min(32, 10 + count[name] * 3),
                };
            }),
            links: links,
            settle: "right",
        });
    },

    _openDetail: function(connection) {
        this._showDetail(connection);
        // In a narrow window the details stand below the map, out of sight.
        var panel = document.getElementById("crossdisc-detail");
        if (panel.offsetTop > panel.previousElementSibling.offsetTop) {
            panel.scrollIntoView({ block: "start" });
        }
    },

    _renderDetailEmpty: function(panel) {
        var target = panel || document.getElementById("crossdisc-detail");
        if (!target) return;
        while (target.firstChild) target.removeChild(target.firstChild);

        var empty = document.createElement("div");
        empty.className = "crossdisc-detail-empty";

        var title = document.createElement("div");
        title.className = "crossdisc-detail-empty-title";
        title.textContent = "Choose a pattern";
        empty.appendChild(title);

        var copy = document.createElement("div");
        copy.className = "crossdisc-detail-empty-copy";
        copy.textContent = "Press a pattern to see the evidence for it, the specialties involved, and a question you can save for your next visit.";
        empty.appendChild(copy);

        target.appendChild(empty);
    },

    _showDetail: function(connection) {
        var panel = document.getElementById("crossdisc-detail");
        if (!panel) return;
        while (panel.firstChild) panel.removeChild(panel.firstChild);

        var card = document.createElement("div");
        card.className = "crossdisc-detail-card";

        var title = document.createElement("div");
        title.className = "crossdisc-detail-title";
        title.textContent = connection.title || connection.disease || "Cross-disciplinary pattern";
        card.appendChild(title);

        if (typeof getClinicalGlossaryEntry === "function") {
            var plainExplanation = getClinicalGlossaryEntry(
                (connection.title || connection.disease || "") + " "
                + (connection.description || connection.pattern || "")
            );
            if (plainExplanation) {
                var plainNote = document.createElement("div");
                plainNote.className = "plain-language-note";
                var plainLead = document.createElement("strong");
                plainLead.textContent = "In plain English: ";
                plainNote.appendChild(plainLead);
                plainNote.appendChild(document.createTextNode(plainExplanation));
                card.appendChild(plainNote);
            }
        }

        var badges = document.createElement("div");
        badges.className = "crossdisc-detail-badges";

        var severity = this._severityOf(connection);
        if (severity !== "unrated") {
            var sevMap = { high: "badge-critical", moderate: "badge-moderate", low: "badge-low" };
            var severityBadge = document.createElement("span");
            severityBadge.className = "badge " + (sevMap[severity] || "badge-info");
            severityBadge.textContent = severity.toUpperCase();
            badges.appendChild(severityBadge);
        }

        var specialtyCount = (connection.specialties || []).length;
        var specialtyChip = document.createElement("span");
        specialtyChip.className = "crossdisc-meta-chip";
        specialtyChip.textContent = specialtyCount + (specialtyCount === 1 ? " specialty" : " specialties");
        badges.appendChild(specialtyChip);

        if (connection.confidence != null && typeof formatConfidence === "function") {
            var confidenceChip = document.createElement("span");
            confidenceChip.className = "crossdisc-meta-chip";
            confidenceChip.textContent = formatConfidence(connection.confidence);
            badges.appendChild(confidenceChip);
        }

        if (connection.type === "ai_discovered_correlation") {
            var aiChip = document.createElement("span");
            aiChip.className = "crossdisc-meta-chip is-ai";
            aiChip.textContent = "AI suggested";
            badges.appendChild(aiChip);
        }

        card.appendChild(badges);

        // Said first, so that nothing below it is read as a verdict.
        var starter = document.createElement("div");
        starter.className = "crossdisc-disclaimer";
        starter.textContent = "A conversation starter for your doctor, not a diagnosis.";
        card.appendChild(starter);

        var dataPoints = connection.patient_data_points || connection.matched_symptoms || [];
        if (dataPoints.length > 0) {
            // An alert of the pattern table rests on these lines of the person's own record.
            card.appendChild(this._sectionLabel(
                connection.connection_type === "pattern_database" ? "Because of" : "What we found in your records"
            ));
            card.appendChild(this._buildList(dataPoints, "crossdisc-list"));
        }

        var matchedLabs = connection.matched_labs || [];
        if (matchedLabs.length > 0) {
            card.appendChild(this._sectionLabel("Matched lab markers"));
            card.appendChild(this._buildList(matchedLabs, "crossdisc-list crossdisc-list--labs"));
        }

        var desc = connection.description || connection.pattern || "";
        if (desc) {
            card.appendChild(this._sectionLabel("Why this might matter"));
            var descDiv = document.createElement("div");
            descDiv.className = "crossdisc-body-copy";
            descDiv.textContent = desc;
            card.appendChild(descDiv);
        }

        var specs = connection.specialties || [];
        if (specs.length > 0) {
            card.appendChild(this._sectionLabel("Who to ask"));

            var connNote = document.createElement("div");
            connNote.className = "crossdisc-note";
            connNote.textContent = "It may help to talk about this with:";
            card.appendChild(connNote);

            card.appendChild(this._buildSpecialtyRow(specs));
        }

        card.appendChild(this._sectionLabel("How we identified this"));
        card.appendChild(this._buildSourceBlock(connection));

        var question = connection.question_for_doctor;
        if (question) {
            var visitBox = document.createElement("div");
            visitBox.className = "crossdisc-visit-box";

            var visitLabel = document.createElement("div");
            visitLabel.className = "crossdisc-visit-label";
            visitLabel.textContent = "Noted for your next visit";
            visitBox.appendChild(visitLabel);

            var qText = document.createElement("div");
            qText.className = "crossdisc-visit-question";
            qText.textContent = question;
            visitBox.appendChild(qText);

            var addBtn = document.createElement("button");
            addBtn.className = "btn btn-sm crossdisc-visit-btn";
            addBtn.type = "button";
            addBtn.textContent = "Add to Visit Prep";
            addBtn.onclick = this._addToVisitPrep.bind(this, connection, addBtn);
            visitBox.appendChild(addBtn);

            card.appendChild(visitBox);
        }

        var self = this;
        var dismissBtn = document.createElement("button");
        dismissBtn.type = "button";
        dismissBtn.className = "btn btn-sm btn-outline crossdisc-hide-btn";
        dismissBtn.textContent = "Not relevant";
        dismissBtn.setAttribute(
            "aria-label",
            "Set this pattern aside — it stays out of your reports until you bring it back"
        );
        dismissBtn.onclick = function() { self._dismiss(connection, dismissBtn); };
        card.appendChild(dismissBtn);

        var disclaimer = document.createElement("div");
        disclaimer.className = "crossdisc-disclaimer";
        disclaimer.textContent = "These things line up in your records. Whether one has to do with the other, and whether it changes testing, monitoring, or treatment, is for your doctor to decide.";
        card.appendChild(disclaimer);

        panel.appendChild(card);
    },

    _sectionLabel: function(text) {
        var el = document.createElement("div");
        el.className = "crossdisc-section-title";
        el.textContent = text;
        return el;
    },

    _buildList: function(items, className) {
        var list = document.createElement("ul");
        list.className = className || "crossdisc-list";
        for (var i = 0; i < items.length; i++) {
            var li = document.createElement("li");
            li.textContent = items[i];
            list.appendChild(li);
        }
        return list;
    },

    _buildSpecialtyRow: function(specs) {
        var row = document.createElement("div");
        row.className = "crossdisc-chip-row";

        for (var i = 0; i < specs.length; i++) {
            var chip = document.createElement("span");
            chip.className = "crossdisc-chip";
            var color = this._specColors[specs[i]] || "#7AB0F0";
            chip.style.color = color;
            chip.style.borderColor = color;
            chip.textContent = specs[i];
            row.appendChild(chip);
        }

        return row;
    },

    _buildSourceBlock: function(connection) {
        var box = document.createElement("div");
        box.className = "crossdisc-source-box";

        var sourceType = connection.type || "";
        var evidenceSource = connection.evidence_source || "";
        var diagnosticSource = connection.diagnostic_source || "";

        if (typeof provenanceText === "function") {
            var recordSource = provenanceText(connection.provenance);
            if (recordSource) {
                var recordMeta = document.createElement("div");
                recordMeta.className = "crossdisc-source-copy finding-meta-source";
                recordMeta.textContent = "Record source: " + recordSource;
                box.appendChild(recordMeta);

                // Said here, beside the page it is about, and not as a number next to the finding's name.
                var readCertainty = typeof readCertaintyText === "function" ? readCertaintyText(connection) : "";
                if (readCertainty) {
                    var readMeta = document.createElement("div");
                    readMeta.className = "crossdisc-source-copy finding-meta-source";
                    readMeta.textContent = readCertainty;
                    box.appendChild(readMeta);
                }
            }
        }

        if (sourceType === "ai_discovered_correlation") {
            var status = document.createElement("div");
            status.className = "crossdisc-source-status is-unverified";
            status.textContent = "AI suggestion only";
            box.appendChild(status);

            var aiLead = document.createElement("div");
            aiLead.className = "crossdisc-source-copy";
            aiLead.textContent = "Your local AI model (running on this Mac) suggested this pattern from your records. It can't look anything up, and nobody has checked its suggestion.";
            box.appendChild(aiLead);

            var pmCitations = connection.pubmed_citations || [];
            if (pmCitations.length > 0) {
                var pmLabel = document.createElement("div");
                pmLabel.className = "crossdisc-source-label";
                pmLabel.textContent = "PubMed search results for this condition";
                box.appendChild(pmLabel);

                var pmNote = document.createElement("div");
                pmNote.className = "crossdisc-source-copy";
                pmNote.textContent = "Found by searching for the condition's name. Nobody has checked whether they apply to you.";
                box.appendChild(pmNote);

                var citeItems = [];
                for (var ci = 0; ci < pmCitations.length; ci++) {
                    var cite = pmCitations[ci];
                    var citeText = cite.title || "";
                    if (cite.journal) citeText += " — " + cite.journal;
                    if (cite.year) citeText += " (" + cite.year + ")";
                    if (cite.pmid) citeText += " [PMID:" + cite.pmid + "]";
                    citeItems.push(citeText);
                }
                box.appendChild(this._buildList(citeItems, "crossdisc-list crossdisc-list--compact"));
            }
            return box;
        }

        // A finding the cloud analysis and the pattern table both name keeps the table's own basis and source.
        var tableBasis = connection.pattern_basis || "";
        var tableSource = connection.pattern_source || "";
        if (tableBasis === evidenceSource) tableBasis = "";
        if (tableSource === diagnosticSource) tableSource = "";

        if (evidenceSource || diagnosticSource || tableBasis) {
            if (evidenceSource) {
                var evidence = document.createElement("div");
                evidence.className = "crossdisc-source-copy";
                evidence.textContent = "Based on: " + evidenceSource;
                box.appendChild(evidence);
            }
            if (tableBasis) {
                var basis = document.createElement("div");
                basis.className = "crossdisc-source-copy";
                basis.textContent = "Based on: " + tableBasis;
                box.appendChild(basis);
            }
            if (tableSource) {
                var ownSource = document.createElement("div");
                ownSource.className = "crossdisc-source-copy";
                ownSource.textContent = "Source: " + tableSource;
                box.appendChild(ownSource);
            }

            if (diagnosticSource) {
                var source = document.createElement("div");
                source.className = "crossdisc-source-copy";
                source.textContent = "Source: " + diagnosticSource;
                box.appendChild(source);

                if (connection.newer_edition) {
                    var newer = document.createElement("div");
                    newer.className = "crossdisc-source-copy";
                    newer.textContent = "Newer edition, not yet compared: " + connection.newer_edition;
                    box.appendChild(newer);
                }
            }
            return box;
        }

        var fallback = document.createElement("div");
        fallback.className = "crossdisc-source-copy";
        fallback.textContent = "Identified by cross-referencing your medical records across specialties.";
        box.appendChild(fallback);
        return box;
    },

    _addToVisitPrep: function(connection, btn) {
        var question = connection.question_for_doctor || "";
        var titleText = connection.title || connection.disease || "";
        if (!question) return;

        btn.disabled = true;
        btn.textContent = "Adding...";

        fetch("/api/questions", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                question: question,
                context: "Cross-disciplinary finding: " + titleText + ". " + (connection.description || connection.pattern || ""),
                priority: connection.severity === "high" ? "high" : "moderate",
                source: "cross_disciplinary",
            }),
        })
        .then(function(res) { return res.json(); })
        .then(function(data) {
            if (data.error) {
                btn.textContent = "Failed";
                btn.style.background = "var(--accent-red, #C84040)";
                setTimeout(function() {
                    btn.textContent = "Add to Visit Prep";
                    btn.style.background = "";
                    btn.disabled = false;
                }, 2000);
                return;
            }

            btn.textContent = "Added to Visit Prep";
            btn.style.background = "var(--accent-green, #58B888)";
        })
        .catch(function() {
            btn.textContent = "Failed";
            btn.style.background = "var(--accent-red, #C84040)";
            setTimeout(function() {
                btn.textContent = "Add to Visit Prep";
                btn.style.background = "";
                btn.disabled = false;
            }, 2000);
        });
    },

    _buildLegend: function(connections) {
        var self = this;
        var present = {};
        connections.forEach(function(c) {
            present[self._severityOf(c)] = true;
        });
        var legend = document.createElement("div");
        legend.className = "crossdisc-legend";
        legend.appendChild(this._legendTitle("Severity"));

        var items = document.createElement("div");
        items.className = "crossdisc-legend-items";
        Object.keys(self._sevColor).forEach(function(severity) {
            if (!present[severity]) return;
            items.appendChild(self._legendItem(self._severityLabel(severity), self._sevColor[severity]));
        });
        if (present.unrated) {
            items.appendChild(self._legendItem(self._unrated.label, self._unrated.color));
        }
        legend.appendChild(items);
        return legend;
    },

    _legendTitle: function(text) {
        var title = document.createElement("div");
        title.className = "crossdisc-legend-title";
        title.textContent = text;
        return title;
    },

    _legendItem: function(labelText, color) {
        var item = document.createElement("div");
        item.className = "crossdisc-legend-item";

        var dot = document.createElement("span");
        dot.className = "crossdisc-dot";
        dot.style.background = color;
        item.appendChild(dot);

        var label = document.createElement("span");
        label.textContent = labelText;
        item.appendChild(label);

        return item;
    },
};
