/* ══════════════════════════════════════════════════════════
   Maps of what belongs together

   The names are ordinary HTML, so they stand in full beside each
   other at any width and text size. Only the lines between them
   are drawn, from where the names have come to stand.
   ══════════════════════════════════════════════════════════ */

function mapPart(tag, className, text) {
    var el = document.createElement(tag);
    if (tag === "button") el.type = "button";
    el.className = className;
    if (text) el.textContent = text;
    return el;
}

/** Where an element stands inside `stage`, in the stage's own pixels. */
function placeInStage(stage, el) {
    var place = { left: 0, top: 0, width: el.offsetWidth, height: el.offsetHeight };
    for (; el && el !== stage; el = el.offsetParent) {
        place.left += el.offsetLeft;
        place.top += el.offsetTop;
    }
    return place;
}

/**
 * Draws one line for each {from, to, className}, two elements inside `stage`:
 * from the right edge of the first to the left edge of the second or, with
 * `downward`, as an arrow from the lower edge to the upper one. Returns the
 * links, each with its line as `path`.
 */
function drawLinks(stage, links, downward) {
    var NS = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "map-lines");
    svg.setAttribute("aria-hidden", "true");
    if (downward) {
        svg.innerHTML = '<defs><marker id="map-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
            + 'markerWidth="8" markerHeight="8" orient="auto"><path d="M0,0L10,5L0,10z"/></marker></defs>';
    }
    stage.insertBefore(svg, stage.firstChild);
    links.forEach(function(link) {
        link.path = document.createElementNS(NS, "path");
        link.path.setAttribute("class", "map-line " + (link.className || ""));
        if (downward) link.path.setAttribute("marker-end", "url(#map-arrow)");
        svg.appendChild(link.path);
    });

    drawToWidth(stage, function() {
        links.forEach(function(link) {
            var a = placeInStage(stage, link.from), b = placeInStage(stage, link.to);
            var x1, y1, x2, y2, half;
            if (downward) {
                x1 = a.left + a.width / 2; y1 = a.top + a.height;
                x2 = b.left + b.width / 2; y2 = b.top - 3;
                half = (y1 + y2) / 2;
                link.path.setAttribute("d", "M" + [x1, y1] + "C" + [x1, half, x2, half, x2, y2]);
            } else {
                x1 = a.left + a.width; y1 = a.top + a.height / 2;
                x2 = b.left; y2 = b.top + b.height / 2;
                half = (x1 + x2) / 2;
                link.path.setAttribute("d", "M" + [x1, y1] + "C" + [half, y1, half, y2, x2, y2]);
            }
        });
    }, true);
    return links;
}

/**
 * Two columns joined by lines. `map` holds
 *   leftTitle, rightTitle
 *   left, right   [{id, name, note, color, size, press}]; with `press` the
 *                 name is a button, and pressing it lights up its lines
 *   links         [{from, to, className}], ids of the left and the right
 *   settle        "left" or "right": the column put in the order that crosses
 *                 the fewest lines; the other one keeps its order
 */
function drawLinkMap(place, map) {
    var stage = mapPart("div", "map-stage");
    var boxes = {}, links;

    // Each name as near as can be to the ones it is joined to.
    function settled(items, end, others, otherEnd) {
        var row = {};
        others.forEach(function(item, i) { row[item.id] = i; });
        function mean(item) {
            var rows = map.links.filter(function(l) { return l[end] === item.id; })
                .map(function(l) { return row[l[otherEnd]]; });
            // Without a line it goes to the end.
            return rows.length ? rows.reduce(function(a, b) { return a + b; }, 0) / rows.length : 1e6;
        }
        return items.slice().sort(function(a, b) { return mean(a) - mean(b); });
    }

    function light(id) {
        links.forEach(function(link, i) {
            var on = map.links[i].from === id || map.links[i].to === id;
            link.path.classList.toggle("is-lit", on);
            link.path.classList.toggle("is-dim", !on);
        });
        Object.keys(boxes).forEach(function(key) {
            var joined = map.links.some(function(l) {
                return (l.from === id && l.to === key) || (l.to === id && l.from === key);
            });
            boxes[key].classList.toggle("is-lit", joined || key === id);
            if (boxes[key].tagName === "BUTTON") {
                boxes[key].setAttribute("aria-pressed", key === id ? "true" : "false");
            }
        });
    }

    function column(side, title, items) {
        var col = mapPart("div", "map-column map-column--" + side);
        col.appendChild(mapPart("div", "map-heading", title));
        items.forEach(function(item) {
            var box = boxes[item.id] = mapPart(item.press ? "button" : "div", "map-item");
            var dot = mapPart("span", "map-dot");
            dot.style.background = item.color;
            dot.style.width = dot.style.height = item.size + "px";
            var words = mapPart("span", "map-words");
            words.appendChild(mapPart("span", "map-name", item.name));
            if (item.note) words.appendChild(mapPart("span", "map-note", item.note));
            box.appendChild(words);
            box.insertBefore(dot, side === "right" ? words : null);
            if (item.press) {
                box.setAttribute("aria-pressed", "false");
                box.addEventListener("click", function() {
                    light(item.id);
                    item.press();
                });
            }
            col.appendChild(box);
        });
        stage.appendChild(col);
    }

    column("left", map.leftTitle, map.settle === "left"
        ? settled(map.left, "from", map.right, "to") : map.left);
    column("right", map.rightTitle, map.settle === "right"
        ? settled(map.right, "to", map.left, "from") : map.right);
    place.appendChild(stage);
    links = drawLinks(stage, map.links.map(function(l) {
        return { from: boxes[l.from], to: boxes[l.to], className: l.className };
    }));
}
