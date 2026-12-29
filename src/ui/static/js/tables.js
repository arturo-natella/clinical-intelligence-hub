/* ══════════════════════════════════════════════════════════
   tidyTable — a table without empty columns, readable at any width

   Called once its rows are filled. A column without a single value
   is hidden. Each cell also gets the name of its column, which
   styles.css shows beside the value where the table is too narrow
   for columns.
   ══════════════════════════════════════════════════════════ */

function tidyTable(table) {
    var heads = Array.from(table.tHead.rows[0].cells);
    // A row of one cell across the table (details, "none found") isn't part of the columns.
    var rows = Array.from(table.tBodies[0].rows).filter(function(row) {
        return row.cells.length === heads.length;
    });
    heads.forEach(function(head, column) {
        var cells = rows.map(function(row) { return row.cells[column]; });
        head.hidden = cells.length > 0 && cells.every(function(cell) {
            return /^[\s\u2014-]*$/.test(cell.textContent);
        });
        cells.forEach(function(cell) {
            cell.hidden = head.hidden;
            cell.setAttribute("data-label", head.textContent);
        });
    });
}
