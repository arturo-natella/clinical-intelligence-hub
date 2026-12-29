/* ══════════════════════════════════════════════════════════
   drawToWidth — a chart follows the width of its place

   An SVG chart is drawn for one width. This draws it for the
   width its container has, and again whenever that changes: a
   smaller window, the page list folded, larger text, a page that
   is opened after its chart was made.
   ══════════════════════════════════════════════════════════ */

/**
 * Calls draw(width, height) now and after each change of the width of `el`,
 * with `alsoHeight` of its height too. The next chart in the same container
 * takes over from the one before.
 */
function drawToWidth(el, draw, alsoHeight) {
    if (el._widthWatch) el._widthWatch.disconnect();
    var drawn = "";
    function fit() {
        var width = el.clientWidth, height = el.clientHeight;
        var size = width + (alsoHeight ? "x" + height : "");
        if (!width || size === drawn) return;
        drawn = size;
        draw(width, height);
    }
    fit();
    el._widthWatch = new ResizeObserver(function() { requestAnimationFrame(fit); });
    el._widthWatch.observe(el);
}
