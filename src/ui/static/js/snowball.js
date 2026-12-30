/**
 * Snowball Differential
 * =====================
 * Clinical Intelligence Hub
 *
 * The person's findings on the left, the conditions worth asking a doctor
 * about on the right (colored by organ system), joined by lines. Pressing a
 * condition shows the person's own lines behind it and the question for the
 * doctor. The printout names the same conditions, in the same words: both read
 * them from what the engine returns, and neither rates how likely anything is.
 */

var SnowballDx = {

    // State
    _overlay: null,
    _data: null,
    _isOpen: false,

    // --- PUBLIC ---

    toggle: function() {
        if (this._isOpen) {
            this.close();
        } else {
            this.open();
        }
    },

    open: function() {
        this._ensureOverlay();
        this._overlay.style.display = 'flex';
        this._isOpen = true;
        this._fetchAndRender();
    },

    close: function() {
        if (this._overlay) {
            this._overlay.style.display = 'none';
        }
        this._isOpen = false;
    },

    // --- OVERLAY SETUP ---

    _ensureOverlay: function() {
        if (this._overlay) return;

        var overlay = mapPart('div', 'snowball-overlay');
        overlay.id = 'snowball-overlay';
        var container = mapPart('div', 'snowball-container');

        var header = mapPart('div', 'snowball-header');
        header.appendChild(mapPart('h3', '', 'Snowball Differential'));
        header.appendChild(mapPart('span', 'snowball-subtitle', 'Conditions worth asking your doctor about'));
        var closeBtn = mapPart('button', 'snowball-close', '\u00D7');
        closeBtn.setAttribute('aria-label', 'Close');
        closeBtn.onclick = function() { SnowballDx.close(); };
        header.appendChild(closeBtn);
        container.appendChild(header);

        var body = mapPart('div', 'snowball-body');
        ['snowball-graph', 'snowball-detail', 'snowball-legend'].forEach(function(name) {
            var part = mapPart('div', name);
            part.id = name;
            (name === 'snowball-legend' ? container : body).appendChild(part);
            if (name === 'snowball-detail') container.appendChild(body);
        });

        var note = mapPart('div', 'snowball-partner-note');
        note.appendChild(mapPart('div', 'snowball-partner-headline', 'This is your starting point, not the finish line.'));
        note.appendChild(mapPart('div', 'snowball-partner-body',
            'A condition here shares several findings with your records. That is a conversation starter for your doctor, not a diagnosis. Your doctor visit printout names the same conditions and questions.'));
        container.appendChild(note);

        overlay.appendChild(container);
        document.body.appendChild(overlay);
        this._overlay = overlay;
    },

    // --- DATA ---

    _fetchAndRender: function() {
        var self = this;
        var place = document.getElementById('snowball-graph');
        var panel = document.getElementById('snowball-detail');
        document.getElementById('snowball-legend').textContent = '';
        panel.textContent = '';
        place.textContent = '';
        place.appendChild(mapPart('div', 'snowball-loading', 'Reading your findings\u2026'));

        function say(message) {
            place.textContent = '';
            place.appendChild(mapPart('div', 'snowball-empty', message));
        }

        api('/api/snowball-diagnoses', { method: 'POST' })
            .then(function(data) {
                if (!data.about) {
                    say('Add your medical records first, then come back here.');
                } else {
                    self._data = data;
                    if (self._shown(data).length) {
                        self._renderGraph(data);
                        self._renderLegend(data);
                    } else {
                        say(data.about);
                    }
                    self._renderList();
                }
            })
            .catch(function() {
                say('This list could not be loaded. Close it and open it again.');
            });
    },

    /** The conditions worth asking about: first what can't wait, then the ones with the most findings. */
    _shown: function(data) {
        return data.ranked_conditions.filter(function(c) { return c.worth_asking; });
    },

    _count: function(c) {
        return c.found_count + ' of ' + c.signs_count + ' typical findings';
    },

    // --- MAP ---

    _renderGraph: function(data) {
        var container = document.getElementById('snowball-graph');
        container.textContent = '';

        var self = this;
        var shown = this._shown(data);
        var links = [], linked = {}, drawn = {};
        shown.forEach(function(c) {
            data.edges.forEach(function(e) {
                // A finding can fit a condition in two ways; it gets one line.
                if (e.target !== 'condition_' + c.id || drawn[e.source + '|' + c.id]) return;
                drawn[e.source + '|' + c.id] = linked[e.source] = true;
                links.push({ from: e.source, to: e.target });
            });
        });
        drawLinkMap(container, {
            leftTitle: 'In your records',
            rightTitle: 'Worth asking about',
            left: data.nodes.filter(function(n) { return linked[n.id]; }).map(function(n) {
                return { id: n.id, name: n.label, color: '#5a8ffc', size: 12 };
            }),
            right: shown.map(function(c) {
                return {
                    id: 'condition_' + c.id,
                    name: c.label,
                    note: self._count(c),
                    color: c.color,
                    size: 16,
                    press: function() { self._openDetail(c); },
                };
            }),
            links: links,
            settle: 'left',
        });
    },

    _openDetail: function(c) {
        this._showDetail(c);
        // In a narrow window the details stand below the map, out of sight.
        var panel = document.getElementById('snowball-detail');
        if (panel.offsetTop > panel.previousElementSibling.offsetTop) {
            panel.scrollIntoView({ block: 'start' });
        }
    },

    // --- ONE CONDITION ---

    _showDetail: function(c) {
        var self = this;
        var panel = document.getElementById('snowball-detail');
        panel.textContent = '';

        var back = mapPart('button', 'btn btn-sm btn-outline snowball-back', '\u2190 All conditions');
        back.onclick = function() { self._renderList(); };
        panel.appendChild(back);

        var card = mapPart('div', 'snowball-detail-card');
        card.appendChild(mapPart('div', 'snowball-detail-title', c.label));
        var category = mapPart('div', 'snowball-detail-category', c.category.replace(/_/g, ' '));
        category.style.color = c.color;
        card.appendChild(category);
        if (c.is_discovered) {
            card.appendChild(mapPart('div', 'snowball-detail-why',
                'Suggested by the AI model on this computer, not from the app\u2019s list.'));
        }

        function list(title, lines) {
            if (!lines.length) return;
            card.appendChild(mapPart('div', 'snowball-section-title', title));
            var ul = mapPart('ul', 'snowball-missing-list');
            lines.forEach(function(line) { ul.appendChild(mapPart('li', '', line)); });
            card.appendChild(ul);
        }
        list('In your records: ' + this._count(c), c.evidence.map(function(entry) { return entry.text; }));
        list('The app didn\u2019t find', c.missing);
        list('Points the other way. How much that says, your doctor can tell', c.against);

        var ask = mapPart('p', 'snowball-ask');
        ask.appendChild(mapPart('strong', '', 'Ask your doctor: '));
        ask.appendChild(document.createTextNode(c.question));
        card.appendChild(ask);
        if (c.right_away) card.appendChild(mapPart('p', 'snowball-right-away', c.right_away));

        panel.appendChild(card);
        panel.scrollTop = 0;
    },

    // --- LEGEND ---

    _renderLegend: function(data) {
        var el = document.getElementById('snowball-legend');
        el.textContent = '';
        var seen = {};
        function item(color, label) {
            if (seen[label]) return;
            seen[label] = true;
            var entry = mapPart('span', 'snowball-legend-item');
            var dot = mapPart('span', 'snowball-dot');
            dot.style.background = color;
            entry.appendChild(dot);
            entry.appendChild(document.createTextNode(' ' + label));
            el.appendChild(entry);
        }
        item('#5a8ffc', 'Finding');
        this._shown(data).forEach(function(c) {
            item(c.color, c.category.charAt(0).toUpperCase() + c.category.slice(1));
        });
    },

    // --- LIST ---

    _renderList: function() {
        var self = this, data = this._data;
        var panel = document.getElementById('snowball-detail');
        var shown = this._shown(data);
        panel.textContent = '';

        if (shown.length) {
            panel.appendChild(mapPart('div', 'snowball-ranked-title', 'Worth asking about'));
            panel.appendChild(mapPart('div', 'snowball-ranked-note', data.about));
        }
        shown.forEach(function(c) {
            var item = mapPart('div', 'snowball-ranked-item');
            item.onclick = function() { self._openDetail(c); };

            var row = mapPart('div', 'snowball-ranked-row');
            row.appendChild(mapPart('button', 'snowball-ranked-label', c.label));
            var why = mapPart('button', 'snowball-why-toggle', 'Why?');
            row.appendChild(why);
            item.appendChild(row);

            // The person's own lines, folded away at first
            var box = mapPart('div', 'snowball-ranked-why', self._count(c) + ' are in your records: '
                + c.evidence.map(function(entry) { return entry.text; }).join('; '));
            box.style.display = 'none';
            item.appendChild(box);
            if (c.right_away) item.appendChild(mapPart('div', 'snowball-right-away', c.right_away));
            why.onclick = function(e) {
                e.stopPropagation();
                var closed = box.style.display === 'none';
                box.style.display = closed ? 'block' : 'none';
                why.textContent = closed ? 'Hide' : 'Why?';
            };
            panel.appendChild(item);
        });
        panel.appendChild(mapPart('div', 'snowball-left-out', data.left_out_text));
        panel.appendChild(mapPart('div', 'emergency-note', data.emergencies));
    },
};
