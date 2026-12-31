/* ══════════════════════════════════════════════════════════
   Clinical Intelligence Hub — Application JavaScript
   Handles view switching, API calls, SSE progress,
   file upload, chat, body map, timeline, and data rendering.

   Security: All dynamic content from APIs is sanitized via
   escapeHtml() before DOM insertion to prevent XSS.
   ══════════════════════════════════════════════════════════ */

// ── Helper Functions ──────────────────────────────────────

function $(id) { return document.getElementById(id); }

/**
 * Escapes HTML entities in a string to prevent XSS.
 * Uses DOM-based escaping (textContent → innerHTML).
 */
function escapeHtml(text) {
    if (text == null) return "";
    const div = document.createElement("div");
    div.textContent = String(text);
    return div.innerHTML;
}

// label: what stands on it instead of the rating
function severityBadge(severity, label) {
    const s = escapeHtml((severity || "info").toLowerCase());
    const map = {
        critical: "badge-critical",
        high: "badge-high",
        moderate: "badge-moderate",
        low: "badge-low",
        info: "badge-info",
    };
    const cls = map[s] || "badge-info";
    return '<span class="badge ' + cls + '">' + (label ? escapeHtml(label.toUpperCase()) : s.toUpperCase()) + "</span>";
}

function formatDate(dateStr) {
    if (!dateStr) return "\u2014";
    const d = parseLocalDate(dateStr);
    // What is no date is shown as it was read rather than made into one.
    if (isNaN(d.getTime())) return escapeHtml(dateStr);
    // A record that names only a year or a month gets no invented day.
    const parts = /^\d{4}(-\d{2})?$/.exec(String(dateStr).trim());
    const form = !parts ? { year: "numeric", month: "short", day: "numeric" }
        : parts[1] ? { year: "numeric", month: "short" } : { year: "numeric" };
    return d.toLocaleDateString("en-US", form);
}

function provenanceText(prov) {
    if (!prov) return "";
    if (Array.isArray(prov)) {
        return prov.slice(0, 3).map(function(item) {
            return provenanceText(item);
        }).filter(Boolean).join("; ");
    }
    const parts = [];
    if (prov.source_file) parts.push(prov.source_file);
    if (prov.source_page) parts.push("p." + prov.source_page);
    if (prov.extraction_model) parts.push(prov.extraction_model);
    return parts.join(", ");
}

function formatProvenance(prov) {
    return escapeHtml(provenanceText(prov));
}

function formatConfidence(confidence) {
    if (confidence == null || confidence === "") return "";
    if (typeof confidence === "number") {
        var pct = confidence <= 1 ? confidence * 100 : confidence;
        return Math.round(pct) + "% confidence";
    }
    var label = String(confidence).trim();
    if (!label) return "";
    return label.charAt(0).toUpperCase() + label.slice(1) + " confidence";
}

// How surely the pages behind a finding were read. It says nothing about the finding itself.
function readCertaintyText(item) {
    var certainty = item ? item.page_read_certainty : null;
    if (typeof certainty !== "number") return "";
    var percent = Math.round(certainty <= 1 ? certainty * 100 : certainty) + "%";
    return Array.isArray(item.provenance) && item.provenance.length > 1
        ? "Pages read with " + percent + " certainty on average"
        : "Page read with " + percent + " certainty";
}

function findingMetadataHtml(item) {
    item = item || {};
    var confidence = item.confidence_label || readCertaintyText(item) || formatConfidence(item.confidence);
    var source = item.source_label
        ? escapeHtml(item.source_label)
        : formatProvenance(item.provenance);
    if (!confidence && !source) return "";

    var parts = [];
    if (confidence) parts.push('<span class="finding-meta-confidence">' + escapeHtml(confidence) + "</span>");
    if (source) parts.push('<span class="finding-meta-source">Source: ' + source + "</span>");
    return '<div class="finding-metadata">' + parts.join("") + "</div>";
}

const LAB_GLOSSARY = {
    "hba1c": {
        fullName: "Hemoglobin A1c",
        summary: "Estimates average blood sugar exposure over roughly the past 2 to 3 months.",
    },
    "fasting glucose": {
        fullName: "Fasting Glucose",
        summary: "Measures blood sugar after fasting and helps track day-to-day glucose control.",
    },
    "ldl cholesterol": {
        fullName: "Low-Density Lipoprotein Cholesterol",
        summary: "Often called LDL or 'bad' cholesterol. Higher levels are associated with plaque buildup in arteries.",
    },
    "hdl cholesterol": {
        fullName: "High-Density Lipoprotein Cholesterol",
        summary: "Often called HDL or 'good' cholesterol. It helps carry cholesterol away from the bloodstream.",
    },
    "total cholesterol": {
        fullName: "Total Cholesterol",
        summary: "Overall cholesterol measurement that includes multiple cholesterol fractions.",
    },
    "triglycerides": {
        fullName: "Triglycerides",
        summary: "A type of blood fat that often rises with insulin resistance, diet, and metabolic syndrome.",
    },
    "creatinine": {
        fullName: "Creatinine",
        summary: "A waste product used to help assess kidney filtration and overall kidney function.",
    },
    "bun": {
        fullName: "Blood Urea Nitrogen",
        summary: "A waste marker influenced by kidney function, hydration, and protein metabolism.",
    },
    "egfr": {
        fullName: "Estimated Glomerular Filtration Rate",
        summary: "An estimate of how well the kidneys are filtering blood.",
    },
    "tsh": {
        fullName: "Thyroid-Stimulating Hormone",
        summary: "A screening marker used to evaluate thyroid function.",
    },
    "alt": {
        fullName: "Alanine Aminotransferase",
        summary: "A liver enzyme that can rise when liver cells are irritated or injured.",
    },
    "ast": {
        fullName: "Aspartate Aminotransferase",
        summary: "An enzyme found in the liver and other tissues that can rise with cell injury.",
    },
    "wbc": {
        fullName: "White Blood Cell Count",
        summary: "Measures the cells involved in infection defense and inflammatory response.",
    },
    "white blood cell count": {
        fullName: "White Blood Cell Count",
        summary: "Measures the cells involved in infection defense and inflammatory response.",
    },
    "hemoglobin": {
        fullName: "Hemoglobin",
        summary: "The oxygen-carrying protein inside red blood cells.",
    },
    "platelets": {
        fullName: "Platelets",
        summary: "Cell fragments that help blood clot and stop bleeding.",
    },
    "vitamin d": {
        fullName: "Vitamin D",
        summary: "Helps reflect vitamin D status, which affects bone health and other body systems.",
    },
    "crp hs": {
        fullName: "High-Sensitivity C-Reactive Protein",
        summary: "A marker of low-grade inflammation often used in cardiovascular risk assessment.",
    },
    "crp": {
        fullName: "C-Reactive Protein",
        summary: "A marker of inflammation in the body.",
    },
    "blood pressure systolic": {
        fullName: "Systolic Blood Pressure",
        summary: "The top blood pressure number, showing pressure when the heart contracts.",
    },
};

const CLINICAL_GLOSSARY = {
    "type 2 diabetes": "A condition where the body has trouble using insulin, causing blood sugar to stay too high.",
    "hypertension": "Blood pressure that stays higher than the recommended range.",
    "chronic kidney disease": "A long-term reduction in how well the kidneys filter the blood.",
    "renal insufficiency": "Kidney filtering is below the expected level.",
    "hyperlipidemia": "Higher-than-recommended levels of cholesterol or other fats in the blood.",
    "atrial fibrillation": "An irregular heart rhythm that can increase the risk of blood clots and stroke.",
    "neuropathy": "Nerve damage that may cause pain, numbness, tingling, or weakness.",
    "inflammation": "The body's immune response to injury or illness; persistent inflammation can affect several organs.",
    "pharmacogenomic": "How inherited genetic differences may change the way a medication works in the body.",
    "insulin resistance": "The body's cells do not respond to insulin as effectively as expected.",
};

function normalizeLabGlossaryKey(name) {
    return String(name || "")
        .toLowerCase()
        .replace(/[()]/g, " ")
        .replace(/[^a-z0-9]+/g, " ")
        .trim();
}

function getLabGlossaryEntry(name) {
    if (!name) return null;

    var normalized = normalizeLabGlossaryKey(name);
    if (LAB_GLOSSARY[normalized]) {
        return LAB_GLOSSARY[normalized];
    }

    if (normalized.indexOf("crp") !== -1) return LAB_GLOSSARY["crp hs"];
    if (normalized.indexOf("white blood cell") !== -1) return LAB_GLOSSARY["wbc"];
    if (normalized.indexOf("blood pressure") !== -1 && normalized.indexOf("systolic") !== -1) {
        return LAB_GLOSSARY["blood pressure systolic"];
    }

    return null;
}

// Whole words only: "ast" must not match inside "asthma" or "last", nor
// "bun" inside "bundle". A last word of 4+ letters may be plural
// ("pharmacogenomics"); short lab abbreviations must match exactly.
function glossaryKeyInText(paddedText, key) {
    if (paddedText.indexOf(" " + key + " ") !== -1) return true;
    var lastWord = key.slice(key.lastIndexOf(" ") + 1);
    if (lastWord.length < 4) return false;
    return paddedText.indexOf(" " + key + "s ") !== -1
        || paddedText.indexOf(" " + key + "es ") !== -1;
}

// The first word of the lists above that a text names, and what it means
function glossaryMatch(text) {
    var padded = " " + normalizeLabGlossaryKey(text) + " ";
    var named = function(key) { return glossaryKeyInText(padded, key); };
    var key = Object.keys(LAB_GLOSSARY).find(named);
    if (key) return { key: key, summary: LAB_GLOSSARY[key].summary };
    key = Object.keys(CLINICAL_GLOSSARY).find(named);
    return key ? { key: key, summary: CLINICAL_GLOSSARY[key] } : null;
}

function getClinicalGlossaryEntry(text) {
    var match = glossaryMatch(text);
    return match && match.summary;
}

// Names the word it explains, as the text writes it: "ALT" can stand in a finding about the liver
function plainLanguageHtml(text) {
    var match = glossaryMatch(text);
    if (!match) return "";
    var written = String(text).match(new RegExp(match.key.split(" ").join("[^a-z0-9]+"), "i"));
    var term = written ? written[0] : match.key;
    if (/^[a-z]+\b/.test(term)) term = term.charAt(0).toUpperCase() + term.slice(1);  // but "eGFR" stays
    return '<div class="plain-language-note"><strong>' + escapeHtml(term) + ", in plain English:</strong> "
        + escapeHtml(match.summary) + "</div>";
}

function labelizeKey(key) {
    return String(key || "")
        .replace(/_/g, " ")
        .replace(/([a-z])([A-Z])/g, "$1 $2")
        .replace(/\b\w/g, function(ch) { return ch.toUpperCase(); });
}

async function api(path, options) {
    options = options || {};
    try {
        var res = await fetch(path, options);
        if (!res.ok) {
            var err = {};
            try { err = await res.json(); } catch (e2) { /* ignore */ }
            throw Object.assign(new Error(err.error || "HTTP " + res.status), {status: res.status});
        }
        return res.json();
    } catch (e) {
        console.error("API " + path + ":", e);
        throw e;
    }
}

/**
 * Safely set innerHTML on an element. All dynamic values MUST be
 * pre-escaped with escapeHtml() before being included in the html string.
 */
function safeSetHtml(element, html) {
    if (typeof element === "string") element = $(element);
    if (element) element.innerHTML = html;
}

/** A page whose request failed says so. Left as it was, it would read as "nothing found". */
function sayNotLoaded(place, what) {
    if (typeof place === "string") place = $(place);
    if (!place) return;
    var line = '<div style="color:var(--text-muted); text-align:center; padding:40px;">'
        + escapeHtml(what) + " could not be loaded. Open this page again to try once more.</div>";
    safeSetHtml(place, place.tagName === "TBODY" ? '<tr><td colspan="6">' + line + "</td></tr>" : line);
}

function updateSettingStatus(elementId, configured, configuredLabel) {
    var el = $(elementId);
    if (!el) return;
    el.textContent = configured ? (configuredLabel || "Configured") : "Not set";
    el.style.color = configured ? "var(--accent-green)" : "var(--accent-amber)";
}


// ══════════════════════════════════════════════════════════
//  App — Main Application Controller
// ══════════════════════════════════════════════════════════

var App = {
    uploadedFiles: [],
    _activeProfileId: null,
    _activeProfileName: null,
    _profiles: [],
    // External calls require an explicit user action after each app launch.
    _apiCallsPaused: true,
    _apiCallsReady: false,
    _pipelineRunning: false,
    _uploadStageActive: false,
    _demoMode: false,
    _demoWasPersisted: false,

    // ── Initialization ────────────────────────────────

    init: async function() {
        // Setup sidebar nav click handlers
        var sidebarItems = document.querySelectorAll(".sidebar-item[data-view]");
        for (var i = 0; i < sidebarItems.length; i++) {
            (function(item) {
                item.addEventListener("click", function() {
                    if (App._narrow) App._foldSidebar(true);
                    App.navigateTo(item.dataset.view);
                });
            })(sidebarItems[i]);
        }

        // System status is profile-independent — check it even before unlock,
        // which is exactly when a broken local stack needs to be visible.
        App.loadSystemHealth();

        // Sync the text-size control to the stored preference (zoom itself
        // was already applied pre-paint by the head script).
        try {
            App.applyTextScale(localStorage.getItem("medprep_text_scale") || "1");
        } catch (e) { /* default size */ }

        // The page list folds to its icons where the window is narrow
        App._fitSidebar();
        window.addEventListener("resize", App._fitSidebar);
        document.addEventListener("click", function(e) {
            if (App._narrow && !$("sidebar").contains(e.target)) App._foldSidebar(true);
        });
        document.addEventListener("keydown", function(e) {
            if (e.key === "Escape" && App._narrow) App._foldSidebar(true);
        });

        // Enter key on passphrase input
        $("passphrase-input").addEventListener("keydown", function(e) {
            if (e.key === "Enter") App.unlock();
        });

        // Enter key on new profile name input
        $("new-profile-name").addEventListener("keydown", function(e) {
            if (e.key === "Enter") App.createProfile();
        });

        // Check if already unlocked (page refresh)
        try {
            var status = await api("/api/session/status");
            if (status.unlocked) {
                App._pipelineRunning = Boolean(status.pipeline_running);
                App._demoMode = Boolean(status.demo_mode);
                App._demoWasPersisted = Boolean(status.demo_was_persisted);
                $("passphrase-modal").style.display = "none";

                // Restore profile state
                try {
                    var profileData = await api("/api/profiles");
                    App._profiles = profileData.profiles || [];
                    App._activeProfileId = profileData.active_profile_id;
                    if (App._activeProfileId) {
                        var p = App._profiles.find(function(p) { return p.id === App._activeProfileId; });
                        App._activeProfileName = p ? p.name : "Profile";
                    }
                } catch (e2) { /* profiles not available in bypass mode */ }

                App._showMainUI();
                App.loadAllData();  // an empty profile says so rather than "Loading…"
                // The same choice unlock() makes: pick a profile unless one is open.
                if (!App._activeProfileId && !App._demoMode) {
                    App.showProfileSelector();
                }

                // Restore progress bar if a pipeline is currently running
                if (status.pipeline_running) {
                    App._restorePipelineProgress();
                }
            }
        } catch (e) {
            // Server not ready yet, show passphrase modal
        }
    },

    // ── Vault Unlock ──────────────────────────────────

    unlock: async function() {
        var passphrase = $("passphrase-input").value;
        if (!passphrase) {
            $("passphrase-error").textContent = "Please enter a passphrase";
            $("passphrase-error").style.display = "block";
            return;
        }

        try {
            var result = await api("/api/unlock", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ passphrase: passphrase }),
            });

            $("passphrase-modal").style.display = "none";

            App._visitPrepSince = null;
            App._profiles = result.profiles || [];
            App._demoMode = Boolean(result.demo_mode);
            App._demoWasPersisted = Boolean(result.demo_was_persisted);

            if (result.active_profile_id) {
                // Single profile auto-activated
                App._activeProfileId = result.active_profile_id;
                var p = App._profiles.find(function(p) { return p.id === result.active_profile_id; });
                App._activeProfileName = p ? p.name : "Profile";
                App._showMainUI();
                App.loadAllData();
            } else if (App._profiles.length > 1) {
                // Multiple profiles — show selector
                App.showProfileSelector();
            } else if (App._profiles.length === 0) {
                // No profiles yet — show selector to create one
                App.showProfileSelector();
            } else {
                // The only profile could not be opened — the selector says why
                App.showProfileSelector();
            }
        } catch (e) {
            $("passphrase-error").textContent = e.message || "Failed to unlock vault";
            $("passphrase-error").style.display = "block";
        }
    },

    _showMainUI: function() {
        Conditions.reset();
        App._resetDashboardCards();
        $("sidebar").style.display = "flex";
        $("main-content").style.display = "block";
        App._setDemoMode(App._demoMode, App._demoWasPersisted);
        App._updateProfileIndicator();
        App.refreshApiCallState();
        App.uploadedFiles = [];
        App._uploadStageActive = false;
        App.renderFileList();
        $("files-card").style.display = "none";
        App.restoreStagedUploads();
        App.loadPersistenceStatus();
    },

    // The dashboard cards as the page first drew them, put back before each
    // profile's answer so no card shows another profile's data.
    _DASHBOARD_CARDS: [
        "kpi-med-count", "kpi-dx-count", "kpi-flags-count", "kpi-symptom-count", "kpi-lab-count",
        "kpi-pgx-badge", "dash-risk-score", "dash-risk-gauge", "dash-ai-narrative", "dash-blood-panel",
        "dash-med-chart", "dash-pgx-alert", "dash-lab-trends", "dash-flags-chart",
        "dash-flags-severity-bar", "dash-flags-urgency", "dash-symptom-chart", "dash-cross-spec",
        "dash-overdue",
    ],
    _dashboardDefaults: null,

    _resetDashboardCards: function() {
        var first = !App._dashboardDefaults;
        if (first) App._dashboardDefaults = {};
        App._DASHBOARD_CARDS.forEach(function(id) {
            var el = $(id);
            if (!el || !el.childNodes) return;
            if (first) {
                App._dashboardDefaults[id] = {
                    nodes: Array.prototype.map.call(el.childNodes, function(n) { return n.cloneNode(true); }),
                    display: el.style.display, color: el.style.color,
                };
                return;
            }
            var saved = App._dashboardDefaults[id];
            if (!saved) return;
            el.replaceChildren.apply(el, saved.nodes.map(function(n) { return n.cloneNode(true); }));
            el.style.display = saved.display;
            el.style.color = saved.color;
        });
    },

    _updateProfileIndicator: function() {
        var indicator = $("profile-indicator");
        var nameEl = $("profile-name-display");
        var actionEl = $("profile-action-display");
        indicator.style.display = "block";
        if (App._demoMode) {
            nameEl.textContent = "Sample Patient";
            if (actionEl) actionEl.textContent = "Temporary sample";
            return;
        }
        if (App._activeProfileName) {
            nameEl.textContent = App._activeProfileName;
            if (actionEl) actionEl.textContent = "Click to switch";
        } else {
            nameEl.textContent = "Patient Profiles";
            if (actionEl) actionEl.textContent = "Create or switch";
        }
    },

    // ── Profile Management ───────────────────────────

    showProfileSelector: async function() {
        // Refresh profile list from server
        var note = null;
        try {
            var data = await api("/api/profiles");
            App._profiles = data.profiles || [];
            App._activeProfileId = data.active_profile_id;
            note = data.profile_error;  // why unlocking opened no profile
        } catch (e) {
            // Use cached list
        }
        var error = $("profile-modal-error");
        error.textContent = note || "";
        error.style.display = note ? "block" : "none";

        var list = $("profile-list");
        if (App._profiles.length === 0) {
            list.innerHTML = '<div style="text-align:center; color:var(--text-muted); padding:20px; font-size:14px;">'
                + 'No profiles yet. Create one below to get started.</div>';
        } else {
            var html = '';
            for (var i = 0; i < App._profiles.length; i++) {
                var p = App._profiles[i];
                var isActive = p.id === App._activeProfileId;
                html += '<div style="display:flex; align-items:center; gap:10px; padding:10px 14px; border-radius:var(--radius-sm); margin-bottom:6px; cursor:pointer; border:1px solid '
                    + (isActive ? 'var(--accent-primary)' : 'var(--border-muted)')
                    + '; background:' + (isActive ? 'var(--accent-primary-12)' : 'var(--bg-card)')
                    + ';" onclick="App.activateProfile(\'' + escapeHtml(p.id) + '\')">'
                    + '<svg class="w-5 h-5" style="color:' + (isActive ? 'var(--accent-primary)' : 'var(--text-muted)') + '; flex-shrink:0;" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M15.75 6a3.75 3.75 0 11-7.5 0 3.75 3.75 0 017.5 0zM4.501 20.118a7.5 7.5 0 0114.998 0A17.933 17.933 0 0112 21.75c-2.676 0-5.216-.584-7.499-1.632z"/></svg>'
                    + '<div style="flex:1; min-width:0;">'
                    + '<div style="font-size:14px; font-weight:500; color:var(--text-primary); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">' + escapeHtml(p.name) + '</div>'
                    + '<div style="font-size:12px; color:var(--text-muted);">Created ' + escapeHtml(p.created || '') + '</div>'
                    + '</div>'
                    + '<button onclick="event.stopPropagation(); App.deleteProfile(\'' + escapeHtml(p.id) + '\', \'' + escapeHtml(p.name) + '\')" style="background:none; border:none; cursor:pointer; color:var(--text-muted); padding:4px;" title="Delete profile">'
                    + '<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0"/></svg>'
                    + '</button>'
                    + '</div>';
            }
            list.innerHTML = html;
        }

        $("profile-modal").style.display = "flex";
        $("new-profile-name").focus();
    },

    createProfile: async function() {
        var nameInput = $("new-profile-name");
        var name = nameInput.value.trim();
        if (!name) {
            $("profile-modal-error").textContent = "Please enter a profile name";
            $("profile-modal-error").style.display = "block";
            return;
        }

        try {
            var result = await api("/api/profiles", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ name: name }),
            });

            App._visitPrepSince = null;
            App._activeProfileId = result.profile_id;
            App._activeProfileName = name;
            App._demoMode = false;
            App._demoWasPersisted = false;
            nameInput.value = "";
            $("profile-modal-error").style.display = "none";
            $("profile-modal").style.display = "none";
            App._showMainUI();
            App.loadAllData();
        } catch (e) {
            $("profile-modal-error").textContent = e.message || "Failed to create profile";
            $("profile-modal-error").style.display = "block";
        }
    },

    activateProfile: async function(profileId) {
        try {
            await api("/api/profiles/" + profileId + "/activate", { method: "POST" });
            var p = App._profiles.find(function(p) { return p.id === profileId; });
            App._visitPrepSince = null;
            App._activeProfileId = profileId;
            App._activeProfileName = p ? p.name : "Profile";
            App._demoMode = false;
            App._demoWasPersisted = false;
            $("profile-modal").style.display = "none";
            App._showMainUI();
            App.loadAllData();
        } catch (e) {
            $("profile-modal-error").textContent = e.message || "Failed to activate profile";
            $("profile-modal-error").style.display = "block";
        }
    },

    deleteProfile: async function(profileId, profileName) {
        if (!confirm("Delete profile \"" + profileName + "\"? This cannot be undone.")) {
            return;
        }
        try {
            await api("/api/profiles/" + profileId, { method: "DELETE" });
            // Refresh the selector
            App.showProfileSelector();
        } catch (e) {
            $("profile-modal-error").textContent = e.message || "Failed to delete profile";
            $("profile-modal-error").style.display = "block";
        }
    },

    resetVault: async function() {
        if (!confirm("This will delete all encrypted patient data and let you start fresh with a new passphrase. Continue?")) {
            return;
        }
        try {
            await api("/api/vault/reset", { method: "POST" });
            App._visitPrepSince = null;
            $("passphrase-error").textContent = "";
            $("passphrase-error").style.display = "none";
            $("passphrase-input").value = "";
            $("passphrase-input").placeholder = "Choose a new passphrase";
            alert("Vault reset. Enter a new passphrase to create a fresh vault.");
        } catch (e) {
            $("passphrase-error").textContent = e.message || "Failed to reset vault";
            $("passphrase-error").style.display = "block";
        }
    },

    // ── View Navigation ───────────────────────────────

    _activeView: "dashboard",

    navigateTo: function(view) {
        var another = App._activeView !== view;
        App._activeView = view;
        // Hide all views
        var views = document.querySelectorAll(".view");
        for (var i = 0; i < views.length; i++) views[i].classList.remove("active");

        // Show target view
        var target = $("view-" + view);
        if (target) target.classList.add("active");
        // Another page starts at its top; news about the same page moves nothing
        if (another) window.scrollTo({ top: 0, behavior: "instant" });

        // Update active sidebar item
        var items = document.querySelectorAll(".sidebar-item[data-view]");
        for (var j = 0; j < items.length; j++) {
            var isActiveItem = items[j].dataset.view === view;
            items[j].classList.toggle("active", isActiveItem);
            if (isActiveItem) {
                items[j].setAttribute("aria-current", "page");
                items[j].scrollIntoView({ block: "nearest", behavior: "instant" });
            } else {
                items[j].removeAttribute("aria-current");
            }
        }

        // Load data for the view if needed
        var loaders = {
            dashboard: function() { App.loadDashboard(); },
            conditions: function() { Conditions.load(); },
            medications: function() { App.loadMedications(); },
            labs: function() { App.loadLabs(); },
            imaging: function() { App.loadImaging(); },
            genetics: function() { App.loadGenetics(); },
            flags: function() { App.loadFlags(); },
            crossdisc: function() { App.loadCrossDisciplinary(); },
            community: function() { App.loadCommunity(); },
            timeline: function() { Timeline.load(); },
            symptoms: function() { Symptoms.load(); },
            alerts: function() { App.loadAlerts(); },
            report: function() { App.loadQuestions(); },
            environmental: function() { App.loadEnvironmental(); },
            tracker: function() { App.loadTracker(); },
            "symptom-landscape": function() { SymptomLandscape.open(); },
        };
        if (loaders[view]) loaders[view]();
    },

    // ── Sidebar Toggle ───────────────────────────────

    _narrow: false,
    _foldedByHand: false,

    // With its names the list takes 224 px. In a narrow window, or with large
    // text, the page needs that room: the list folds to its icons and, opened
    // by hand, lies over the page until something is chosen.
    _fitSidebar: function() {
        var zoom = parseFloat(document.documentElement.style.zoom) || 1;
        App._narrow = window.innerWidth / zoom < 900;
        document.body.classList.toggle("narrow-window", App._narrow);
        App._foldSidebar(App._narrow || App._foldedByHand);
    },

    toggleSidebar: function() {
        var fold = !$("sidebar").classList.contains("collapsed");
        if (!App._narrow) App._foldedByHand = fold;
        App._foldSidebar(fold);
    },

    _foldSidebar: function(fold) {
        $("sidebar").classList.toggle("collapsed", fold);
        $("sidebar-menu-btn").setAttribute("aria-expanded", String(!fold));
        // Without its name, an icon says what it is when pointed at
        var items = document.querySelectorAll("#sidebar .sidebar-item, #profile-indicator");
        for (var i = 0; i < items.length; i++) {
            items[i].title = fold ? items[i].getAttribute("aria-label") : "";
        }
    },

    // ── Dashboard Chat Toggle ─────────────────────────

    toggleDashboardChat: function() {
        var panel = $("dashboard-chat");
        if (!panel) return;
        var isOpen = !panel.inert;
        panel.inert = isOpen;
        panel.style.transform = isOpen ? "translateX(100%)" : "translateX(0px)";
        if (!isOpen) $("chat-input").focus({ preventScroll: true });
    },

    // ── Demo Data ──────────────────────────────────────

    _setDemoMode: function(active, wasPersisted) {
        if (App._demoMode !== Boolean(active)) Conditions.reset();
        App._demoMode = Boolean(active);
        App._demoWasPersisted = App._demoMode && Boolean(wasPersisted);
        var banner = $("demo-mode-banner");
        if (banner) {
            banner.style.display = App._demoMode ? "flex" : "none";
            banner.classList.toggle("is-persisted", App._demoWasPersisted);
        }
        var title = $("demo-mode-title");
        var description = $("demo-mode-description");
        var exitButton = $("demo-mode-exit");
        if (App._demoWasPersisted) {
            if (title) title.textContent = "SAMPLE DATA DETECTED — NOT YOUR MEDICAL RECORD";
            if (description) description.textContent = "An earlier version saved the built-in sample into this profile. Remove it before uploading your records.";
            if (exitButton) exitButton.textContent = "Remove Saved Sample Data";
        } else {
            if (title) title.textContent = "SAMPLE PATIENT — NOT YOUR MEDICAL RECORD";
            if (description) description.textContent = "You are previewing temporary demonstration data. It will not be saved to your encrypted patient profile.";
            if (exitButton) exitButton.textContent = "Exit Sample and Restore My Profile";
        }
        App._updateProfileIndicator();
    },

    loadDemoData: async function() {
        if (!confirm(
            "Preview a temporary sample patient?\n\n"
            + "This is fictional demonstration data. It will not be saved to your encrypted patient profile."
        )) {
            return;
        }
        try {
            var result = await api("/api/demo-data", { method: "POST" });
            App._visitPrepSince = null;
            App._setDemoMode(
                Boolean(result.demo_mode),
                Boolean(result.demo_was_persisted)
            );
            App.loadPersistenceStatus();
            App.loadDashboard();
            if (App._activeView !== "dashboard") App.navigateTo(App._activeView);
        } catch (e) {
            alert("Could not open the sample patient: " + e.message);
        }
    },

    exitDemoData: async function() {
        if (App._demoWasPersisted && !confirm(
            "Remove the built-in sample data saved by the earlier Hub version?\n\n"
            + "This removes the fictional sample from the active profile."
        )) {
            return;
        }
        try {
            await api("/api/demo-data/exit", { method: "POST" });
            App._visitPrepSince = null;
            App._setDemoMode(false, false);
            window.location.reload();
        } catch (e) {
            alert("Could not exit the sample patient: " + e.message);
        }
    },

    loadPersistenceStatus: async function() {
        var statusEl = $("profile-save-status");
        var backupButton = $("download-parsed-backup");
        if (!statusEl || !backupButton) return;

        try {
            var status = await api("/api/profile/persistence");
            backupButton.disabled = !status.backup_available;

            if (status.demo_mode) {
                statusEl.textContent = "Sample data is temporary and is never written into your encrypted patient profile.";
                statusEl.style.color = "var(--accent-amethyst)";
                return;
            }

            var itemCount = Number(status.parsed_items || 0);
            if (status.pipeline_running) {
                statusEl.textContent = "Processing is active. " + itemCount
                    + " parsed item" + (itemCount === 1 ? " has" : "s have")
                    + " been encrypted and saved so far.";
            } else if (status.saved && itemCount > 0) {
                statusEl.textContent = itemCount + " parsed item"
                    + (itemCount === 1 ? " is" : "s are")
                    + " saved in your encrypted local vault. You can safely close this browser window.";
            } else if (status.saved) {
                statusEl.textContent = "Your encrypted profile is saved locally. Parsed results will be added after every completed processing chunk.";
            } else {
                statusEl.textContent = "Nothing has been parsed yet. Completed chunks will be encrypted and saved automatically.";
            }
            statusEl.style.color = "var(--accent-green)";
        } catch (e) {
            backupButton.disabled = true;
            statusEl.textContent = "Local save status is temporarily unavailable.";
            statusEl.style.color = "var(--accent-amber)";
        }
    },

    downloadEncryptedBackup: function() {
        if (App._demoMode) return;
        window.location.href = "/api/profile/backup";
    },

    // ── File Upload ───────────────────────────────────

    handleDrop: function(event) {
        event.preventDefault();
        $("drop-zone").classList.remove("drag-over");
        var files = event.dataTransfer.files;
        if (files.length) App.handleFiles(files);
    },

    restoreStagedUploads: async function() {
        try {
            var result = await api("/api/upload");
            App.uploadedFiles = result.files || [];
            App._uploadStageActive = App.uploadedFiles.length > 0;
            App.renderFileList();
            $("files-card").style.display = App._uploadStageActive ? "block" : "none";
        } catch (e) {
            App.uploadedFiles = [];
            App._uploadStageActive = false;
        }
    },

    showUpload: function() {
        App.navigateTo("dashboard");

        if (App._pipelineRunning) {
            var progressCard = $("progress-card");
            if (progressCard) {
                progressCard.scrollIntoView({ behavior: "smooth", block: "start" });
            }
            return;
        }

        var uploadCard = $("upload-card");
        if (!uploadCard) return;

        uploadCard.style.display = "block";
        uploadCard.scrollIntoView({ behavior: "smooth", block: "start" });

        var dropZone = $("drop-zone");
        if (dropZone) dropZone.focus({ preventScroll: true });
    },

    handleFiles: async function(files) {
        var formData = new FormData();
        formData.append("start_new_stage", App._uploadStageActive ? "0" : "1");
        for (var i = 0; i < files.length; i++) {
            formData.append("files", files[i]);
        }

        try {
            var result = await api("/api/upload", {
                method: "POST",
                body: formData,
            });

            App.uploadedFiles = result.staged_files || result.files || [];
            App._uploadStageActive = App.uploadedFiles.length > 0;
            App.renderFileList();
            $("files-card").style.display = "block";
        } catch (e) {
            alert("Upload failed: " + e.message);
        }
    },

    renderFileList: function() {
        var html = "";
        for (var i = 0; i < App.uploadedFiles.length; i++) {
            var f = App.uploadedFiles[i];
            var size = (f.size / 1024).toFixed(1);
            html += '<div style="display:flex; justify-content:space-between; padding:8px 0; border-bottom:1px solid var(--border-faint); font-size:14px;">'
                + "<span>" + escapeHtml(f.name) + "</span>"
                + '<span style="color:var(--text-muted);">' + escapeHtml(size) + " KB</span>"
                + "</div>";
        }
        safeSetHtml("file-list", html);
    },

    // ── Analysis Pipeline ─────────────────────────────

    _restorePipelineProgress: async function() {
        /**
         * Called on page load when a pipeline is running.
         * Fetches persisted progress state and restores the progress bar,
         * terminal log, and SSE listener so the user sees continuity.
         */
        try {
            var status = await api("/api/pipeline/status");
            App._apiCallsReady = Boolean(status.api_calls_ready);
            App._updateApiCallControls(Boolean(status.api_calls_paused));
            App._pipelineRunning = Boolean(status.running);
            if (!status.running) return;

            // Show the progress card, hide upload/actions
            $("upload-card").style.display = "none";
            if ($("files-card")) $("files-card").style.display = "none";
            $("progress-card").style.display = "block";
            $("actions-card").style.display = "none";

            // Restore progress bar position
            if (status.percent >= 0) {
                $("progress-fill").style.width = status.percent + "%";
                $("progress-text").textContent = status.message || "Resuming...";
            }

            // Restore pause button state
            if (status.paused) {
                var btn = $("pause-btn");
                if (btn) {
                    btn.textContent = "Resume Processing";
                    btn.style.background = "var(--accent-green, #3fb950)";
                }
                $("progress-text").textContent = "Paused \u2014 safe to close laptop";
            }

            // Replay terminal log from server
            var terminal = $("pipeline-terminal");
            if (terminal && status.terminal_log) {
                terminal.textContent = "";
                for (var i = 0; i < status.terminal_log.length; i++) {
                    var entry = status.terminal_log[i];
                    var ts = new Date(entry.timestamp * 1000);
                    var timeStr = ts.toLocaleTimeString("en-US", {hour12:false, hour:"2-digit", minute:"2-digit", second:"2-digit"});
                    var color = "#8b949e";
                    if (entry.pass === "error") color = "#f85149";
                    else if (entry.pass === "complete") color = "#3fb950";
                    else if (entry.pass === "log") color = "#7d8590";
                    else if (entry.pass && entry.pass.startsWith("pass_")) color = "#58a6ff";
                    App._appendTerminalLine(timeStr, entry.message, color);
                }
            }

            // Reconnect to SSE for future progress events (skip terminal clear)
            App.listenProgress(true);
        } catch (e) {
            console.error("Failed to restore pipeline progress:", e);
        }
    },

    startAnalysis: async function() {
        try {
            await api("/api/analyze", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
            });

            App.uploadedFiles = [];
            App._uploadStageActive = false;
            App._apiCallsReady = false;
            App._updateApiCallControls(true);
            App._pipelineRunning = true;
            $("upload-card").style.display = "none";
            $("files-card").style.display = "none";
            $("progress-card").style.display = "block";
            $("actions-card").style.display = "none";

            App.listenProgress();
        } catch (e) {
            alert("Failed to start analysis: " + e.message);
        }
    },

    _evtSource: null,

    _appendTerminalLine: function(timeStr, message, color) {
        var terminal = $("pipeline-terminal");
        if (!terminal) return;
        var line = document.createElement("div");
        var tsSpan = document.createElement("span");
        tsSpan.style.color = "#484f58";
        tsSpan.textContent = timeStr + " ";
        var msgSpan = document.createElement("span");
        msgSpan.style.color = color;
        msgSpan.textContent = message;
        line.appendChild(tsSpan);
        line.appendChild(msgSpan);
        terminal.appendChild(line);
        terminal.scrollTop = terminal.scrollHeight;
    },

    listenProgress: function(skipTerminalClear) {
        if (App._evtSource) {
            try { App._evtSource.close(); } catch(e) {}
        }
        App._evtSource = new EventSource("/api/progress");
        var terminal = $("pipeline-terminal");
        if (terminal && !skipTerminalClear) terminal.textContent = "";

        App._evtSource.onmessage = function(event) {
            var data = JSON.parse(event.data);

            if (data.pass === "heartbeat") return;

            // Update progress bar
            if (data.percent >= 0) {
                $("progress-fill").style.width = data.percent + "%";
                $("progress-text").textContent = data.message;
            }

            // Append to terminal
            var ts = new Date(data.timestamp * 1000);
            var timeStr = ts.toLocaleTimeString("en-US", {hour12:false, hour:"2-digit", minute:"2-digit", second:"2-digit"});
            var color = "#8b949e";
            if (data.pass === "error") color = "#f85149";
            else if (data.pass === "complete") color = "#3fb950";
            else if (data.pass === "log") color = "#7d8590";
            else if (data.pass && data.pass.startsWith("pass_")) color = "#58a6ff";
            App._appendTerminalLine(timeStr, data.message, color);

            if (data.pass === "profile_updated") {
                App.loadPersistenceStatus();
                // An analysis finds no alerts. Loading them again would close the ones set aside
                if (App._activeView !== "alerts") App.loadAllData();
                return;
            }

            if (data.pass === "api_calls_paused" || data.pass === "api_waiting") {
                App._apiCallsReady = data.pass === "api_waiting";
                App._updateApiCallControls(true);
                if (data.pass === "api_waiting") {
                    $("progress-text").textContent = data.message;
                }
            } else if (data.pass === "api_calls_resumed") {
                App._apiCallsReady = true;
                App._updateApiCallControls(false);
            }

            if (data.pass === "paused") {
                $("pause-btn").textContent = "Resume Processing";
                $("pause-btn").style.background = "var(--accent-green, #3fb950)";
                $("progress-text").textContent = "Paused \u2014 safe to close laptop";
            }

            if (data.pass === "complete") {
                App._evtSource.close();
                App._pipelineRunning = false;
                App._apiCallsReady = false;
                $("progress-card").style.display = "none";
                $("actions-card").style.display = "block";
                App.loadPersistenceStatus();
                if (App._activeView !== "alerts") App.loadAllData();  // As above
            }

            if (data.pass === "error") {
                App._evtSource.close();
                App._pipelineRunning = false;
                App._apiCallsReady = false;
                $("progress-text").textContent = data.message;
                $("progress-fill").style.background = "var(--accent-red)";
                $("upload-card").style.display = "block";
                App.loadPersistenceStatus();
            }
        };

        App._evtSource.onerror = function() {
            // SSE auto-reconnects by default in EventSource.
            // Only close permanently if the pipeline finished.
            if (App._evtSource && App._evtSource.readyState === 2) {
                App._evtSource.close();
            }
        };
    },

    togglePause: async function() {
        try {
            var resp = await fetch("/api/pipeline/pause", {method: "POST"});
            var data = await resp.json();
            var btn = $("pause-btn");
            if (data.state === "paused") {
                btn.textContent = "Resume Processing";
                btn.style.background = "var(--accent-green, #3fb950)";
            } else {
                btn.textContent = "Pause Processing";
                btn.style.background = "var(--accent-amber, #f59e0b)";
            }
        } catch (e) {
            console.error("Pause toggle failed:", e);
        }
    },

    _updateApiCallControls: function(paused) {
        App._apiCallsPaused = Boolean(paused);

        var buttons = document.querySelectorAll("[data-api-pause-button]");
        for (var i = 0; i < buttons.length; i++) {
            var locked = paused && !App._apiCallsReady;
            buttons[i].disabled = locked;
            buttons[i].textContent = locked
                ? "APIs Locked During Local Processing"
                : (paused ? "Resume API Calls" : "Pause API Calls");
            buttons[i].setAttribute("aria-pressed", paused ? "true" : "false");
            buttons[i].setAttribute("aria-disabled", locked ? "true" : "false");
            buttons[i].style.color = paused
                ? "var(--accent-green, #3fb950)"
                : "var(--accent-amber, #f59e0b)";
            buttons[i].style.borderColor = paused
                ? "var(--accent-green, #3fb950)"
                : "var(--accent-amber, #f59e0b)";
        }

        var statuses = document.querySelectorAll("[data-api-pause-status]");
        for (var j = 0; j < statuses.length; j++) {
            statuses[j].textContent = paused && !App._apiCallsReady
                ? "External APIs stay off until local processing and redaction finish"
                : paused
                ? "Local processing is complete — external APIs are waiting for you"
                : "APIs enabled after local processing";
            statuses[j].style.color = paused
                ? "var(--accent-amber, #f59e0b)"
                : "var(--accent-green, #3fb950)";
        }
    },

    refreshApiCallState: async function() {
        try {
            var status = await api("/api/pipeline/status");
            App._apiCallsReady = Boolean(status.api_calls_ready);
            App._updateApiCallControls(Boolean(status.api_calls_paused));
        } catch (e) {
            console.error("Failed to load API call state:", e);
        }
    },

    toggleApiCalls: async function() {
        if (App._apiCallsPaused && !App._apiCallsReady) return;
        var shouldPause = !App._apiCallsPaused;
        try {
            var result = await api("/api/pipeline/api-calls", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ paused: shouldPause }),
            });
            App._updateApiCallControls(Boolean(result.api_calls_paused));
        } catch (e) {
            alert("Could not change API call state: " + e.message);
        }
    },

    // ── Load All Data ─────────────────────────────────

    loadAllData: async function() {
        // Reload whichever view is active so incremental data shows everywhere
        App.navigateTo(App._activeView || "dashboard");
    },

    // ── Dashboard ─────────────────────────────────────

    // Imaging findings are list[ImagingFinding], but legacy records stored a
    // single string — indexing that renders one empty box per character.
    _normalizeFindings: function(findings) {
        if (!findings) return [];
        if (typeof findings === "string") {
            var text = findings.trim();
            return text ? [{description: text}] : [];
        }
        if (!Array.isArray(findings)) return [];
        var out = [];
        for (var i = 0; i < findings.length; i++) {
            var f = findings[i];
            if (typeof f === "string") {
                if (f.trim()) out.push({description: f.trim()});
            } else if (f && f.description) {
                out.push(f);
            }
        }
        return out;
    },

    TEXT_SCALE_STEPS: [
        { value: "1", label: "Standard" },
        { value: "1.15", label: "Large" },
        { value: "1.3", label: "Extra large" }
    ],

    applyTextScale: function(value) {
        var step = null;
        for (var i = 0; i < App.TEXT_SCALE_STEPS.length; i++) {
            if (App.TEXT_SCALE_STEPS[i].value === value) { step = App.TEXT_SCALE_STEPS[i]; break; }
        }
        if (!step) step = App.TEXT_SCALE_STEPS[0];
        document.documentElement.style.zoom = step.value === "1" ? "" : step.value;
        App._fitSidebar();
        try { localStorage.setItem("medprep_text_scale", step.value); } catch (e) { /* private mode — session-only */ }
        var label = $("text-size-label");
        if (label) label.textContent = "Text Size: " + step.label;
        var btn = $("text-size-btn");
        if (btn) btn.setAttribute("aria-label", "Text size: " + step.label + " — press to change");
    },

    cycleTextSize: function() {
        var current = "1";
        try { current = localStorage.getItem("medprep_text_scale") || "1"; } catch (e) { /* default */ }
        var idx = 0;
        for (var i = 0; i < App.TEXT_SCALE_STEPS.length; i++) {
            if (App.TEXT_SCALE_STEPS[i].value === current) { idx = i; break; }
        }
        var next = App.TEXT_SCALE_STEPS[(idx + 1) % App.TEXT_SCALE_STEPS.length];
        App.applyTextScale(next.value);
    },

    loadSystemHealth: async function(force) {
        var container = $("dash-health-body");
        if (!container) return;
        try {
            var data = await api("/api/system-health" + (force ? "?refresh=1" : ""));
            App.renderSystemHealth(data);
        } catch (e) {
            while (container.firstChild) container.removeChild(container.firstChild);
            var err = document.createElement("div");
            err.className = "health-hint";
            err.textContent = "Couldn't check your system — press Refresh to try again.";
            container.appendChild(err);
        }
    },

    renderSystemHealth: function(data) {
        var overallEl = $("dash-health-overall");
        if (overallEl) {
            overallEl.className = "health-overall health-" + data.overall;
            overallEl.textContent = data.overall === "ok" ? "All systems ready"
                : data.overall === "fail" ? "Needs attention before analyzing"
                : "Working, with warnings";
        }
        var container = $("dash-health-body");
        if (!container) return;
        while (container.firstChild) container.removeChild(container.firstChild);
        (data.checks || []).forEach(function(check) {
            var item = document.createElement("div");
            item.className = "health-item";
            var row = document.createElement("div");
            row.className = "health-row";
            var dot = document.createElement("span");
            dot.className = "health-dot health-" + check.status;
            row.appendChild(dot);
            var label = document.createElement("span");
            label.className = "health-label";
            label.textContent = check.label;
            row.appendChild(label);
            var detail = document.createElement("span");
            detail.className = "health-detail";
            detail.textContent = check.detail;
            row.appendChild(detail);
            item.appendChild(row);
            if (check.status !== "ok" && check.hint) {
                var hint = document.createElement("div");
                hint.className = "health-hint";
                hint.textContent = check.hint;
                item.appendChild(hint);
            }
            container.appendChild(item);
        });
        var stamp = $("dash-health-stamp");
        if (stamp) stamp.textContent = "Checked just now";
    },

    // ── Deep Analysis (persisted insights) ────────────────

    // Saved analyses live in the encrypted profile. Surfacing them here means
    // a reload doesn't hide work already done — and the overlays that show
    // them (buried in Labs/Genetics) become reachable from the dashboard.
    DEEP_INSIGHTS: [
        { type: "snowball", label: "Differential diagnosis", launcher: "SnowballDx", method: "toggle" },
        { type: "biomarker_cascades", label: "Biomarker cascades", launcher: "BiomarkerCascades", method: "open" },
        { type: "pgx_collisions", label: "Gene–medication collisions", launcher: "PgxMap", method: "open" },
        { type: "trajectories", label: "Lab trajectories", launcher: "Trajectories", method: "open" },
        // Cross-specialty has its own view rather than an overlay.
        { type: "cross_specialty", label: "Cross-specialty patterns", launcher: "App", method: "navigateTo", arg: "crossdisc" }
    ],

    loadDeepInsights: async function() {
        var container = $("dash-deep-insights-body");
        if (!container) return;
        try {
            App.renderDeepInsights(await api("/api/deep-insights"));
        } catch (e) {
            while (container.firstChild) container.removeChild(container.firstChild);
            var err = document.createElement("div");
            err.className = "health-hint";
            err.textContent = "Couldn't load your saved analyses right now.";
            container.appendChild(err);
        }
    },

    renderDeepInsights: function(data) {
        var container = $("dash-deep-insights-body");
        if (!container) return;
        while (container.firstChild) container.removeChild(container.firstChild);

        var saved = App.DEEP_INSIGHTS.filter(function(insight) {
            return data && data[insight.type];
        });

        if (!saved.length) {
            var hint = document.createElement("div");
            hint.className = "health-hint";
            hint.textContent = "No deeper analyses saved yet — they appear here "
                + "once your records have been analyzed.";
            container.appendChild(hint);
            return;
        }

        saved.forEach(function(insight) {
            var snapshot = data[insight.type] || {};
            var item = document.createElement("div");
            item.className = "insight-item";

            var text = document.createElement("div");
            text.className = "insight-text";
            var label = document.createElement("div");
            label.className = "insight-label";
            label.textContent = insight.label;
            text.appendChild(label);
            var stamp = document.createElement("div");
            stamp.className = "insight-stamp";
            stamp.textContent = App.formatInsightStamp(snapshot.generated_at);
            text.appendChild(stamp);
            item.appendChild(text);

            var btn = document.createElement("button");
            btn.className = "btn btn-outline btn-sm";
            btn.textContent = "View";
            btn.addEventListener("click", function() {
                var target = window[insight.launcher];
                if (target && typeof target[insight.method] === "function") {
                    target[insight.method](insight.arg);
                }
            });
            item.appendChild(btn);

            container.appendChild(item);
        });
    },

    formatInsightStamp: function(generatedAt) {
        if (!generatedAt) return "Saved earlier";
        var when = new Date(generatedAt);
        if (isNaN(when.getTime())) return "Saved earlier";
        return "Saved " + when.toLocaleDateString(undefined, {
            month: "short", day: "numeric", year: "numeric"
        });
    },

    loadDashboard: async function() {
        App.loadSystemHealth();
        App.loadDeepInsights();
        try {
            var data;
            try {
                data = await api("/api/dashboard");
            } catch (e) {
                Conditions.renderPreviewMessage("Conditions could not be loaded.");
                throw e;
            }
            Conditions.renderPreview(data.diagnoses_list || [], data.ruled_out_count || 0);
            // Cards keep nothing from another profile or an earlier answer.
            App._resetDashboardCards();
            if (!data.has_data) return;

            var hasDC = typeof DashboardCharts !== "undefined";

            // ── KPI Cards ─────────────────────────────────────
            var kpiMed = $("kpi-med-count");
            if (kpiMed) kpiMed.textContent = data.active_medications || 0;

            var kpiDx = $("kpi-dx-count");
            if (kpiDx) kpiDx.textContent = data.diagnoses_count || 0;

            var kpiFlags = $("kpi-flags-count");
            if (kpiFlags) kpiFlags.textContent = data.flags_count || 0;

            var kpiSym = $("kpi-symptom-count");
            if (kpiSym) kpiSym.textContent = data.symptoms_count || 0;

            var kpiLab = $("kpi-lab-count");
            if (kpiLab) kpiLab.textContent = (data.latest_labs || []).length;

            // PGx badge on KPI card
            if (data.pgx_collisions > 0) {
                var pgxBadge = $("kpi-pgx-badge");
                if (pgxBadge) {
                    pgxBadge.textContent = data.pgx_collisions + (data.pgx_collisions > 1 ? " with gene results" : " with a gene result");
                    pgxBadge.style.display = "inline-block";
                }
            }

            // Risk score — gauge or number
            var riskScore = data.risk_score || 0;
            var riskEl = $("dash-risk-score");
            if (riskEl) {
                riskEl.textContent = riskScore;
                if (riskScore <= 25) riskEl.style.color = "#5cd47f";
                else if (riskScore <= 50) riskEl.style.color = "#f0c550";
                else if (riskScore <= 75) riskEl.style.color = "#f05545";
                else riskEl.style.color = "#dc2626";
            }
            if (hasDC && riskScore > 0) {
                DashboardCharts.renderRiskGauge("dash-risk-gauge", riskScore, 100);
            }

            // ── Clinical summary narrative ────────────────────
            var narrativeEl = $("dash-ai-narrative");
            if (narrativeEl && data.narrative) {
                narrativeEl.textContent = data.narrative;
            }

            // ── Blood Panel — D3 range bars ───────────────────
            if (data.latest_labs && data.latest_labs.length > 0 && hasDC) {
                DashboardCharts.renderLabRangeBars("dash-blood-panel", data.latest_labs, { maxItems: 10 });
            }

            // ── Medications — donut by route/category ─────────
            if (data.medications_breakdown && data.medications_breakdown.length > 0 && hasDC) {
                DashboardCharts.renderDonut("dash-med-chart", data.medications_breakdown, {
                    size: 130, thickness: 20,
                    centerText: data.active_medications,
                    centerLabel: "active",
                });
            }
            // PGx alert below donut
            if (data.pgx_collisions > 0) {
                var pgxEl = $("dash-pgx-alert");
                if (pgxEl) {
                    pgxEl.textContent = data.pgx_collisions > 1
                        ? data.pgx_collisions + " medicines have a gene result to ask about. See the PGx map under Medications."
                        : "One medicine has a gene result to ask about. See the PGx map under Medications.";
                    pgxEl.style.display = "block";
                }
            }

            // ── Lab Trends — a small line per test ────────────
            if (data.lab_trends && Object.keys(data.lab_trends).length > 0 && hasDC) {
                DashboardCharts.renderTrends("dash-lab-trends", data.lab_trends);
            }

            // ── Flags — donut by severity + stacked bar ───────
            if (data.flags_by_severity && hasDC) {
                var sevSegs = [];
                // A result outside its range has no severity: nobody has rated it
                var sevCounts = Object.assign({}, data.flags_by_severity, { outside: data.flags_outside_range || 0 });
                var sevOrder = ["critical", "high", "moderate", "low", "outside"];
                for (var sv = 0; sv < sevOrder.length; sv++) {
                    var key = sevOrder[sv];
                    if (sevCounts[key] > 0) {
                        sevSegs.push({
                            label: key === "outside" ? "Outside range" : key.charAt(0).toUpperCase() + key.slice(1),
                            value: sevCounts[key],
                            color: DashboardCharts.severity[key],
                        });
                    }
                }
                if (sevSegs.length > 0) {
                    DashboardCharts.renderDonut("dash-flags-chart", sevSegs, {
                        size: 130, thickness: 20,
                        centerText: data.flags_count,
                        centerLabel: "flags",
                    });
                    DashboardCharts.renderSeverityBar("dash-flags-severity-bar", sevCounts);
                }
            }

            // Plain-language urgency line under the flags donut
            var urgencyEl = $("dash-flags-urgency");
            if (urgencyEl && data.flags_by_severity) {
                var critCount = data.flags_by_severity.critical || 0;
                var highCount = data.flags_by_severity.high || 0;
                var urgencyMsg = "";
                urgencyEl.classList.remove("is-critical");
                if (critCount > 0) {
                    urgencyMsg = critCount + " critical finding" + (critCount > 1 ? "s" : "") + " — discuss with your doctor promptly.";
                    urgencyEl.classList.add("is-critical");
                } else if (highCount > 0) {
                    urgencyMsg = highCount + " finding" + (highCount > 1 ? "s" : "") + " worth discussing at your next visit.";
                } else if (data.flags_outside_range > 0) {
                    urgencyMsg = "Results outside their range are not rated here. Ask your doctor what they mean.";
                } else if (data.flags_count > 0) {
                    urgencyMsg = "None of these is marked critical or high. That is no all-clear: ask your doctor what they mean.";
                }
                urgencyEl.textContent = urgencyMsg;
                urgencyEl.style.display = urgencyMsg ? "block" : "none";
            }

            // ── Symptoms — a bar per symptom ──────────────────
            if (data.symptoms_list && data.symptoms_list.length > 0 && hasDC) {
                var symItems = data.symptoms_list.slice(0, 8).map(function(s) {
                    return { label: s.name, value: s.episodes };
                });
                DashboardCharts.renderBars("dash-symptom-chart", symItems);
            }

            // ── Cross-Specialty Patterns ──────────────────────
            if (data.cross_specialty_list && data.cross_specialty_list.length > 0) {
                var csEl = $("dash-cross-spec");
                if (csEl) {
                    while (csEl.firstChild) csEl.removeChild(csEl.firstChild);
                    for (var c = 0; c < data.cross_specialty_list.length; c++) {
                        var pat = data.cross_specialty_list[c];
                        var patDiv = document.createElement("div");
                        patDiv.style.cssText = "padding:8px 12px; margin-bottom:8px; border-radius:8px; background:rgba(240,197,80,0.08); border-left:3px solid var(--accent-honey);";
                        var patTitle = document.createElement("div");
                        patTitle.textContent = pat.title;
                        patTitle.style.cssText = "font-size:13px; font-weight:600; color:var(--text-primary); margin-bottom:4px;";
                        patDiv.appendChild(patTitle);
                        if (pat.specialties && pat.specialties.length > 0) {
                            var specSpan = document.createElement("div");
                            specSpan.textContent = pat.specialties.join(" · ");
                            specSpan.style.cssText = "font-size:13px; color:var(--text-secondary);";
                            patDiv.appendChild(specSpan);
                        }
                        csEl.appendChild(patDiv);
                    }
                }
            }

            // ── Overdue / Missing Tests — table-style ─────────
            if (data.missing_tests && data.missing_tests.length > 0) {
                var overdueEl = $("dash-overdue");
                if (overdueEl) {
                    while (overdueEl.firstChild) overdueEl.removeChild(overdueEl.firstChild);
                    // Table header
                    var hdr = document.createElement("div");
                    hdr.style.cssText = "display:grid; grid-template-columns:1fr auto; gap:16px; padding:6px 0; border-bottom:1px solid var(--border-faint); font-size:12px; font-weight:600; color:var(--text-muted);";
                    var h1 = document.createElement("span"); h1.textContent = "TEST";
                    var h2 = document.createElement("span"); h2.textContent = "STATUS";
                    hdr.appendChild(h1); hdr.appendChild(h2);
                    overdueEl.appendChild(hdr);
                    for (var m = 0; m < data.missing_tests.length; m++) {
                        var test = data.missing_tests[m];
                        var testRow = document.createElement("div");
                        testRow.style.cssText = "display:grid; grid-template-columns:1fr auto; gap:16px; padding:8px 0; border-bottom:1px solid rgba(255,255,255,0.03); font-size:13px;";
                        var nameCell = document.createElement("span");
                        nameCell.textContent = test.title || test.missing_test || "—";
                        nameCell.style.color = "var(--text-primary)";
                        var statusCell = document.createElement("span");
                        statusCell.textContent = /overdue/i.test([nameCell.textContent].concat(test.evidence || []).join(" ")) ? "OVERDUE" : "NOT IN RECORDS";
                        statusCell.style.cssText = "font-size:12px; font-weight:600; padding:2px 8px; border-radius:4px; background:rgba(240,197,80,0.15); color:#f0c550;";
                        testRow.appendChild(nameCell); testRow.appendChild(statusCell);
                        overdueEl.appendChild(testRow);
                    }
                }
            }

            // Existing profiles can always add more records between analysis runs.
            $("actions-card").style.display = "block";
            $("upload-card").style.display = App._pipelineRunning ? "none" : "block";
            $("files-card").style.display = App.uploadedFiles.length ? "block" : "none";
        } catch (e) {
            App._resetDashboardCards();
            sayNotLoaded("dash-ai-narrative", "Your dashboard");
            ["dash-blood-panel", "dash-lab-trends"].forEach(function(id) { sayNotLoaded(id, "Your lab results"); });
        }
    },

    // ── Medications ───────────────────────────────────

    loadMedications: async function() {
        $("interactions-card").style.display = "none";  // nothing stays from somebody else's list
        try {
            var results = await Promise.all([
                api("/api/medications"),
                api("/api/interactions"),
            ]);
            var meds = results[0];
            var interactions = results[1];

            var tbody = $("meds-active-body");
            if (!meds.length) {
                safeSetHtml(tbody, '<tr><td colspan="6" style="text-align:center; color:var(--text-muted);">No medications found</td></tr>');
                return;
            }

            // What is taken now comes first. A dose that ended the day the next began was changed, not stopped.
            var past = function(m) { return m.status && m.status !== "active" ? 1 : 0; };
            var changed = function(m) {
                return m.end_date && meds.some(function(o) {
                    return o !== m && o.start_date === m.end_date && (o.name || "").toLowerCase() === (m.name || "").toLowerCase();
                });
            };
            meds = meds.slice().sort(function(a, b) { return past(a) - past(b); });

            var html = "";
            for (var i = 0; i < meds.length; i++) {
                var m = meds[i];
                var statusBadge = !m.status ? ""
                    : ' <span class="badge ' + (m.status === "active" ? "badge-active" : "badge-info") + '">'
                        + escapeHtml(past(m) && changed(m) ? "earlier dose" : m.status) + "</span>";
                html += "<tr>"
                    + "<td><strong>" + escapeHtml(m.name) + "</strong>" + statusBadge + "</td>"
                    + "<td>" + escapeHtml(m.dosage || "\u2014") + "</td>"
                    + "<td>" + escapeHtml(m.frequency || "\u2014") + "</td>"
                    + "<td>" + escapeHtml(m.reason || "\u2014") + "</td>"
                    + '<td class="date-cell">' + formatDate(m.start_date)
                        + (m.end_date ? "<br>to " + formatDate(m.end_date) : "") + "</td>"
                    + '<td style="font-size:12px; color:var(--text-muted);">' + formatProvenance(m.provenance) + "</td>"
                    + "</tr>";
            }
            safeSetHtml(tbody, html);
            tidyTable($("meds-active-table"));

            // Drug interactions
            if (interactions.length) {
                $("interactions-card").style.display = "block";
                var iHtml = "";
                for (var j = 0; j < interactions.length; j++) {
                    var ix = interactions[j];
                    var drugPair = escapeHtml(ix.drug_a);
                    if (ix.drug_b) drugPair += " + " + escapeHtml(ix.drug_b);
                    if (ix.gene) drugPair += " / " + escapeHtml(ix.gene);

                    iHtml += '<div style="padding:12px 0; border-bottom:1px solid var(--border-faint);">'
                        + '<div style="display:flex; align-items:center; gap:12px; margin-bottom:4px;">'
                        + severityBadge(ix.severity)
                        + "<strong>" + drugPair + "</strong>"
                        + "</div>"
                        + '<div style="color:var(--text-secondary); font-size:13px;">' + escapeHtml(ix.description || "") + "</div>"
                        + '<div style="color:var(--text-muted); font-size:12px; margin-top:4px;">' + escapeHtml(ix.source || "") + "</div>"
                        + "</div>";
                }
                safeSetHtml("interactions-list", iHtml);
            }
        } catch (e) {
            sayNotLoaded("meds-active-body", "Your medicines");
        }
    },

    // ── Labs ──────────────────────────────────────────

    loadLabs: async function() {
        try {
            var labs = await api("/api/labs");
            var tbody = $("labs-body");
            while (tbody && tbody.firstChild) tbody.removeChild(tbody.firstChild);

            if (!labs.length) {
                var emptyRow = document.createElement("tr");
                var emptyCell = document.createElement("td");
                emptyCell.colSpan = 6;
                emptyCell.style.textAlign = "center";
                emptyCell.style.color = "var(--text-muted)";
                emptyCell.textContent = "No lab results found";
                emptyRow.appendChild(emptyCell);
                tbody.appendChild(emptyRow);
                return;
            }

            var normalizedLabs = labs.map(function(lab, index) {
                return App._normalizeLabRecord(lab, index);
            });

            // Group by canonical lab name so repeated measurements collapse
            // into a single row with a trend, instead of N separate alerts.
            var groups = App._groupLabsByName(normalizedLabs);

            // Sort: groups whose latest reading is flagged or outside its range first, then by latest date.
            var place = function(group) {  // what can't wait first, then what is off
                if (App._rowNotes(group).length) return 0;
                return App._isFlaggedLab(group.latest.flag) || group.latest.outside ? 1 : 2;
            };
            groups.sort(function(a, b) {
                if (place(a) !== place(b)) return place(a) - place(b);
                return (b.latest.test_date || "").localeCompare(a.latest.test_date || "");
            });

            for (var i = 0; i < groups.length; i++) {
                App._appendGroupedLabRow(tbody, groups[i], normalizedLabs);
            }
            tidyTable(tbody.closest("table"));
        } catch (e) {
            sayNotLoaded("labs-body", "Your lab results");
        }
    },

    _normalizeLabRecord: function(lab, index) {
        var knownKeys = {
            name: true,
            test_name: true,
            value: true,
            value_text: true,
            unit: true,
            flag: true,
            test_date: true,
            date: true,
            reference_low: true,
            reference_high: true,
            reference_range_source: true,
            typical_range: true,
            outside: true,
            newest: true,
            row_note: true,
            ordering_provider: true,
            provider: true,
            lab_facility: true,
            facility: true,
            loinc_code: true,
            provenance: true,
            source_procedure: true,
            panel_name: true,
            description: true,
            summary: true,
            interpretation: true,
            note: true,
            notes: true,
            raw_text: true,
            source_file: true,
            source_page: true,
            confidence: true,
        };

        var normalized = {
            _labKey: "lab:" + index,
            _original: lab,
            source_procedure: lab.source_procedure || null,
            name: lab.name || lab.test_name || "Lab Result",
            value: lab.value,
            value_text: lab.value_text,
            unit: lab.unit || "",
            flag: lab.flag || "",
            test_date: lab.test_date || lab.date || "",
            reference_low: lab.reference_low,
            reference_high: lab.reference_high,
            typical_range: lab.typical_range,
            outside: lab.outside || "",
            newest: lab.newest,
            row_note: lab.row_note || "",
            provider: lab.ordering_provider || lab.provider || "",
            facility: lab.lab_facility || lab.facility || "",
            loinc_code: lab.loinc_code || "",
            panel_name: lab.panel_name || "",
            description: lab.description || lab.summary || "",
            interpretation: lab.interpretation || lab.note || lab.notes || "",
            provenance: lab.provenance || null,
            extra_fields: [],
        };

        for (var key in lab) {
            if (!Object.prototype.hasOwnProperty.call(lab, key) || knownKeys[key]) continue;
            if (lab[key] == null || String(lab[key]).trim() === "") continue;
            normalized.extra_fields.push({
                key: key,
                label: labelizeKey(key),
                value: lab[key],
            });
        }

        return normalized;
    },

    _groupLabsByName: function(normalizedLabs) {
        var buckets = {};
        var order = [];
        for (var i = 0; i < normalizedLabs.length; i++) {
            var lab = normalizedLabs[i];
            // One row per test, however written: "HbA1c" and "Hemoglobin A1c" share a code.
            var key = LabResults.testKey(lab);
            if (!key) key = "lab:" + i;
            if (!buckets[key]) {
                buckets[key] = { key: key, entries: [] };
                order.push(key);
            }
            buckets[key].entries.push(lab);
        }
        var out = [];
        for (var oi = 0; oi < order.length; oi++) {
            var g = buckets[order[oi]];
            g.entries.sort(function(a, b) {
                var ad = LabResults.resultDay(a);
                var bd = LabResults.resultDay(b);
                if (ad === bd) return 0;
                if (!ad) return 1;
                if (!bd) return -1;
                return bd.localeCompare(ad);
            });
            // A test listed without a result never stands in for the latest
            // measured one; it stays in the history.
            var resulted = g.entries.filter(LabResults.hasResult);
            g.latest = LabResults.newestWithResult(g.entries);
            var latestIndex = resulted.indexOf(g.latest);
            g.prior = latestIndex >= 0 && latestIndex + 1 < resulted.length ? resulted[latestIndex + 1] : null;
            g.history = g.entries;
            out.push(g);
        }
        return out;
    },

    // The entries of a test that have something to say below its row, the newest first
    _rowNotes: function(group) {
        return group.entries.filter(function(entry) { return entry.row_note; }).sort(function(a, b) {
            return (b === group.latest) - (a === group.latest);
        });
    },

    _appendGroupedLabRow: function(tbody, group, allLabs) {
        var lab = group.latest;
        var mainRow = document.createElement("tr");
        mainRow.className = "lab-row-main";
        mainRow.tabIndex = 0;
        mainRow.setAttribute("role", "button");
        mainRow.setAttribute("aria-expanded", "false");

        var detailRow = document.createElement("tr");
        detailRow.className = "lab-row-detail";
        detailRow.style.display = "none";

        var detailCell = document.createElement("td");
        detailCell.colSpan = 6;
        detailRow.appendChild(detailCell);

        var testCell = document.createElement("td");
        var testWrap = document.createElement("div");
        testWrap.className = "lab-test-cell";

        var nameEl = document.createElement("strong");
        nameEl.className = "lab-test-name";
        nameEl.textContent = lab.name;
        testWrap.appendChild(nameEl);

        var glossary = getLabGlossaryEntry(lab.name);
        if (glossary) {
            var tooltip = document.createElement("span");
            tooltip.className = "info-tooltip lab-info-tooltip";

            var trigger = document.createElement("button");
            trigger.type = "button";
            trigger.className = "lab-info-trigger";
            trigger.setAttribute("aria-label", "About " + lab.name);
            trigger.textContent = "i";
            trigger.addEventListener("click", function(event) {
                event.stopPropagation();
            });
            tooltip.appendChild(trigger);

            var tooltipText = document.createElement("span");
            tooltipText.className = "tooltip-text";
            tooltipText.textContent = glossary.fullName + ". " + glossary.summary;
            tooltip.appendChild(tooltipText);

            testWrap.appendChild(tooltip);
        }
        testCell.appendChild(testWrap);

        if (group.entries.length > 1) {
            var countEl = document.createElement("div");
            countEl.className = "lab-test-count";
            countEl.textContent = group.entries.length + " records";
            testCell.appendChild(countEl);
        }
        mainRow.appendChild(testCell);

        var valueCell = document.createElement("td");
        var valueWrap = document.createElement("div");
        valueWrap.className = "lab-value-cell";

        var valueMain = document.createElement("div");
        valueMain.className = "lab-value-main";
        valueMain.textContent = LabResults.resultText(lab, false);
        valueMain.setAttribute("data-unit", lab.unit || "");  // shown here where there is no unit column
        valueWrap.appendChild(valueMain);

        var trend = App._buildTrendIndicator(lab, group.prior);
        var spark = App._buildSparkline(group.history, lab);
        if (trend || spark) {
            var meta = document.createElement("div");
            meta.className = "lab-value-meta";
            if (trend) meta.appendChild(trend);
            if (spark) meta.appendChild(spark);
            valueWrap.appendChild(meta);
        }
        valueCell.appendChild(valueWrap);
        mainRow.appendChild(valueCell);

        var unitCell = document.createElement("td");
        unitCell.textContent = lab.unit || "";
        mainRow.appendChild(unitCell);

        var flagCell = document.createElement("td");
        // "Not flagged" only for the entry's own result, never a listed outcome.
        flagCell.appendChild(App._buildLabFlagBadge(lab.flag, LabResults.hasResult(lab, false), lab.outside));
        mainRow.appendChild(flagCell);

        var dateCell = document.createElement("td");
        dateCell.className = "date-cell";
        dateCell.textContent = formatDate(lab.test_date);
        mainRow.appendChild(dateCell);

        var sourceCell = document.createElement("td");
        sourceCell.className = "lab-source-cell";
        sourceCell.textContent = App._labSourceText(lab);
        mainRow.appendChild(sourceCell);

        App._populateLabDetail(detailCell, lab, allLabs);

        function toggleRow() {
            var isOpen = detailRow.style.display !== "none";
            detailRow.style.display = isOpen ? "none" : "";
            mainRow.classList.toggle("is-open", !isOpen);
            mainRow.setAttribute("aria-expanded", isOpen ? "false" : "true");
        }

        mainRow.addEventListener("click", toggleRow);
        mainRow.addEventListener("keydown", function(event) {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toggleRow();
            }
        });

        tbody.appendChild(mainRow);
        App._rowNotes(group).forEach(function(entry) {
            var noteRow = document.createElement("tr"), noteCell = document.createElement("td");
            var note = document.createElement("div");  // the table colors its own cells
            noteCell.colSpan = 6;
            noteCell.style.padding = "0";
            note.className = LabResults.isCritical(entry.flag) ? "critical-note" : "visit-prep-warning";
            note.textContent = "\u26a0 " + entry.row_note;
            noteCell.appendChild(note);
            noteRow.appendChild(noteCell);
            tbody.appendChild(noteRow);
        });
        tbody.appendChild(detailRow);
    },

    // A measured value with nothing beside it that qualifies it: text such
    // as "<0.01" or a titer "1:80" is not a point on a trend.
    _numericLabValue: function(lab) {
        return LabResults.trendNumber(lab);
    },

    _monthsAgoLabel: function(laterStr, earlierStr) {
        if (!laterStr || !earlierStr) return "";
        var later = parseLocalDate(laterStr);
        var earlier = parseLocalDate(earlierStr);
        if (isNaN(later.getTime()) || isNaN(earlier.getTime())) return "";
        var diffDays = Math.round((later - earlier) / 86400000);
        if (diffDays < 0) return "";
        if (diffDays < 30) return diffDays + "d";
        var months = Math.round(diffDays / 30.44);
        if (months < 12) return months + "mo";
        var years = Math.round(months / 12 * 10) / 10;
        return years + "y";
    },

    _buildTrendIndicator: function(latest, prior) {
        // 7.6 % and 58 mmol/mol are about the same level; only one unit, and
        // two days, compare: nothing says which of one day's results came later.
        if (!LabResults.comparable(latest, prior)) return null;
        var latestNum = App._numericLabValue(latest);
        var priorNum = App._numericLabValue(prior);
        if (latestNum == null || priorNum == null) return null;

        var arrow, label, cls;
        if (latestNum > priorNum) { arrow = "\u2191"; label = "Up"; cls = "trend-up"; }
        else if (latestNum < priorNum) { arrow = "\u2193"; label = "Down"; cls = "trend-down"; }
        else { arrow = "\u2192"; label = "Unchanged"; cls = "trend-flat"; }

        var span = document.createElement("span");
        span.className = "lab-trend " + cls;

        var arrowEl = document.createElement("span");
        arrowEl.className = "lab-trend-arrow";
        arrowEl.setAttribute("aria-label", label + " from previous reading");
        arrowEl.textContent = arrow;
        span.appendChild(arrowEl);

        var fromEl = document.createElement("span");
        fromEl.className = "lab-trend-from";
        var ago = App._monthsAgoLabel(latest.test_date, prior.test_date);
        fromEl.textContent = " from " + priorNum + (ago ? " (" + ago + ")" : "");
        span.appendChild(fromEl);

        return span;
    },

    _buildSparkline: function(history, latest) {
        var nums = [];
        for (var i = history.length - 1; i >= 0; i--) {
            if (!LabResults.resultDay(history[i]) || latest && !LabResults.sameUnit(history[i], latest)) continue;
            var n = App._numericLabValue(history[i]);
            if (n != null) nums.push(n);
        }
        if (nums.length < 2) return null;

        var w = 64, h = 18, pad = 2;
        var min = Math.min.apply(null, nums);
        var max = Math.max.apply(null, nums);
        var span = max - min || 1;
        var step = nums.length > 1 ? (w - 2 * pad) / (nums.length - 1) : 0;

        var coords = nums.map(function(v, i) {
            var x = pad + i * step;
            var y = h - pad - ((v - min) / span) * (h - 2 * pad);
            return x.toFixed(1) + "," + y.toFixed(1);
        });

        var svgNs = "http://www.w3.org/2000/svg";
        var svg = document.createElementNS(svgNs, "svg");
        svg.setAttribute("class", "lab-sparkline");
        svg.setAttribute("width", w);
        svg.setAttribute("height", h);
        svg.setAttribute("viewBox", "0 0 " + w + " " + h);
        svg.setAttribute("aria-hidden", "true");

        var poly = document.createElementNS(svgNs, "polyline");
        poly.setAttribute("fill", "none");
        poly.setAttribute("stroke", "currentColor");
        poly.setAttribute("stroke-width", "1.4");
        poly.setAttribute("stroke-linejoin", "round");
        poly.setAttribute("stroke-linecap", "round");
        poly.setAttribute("points", coords.join(" "));
        svg.appendChild(poly);

        var lastIdx = nums.length - 1;
        var lastX = pad + lastIdx * step;
        var lastY = h - pad - ((nums[lastIdx] - min) / span) * (h - 2 * pad);
        var dot = document.createElementNS(svgNs, "circle");
        dot.setAttribute("cx", lastX.toFixed(1));
        dot.setAttribute("cy", lastY.toFixed(1));
        dot.setAttribute("r", "1.6");
        dot.setAttribute("fill", "currentColor");
        svg.appendChild(dot);

        return svg;
    },

    _populateLabDetail: function(container, lab, allLabs) {
        var panel = document.createElement("div");
        panel.className = "lab-detail-panel";

        var header = document.createElement("div");
        header.className = "lab-detail-header";

        var titleBlock = document.createElement("div");
        var title = document.createElement("div");
        title.className = "lab-detail-title";
        title.textContent = lab.name;
        titleBlock.appendChild(title);

        var glossary = getLabGlossaryEntry(lab.name);
        if (glossary) {
            var subtitle = document.createElement("div");
            subtitle.className = "lab-detail-subtitle";
            subtitle.textContent = glossary.fullName + ". " + glossary.summary;
            titleBlock.appendChild(subtitle);
        }
        header.appendChild(titleBlock);

        var currentValue = document.createElement("div");
        currentValue.className = "lab-detail-current";
        currentValue.textContent = App._compactLabParts([
            LabResults.resultText(lab, true),
            App._normalizedFlagLabel(lab.flag),
        ]);
        header.appendChild(currentValue);
        panel.appendChild(header);

        var grid = document.createElement("div");
        grid.className = "lab-detail-grid";
        App._appendLabDetailField(grid, "Date", formatDate(lab.test_date));
        App._appendLabDetailField(grid, lab.typical_range ? "Typical Range" : "Reference Range", App._labRange(lab));
        App._appendLabDetailField(grid, "Provider", lab.provider);
        App._appendLabDetailField(grid, "Facility", lab.facility);
        App._appendLabDetailField(grid, "LOINC", lab.loinc_code);
        App._appendLabDetailField(grid, "Panel", lab.panel_name);
        if (grid.childNodes.length) {
            panel.appendChild(grid);
        }

        App._appendLabDetailBody(panel, "Description", lab.description);
        App._appendLabDetailBody(panel, "Interpretation", lab.interpretation);

        if (lab.extra_fields && lab.extra_fields.length) {
            var extraTitle = document.createElement("div");
            extraTitle.className = "lab-detail-section-title";
            extraTitle.textContent = "Additional Details";
            panel.appendChild(extraTitle);

            var extraGrid = document.createElement("div");
            extraGrid.className = "lab-detail-grid";
            for (var i = 0; i < lab.extra_fields.length; i++) {
                App._appendLabDetailField(extraGrid, lab.extra_fields[i].label, lab.extra_fields[i].value);
            }
            if (extraGrid.childNodes.length) {
                panel.appendChild(extraGrid);
            }
        }

        var history = allLabs
            .filter(function(other) { return LabResults.testKey(other) === LabResults.testKey(lab); })
            .sort(function(a, b) { return (b.test_date || "").localeCompare(a.test_date || ""); });

        if (history.length > 1) {
            var historyTitle = document.createElement("div");
            historyTitle.className = "lab-detail-section-title";
            historyTitle.textContent = "Recent History";
            panel.appendChild(historyTitle);

            var historyWrap = document.createElement("div");
            historyWrap.className = "lab-history-chips";

            for (var hi = 0; hi < Math.min(history.length, 6); hi++) {
                var chip = document.createElement("div");
                chip.className = "lab-history-chip";

                var chipValue = document.createElement("div");
                chipValue.className = "lab-history-value";
                chipValue.textContent = LabResults.resultText(history[hi], true);
                chip.appendChild(chipValue);

                var chipMeta = document.createElement("div");
                chipMeta.className = "lab-history-meta";
                chipMeta.textContent = formatDate(history[hi].test_date) + (
                    App._normalizedFlagLabel(history[hi].flag) ? " • " + App._normalizedFlagLabel(history[hi].flag) : ""
                );
                chip.appendChild(chipMeta);

                historyWrap.appendChild(chip);
            }

            panel.appendChild(historyWrap);
        }

        var sourceText = App._labSourceText(lab);
        if (sourceText || (lab.provenance && lab.provenance.raw_text)) {
            var sourceTitle = document.createElement("div");
            sourceTitle.className = "lab-detail-section-title";
            sourceTitle.textContent = "Source";
            panel.appendChild(sourceTitle);

            var sourceBox = document.createElement("div");
            sourceBox.className = "lab-detail-source";
            if (sourceText) {
                var sourceMeta = document.createElement("div");
                sourceMeta.className = "lab-detail-source-meta";
                sourceMeta.textContent = sourceText;
                sourceBox.appendChild(sourceMeta);
            }

            if (lab.provenance && lab.provenance.raw_text) {
                var raw = document.createElement("div");
                raw.className = "lab-detail-source-copy";
                raw.textContent = lab.provenance.raw_text;
                sourceBox.appendChild(raw);
            }
            panel.appendChild(sourceBox);
        }

        container.appendChild(panel);
    },

    _appendLabDetailField: function(container, label, value) {
        if (!value && value !== 0) return;

        var field = document.createElement("div");
        field.className = "lab-detail-field";

        var labelEl = document.createElement("div");
        labelEl.className = "lab-detail-field-label";
        labelEl.textContent = label;
        field.appendChild(labelEl);

        var valueEl = document.createElement("div");
        valueEl.className = "lab-detail-field-value";
        valueEl.textContent = App._labDisplayValue(value);
        field.appendChild(valueEl);

        container.appendChild(field);
    },

    _appendLabDetailBody: function(container, label, value) {
        if (!value && value !== 0) return;

        var block = document.createElement("div");
        block.className = "lab-detail-body-block";

        var labelEl = document.createElement("div");
        labelEl.className = "lab-detail-field-label";
        labelEl.textContent = label;
        block.appendChild(labelEl);

        var valueEl = document.createElement("div");
        valueEl.className = "lab-detail-body-copy";
        valueEl.textContent = App._labDisplayValue(value);
        block.appendChild(valueEl);

        container.appendChild(block);
    },

    _buildLabFlagBadge: function(flag, hasResult, outside) {
        var wrapper = document.createElement("span");
        var text = LabResults.flagText(flag, hasResult);
        // An INR on warfarin can be "Normal" for people without it, and below its goal
        if ((text === "Not flagged" || text === "Normal") && outside) text = outside;
        if (!text) return wrapper;  // no result and no flag: nothing to badge

        var flagged = LabResults.isFlagged(flag);
        if (LabResults.isCritical(flag)) {
            wrapper.className = "badge badge-critical";
        } else if (flagged && /\bhigh\b/i.test(text)) {  // also "High (H*)"
            wrapper.className = "badge badge-high";
        } else if (text === outside || flagged && /\blow\b/i.test(text)) {
            wrapper.className = "badge badge-moderate";
        } else if (text === "Normal") {
            wrapper.className = "badge badge-active";
        } else if (text === "Not flagged") {
            wrapper.className = "badge badge-info";
        } else if (!flagged) {
            wrapper.className = "badge badge-active";  // "Not detected", "Non-reactive"
        } else {
            wrapper.className = "badge badge-warning";
        }
        wrapper.textContent = text;
        return wrapper;
    },

    _normalizedFlagLabel: function(flag) {
        var text = LabResults.flagText(flag, false);
        if (!text || text === "Normal") return "";
        // "HIGH" and "CRITICAL LOW" as words: "High", "Critical Low"
        return /^(CRITICAL|CRITICALLY|ABNORMAL|HIGH|LOW| )+$/.test(text)
            ? text.toLowerCase().replace(/\b[a-z]/g, function(first) { return first.toUpperCase(); }) : text;
    },

    _isFlaggedLab: function(flag) {
        return LabResults.isFlagged(flag);
    },

    /** The range beside a result, and where it comes from when it may be the app's own (loinc.is_typical_range). */
    _labRange: function(lab) {
        var range = App._formatLabReferenceRange(lab.reference_low, lab.reference_high, lab.unit);
        return range && lab.typical_range ? range + " (from this app's own table; the range your lab uses can differ)" : range;
    },

    _formatLabReferenceRange: function(low, high, unit) {
        if (low == null && high == null) return "";
        unit = unit ? " " + unit : "";
        if (low == null) return "up to " + high + unit;
        return low + (high == null ? unit + " or more" : " to " + high + unit);
    },

    _compactLabParts: function(parts) {
        return parts
            .filter(function(part) {
                return part !== null && part !== undefined && String(part).trim() !== "";
            })
            .join(" ");
    },

    _labSourceText: function(lab) {
        var parts = [];
        var provenance = lab.provenance || {};
        if (provenance.source_file) parts.push(provenance.source_file);
        if (provenance.source_page) parts.push("p." + provenance.source_page);
        if (provenance.extraction_model) parts.push(provenance.extraction_model);
        if (parts.length) return parts.join(", ");

        return [lab.provider, lab.facility]
            .filter(function(part) { return !!part; })
            .join(", ");
    },

    _labDisplayValue: function(value) {
        if (value == null) return "";
        if (Array.isArray(value)) {
            return value.map(function(item) { return App._labDisplayValue(item); }).join(", ");
        }
        if (typeof value === "object") {
            try {
                return JSON.stringify(value);
            } catch (e) {
                return String(value);
            }
        }
        return String(value);
    },

    // ── Imaging ───────────────────────────────────────

    loadImaging: async function() {
        try {
            var studies = await api("/api/imaging");
            var container = $("imaging-list");

            if (!studies.length) {
                safeSetHtml(container, '<div style="color:var(--text-muted); text-align:center; padding:40px;">No imaging studies found</div>');
                return;
            }

            var html = "";
            for (var i = 0; i < studies.length; i++) {
                var s = studies[i];
                var findingsHtml = "";
                var findings = App._normalizeFindings(s.findings);
                for (var j = 0; j < findings.length; j++) {
                    var f = findings[j];
                    findingsHtml += '<div style="padding:8px 12px; background:var(--bg-raised); border-radius:8px; margin-top:8px;">'
                        + '<div style="font-size:14px;">' + escapeHtml(f.description || "") + "</div>"
                        + (f.body_region ? '<div style="font-size:12px; color:var(--text-muted); margin-top:4px;">Region: ' + escapeHtml(f.body_region) + "</div>" : "")
                        + (f.confidence ? '<div style="font-size:12px; color:var(--text-muted);">Confidence: ' + Math.round(f.confidence * 100) + "%</div>" : "")
                        + "</div>";
                }

                html += '<div style="padding:16px 0; border-bottom:1px solid var(--border-faint);">'
                    + '<div style="display:flex; justify-content:space-between; align-items:center;">'
                    + "<div>"
                    + "<strong>" + escapeHtml(s.modality || "Study") + " \u2014 " + escapeHtml(s.body_region || "") + "</strong>"
                    + '<div style="color:var(--text-secondary); font-size:13px; margin-top:4px;">' + escapeHtml(s.description || "") + "</div>"
                    + "</div>"
                    + '<div style="font-size:13px; color:var(--text-muted);">' + formatDate(s.study_date) + "</div>"
                    + "</div>"
                    + (findingsHtml ? '<div style="margin-top:8px;"><div style="font-size:12px; color:var(--text-secondary); margin-bottom:4px;">Findings:</div>' + findingsHtml + "</div>" : "")
                    + '<div style="font-size:12px; color:var(--text-muted); margin-top:8px;">' + formatProvenance(s.provenance) + "</div>"
                    + "</div>";
            }
            safeSetHtml(container, html);
        } catch (e) {
            sayNotLoaded("imaging-list", "Your imaging studies");
        }
    },

    // ── Genetics ──────────────────────────────────────

    loadGenetics: async function() {
        try {
            var variants = await api("/api/genetics");
            var tbody = $("genetics-body");

            if (!variants.length) {
                safeSetHtml(tbody, '<tr><td colspan="5" style="text-align:center; color:var(--text-muted);">No genetic data found</td></tr>');
                return;
            }

            var html = "";
            for (var i = 0; i < variants.length; i++) {
                var g = variants[i];
                var sigBadge = (g.clinical_significance || "").toLowerCase() === "actionable"
                    ? '<span class="badge badge-high">Actionable</span>'
                    : '<span class="badge badge-info">' + escapeHtml(g.clinical_significance || "Unknown") + "</span>";

                html += "<tr>"
                    + "<td><strong>" + escapeHtml(g.gene || "\u2014") + "</strong></td>"
                    + "<td>" + escapeHtml(g.variant || "\u2014") + "</td>"
                    + "<td>" + escapeHtml(g.phenotype || "\u2014") + "</td>"
                    + "<td>" + sigBadge + "</td>"
                    + '<td style="font-size:13px;">' + escapeHtml(g.implications || "\u2014") + "</td>"
                    + "</tr>";
            }
            safeSetHtml(tbody, html);
            tidyTable(tbody.closest("table"));
        } catch (e) {
            sayNotLoaded("genetics-body", "Your genetic results");
        }
    },

    // ── Flags & Patterns ──────────────────────────────

    _IN_VISIT_PREP: ' <span class="badge badge-info" style="margin-left:6px; font-size:12px; vertical-align:middle;">in Visit Prep</span>',

    addFlagQuestion: async function(index, button) {
        var flag = App._flagsShown[index];
        button.disabled = true;
        button.textContent = "Adding\u2026";
        try {
            await api("/api/questions", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ question: flag.question_for_doctor, context: flag.title || "",
                                       priority: (flag.severity || "moderate").toLowerCase(), source: "flag" }),
            });
            button.outerHTML = App._IN_VISIT_PREP;
        } catch (e) {
            button.disabled = false;
            button.textContent = "Couldn't add it. Try again";
        }
    },

    loadFlags: async function() {
        try {
            var flags = await api("/api/flags");
            var container = $("flags-list");

            if (!flags.length) {
                safeSetHtml(container, '<div style="color:var(--text-muted); text-align:center; padding:40px;">No flags detected</div>');
                return;
            }

            // Sort by severity
            var order = { critical: 0, high: 1, moderate: 2, low: 3, info: 4 };
            var rank = function(flag) {
                var at = order[(flag.severity || "info").toLowerCase()];
                return at === undefined ? 4 : at;  // critical is 0, so no "|| 4" here
            };
            var sorted = flags.slice().sort(function(a, b) { return rank(a) - rank(b); });

            App._flagsShown = sorted;
            var html = "";
            for (var i = 0; i < sorted.length; i++) {
                var f = sorted[i];
                var evidenceHtml = "";
                if (f.evidence && f.evidence.length) {
                    for (var j = 0; j < f.evidence.length; j++) {
                        evidenceHtml += '<div style="font-size:12px; color:var(--text-muted); padding:2px 0;">'
                            + escapeHtml(f.evidence[j]) + "</div>";
                    }
                    evidenceHtml = '<div style="margin-top:8px;">' + evidenceHtml + "</div>";
                }

                var questionHtml = "";
                if (f.question_for_doctor) {
                    questionHtml = '<div style="margin-top:10px; padding:10px 14px; background:rgba(94,140,255,0.07); border-left:3px solid var(--accent-blue, #5b8cff); border-radius:4px; font-size:14px; line-height:1.5;">'
                        + '<span style="font-weight:600;">Ask your doctor: </span>'
                        + escapeHtml(f.question_for_doctor)
                        + (f.in_visit_prep ? App._IN_VISIT_PREP
                            : ' <button class="btn btn-sm btn-outline" style="margin-left:6px;" '
                              + 'onclick="App.addFlagQuestion(' + i + ', this)">Add to Visit Prep</button>')
                        + "</div>";
                }

                html += '<div style="padding:16px 0; border-bottom:1px solid var(--border-faint);">'
                    + '<div style="display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px; margin-bottom:8px;">'
                    + severityBadge(f.severity, f.severity_label)
                    + '<span class="badge badge-info">' + escapeHtml(f.category || "") + "</span>"
                    + '<strong style="font-size:15px;">' + escapeHtml(f.title || "") + "</strong>"
                    + "</div>"
                    + '<div style="color:var(--text-secondary); font-size:14px; line-height:1.6;">'
                    + escapeHtml(f.description || "") + "</div>"
                    + plainLanguageHtml((f.title || "") + " " + (f.description || ""))
                    + findingMetadataHtml(f)
                    + evidenceHtml
                    + questionHtml
                    + "</div>";
            }
            safeSetHtml(container, html);
        } catch (e) {
            sayNotLoaded("flags-list", "Your flags");
        }
    },

    // ── Cross-Disciplinary ────────────────────────────

    loadCrossDisciplinary: async function() {
        try {
            var connections = await api("/api/cross-disciplinary");
            // Normalise: demo data uses "pattern" field, API adds "description"
            for (var i = 0; i < connections.length; i++) {
                if (!connections[i].description && connections[i].pattern) {
                    connections[i].description = connections[i].pattern;
                }
            }
            CrossDiscGraph.render("crossdisc-list", connections);
        } catch (e) {
            sayNotLoaded("crossdisc-list", "The connections");
        }
    },

    // ── Community Insights ────────────────────────────

    loadCommunitySearches: async function() {
        var box = $("community-searches");
        if (!box) return;
        var line = function(className, text) {
            var el = document.createElement("div");
            el.className = className;
            el.textContent = text;
            box.appendChild(el);
            return el;
        };
        try {
            box.textContent = "Preparing the searches…";
            var found = await api("/api/community/searches");
            box.replaceChildren();
            [["condition", "Your conditions"], ["medicine", "Your medicines, searched with \"side effects\""]].forEach(function(group) {
                var links = found.links.filter(function(link) { return link.kind === group[0]; });
                if (!links.length) return;
                line("community-group", group[1]);
                var row = line("community-links", "");
                links.forEach(function(link) {
                    var a = document.createElement("a");
                    a.className = "btn btn-outline btn-sm";
                    a.href = link.url;
                    a.target = "_blank";
                    a.rel = "noopener noreferrer";
                    a.textContent = link.name + " ↗";
                    a.setAttribute("aria-label", "Search Reddit for " + link.name + " (opens in your browser)");
                    row.appendChild(a);
                });
            });
            if (!found.links.length && !found.left_out) {
                line("community-text", "No current conditions or medicines are in your records yet.");
            }
            if (found.left_out) {
                line("community-text", (found.left_out === 1 ? "1 entry has" : found.left_out + " entries have")
                    + " no link, because the name may contain a person or a place.");
            }
        } catch (e) {
            box.textContent = "The searches could not be prepared. Open this page again to try once more.";
        }
    },

    loadCommunity: async function() {
        try {
            var insights = await api("/api/community").finally(function() { App.loadCommunitySearches(); });
            var container = $("community-list");
            $("community-reports").hidden = !insights.length;
            if (!insights.length) return;

            var html = "";
            for (var i = 0; i < insights.length; i++) {
                var ci = insights[i];

                var mechanismHtml = ci.cross_disciplinary_context
                    ? '<div style="margin:8px 0; padding:8px 12px; background:rgba(240,197,80,0.06); border-left:3px solid var(--accent-honey); border-radius:4px; font-size:13px; line-height:1.5;">'
                        + '<span style="font-weight:600;">Possible connection (AI-suggested, unverified): </span>'
                        + escapeHtml(ci.cross_disciplinary_context) + "</div>"
                    : "";

                var metaParts = [];
                if (ci.subreddit) {
                    metaParts.push("r/" + escapeHtml(ci.subreddit) + " | " + escapeHtml(ci.upvotes || 0) + " upvotes");
                }
                if (ci.post_url) {
                    metaParts.push('<a href="' + escapeHtml(ci.post_url) + '" target="_blank" rel="noopener noreferrer" style="color:var(--accent-teal);">View original post</a>');
                }
                var metaHtml = metaParts.length
                    ? '<div style="font-size:12px; color:var(--text-muted); margin-bottom:6px;">' + metaParts.join(" &nbsp;|&nbsp; ") + "</div>"
                    : "";

                var disclaimerHtml = '<div style="font-size:13px; color:var(--text-muted); font-style:italic;">'
                    + escapeHtml(ci.disclaimer || "Unverified community report — NOT clinical data. For discussion with your doctor only.")
                    + "</div>";

                html += '<div style="padding:16px 0; border-bottom:1px solid var(--border-faint);">'
                    + '<div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-start; gap:6px 12px; margin-bottom:8px;">'
                    + "<strong>" + escapeHtml(ci.title || "Community Report") + "</strong>"
                    + '<span class="badge badge-warning" style="flex-shrink:0;">Unverified Community Report</span>'
                    + "</div>"
                    + '<div style="color:var(--text-secondary); font-size:14px; margin-bottom:8px;">'
                    + escapeHtml(ci.summary || ci.description || "") + "</div>"
                    + mechanismHtml
                    + findingMetadataHtml(ci)
                    + metaHtml
                    + disclaimerHtml
                    + "</div>";
            }
            safeSetHtml(container, html);
        } catch (e) {
            var reports = $("community-reports");
            if (reports) reports.hidden = false;
            sayNotLoaded("community-list", "Saved reports");
        }
    },

    // ── Alerts ────────────────────────────────────────

    // What the page shows, and whose alerts these are. The ones set aside are marked as
    // addressed. The server refuses when somebody else is open by now
    _alerts: [],
    _alertsProfile: "",

    // When a press counts again. While the list is about to move, and for a second after it
    // has, a press was meant for what stood there before: think of a slow double-click
    _alertsReadyAt: 0,

    // The end of Sweep Now moves the list too, as the box above it is not as high then
    _sweepEndedAt: 0,

    loadAlerts: async function() {
        App._alertsReadyAt = Infinity;
        var profile = App._demoMode ? "sample" : App._activeProfileId || "";
        try {
            App._alerts = await api("/api/alerts?profile=" + profile);
            App._alertsProfile = profile;
            App.showAlerts(false);
        } catch (e) {
            App._alertsNeedReload();
        }
    },

    _alertsNeedReload: function() {
        safeSetHtml("alerts-list", '<div style="color:var(--text-muted); text-align:center; padding:40px;">Could not load the alerts. Reload this page to try again.</div>');
    },

    // Shows the alerts, or the ones that were set aside while there are any
    showAlerts: function(setAside) {
        var count = App._alerts.filter(function(a) { return a.addressed; }).length;
        setAside = setAside && count > 0;

        var html = "";
        for (var i = 0; i < App._alerts.length; i++) {
            var a = App._alerts[i];
            if (Boolean(a.addressed) !== setAside) continue;
            html += '<div style="padding:16px 0; border-bottom:1px solid var(--border-faint);">'
                + '<div style="display:flex; align-items:center; gap:12px; margin-bottom:8px;">'
                + severityBadge(a.severity)
                + "<strong>" + escapeHtml(a.title || "Alert") + "</strong>"
                + '<span style="font-size:12px; color:var(--text-muted); margin-left:auto;">' + escapeHtml(a.source || "") + "</span>"
                + "</div>"
                + '<div style="color:var(--text-secondary); font-size:14px; margin-bottom:4px;">' + escapeHtml(a.description || "") + "</div>"
                + (a.relevance_explanation ? '<div style="font-size:13px; color:var(--accent-amber); margin-top:8px;">Why this matters: ' + escapeHtml(a.relevance_explanation) + "</div>" : "")
                + '<div style="margin-top:12px;">'
                + App._alertsButton(
                    setAside ? "Bring back" : a.changed ? "This has changed \u2014 set aside" : "Set aside",
                    "App.setAlertAside(this, " + i + ", " + !setAside + ")")
                + "</div>"
                + "</div>";
        }
        if (!html) {
            html = '<div style="color:var(--text-muted); text-align:center; padding:40px;">No alerts. Monitoring will check for new findings relevant to your profile.</div>';
        }
        if (count) {
            html = App._alertsButton(
                setAside ? "Back to the alerts" : count + " set aside \u2014 show",
                setAside ? "App.loadAlerts()" : "App.showAlerts(true)") + html;
        }
        safeSetHtml("alerts-list", html);
        App._alertsReadyAt = performance.now() + 1000;
    },

    _alertsButton: function(label, onclick) {
        return '<button class="btn btn-sm btn-outline" onclick="if (App._alertsReadyAt < performance.now()) '
            + onclick + ';">' + label + "</button>";
    },

    // Sets alert number i aside, or brings it back. The others stay as they are, even if
    // there is news by now: what is under the pointer has to be what the person saw there
    setAlertAside: async function(button, i, setAside) {
        var a = App._alerts[i];
        App._alertsReadyAt = Infinity;
        button.disabled = true;
        button.textContent = setAside ? "Setting aside\u2026" : "Bringing back\u2026";
        try {
            var alerts = await api("/api/alerts/set-aside", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({
                    alert_id: a.alert_id,
                    date_detected: a.date_detected,
                    set_aside: setAside,
                    profile: App._alertsProfile,
                }),
            });
        } catch (e) {
            // What has taken the place of this list meanwhile stays, and keeps its second
            if (!button.isConnected) return;
            // The app was started again, or somebody else is open: trying again doesn't help
            if (e.status === 401 || e.status === 409) {
                App._alertsNeedReload();
                return;
            }
            App._alertsReadyAt = App._sweepEndedAt + 1000;
            button.disabled = false;
            button.textContent = "Couldn't save \u2014 try again";
            return;
        }
        // Sweep Now may have put its results there meanwhile, which are saved nowhere
        if (!button.isConnected) return;

        var now = alerts.find(function(x) { return x.alert_id === a.alert_id; });
        if (now) {
            // Another date means news since the page was opened. Then it was not set aside
            now.changed = now.date_detected !== a.date_detected;
            App._alerts[i] = now;
        } else {
            App._alerts.splice(i, 1);  // There is no such alert any more
        }
        // Before it says "No alerts", have any come in since the page was opened?
        if (App._alerts.every(function(x) { return x.addressed; })) App._alerts = alerts;
        App.showAlerts(!setAside);
    },

    // ── Environmental ──────────────────────────────────

    loadEnvironmental: async function() {
        try {
            var data = await api("/api/environmental");
            var locBadge = $("env-location-badge");
            var personalizedList = $("env-personalized-list");
            var regionalList = $("env-regional-list");
            var emptyState = $("env-empty");
            var personalizedSection = $("env-personalized");
            var regionalSection = $("env-regional");
            var focusBox = $("env-analysis-focus");
            var focusText = $("env-analysis-focus-text");
            var focusDomains = $("env-analysis-domains");
            var sourceSummary = $("env-source-summary");
            var sourceList = $("env-source-list");
            var syncStatus = $("env-sync-status");

            while (personalizedList.firstChild) personalizedList.removeChild(personalizedList.firstChild);
            while (regionalList.firstChild) regionalList.removeChild(regionalList.firstChild);
            while (focusDomains && focusDomains.firstChild) focusDomains.removeChild(focusDomains.firstChild);
            while (sourceSummary && sourceSummary.firstChild) sourceSummary.removeChild(sourceSummary.firstChild);
            while (sourceList && sourceList.firstChild) sourceList.removeChild(sourceList.firstChild);

            if (focusBox) focusBox.style.display = data && data.analysis_focus ? "block" : "none";
            if (focusText) {
                focusText.textContent = data && data.analysis_focus
                    ? (data.analysis_focus.goal || "")
                    : "";
            }
            if (focusDomains && data && data.analysis_focus && data.analysis_focus.domains) {
                for (var d = 0; d < data.analysis_focus.domains.length; d++) {
                    var domainBadge = document.createElement("div");
                    domainBadge.style.cssText = "font-size:12px; color:var(--text-primary); padding:6px 10px; border-radius:999px; border:1px solid var(--border-muted); background:rgba(255,255,255,0.03);";
                    domainBadge.textContent = data.analysis_focus.domains[d];
                    focusDomains.appendChild(domainBadge);
                }
            }

            App._renderEnvironmentalSourceCoverage(sourceSummary, sourceList, data);

            if (syncStatus) {
                var syncSettings = data && data.sync_settings ? data.sync_settings : null;
                var updatedAt = syncSettings && syncSettings.last_run_at ? syncSettings.last_run_at : "";
                var nextRun = syncSettings && syncSettings.next_run_at ? syncSettings.next_run_at : "";
                var statusBits = [];
                if (updatedAt) statusBits.push("Last sync: " + formatDate(updatedAt));
                if (syncSettings && syncSettings.enabled && nextRun) statusBits.push("Next auto-sync: " + formatDate(nextRun));
                syncStatus.style.display = statusBits.length ? "block" : "none";
                syncStatus.textContent = statusBits.join(" • ");
            }

            if (locBadge) locBadge.textContent = data && data.location ? data.location : "Location not set";

            if (!data || !data.risks || !data.risks.length) {
                emptyState.style.display = "block";
                emptyState.textContent = data && data.location
                    ? "The app's list holds nothing for " + data.location + "."
                    : "Set your location in Settings to see environmental health risks for your area.";
                personalizedSection.style.display = "none";
                regionalSection.style.display = "none";
                return;
            }
            emptyState.style.display = "none";
            personalizedSection.style.display = "block";
            regionalSection.style.display = "block";

            if (data.location) locBadge.textContent = data.location;

            var hasPersonalized = false, hasRegional = false;
            for (var i = 0; i < data.risks.length; i++) {
                var risk = data.risks[i];
                var card = document.createElement("div");
                var personalized = Boolean(risk.personalized);
                card.style.cssText = "background:var(--bg-raised); border-radius:12px; padding:16px; margin-bottom:12px; border-left:3px solid " + (personalized ? "var(--accent-primary)" : "var(--border-muted)") + ";";

                var header = document.createElement("div");
                header.style.cssText = "display:flex; align-items:flex-start; justify-content:space-between; gap:12px; margin-bottom:4px;";

                var title = document.createElement("div");
                title.style.cssText = "font-weight:500; color:var(--text-primary);";
                title.textContent = risk.name || risk.title || "Risk";
                header.appendChild(title);

                var badges = document.createElement("div");
                badges.style.cssText = "display:flex; gap:6px; flex-wrap:wrap; justify-content:flex-end;";
                badges.appendChild(App._buildEnvironmentalBadge(risk.severity || "info", "severity"));
                if (risk.category) badges.appendChild(App._buildEnvironmentalBadge(risk.category, "category"));
                header.appendChild(badges);
                card.appendChild(header);

                var desc = document.createElement("div");
                desc.style.cssText = "font-size:14px; color:var(--text-secondary); margin-bottom:8px;";
                desc.textContent = risk.description || "";
                card.appendChild(desc);

                if (risk.relevance_reasons && risk.relevance_reasons.length) {
                    var reasons = document.createElement("div");
                    reasons.style.cssText = "font-size:14px; color:var(--text-primary); margin-bottom:8px;";
                    reasons.textContent = risk.relevance_reasons.concat(risk.note).join(". ");
                    card.appendChild(reasons);
                }

                if (risk.symptoms_to_watch && risk.symptoms_to_watch.length) {
                    var symptoms = document.createElement("div");
                    symptoms.style.cssText = "font-size:13px; color:var(--text-muted); margin-bottom:8px;";
                    symptoms.textContent = "Symptoms to watch: " + risk.symptoms_to_watch.join(", ");
                    card.appendChild(symptoms);
                }

                if (risk.action) {
                    var action = document.createElement("div");
                    action.style.cssText = "font-size:14px; color:var(--accent-teal);";
                    action.textContent = risk.action;
                    card.appendChild(action);
                }

                if (risk.question) {
                    var ask = document.createElement("p"), who = document.createElement("strong");
                    ask.className = "ax-ask";
                    who.textContent = "Ask your doctor: ";
                    ask.append(who, risk.question);
                    card.appendChild(ask);
                }

                if (personalized) {
                    personalizedList.appendChild(card);
                    hasPersonalized = true;
                } else {
                    regionalList.appendChild(card);
                    hasRegional = true;
                }
            }
            if (!hasPersonalized) personalizedSection.style.display = "none";
            if (!hasRegional) regionalSection.style.display = "none";
        } catch (e) {
            sayNotLoaded("env-empty", "The environmental risks");
            $("env-empty").style.display = "block";
            $("env-personalized").style.display = "none";
            $("env-regional").style.display = "none";
        }
    },

    syncEnvironmentalData: async function() {
        var btn = $("env-sync-btn");
        var status = $("env-sync-status");
        if (btn) {
            btn.disabled = true;
            btn.textContent = "Syncing…";
        }
        if (status) {
            status.style.display = "block";
            status.style.color = "var(--text-secondary)";
            status.textContent = "Fetching environmental source snapshots for your saved location…";
        }

        try {
            var result = await api("/api/environmental/sync", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: "{}",
            });

            if (status) {
                status.style.display = "block";
                status.style.color = "var(--accent-green)";
                status.textContent =
                    "Environmental sync complete. "
                    + result.summary.downloaded + " downloaded, "
                    + (result.summary.cached || 0) + " reused from cache, "
                    + result.summary.skipped + " skipped, "
                    + result.summary.errors + " errors.";
            }
            await App.loadEnvironmental();
            // loadEnvironmental rewrites the status line, so this has to come after it
            if (status && result.message) {
                status.style.display = "block";
                status.style.color = "var(--accent-amber)";
                status.textContent = result.message;
            }
        } catch (e) {
            if (status) {
                status.style.display = "block";
                status.style.color = "var(--accent-red)";
                status.textContent = "Environmental sync failed: " + e.message;
            }
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.textContent = "Sync Data";
            }
        }
    },

    _renderEnvironmentalSettings: function(payload) {
        var settings = payload && payload.settings ? payload.settings : {};
        var sources = payload && payload.source_catalog ? payload.source_catalog : [];
        var automatedIds = payload && payload.automated_source_ids ? payload.automated_source_ids : [];

        var enabledCheckbox = $("setting-environmental-auto-enabled");
        var intervalSelect = $("setting-environmental-auto-interval");
        var autoSources = $("settings-environmental-auto-sources");
        var autoStatus = $("settings-environmental-auto-status");
        var inventory = $("settings-environmental-sources");

        if (enabledCheckbox) enabledCheckbox.checked = Boolean(settings.enabled);
        if (intervalSelect) intervalSelect.value = String(settings.interval_hours || 24);
        if (autoSources) while (autoSources.firstChild) autoSources.removeChild(autoSources.firstChild);
        if (inventory) while (inventory.firstChild) inventory.removeChild(inventory.firstChild);

        var selectedIds = settings.source_ids || automatedIds;
        for (var i = 0; i < sources.length; i++) {
            var source = sources[i];
            if (automatedIds.indexOf(source.id) !== -1 && autoSources) {
                var option = document.createElement("label");
                option.style.cssText = "display:flex; align-items:flex-start; gap:10px; padding:10px 12px; border-radius:10px; border:1px solid var(--border-faint); background:rgba(255,255,255,0.02);";

                var input = document.createElement("input");
                input.type = "checkbox";
                input.value = source.id;
                input.checked = selectedIds.indexOf(source.id) !== -1;
                input.setAttribute("data-environmental-source-check", "1");
                option.appendChild(input);

                var text = document.createElement("div");
                text.innerHTML =
                    '<div style="font-size:13px; color:var(--text-primary); margin-bottom:3px;">' + escapeHtml(source.name || source.id) + "</div>"
                    + '<div style="font-size:12px; color:var(--text-muted); line-height:1.4;">' + escapeHtml(source.purpose || "") + "</div>";
                option.appendChild(text);
                autoSources.appendChild(option);
            }

            if (!inventory) continue;

            var card = document.createElement("div");
            card.style.cssText = "padding:12px 14px; border-radius:12px; border:1px solid var(--border-faint); background:rgba(255,255,255,0.02);";

            var header = document.createElement("div");
            header.style.cssText = "display:flex; justify-content:space-between; gap:12px; align-items:flex-start; margin-bottom:6px;";
            header.innerHTML =
                '<div>'
                + '<div style="font-size:14px; color:var(--text-primary); margin-bottom:2px;">' + escapeHtml(source.name || source.id) + "</div>"
                + '<div style="font-size:12px; color:var(--text-muted);">' + escapeHtml((source.provider || "") + " • " + (source.category || "")) + "</div>"
                + "</div>";

            var right = document.createElement("div");
            right.style.cssText = "text-align:right; font-size:12px; color:var(--text-muted);";
            right.innerHTML =
                '<div style="margin-bottom:4px;">' + escapeHtml(source.auth || "") + "</div>"
                + '<div>' + escapeHtml(source.status || "") + "</div>";
            header.appendChild(right);
            card.appendChild(header);

            var details = document.createElement("div");
            details.style.cssText = "display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:8px; font-size:12px;";
            var detailFields = [
                { label: "Layer", value: source.layer },
                { label: "Cadence", value: source.cadence },
                { label: "Endpoint", value: source.endpoint },
                { label: "Last Updated", value: source.last_updated ? formatDate(source.last_updated) : "Not synced yet" },
                { label: "Local Data", value: source.local_path || "Not staged yet" },
            ];
            for (var d = 0; d < detailFields.length; d++) {
                var field = document.createElement("div");
                field.style.cssText = "padding:8px 10px; border-radius:10px; background:rgba(0,0,0,0.18);";
                field.innerHTML =
                    '<div style="font-size:12px; text-transform:uppercase; letter-spacing:0.08em; color:var(--text-muted); margin-bottom:4px;">'
                    + escapeHtml(detailFields[d].label)
                    + "</div>"
                    + '<div style="color:var(--text-secondary); line-height:1.5; word-break:break-word;">'
                    + escapeHtml(detailFields[d].value || "\u2014")
                    + "</div>";
                details.appendChild(field);
            }
            card.appendChild(details);

            if (source.purpose) {
                var purpose = document.createElement("div");
                purpose.style.cssText = "font-size:12px; color:var(--text-secondary); line-height:1.6; margin-top:8px;";
                purpose.textContent = source.purpose;
                card.appendChild(purpose);
            }

            if (source.coverage_notes) {
                var notes = document.createElement("div");
                notes.style.cssText = "margin-top:8px; font-size:12px; color:var(--accent-teal);";
                notes.textContent = source.coverage_notes;
                card.appendChild(notes);
            }

            inventory.appendChild(card);
        }

        if (autoStatus) {
            var statusText = [];
            statusText.push(settings.enabled ? "Automatic sync is enabled." : "Automatic sync is off.");
            if (settings.last_run_at) statusText.push("Last run: " + formatDate(settings.last_run_at));
            if (settings.next_run_at && settings.enabled) statusText.push("Next run: " + formatDate(settings.next_run_at));
            if (settings.last_error) statusText.push("Last error: " + settings.last_error);
            autoStatus.textContent = statusText.join(" ");
        }
    },

    _buildEnvironmentalBadge: function(text, kind) {
        var badge = document.createElement("div");
        var normalizedKind = String(kind || "").toLowerCase();
        var color = "var(--text-muted)";
        var border = "var(--border-muted)";

        if (normalizedKind === "severity") {
            var severity = String(text || "").toLowerCase();
            if (severity === "high") {
                color = "var(--accent-red)";
                border = "rgba(255,79,79,0.35)";
            } else if (severity === "moderate") {
                color = "var(--accent-amber)";
                border = "rgba(248,181,52,0.35)";
            } else if (severity === "low") {
                color = "var(--accent-green)";
                border = "rgba(52,211,153,0.35)";
            }
        } else if (normalizedKind === "status") {
            var status = String(text || "").toLowerCase();
            if (status.indexOf("active") !== -1) {
                color = "var(--accent-green)";
                border = "rgba(52,211,153,0.35)";
            } else if (status.indexOf("planned") !== -1) {
                color = "var(--accent-bluetron)";
                border = "rgba(80,128,176,0.35)";
            } else if (status.indexOf("candidate") !== -1) {
                color = "var(--accent-amber)";
                border = "rgba(248,181,52,0.35)";
            } else if (status.indexOf("reference") !== -1) {
                color = "var(--accent-teal)";
                border = "rgba(56,189,248,0.35)";
            }
        } else if (normalizedKind === "download") {
            var downloaded = String(text || "").toLowerCase().indexOf("downloaded") !== -1
                && String(text || "").toLowerCase().indexOf("not") === -1;
            color = downloaded ? "var(--accent-green)" : "var(--text-muted)";
            border = downloaded ? "rgba(52,211,153,0.35)" : "var(--border-muted)";
        }

        badge.style.cssText = "font-size:12px; color:" + color + "; padding:4px 8px; border-radius:999px; border:1px solid " + border + "; background:rgba(255,255,255,0.02);";
        badge.textContent = text;
        return badge;
    },

    _renderEnvironmentalSourceCoverage: function(summaryContainer, listContainer, data) {
        if (!summaryContainer || !listContainer || !data) return;

        var summary = data.source_summary || {};
        var cards = [
            {
                label: "Total Sources",
                value: summary.total_sources != null ? String(summary.total_sources) : "\u2014",
            },
            {
                label: "Downloaded Locally",
                value: summary.downloaded_sources != null ? String(summary.downloaded_sources) : "0",
            },
            {
                label: "Active Now",
                value: String((summary.status_counts || {})["active-now"] || 0),
            },
            {
                label: "Planned / Candidate",
                value: String(((summary.status_counts || {}).planned || 0) + ((summary.status_counts || {}).candidate || 0) + ((summary.status_counts || {}).reference || 0)),
            },
        ];

        for (var i = 0; i < cards.length; i++) {
            var card = document.createElement("div");
            card.style.cssText = "padding:12px 14px; border-radius:12px; border:1px solid var(--border-faint); background:rgba(255,255,255,0.02);";

            var label = document.createElement("div");
            label.style.cssText = "font-size:12px; text-transform:uppercase; letter-spacing:0.08em; color:var(--text-muted); margin-bottom:6px;";
            label.textContent = cards[i].label;
            card.appendChild(label);

            var value = document.createElement("div");
            value.style.cssText = "font-size:22px; font-weight:600; color:var(--text-primary);";
            value.textContent = cards[i].value;
            card.appendChild(value);

            summaryContainer.appendChild(card);
        }

        var sources = data.source_catalog || [];
        for (var j = 0; j < sources.length; j++) {
            var source = sources[j];
            var sourceCard = document.createElement("div");
            sourceCard.style.cssText = "padding:14px 16px; border-radius:12px; border:1px solid var(--border-faint); background:rgba(255,255,255,0.02); margin-bottom:10px;";

            var header = document.createElement("div");
            header.style.cssText = "display:flex; align-items:flex-start; justify-content:space-between; gap:12px; margin-bottom:6px;";

            var titleWrap = document.createElement("div");
            var title = document.createElement("div");
            title.style.cssText = "font-size:15px; font-weight:500; color:var(--text-primary); margin-bottom:2px;";
            title.textContent = source.name;
            titleWrap.appendChild(title);

            var provider = document.createElement("div");
            provider.style.cssText = "font-size:12px; color:var(--text-muted);";
            provider.textContent = source.provider + " • " + source.category;
            titleWrap.appendChild(provider);
            header.appendChild(titleWrap);

            var badgeRow = document.createElement("div");
            badgeRow.style.cssText = "display:flex; gap:6px; flex-wrap:wrap; justify-content:flex-end;";
            badgeRow.appendChild(App._buildEnvironmentalBadge(source.status || "planned", "status"));
            badgeRow.appendChild(App._buildEnvironmentalBadge(source.layer || "", "category"));
            badgeRow.appendChild(App._buildEnvironmentalBadge(source.downloaded ? "Downloaded" : "Not downloaded", "download"));
            header.appendChild(badgeRow);
            sourceCard.appendChild(header);

            var purpose = document.createElement("div");
            purpose.style.cssText = "font-size:13px; color:var(--text-secondary); line-height:1.6; margin-bottom:8px;";
            purpose.textContent = source.purpose || "";
            sourceCard.appendChild(purpose);

            var meta = document.createElement("div");
            meta.style.cssText = "display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:8px; font-size:12px; color:var(--text-muted);";

            var metaFields = [
                { label: "Horizon", value: source.time_horizon },
                { label: "Geography", value: source.geography },
                { label: "Cadence", value: source.cadence },
                { label: "Auth", value: source.auth },
                { label: "Last Updated", value: source.last_updated ? formatDate(source.last_updated) : "Not synced yet" },
                { label: "Endpoint", value: source.endpoint },
                { label: "Local Data", value: source.local_path || "Not staged yet" },
                { label: "Snapshot Count", value: source.snapshot_count != null ? String(source.snapshot_count) : "0" },
            ];

            for (var m = 0; m < metaFields.length; m++) {
                var field = document.createElement("div");
                field.style.cssText = "padding:8px 10px; border-radius:10px; background:rgba(0,0,0,0.18);";

                var fieldLabel = document.createElement("div");
                fieldLabel.style.cssText = "font-size:12px; text-transform:uppercase; letter-spacing:0.08em; color:var(--text-muted); margin-bottom:4px;";
                fieldLabel.textContent = metaFields[m].label;
                field.appendChild(fieldLabel);

                var fieldValue = document.createElement("div");
                fieldValue.style.cssText = "color:var(--text-secondary); line-height:1.5; word-break:break-word;";
                fieldValue.textContent = metaFields[m].value || "\u2014";
                field.appendChild(fieldValue);

                meta.appendChild(field);
            }

            if (source.coverage_notes) {
                var notes = document.createElement("div");
                notes.style.cssText = "margin-top:8px; font-size:12px; color:var(--accent-teal);";
                notes.textContent = source.coverage_notes;
                sourceCard.appendChild(notes);
            }

            sourceCard.appendChild(meta);
            listContainer.appendChild(sourceCard);
        }
    },

    // ── Health Tracker (stub — implemented in Phase I) ──

    loadTracker: async function() {
        Tracker.loadVitalsTypes();
        Tracker.load();
    },

    // ── PubMed Sweep ────────────────────────────────────

    sweepNow: async function() {
        var btn = document.getElementById("sweep-now-btn");
        var statusDiv = document.getElementById("sweep-status");
        if (!btn || !statusDiv) return;

        // Show loading state
        btn.disabled = true;
        btn.textContent = "Sweeping\u2026";
        statusDiv.style.display = "block";
        safeSetHtml(statusDiv,
            '<div style="padding:16px; text-align:center; color:var(--accent-teal);">'
            + '<div style="font-size:14px; margin-bottom:4px;">'
            + 'Searching PubMed for research relevant to your profile\u2026</div>'
            + '<div style="font-size:12px; color:var(--text-muted);">'
            + 'This may take a moment \u2014 checking symptoms, medications, genetics, and more.</div>'
            + '</div>'
        );

        try {
            var result = await api("/api/sweep-now", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: "{}",
            });

            var alerts = result.alerts || [];
            var summary = result.query_summary || {};

            // Show query summary
            var catParts = [];
            var cats = summary.categories || {};
            if (cats.symptom_research) catParts.push(cats.symptom_research + " symptom");
            if (cats.medication_safety) catParts.push(cats.medication_safety + " medication safety");
            if (cats.medication_combination) catParts.push(cats.medication_combination + " drug combo");
            if (cats.diagnosis_treatment) catParts.push(cats.diagnosis_treatment + " diagnosis");
            if (cats.genetic_variant) catParts.push(cats.genetic_variant + " genetics");

            var summaryText = "Searched " + (summary.total_queries || 0)
                + " queries (" + (catParts.join(", ") || "none") + "). "
                + "Found " + alerts.length + " result" + (alerts.length !== 1 ? "s" : "") + ".";
            var notSearched = summary.not_searched || [];
            if (notSearched.length) {
                summaryText += " Not searched, in case they include a name or address, or don't "
                    + "apply to you: " + notSearched.join("; ") + ".";
            }

            safeSetHtml(statusDiv,
                '<div style="padding:12px 16px; background:var(--bg-secondary); '
                + 'border-radius:8px; margin-bottom:16px; border-left:3px solid var(--accent-'
                + (summary.failed ? "amber" : "teal") + ');">'
                + '<div style="font-size:13px; color:var(--text-secondary);">'
                + escapeHtml(summaryText) + '</div>'
                + (summary.failed
                    ? '<div style="font-size:14px; color:var(--accent-amber); margin-top:8px;">'
                      + summary.failed + " of " + summary.total_queries + " searches failed, so "
                      + "there may be news that isn't shown here. Please try again later.</div>"
                    : "")
                + '</div>'
            );

            // Render results into alerts-list
            if (alerts.length) {
                var container = $("alerts-list");
                var html = "";
                for (var i = 0; i < alerts.length; i++) {
                    var a = alerts[i];
                    html += '<div style="padding:16px 0; border-bottom:1px solid var(--border-faint);">'
                        + '<div style="display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px; margin-bottom:8px;">'
                        + severityBadge(a.severity)
                        + "<strong>" + escapeHtml(a.title || "Alert") + "</strong>"
                        + '<span style="font-size:12px; color:var(--text-muted); margin-left:auto;">'
                        + escapeHtml(a.source || "") + "</span>"
                        + "</div>"
                        + '<div style="color:var(--text-secondary); font-size:14px; margin-bottom:4px;">'
                        + escapeHtml(a.description || "") + "</div>"
                        + (a.relevance
                            ? '<div style="font-size:13px; color:var(--accent-amber); margin-top:8px;">'
                              + 'Why this matters: ' + escapeHtml(a.relevance) + "</div>"
                            : "")
                        + (a.url
                            ? '<div style="margin-top:8px;">'
                              + '<a href="' + escapeHtml(a.url) + '" target="_blank" rel="noopener" '
                              + 'style="font-size:13px; color:var(--accent-teal); text-decoration:none;">'
                              + 'View on PubMed \u2192</a></div>'
                            : "")
                        + "</div>";
                }
                safeSetHtml(container, html);
            } else if (!summary.failed) {
                safeSetHtml($("alerts-list"),
                    '<div style="color:var(--text-muted); text-align:center; padding:40px;">'
                    + (summary.total_queries
                        ? 'No new publications found in the past 30 days. '
                          + 'This is good \u2014 no urgent updates for your profile.'
                        : 'Nothing was searched.')
                    + '</div>'
                );
            }

        } catch (e) {
            safeSetHtml(statusDiv,
                '<div style="padding:12px 16px; background:var(--bg-secondary); '
                + 'border-radius:8px; margin-bottom:16px; border-left:3px solid var(--accent-crimson);">'
                + '<div style="font-size:13px; color:var(--accent-crimson);">'
                + 'Sweep failed: ' + escapeHtml(e.message || "Unknown error")
                + '. This may be due to network issues or PubMed rate limits.</div></div>'
            );
        } finally {
            btn.disabled = false;
            btn.textContent = "Sweep Now";
            App._sweepEndedAt = performance.now();
            App._alertsReadyAt = Math.max(App._alertsReadyAt, App._sweepEndedAt + 1000);
        }
    },

    // ── Questions for Doctor ──────────────────────────

    loadQuestions: async function() {
        $("questions-card").style.display = "none";
        try {
            var questions = await api("/api/questions");
            var container = $("questions-list");

            if (questions.length) {
                $("questions-card").style.display = "block";
                var html = "";
                for (var i = 0; i < questions.length; i++) {
                    // Entries may be legacy strings or {question, context, source} objects.
                    var entry = questions[i];
                    var qText = (typeof entry === "string") ? entry : ((entry && entry.question) || "");
                    var qContext = (entry && typeof entry === "object" && entry.context)
                        ? '<div style="font-size:12px; color:var(--text-muted); margin-top:3px;">' + escapeHtml(entry.context) + "</div>"
                        : "";
                    var qChip = (entry && typeof entry === "object" && entry.source === "flag")
                        ? ' <span class="badge badge-info" style="font-size:12px; vertical-align:middle;">from a flagged finding</span>'
                        : "";
                    html += '<div style="padding:12px 0; border-bottom:1px solid var(--border-faint); display:flex; gap:12px; align-items:flex-start;">'
                        + '<span style="color:var(--accent-teal); font-weight:600; font-size:16px;">' + (i + 1) + ".</span>"
                        + '<span style="font-size:14px; line-height:1.6;">' + escapeHtml(qText) + qChip + qContext + "</span>"
                        + "</div>";
                }
                safeSetHtml(container, html);
            }
        } catch (e) {
            $("questions-card").style.display = "block";
            sayNotLoaded("questions-list", "Your questions");
        }
    },

    // ── Chat ──────────────────────────────────────────

    sendChat: async function() {
        var input = $("chat-input");
        var message = input.value.trim();
        if (!message) return;

        input.value = "";
        var container = $("chat-messages");

        // Add user message
        var userDiv = document.createElement("div");
        userDiv.className = "chat-message user";
        var userBubble = document.createElement("div");
        userBubble.className = "chat-bubble";
        userBubble.textContent = message;
        userDiv.appendChild(userBubble);
        container.appendChild(userDiv);
        container.scrollTop = container.scrollHeight;

        try {
            var result = await api("/api/chat", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ message: message }),
            });

            // Add assistant response using safe DOM methods
            var asstDiv = document.createElement("div");
            asstDiv.className = "chat-message assistant";
            var asstBubble = document.createElement("div");
            asstBubble.className = "chat-bubble";
            // Split on newlines to create line breaks safely
            var lines = result.response.split("\n");
            for (var i = 0; i < lines.length; i++) {
                if (i > 0) asstBubble.appendChild(document.createElement("br"));
                asstBubble.appendChild(document.createTextNode(lines[i]));
            }
            asstDiv.appendChild(asstBubble);
            container.appendChild(asstDiv);
        } catch (e) {
            var errDiv = document.createElement("div");
            errDiv.className = "chat-message assistant";
            var errBubble = document.createElement("div");
            errBubble.className = "chat-bubble";
            errBubble.style.borderColor = "var(--accent-red)";
            errBubble.textContent = "Sorry, I couldn't process that request. " + e.message;
            errDiv.appendChild(errBubble);
            container.appendChild(errDiv);
        }
        container.scrollTop = container.scrollHeight;
    },

    // ── Report ────────────────────────────────────────

    generateReport: async function() {
        try {
            $("report-status").textContent = "Generating report...";
            await api("/api/report/generate", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
            });
            $("report-status").textContent = "Report generated successfully.";
            $("report-download-btn").style.display = "inline-flex";
        } catch (e) {
            $("report-status").textContent = "Failed to generate report: " + e.message;
        }
    },

    downloadReport: function() {
        window.location.href = "/api/report/download";
    },

    // ── Session ───────────────────────────────────────

    clearSession: async function() {
        if (!confirm(
            "Delete all local patient data from MedPrep?\n\n"
            + "This removes uploaded files, derived findings, the encrypted patient profile, the local SQLite database, and generated reports from this Mac.\n\n"
            + "API keys and downloaded anatomy/model assets are kept."
        )) {
            return;
        }

        try {
            await api("/api/session/clear", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
            });
            App.uploadedFiles = [];
            App.hideSettings();
            alert("Local patient data deleted from MedPrep. API keys and downloaded models were kept.");
            window.location.reload();
        } catch (e) {
            alert("Failed to delete local patient data: " + e.message);
        }
    },

    deleteLocalPatientData: async function() {
        await App.clearSession();
    },

    // ── Settings ──────────────────────────────────────

    showSettings: async function() {
        $("settings-overlay").style.display = "flex";

        // Load current key status
        try {
            var status = await api("/api/keys/status");
            updateSettingStatus("gemini-key-status", Boolean(status.gemini));
            updateSettingStatus("ncbi-key-status", Boolean(status.ncbi));
            updateSettingStatus("openfda-key-status", Boolean(status.openfda));
            updateSettingStatus("airnow-key-status", Boolean(status.airnow));
            updateSettingStatus("nws-contact-status", Boolean(status.nws_contact), "Saved");
        } catch (e) { /* ignore */ }

        // Load current location
        try {
            var locData = await api("/api/location");
            var locInput = $("setting-location");
            if (locInput && locData.location) {
                locInput.value = locData.location;
            }
        } catch (e) { /* ignore */ }

        try {
            var environmentalSettings = await api("/api/environmental/settings");
            App._renderEnvironmentalSettings(environmentalSettings);
        } catch (e) { /* ignore */ }
    },

    hideSettings: function() {
        $("settings-overlay").style.display = "none";
    },

    saveSettings: async function() {
        var keys = [
            { id: "setting-gemini-key", service: "gemini" },
            { id: "setting-ncbi-key", service: "ncbi" },
            { id: "setting-openfda-key", service: "openfda" },
            { id: "setting-airnow-key", service: "airnow" },
            { id: "setting-nws-contact", service: "nws_contact" },
        ];

        for (var i = 0; i < keys.length; i++) {
            var value = $(keys[i].id).value.trim();
            if (value) {
                try {
                    await api("/api/keys", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ service: keys[i].service, key: value }),
                    });
                } catch (e) {
                    alert("Failed to save " + keys[i].service + " key: " + e.message);
                    return;
                }
            }
        }

        // Save location separately (not an API key)
        var locationVal = $("setting-location").value.trim();
        try {
            await api("/api/location", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ location: locationVal }),
            });
        } catch (e) {
            alert("Failed to save location: " + e.message);
            return;
        }

        try {
            updateSettingStatus("gemini-key-status", Boolean($("setting-gemini-key").value.trim()));
            updateSettingStatus("ncbi-key-status", Boolean($("setting-ncbi-key").value.trim()));
            updateSettingStatus("openfda-key-status", Boolean($("setting-openfda-key").value.trim()));
            updateSettingStatus("airnow-key-status", Boolean($("setting-airnow-key").value.trim()));
            updateSettingStatus("nws-contact-status", Boolean($("setting-nws-contact").value.trim()), "Saved");
        } catch (e) { /* ignore */ }

        try {
            var selectedSourceIds = [];
            var sourceChecks = document.querySelectorAll("[data-environmental-source-check='1']");
            for (var s = 0; s < sourceChecks.length; s++) {
                if (sourceChecks[s].checked) {
                    selectedSourceIds.push(sourceChecks[s].value);
                }
            }

            await api("/api/environmental/settings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    enabled: Boolean($("setting-environmental-auto-enabled") && $("setting-environmental-auto-enabled").checked),
                    interval_hours: parseInt(($("setting-environmental-auto-interval") || {}).value || "24", 10),
                    source_ids: selectedSourceIds,
                }),
            });
        } catch (e) {
            alert("Failed to save environmental sync settings: " + e.message);
            return;
        }

        App.hideSettings();
    },

    // ── Visit Prep ──────────────────────────────────────

    // The day the front sheet starts from, when the person changed it. Kept in memory only,
    // and forgotten when another profile opens.
    _visitPrepSince: null,

    prepareForVisit: async function() {
        var overlay = $("visit-prep-overlay");
        var content = $("visit-prep-content");
        if (!overlay || !content) return;

        overlay.style.display = "flex";
        while (content.firstChild) content.removeChild(content.firstChild);
        var loading = document.createElement("div");
        loading.style.cssText = "text-align:center; padding:40px; color:var(--text-muted);";
        loading.textContent = "Generating your visit prep...";
        content.appendChild(loading);

        try {
            var since = App._visitPrepSince;
            var data = await api("/api/visit-prep", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(since ? { since: since } : {}),
            });
            while (content.firstChild) content.removeChild(content.firstChild);
            App._renderVisitPrep(content, data);
        } catch (e) {
            while (content.firstChild) content.removeChild(content.firstChild);
            var err = document.createElement("div");
            err.style.cssText = "text-align:center; padding:40px; color:var(--accent-crimson);";
            err.textContent = "Failed to generate visit prep: " + e.message;
            content.appendChild(err);
        }
    },

    closeVisitPrep: function() {
        var overlay = $("visit-prep-overlay");
        if (overlay) overlay.style.display = "none";
    },

    downloadVisitPrep: function() {
        var since = App._visitPrepSince;
        window.open("/api/visit-prep/download" + (since ? "?since=" + encodeURIComponent(since) : ""), "_blank");
    },

    _renderVisitPrep: function(container, data) {
        var self = this;

        if (data.front_sheet) {
            container.appendChild(self._vpFrontSheet(data.front_sheet));
        } else if (data.front_sheet_error) {
            var failed = document.createElement("div");
            failed.className = "visit-prep-section";
            failed.textContent = "The front sheet could not be put together this time. The rest of Visit Prep is below.";
            container.appendChild(failed);
        }

        var tests = function(count) { return count === 1 ? " lab test" : " lab tests"; }, drawn = [];
        if (data.card_count) drawn.push(data.card_count + tests(data.card_count) + " with the medicines and symptoms of the same time");
        if (data.chart_count) drawn.push(data.chart_count + (data.card_count ? " more" : "") + tests(data.chart_count) + " over time");
        if (drawn.length) {
            var charts = document.createElement("p");
            charts.style.cssText = "margin:0 0 16px; color:var(--text-secondary); font-size:14px;";
            charts.textContent = "The Word file also has charts for your doctor: " + drawn.join(", and ") + ".";
            container.appendChild(charts);
        }

        // Narrative summary (if Gemini generated one)
        if (data.narrative) {
            var narCard = document.createElement("div");
            narCard.className = "visit-prep-section";
            var narTitle = document.createElement("h3");
            narTitle.textContent = "Summary";
            narCard.appendChild(narTitle);
            var narText = document.createElement("p");
            narText.textContent = data.narrative;
            narCard.appendChild(narText);
            container.appendChild(narCard);
        }

        // Section: What the doctor said
        var evidence = data.counter_evidence || [];
        if (evidence.length > 0) {
            var evCard = document.createElement("div");
            evCard.className = "visit-prep-section visit-prep-evidence";
            var evTitle = document.createElement("h3");
            evTitle.textContent = "What Your Doctor Said, and What You Rated";
            evCard.appendChild(evTitle);
            var evDesc = document.createElement("p");
            evDesc.className = "visit-prep-section-desc";
            evDesc.textContent = "What your doctor said about a symptom, and what you rated each time you logged it. "
                + "What the two mean together is a question for your doctor.";
            evCard.appendChild(evDesc);

            for (var ei = 0; ei < evidence.length; ei++) {
                evCard.appendChild(self._vpEvidenceRow(evidence[ei]));
            }
            container.appendChild(evCard);
        }

        // Section: Active Conditions
        var conditions = data.conditions || [];
        if (conditions.length > 0) {
            container.appendChild(
                self._vpTable("Active Conditions", ["Condition", "Status", "Since"],
                    conditions.map(function(c) { return [c.name, c.status, formatDate(c.date_diagnosed)]; }))
            );
        }

        // Section: Recent Symptoms
        var symptoms = data.recent_symptoms || [];
        if (symptoms.length > 0) {
            container.appendChild(self._vpSymptoms(symptoms));
        }

        // Section: Flagged Labs
        var labs = data.flagged_labs || [];
        if (labs.length > 0) {
            container.appendChild(self._vpLabs(labs));
        }

        // Section: Medications
        var meds = data.medications || [];
        if (meds.length > 0) {
            container.appendChild(self._vpMeds(meds));
        }

        // Section: Questions
        var questions = data.questions || [];
        if (questions.length > 0) {
            container.appendChild(self._vpQuestions(questions));
        }

        // Section: Patterns
        var patterns = data.patterns || [];
        if (patterns.length > 0) {
            container.appendChild(
                self._vpTable("Symptom Patterns", ["Symptom", "Last 4 weeks", "Strength", "Most often at"],
                    patterns.map(function(p) { return [p.name, p.last_four_weeks, p.strength, clockText(p.peak_time_of_day)]; }))
            );
        }

        // Empty state
        if (!conditions.length && !symptoms.length && !labs.length && !meds.length && !evidence.length) {
            var empty = document.createElement("div");
            empty.style.cssText = "text-align:center; padding:40px; color:var(--text-muted);";
            empty.textContent = "No data available yet. Upload medical records or start tracking symptoms to generate a visit prep.";
            container.appendChild(empty);
        }
    },

    // "2025-12-01" as "December 1, 2025", from its parts: reading the text as a date would shift it by time zone.
    _vpDayWords: function(day) {
        var months = ["January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December"];
        var parts = day.split("-");
        return months[Number(parts[1]) - 1] + " " + Number(parts[2]) + ", " + parts[0];
    },

    _vpFrontSheet: function(sheet) {
        var card = document.createElement("div");
        card.className = "visit-prep-section visit-prep-front";
        var add = function(parent, tag, className, text) {
            var node = document.createElement(tag);
            if (className) node.className = className;
            node.textContent = text;
            parent.appendChild(node);
            return node;
        };
        add(card, "h3", "", sheet.title);
        add(card, "p", "visit-prep-section-desc", sheet.subtitle);
        card.appendChild(this._vpSinceControl(sheet.start, sheet.choices));
        sheet.sections.forEach(function(section) {
            add(card, "h4", "", section.heading);
            section.lines.forEach(function(line) {
                var mark = line.mark === "out" ? "\u25cf " : line.mark === "in" ? "\u25cb " : "";
                var row = add(card, "div", "visit-prep-symptom-row", mark + line.text);
                if (line.source) add(row, "span", "visit-prep-q-source", "  " + line.source);
            });
            if (section.note) add(card, "p", section.urgent ? "critical-note" : "visit-prep-section-desc", section.note);
        });
        if (sheet.chart) {
            add(card, "h4", "", sheet.chart.heading);
            add(card, "div", "visit-prep-symptom-row", sheet.chart.screen);
        }
        add(card, "p", "visit-prep-section-desc", sheet.closing);
        return card;
    },

    _vpSinceControl: function(start, choices) {
        var self = this;
        var group = document.createElement("div");
        group.className = "form-group";
        var label = document.createElement("label");
        label.className = "form-label";
        label.htmlFor = "visit-prep-since";
        label.textContent = "Change the day";
        group.appendChild(label);

        var select = document.createElement("select");
        select.id = "visit-prep-since";
        select.className = "form-input";
        var option = function(value, text) {
            var node = document.createElement("option");
            node.value = value;
            node.textContent = text;
            select.appendChild(node);
        };
        option("", "The suggested day");
        choices.forEach(function(choice) {
            var words = self._vpDayWords(choice.day);
            option(choice.day, choice.provider ? words + ", " + choice.provider : words);
        });
        option("other", "Another day\u2026");
        group.appendChild(select);

        var input = document.createElement("input");
        input.type = "date";
        input.id = "visit-prep-since-day";
        input.className = "form-input";
        input.setAttribute("aria-label", "The day to start from");
        var now = new Date();
        var two = function(n) { return (n < 10 ? "0" : "") + n; };
        input.min = "1900-01-01";
        input.max = now.getFullYear() + "-" + two(now.getMonth() + 1) + "-" + two(now.getDate());

        // The box and its button show and hide together.
        var row = document.createElement("div");
        row.className = "visit-prep-since-row";
        row.style.display = "none";
        row.appendChild(input);
        var go = document.createElement("button");
        go.type = "button";
        go.id = "visit-prep-since-go";
        go.className = "btn btn-outline btn-sm";
        go.textContent = "Show this day";
        row.appendChild(go);
        group.appendChild(row);

        var hint = document.createElement("p");
        hint.id = "visit-prep-since-hint";
        hint.className = "visit-prep-section-desc";
        hint.setAttribute("role", "status");
        hint.textContent = "Choose a day up to today.";
        hint.style.display = "none";
        group.appendChild(hint);

        if (start.from === "chosen") {
            if (choices.some(function(choice) { return choice.day === start.day; })) {
                select.value = start.day;
            } else {
                select.value = "other";
                input.value = start.day;
                row.style.display = "";
            }
        }

        select.addEventListener("change", function() {
            if (select.value === "other") {
                row.style.display = "";
                input.focus();
                return;
            }
            App._visitPrepSince = select.value || null;
            App.prepareForVisit();
        });
        // Nothing is sent while a day is being typed or picked: a half-typed one is already a whole date.
        var apply = function() {
            var usable = input.value >= input.min && input.value <= input.max;
            hint.style.display = usable ? "none" : "";
            if (!usable) return;
            App._visitPrepSince = input.value;
            App.prepareForVisit();
        };
        go.addEventListener("click", apply);
        input.addEventListener("keydown", function(event) {
            if (event.key !== "Enter") return;
            event.preventDefault();
            apply();
        });
        return group;
    },

    _vpEvidenceRow: function(ev) {
        var row = document.createElement("div");
        row.className = "visit-prep-evidence-row" + (ev.archived ? " archived" : "");
        var claim = document.createElement("div");
        claim.className = "visit-prep-claim";
        claim.textContent = ev.symptom + " \u2014 Doctor says: " + ev.doctor_claim;
        row.appendChild(claim);
        var d = document.createElement("div");
        d.className = "visit-prep-data";
        d.textContent = ev.summary;
        row.appendChild(d);
        return row;
    },

    _vpSymptoms: function(symptoms) {
        var card = document.createElement("div");
        card.className = "visit-prep-section";
        var t = document.createElement("h3");
        t.textContent = "Recent Symptoms (Last 4 Weeks)";
        card.appendChild(t);
        for (var i = 0; i < symptoms.length; i++) {
            var s = symptoms[i];
            var row = document.createElement("div");
            row.className = "visit-prep-symptom-row";
            var n = document.createElement("strong");
            n.textContent = s.name;
            row.appendChild(n);
            var info = document.createElement("span");
            info.textContent = " \u2014 " + s.entries;
            row.appendChild(info);
            card.appendChild(row);
            var cs = s.counter_stats || [];
            for (var j = 0; j < cs.length; j++) {
                var c = document.createElement("div");
                c.className = "visit-prep-counter-inline";
                c.textContent = "Your doctor said: \u201c" + cs[j].doctor_claim + "\u201d. " + cs[j].summary;
                card.appendChild(c);
            }
        }
        return card;
    },

    _vpLabs: function(labs) {
        var card = this._vpTable("Flagged Lab Results", ["Test", "Value", "Flag", "Since last time", "Date"],
            labs.map(function(l) { return [l.name, l.result || LabResults.resultText(l, true), App._normalizedFlagLabel(l.flag), l.trend, formatDate(l.test_date)]; }));
        this._vpWarnings(card, labs.map(function(lab) {
            return lab.note && labs.filter(function(l) { return l.note === lab.note; }).map(function(l) { return l.name; }).join(", ") + ": " + lab.note;
        }), "critical-note");
        return card;
    },

    // Each one once, however many rows it belongs to
    _vpWarnings: function(card, texts, look) {
        new Set(texts.filter(Boolean)).forEach(function(text) {
            var w = document.createElement("div");
            w.className = look || "visit-prep-warning";
            w.textContent = "\u26a0 " + text;
            card.appendChild(w);
        });
    },

    _vpMeds: function(meds) {
        var card = this._vpTable("Current Medications", ["Medication", "Dosage", "Frequency", "For"],
            meds.map(function(m) { return [m.name, m.dosage, m.frequency, m.reason]; }));
        // A warning comes with each of its medicines: say it once, with both names as the Word file has them.
        // The list may write one of them differently ("Metoprolol Succinate" for "Metoprolol").
        var warnings = [];
        meds.forEach(function(m) {
            (m.interactions || []).forEach(function(ix) {
                if (ix.description) warnings.push(ix.drugs + ": " + ix.description);
            });
        });
        this._vpWarnings(card, warnings);
        return card;
    },

    _vpQuestions: function(questions) {
        var card = document.createElement("div");
        card.className = "visit-prep-section";
        var t = document.createElement("h3");
        t.textContent = "Questions to Ask Your Doctor";
        card.appendChild(t);
        var ol = document.createElement("ol");
        ol.className = "visit-prep-questions";
        var srcLabels = {counter_evidence: "Based on your tracked data", interaction: "Drug interaction", flag: "Flagged finding", analysis: "From analysis"};
        for (var i = 0; i < questions.length; i++) {
            var li = document.createElement("li");
            li.textContent = questions[i].question;
            var label = srcLabels[questions[i].source] || "";
            if (label) {
                var sp = document.createElement("span");
                sp.className = "visit-prep-q-source";
                sp.textContent = " (" + label + ")";
                li.appendChild(sp);
            }
            ol.appendChild(li);
        }
        card.appendChild(ol);
        return card;
    },

    _vpTable: function(title, headers, rows) {
        var section = document.createElement("div");
        section.className = "visit-prep-section";
        var h3 = document.createElement("h3");
        h3.textContent = title;
        section.appendChild(h3);
        var table = document.createElement("table");
        table.className = "visit-prep-table";
        var thead = document.createElement("thead");
        var tr = document.createElement("tr");
        for (var h = 0; h < headers.length; h++) {
            var th = document.createElement("th");
            th.textContent = headers[h];
            tr.appendChild(th);
        }
        thead.appendChild(tr);
        table.appendChild(thead);
        var tbody = document.createElement("tbody");
        for (var r = 0; r < rows.length; r++) {
            var row = document.createElement("tr");
            for (var c = 0; c < rows[r].length; c++) {
                var td = document.createElement("td");
                td.textContent = rows[r][c] || "\u2014";
                row.appendChild(td);
            }
            tbody.appendChild(row);
        }
        table.appendChild(tbody);
        tidyTable(table);
        section.appendChild(table);
        return section;
    },
};


// ══════════════════════════════════════════════════════════
//  Health Tracker — Vitals Logging + Trends + Risk Score
// ══════════════════════════════════════════════════════════

var Tracker = {
    formVisible: false,
    _types: null,
    _rangeBound: false,

    // The backend validates every logged entry against VITALS_TYPES, so the
    // form takes its options and bounds from there. The options in index.html
    // are a fallback for a failed fetch, not a second source of truth.
    loadVitalsTypes: async function() {
        try {
            Tracker.renderVitalsTypes(await api("/api/tracker/vitals-types"));
        } catch (e) { /* static options in index.html remain usable */ }
    },

    renderVitalsTypes: function(types) {
        var select = $("tracker-type");
        if (!select || !types || !types.length) return;

        // Keyed by type for range lookups; the array keeps the backend's order.
        Tracker._types = {};
        types.forEach(function(meta) { Tracker._types[meta.key] = meta; });
        var previous = select.value;

        while (select.firstChild) select.removeChild(select.firstChild);
        types.forEach(function(meta) {
            var option = document.createElement("option");
            option.value = meta.key;
            option.textContent = meta.unit
                ? meta.label + " (" + meta.unit + ")"
                : meta.label || meta.key;
            select.appendChild(option);
        });
        if (Tracker._types[previous]) select.value = previous;

        if (!Tracker._rangeBound) {
            select.addEventListener("change", Tracker.applyVitalRange);
            Tracker._rangeBound = true;
        }
        Tracker.applyVitalRange();
    },

    // Show the accepted range up front instead of letting the server reject it.
    applyVitalRange: function() {
        var select = $("tracker-type");
        var input = $("tracker-value");
        if (!select || !input || !Tracker._types) return;
        var meta = Tracker._types[select.value];
        var range = meta && meta.range;
        if (!range || range.length !== 2) {
            input.removeAttribute("min");
            input.removeAttribute("max");
            return;
        }
        input.min = range[0];
        input.max = range[1];
        input.placeholder = range[0] + "–" + range[1]
            + (meta.unit ? " " + meta.unit : "");
    },

    load: async function() {
        try {
            await Promise.all([
                Tracker.loadTrends(),
                Tracker.loadEntries(),
                Tracker.loadRiskBreakdown(),
            ]);
        } catch (e) { /* partial load is fine */ }
    },

    toggleForm: function() {
        Tracker.formVisible = !Tracker.formVisible;
        var form = $("tracker-form");
        var btn = $("tracker-form-toggle");
        if (form) form.style.display = Tracker.formVisible ? "" : "none";
        if (btn) btn.textContent = Tracker.formVisible ? "Cancel" : "+ New Entry";
    },

    logEntry: async function() {
        var vtype = $("tracker-type").value;
        var value = $("tracker-value").value;
        var notes = $("tracker-notes").value;
        var errEl = $("tracker-form-error");

        if (!value) {
            if (errEl) { errEl.textContent = "Value is required"; errEl.style.display = "block"; }
            return;
        }
        if (errEl) errEl.style.display = "none";

        try {
            var result = await api("/api/tracker/log", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({
                    vital_type: vtype,
                    value: parseFloat(value),
                    notes: notes,
                }),
            });

            if (result.error) {
                if (errEl) { errEl.textContent = result.error; errEl.style.display = "block"; }
                return;
            }

            // Clear form
            $("tracker-value").value = "";
            $("tracker-notes").value = "";

            // Refresh data
            Tracker.load();
        } catch (e) {
            if (errEl) { errEl.textContent = "Failed to log entry"; errEl.style.display = "block"; }
        }
    },

    deleteEntry: async function(id) {
        try {
            await api("/api/tracker/delete", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({ id: id }),
            });
            Tracker.load();
        } catch (e) { /* silent */ }
    },

    loadTrends: async function() {
        var container = $("tracker-trends");
        if (!container) return;

        try {
            var trends = await api("/api/tracker/trends");
            if (!trends || !Object.keys(trends).length) {
                safeSetHtml(container, '<div style="grid-column:1/-1; color:var(--text-muted); text-align:center; padding:20px;">Log vitals above to see trends.</div>');
                return;
            }

            var cards = [];
            var order = ["blood_pressure_sys", "blood_pressure_dia", "heart_rate",
                         "blood_glucose", "a1c", "weight", "temperature", "oxygen_sat"];

            for (var i = 0; i < order.length; i++) {
                var key = order[i];
                var t = trends[key];
                if (!t) continue;

                var trendDir = "";
                if (t.values.length >= 2) {
                    var last = t.values[t.values.length - 1];
                    var prev = t.values[t.values.length - 2];
                    if (last > prev) trendDir = ' <span style="color:var(--text-secondary);">\u25b2</span>';
                    else if (last < prev) trendDir = ' <span style="color:var(--text-secondary);">\u25bc</span>';
                    else trendDir = ' <span style="color:var(--text-muted);">\u2192</span>';
                }

                var sparkId = "spark-" + key;
                cards.push(
                    '<div style="background:var(--bg-card); border-radius:var(--radius-sm); padding:14px; border:1px solid var(--border-faint);">'
                    + '<div style="font-size:12px; font-weight:600; letter-spacing:0.08em; color:var(--text-muted); margin-bottom:6px;">'
                    + escapeHtml(t.label.toUpperCase())
                    + '</div>'
                    + '<div style="display:flex; align-items:baseline; gap:4px; margin-bottom:8px;">'
                    + '<div style="font-size:22px; font-weight:700; color:#fff;">' + escapeHtml(String(t.latest)) + '</div>'
                    + '<div style="font-size:12px; color:var(--text-muted);">' + escapeHtml(t.unit) + '</div>'
                    + trendDir
                    + '</div>'
                    + '<div id="' + escapeHtml(sparkId) + '" style="height:30px;"></div>'
                    + '<div style="display:flex; justify-content:space-between; margin-top:4px;">'
                    + '<span style="font-size:12px; color:var(--text-muted);">Avg: ' + escapeHtml(String(t.average)) + '</span>'
                    + '<span style="font-size:12px; color:var(--text-muted);">' + escapeHtml(String(t.count)) + ' entries</span>'
                    + '</div>'
                    + '</div>'
                );
            }

            safeSetHtml(container, cards.join(""));

            // Render sparklines after DOM update
            for (var j = 0; j < order.length; j++) {
                var k = order[j];
                var tr = trends[k];
                if (tr && tr.values.length > 1) {
                    Sparkline.render("spark-" + k, tr.values.map(function(value, n) {
                        return { date: tr.dates[n], value: value };
                    }), { height: 44, strokeWidth: 2 });
                }
            }
        } catch (e) {
            safeSetHtml(container, '<div style="grid-column:1/-1; color:var(--text-muted); text-align:center; padding:20px;">Could not load trends.</div>');
        }
    },

    loadEntries: async function() {
        var container = $("tracker-entries");
        if (!container) return;

        try {
            var entries = await api("/api/tracker/entries?limit=30");
            if (!entries || !entries.length) {
                safeSetHtml(container, '<div style="color:var(--text-muted); text-align:center; padding:40px;">No entries yet. Log your first vital sign above.</div>');
                return;
            }

            var html = '<table style="width:100%; border-collapse:collapse;">'
                + '<tr style="border-bottom:1px solid var(--border-faint);">'
                + '<th style="text-align:left; padding:8px; font-size:12px; color:var(--text-muted); font-weight:600;">Date</th>'
                + '<th style="text-align:left; padding:8px; font-size:12px; color:var(--text-muted); font-weight:600;">Type</th>'
                + '<th style="text-align:right; padding:8px; font-size:12px; color:var(--text-muted); font-weight:600;">Value</th>'
                + '<th style="text-align:left; padding:8px; font-size:12px; color:var(--text-muted); font-weight:600;">Notes</th>'
                + '<th style="width:40px;"></th>'
                + '</tr>';

            for (var i = 0; i < entries.length; i++) {
                var e = entries[i];
                var dateStr = e.timestamp ? formatDate(e.timestamp.substring(0, 10)) : "";
                var timeStr = e.timestamp ? e.timestamp.substring(11, 16) : "";

                html += '<tr style="border-bottom:1px solid var(--border-faint);">'
                    + '<td style="padding:8px; font-size:13px;">'
                    + escapeHtml(dateStr) + ' <span style="color:var(--text-muted); font-size:12px;">' + escapeHtml(timeStr) + '</span></td>'
                    + '<td style="padding:8px; font-size:13px;">' + escapeHtml(e.vital_type || "").replace(/_/g, " ") + '</td>'
                    + '<td style="padding:8px; font-size:13px; text-align:right; font-weight:600;">'
                    + escapeHtml(String(e.value)) + ' <span style="color:var(--text-muted); font-size:12px;">' + escapeHtml(e.unit || "") + '</span></td>'
                    + '<td style="padding:8px; font-size:12px; color:var(--text-secondary);">' + escapeHtml(e.notes || "") + '</td>'
                    + '<td style="padding:8px;">'
                    + '<button onclick="Tracker.deleteEntry(\'' + escapeHtml(e.id) + '\');" '
                    + 'style="background:none; border:none; cursor:pointer; color:var(--text-muted); font-size:14px;" title="Delete">\u00d7</button>'
                    + '</td>'
                    + '</tr>';
            }
            html += '</table>';
            safeSetHtml(container, html);
        } catch (e) {
            safeSetHtml(container, '<div style="color:var(--text-muted); text-align:center; padding:40px;">Could not load entries.</div>');
        }
    },

    loadRiskBreakdown: async function() {
        var container = $("risk-breakdown-content");
        if (!container) return;

        try {
            var data = await api("/api/tracker/risk-breakdown");
            if (!data || !data.factors || !data.factors.length) {
                safeSetHtml(container, '<div style="text-align:center; padding:20px;">'
                    + '<div style="font-size:32px; font-weight:700; color:#5cd47f; margin-bottom:8px;">0</div>'
                    + '<div style="color:var(--text-muted); font-size:12px;">No risk factors identified</div>'
                    + '</div>');
                return;
            }

            var scoreColor = data.score <= 25 ? "#5cd47f" :
                             data.score <= 50 ? "#f0c550" :
                             data.score <= 75 ? "#f05545" : "#dc2626";

            var html = '<div style="display:flex; gap:24px; align-items:flex-start;">'
                + '<div style="text-align:center; min-width:100px;">'
                + '<div style="font-size:42px; font-weight:700; color:' + scoreColor + ';">' + escapeHtml(String(data.score)) + '</div>'
                + '<div style="font-size:12px; color:var(--text-muted);">/100 Risk Score</div>'
                + '</div>'
                + '<div style="flex:1;">';

            for (var i = 0; i < data.factors.length; i++) {
                var f = data.factors[i];
                var pct = Math.min(f.points / 100 * 100, 100);
                html += '<div style="margin-bottom:10px;">'
                    + '<div style="display:flex; justify-content:space-between; margin-bottom:3px;">'
                    + '<span style="font-size:12px; font-weight:500;">' + escapeHtml(f.category) + '</span>'
                    + '<span style="font-size:12px; color:var(--text-muted);">+' + escapeHtml(String(f.points)) + ' pts \u2014 ' + escapeHtml(f.detail) + '</span>'
                    + '</div>'
                    + '<div style="height:6px; background:var(--bg-raised); border-radius:3px; overflow:hidden;">'
                    + '<div style="height:100%; width:' + pct + '%; background:' + escapeHtml(f.color) + '; border-radius:3px;"></div>'
                    + '</div>'
                    + '</div>';
            }

            html += '</div></div>';
            safeSetHtml(container, html);
        } catch (e) {
            safeSetHtml(container, '<div style="color:var(--text-muted); text-align:center; padding:20px;">Could not load risk breakdown.</div>');
        }
    },
};


// ══════════════════════════════════════════════════════════
//  Timeline — Health Timeline Controller
// ══════════════════════════════════════════════════════════

var Timeline = {
    events: [],
    currentFilter: "all",

    load: async function() {
        try {
            Timeline.events = await api("/api/timeline");
            Timeline.render();
        } catch (e) {
            $("timeline-list").textContent = "The timeline could not be loaded. Open this page again to try once more.";
        }
    },

    filter: function(type) {
        Timeline.currentFilter = type;
        Timeline.render();
    },

    _found: function() {
        var words = ($("timeline-search").value || "").toLowerCase().split(/\s+/).filter(Boolean);
        return Timeline.events.filter(function(event) {
            var text = [event.title, event.name, event.detail, event.description, event.findings, event.reason,
                        event.provider, event.facility, event.date].filter(Boolean).join(" ").toLowerCase();
            return words.every(function(word) { return text.indexOf(word) !== -1; });
        });
    },

    render: function() {
        var container = $("timeline-list"), found = Timeline._found();
        var ofType = function(type) {
            return type === "all" ? found : found.filter(function(event) { return event.type === type; });
        };
        document.querySelectorAll(".timeline-filter").forEach(function(button) {
            var chosen = button.dataset.type === Timeline.currentFilter;
            button.textContent = button.dataset.label + " " + ofType(button.dataset.type).length;
            button.classList.toggle("active", chosen);
            button.setAttribute("aria-pressed", String(chosen));
        });
        var lines = TimelineLines.render(container, ofType(Timeline.currentFilter), {
            strength: Timeline._strengthAndTime,
            item: Timeline._buildListItem,
            details: Timeline._appendListEventDetails,
        });
        if (!lines) {
            container.textContent = Timeline.events.length
                ? "Nothing matches. Clear the search or choose All."
                : "Nothing with a date is in your records yet. Add records to see your health timeline.";
        }
    },

    _buildListItem: function(event) {
        var item = document.createElement("details");
        item.className = "timeline-item timeline-item--expandable";

        var summary = document.createElement("summary");
        summary.className = "timeline-item-summary";

        var dot = document.createElement("div");
        dot.className = "timeline-dot " + (event.type || "");
        summary.appendChild(dot);

        var dateEl = document.createElement("div");
        dateEl.className = "timeline-date";
        dateEl.textContent = formatDate(event.date);
        summary.appendChild(dateEl);

        var body = document.createElement("div");
        body.className = "timeline-item-main";

        var title = document.createElement("div");
        title.className = "timeline-title";
        title.textContent = event.title || "Timeline event";
        body.appendChild(title);

        var detail = document.createElement("div");
        detail.className = "timeline-detail";
        detail.textContent = [Timeline._strengthAndTime(event), event.detail].filter(Boolean).join(". ")
            || "Open for more context.";
        body.appendChild(detail);

        summary.appendChild(body);

        var badge = document.createElement("span");
        badge.className = "badge badge-info timeline-item-badge";
        badge.textContent = (event.type || "event").toUpperCase();
        summary.appendChild(badge);

        item.appendChild(summary);

        var content = document.createElement("div");
        content.className = "timeline-item-content";
        Timeline._appendListEventDetails(content, event);
        item.appendChild(content);

        return item;
    },

    // "Moderate, 4:00 PM" for a symptom, nothing for other entries
    _strengthAndTime: function(event) {
        if (event.type !== "symptom") return "";
        return [SymptomLandscape.STRENGTH[event.intensity] || event.intensity, clockText(event.time_of_day)]
            .filter(Boolean).join(", ");
    },

    _appendListEventDetails: function(container, event) {
        var hasContent = false;
        var grid = document.createElement("div");
        grid.className = "timeline-item-grid";

        if (event.type === "medication") {
            Timeline._appendListField(grid, "Dose", event.dosage);
            Timeline._appendListField(grid, "Frequency", event.frequency);
            Timeline._appendListField(grid, "Route", event.route);
            Timeline._appendListField(grid, "Prescriber", event.prescriber || event.provider);
            Timeline._appendListField(grid, "Status", event.status);
        } else if (event.type === "lab") {
            Timeline._appendListField(grid, "Result", LabResults.resultText(event, true));
            Timeline._appendListField(grid, "Flag", App._normalizedFlagLabel(event.flag));
            Timeline._appendListField(grid, event.typical_range ? "Typical Range" : "Reference Range", App._labRange(event));
            Timeline._appendListField(grid, "Provider", event.provider);
            Timeline._appendListField(grid, "Facility", event.facility);
        } else if (event.type === "diagnosis") {
            Timeline._appendListField(grid, "Status", event.status);
            Timeline._appendListField(grid, "ICD-10", event.icd10);
            Timeline._appendListField(grid, "Provider", event.provider);
        } else if (event.type === "procedure") {
            Timeline._appendListField(grid, "Provider", event.provider);
            Timeline._appendListField(grid, "Facility", event.facility);
            Timeline._appendListField(grid, "Outcome", event.outcome);
        } else if (event.type === "imaging") {
            Timeline._appendListField(grid, "Modality", event.modality);
            Timeline._appendListField(grid, "Region", event.body_region);
            Timeline._appendListField(grid, "Provider", event.provider);
            Timeline._appendListField(grid, "Facility", event.facility);
        } else if (event.type === "symptom") {
            Timeline._appendListField(grid, "Strength", SymptomLandscape.STRENGTH[event.intensity] || event.intensity);
            Timeline._appendListField(grid, "Time of Day", clockText(event.time_of_day));
            Timeline._appendListField(grid, "Duration", event.duration);
            Timeline._appendListField(grid, "Triggers", event.triggers);
        }

        if (grid.childNodes.length) {
            container.appendChild(Timeline._buildListSectionTitle("Entry Details"));
            container.appendChild(grid);
            hasContent = true;
        }

        if (event.type === "medication") {
            hasContent = Timeline._appendListBody(container, "Reason", event.reason) || hasContent;
        } else if (event.type === "procedure") {
            hasContent = Timeline._appendListBody(container, "Procedure Notes", event.notes || event.detail) || hasContent;
        } else if (event.type === "imaging") {
            hasContent = Timeline._appendListBody(container, "Study Summary", event.description) || hasContent;
            hasContent = Timeline._appendListBody(container, "Findings", event.findings || event.detail) || hasContent;
        } else if (event.type === "symptom") {
            hasContent = Timeline._appendListBody(container, "Episode Description", event.description || event.detail) || hasContent;
        } else if (event.detail) {
            hasContent = Timeline._appendListBody(container, "Details", event.detail) || hasContent;
        }

        if (event.related_notes && event.related_notes.length) {
            container.appendChild(Timeline._buildListSectionTitle("Doctor Notes"));
            container.appendChild(Timeline._buildTimelineNotes(event.related_notes));
            hasContent = true;
        }

        if (event.related_labs && event.related_labs.length) {
            container.appendChild(Timeline._buildListSectionTitle("Labs Around the Same Time"));
            container.appendChild(Timeline._buildTimelineContextList(event.related_labs));
            hasContent = true;
        }

        if (event.related_events && event.related_events.length) {
            container.appendChild(Timeline._buildListSectionTitle("Around the Same Time"));
            container.appendChild(Timeline._buildTimelineContextList(event.related_events));
            hasContent = true;
        }

        if (event.source_file || event.source_page || event.confidence || event.raw_text) {
            container.appendChild(Timeline._buildListSectionTitle("Source"));
            container.appendChild(Timeline._buildTimelineSource(event));
            hasContent = true;
        }

        if (!hasContent) {
            var empty = document.createElement("div");
            empty.className = "timeline-item-empty";
            empty.textContent = "No additional context was attached to this entry.";
            container.appendChild(empty);
        }
    },

    _appendListField: function(container, label, value) {
        if (!value && value !== 0) return;

        var field = document.createElement("div");
        field.className = "timeline-item-field";

        var labelEl = document.createElement("div");
        labelEl.className = "timeline-item-field-label";
        labelEl.textContent = label;
        field.appendChild(labelEl);

        var valueEl = document.createElement("div");
        valueEl.className = "timeline-item-field-value";
        valueEl.textContent = String(value);
        field.appendChild(valueEl);

        container.appendChild(field);
    },

    _appendListBody: function(container, label, value) {
        if (!value && value !== 0) return false;

        var block = document.createElement("div");
        block.className = "timeline-item-body-block";

        var labelEl = document.createElement("div");
        labelEl.className = "timeline-item-field-label";
        labelEl.textContent = label;
        block.appendChild(labelEl);

        var valueEl = document.createElement("div");
        valueEl.className = "timeline-item-body-copy";
        valueEl.textContent = String(value);
        block.appendChild(valueEl);

        container.appendChild(block);
        return true;
    },

    _buildListSectionTitle: function(text) {
        var title = document.createElement("div");
        title.className = "timeline-item-section-title";
        title.textContent = text;
        return title;
    },

    _buildTimelineNotes: function(notes) {
        var list = document.createElement("div");
        list.className = "timeline-context-list";

        for (var i = 0; i < notes.length; i++) {
            var note = notes[i];
            var card = document.createElement("div");
            card.className = "timeline-context-card";

            var top = document.createElement("div");
            top.className = "timeline-context-top";

            var title = document.createElement("div");
            title.className = "timeline-context-title";
            title.textContent = note.note_type || "Clinical note";
            top.appendChild(title);

            var meta = document.createElement("div");
            meta.className = "timeline-context-date";
            meta.textContent = formatDate(note.date);
            top.appendChild(meta);
            card.appendChild(top);

            var providerParts = [];
            if (note.provider) providerParts.push(note.provider);
            if (note.facility) providerParts.push(note.facility);
            if (providerParts.length) {
                var provider = document.createElement("div");
                provider.className = "timeline-context-meta";
                provider.textContent = providerParts.join(" • ");
                card.appendChild(provider);
            }

            var summary = document.createElement("div");
            summary.className = "timeline-context-body";
            summary.textContent = note.summary || "Clinical note attached to this time period.";
            card.appendChild(summary);

            list.appendChild(card);
        }

        return list;
    },

    _buildTimelineContextList: function(items) {
        var list = document.createElement("div");
        list.className = "tl-near";
        items.forEach(function(item) {
            var row = document.createElement("div");
            var date = document.createElement("span");
            date.className = "tl-day";
            date.textContent = formatDate(item.date);
            var text = document.createElement("span");
            text.textContent = (item.title || "Related entry") + (item.detail ? ": " + item.detail : "");
            row.append(date, text);
            list.appendChild(row);
        });
        return list;
    },

    _buildTimelineSource: function(event) {
        var box = document.createElement("div");
        box.className = "timeline-source-box";

        var metaParts = [];
        var confidence = Number(event.confidence);
        if (event.source_file) metaParts.push(event.source_file);
        if (event.source_page) metaParts.push("Page " + event.source_page);
        if (event.confidence != null && !isNaN(confidence)) {
            metaParts.push("Confidence " + Math.round(confidence * 100) + "%");
        }

        if (metaParts.length) {
            var meta = document.createElement("div");
            meta.className = "timeline-context-meta";
            meta.textContent = metaParts.join(" • ");
            box.appendChild(meta);
        }

        if (event.raw_text) {
            var raw = document.createElement("div");
            raw.className = "timeline-context-body";
            raw.textContent = event.raw_text;
            box.appendChild(raw);
        }

        return box;
    },

    _compactParts: function(parts) {
        return parts
            .filter(function(part) {
                return part !== null && part !== undefined && String(part).trim() !== "";
            })
            .join(" ");
    },
};


// ══════════════════════════════════════════════════════════
//  Boot — Initialize on DOM ready
// ══════════════════════════════════════════════════════════

document.addEventListener("DOMContentLoaded", function() { App.init(); });
