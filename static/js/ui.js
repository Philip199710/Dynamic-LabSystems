/* Small page helpers shared by every staff page. */
(function () {
  // Buttons that show/hide a panel: <button data-toggle="panel-id" aria-expanded>
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-toggle]");
    if (btn) {
      var panel = document.getElementById(btn.getAttribute("data-toggle"));
      if (panel) {
        var open = panel.hidden;
        panel.hidden = !open;
        btn.setAttribute("aria-expanded", open ? "true" : "false");
        if (open) { var f = panel.querySelector("select, input:not([type=hidden])"); if (f) f.focus(); }
      }
    }
    // Close an open "More" menu when clicking elsewhere.
    document.querySelectorAll("details.more-menu[open]").forEach(function (d) {
      if (!d.contains(e.target)) d.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") document.querySelectorAll("details.more-menu[open]").forEach(function (d) { d.removeAttribute("open"); });
  });

  // Forms marked data-enter-next: Enter moves to the next box instead of submitting early.
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey) return;
    var el = e.target, form = el.form;
    if (!form || !form.hasAttribute("data-enter-next") || el.tagName !== "INPUT" || el.type === "checkbox") return;
    var items = Array.prototype.filter.call(form.elements, function (x) {
      return !x.disabled && x.type !== "hidden" && x.offsetParent !== null && /^(INPUT|SELECT|TEXTAREA)$/.test(x.tagName);
    });
    var i = items.indexOf(el);
    if (i > -1 && i < items.length - 1) { e.preventDefault(); items[i + 1].focus(); }
  });

  // Phone layout: each data table row becomes a small card. The column name is copied
  // onto every cell so it can be shown as a label (CSS does the rest below 640px).
  function headRow(t) {
    if (t.tHead && t.tHead.rows.length) return t.tHead.rows[t.tHead.rows.length - 1];
    var first = t.rows[0];
    if (first && first.querySelector("th") && !first.querySelector("td")) return first;
    return null;
  }
  function labelTable(t) {
    var head = headRow(t); if (!head) return;
    var labels = [];
    Array.prototype.forEach.call(head.cells, function (th) {
      var txt = (th.innerText || th.textContent).replace(/\s+/g, " ").trim();
      for (var k = 0; k < (th.colSpan || 1); k++) labels.push(k ? "" : txt);
    });
    head.classList.add("stack-head");
    Array.prototype.forEach.call(t.rows, function (tr) {
      if (tr === head || tr.parentNode === t.tHead) return;
      var i = 0;
      Array.prototype.forEach.call(tr.cells, function (td) {
        var span = td.colSpan || 1;
        if (!td.hasAttribute("data-label")) td.setAttribute("data-label", span > 1 ? "" : (labels[i] || ""));
        if (!td.querySelector(":scope > .tdv")) {
          var wrap = document.createElement("div"); wrap.className = "tdv";
          while (td.firstChild) wrap.appendChild(td.firstChild);
          td.appendChild(wrap);
        }
        i += span;
      });
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("main table"), function (t) {
    if (t.closest(".no-stack") || t.matches(".kv, .kv-table, .tr-grid, .vf-kv, .no-stack")) return;
    var head = headRow(t);
    if (!head || head.cells.length < 3 || t.querySelector("tbody th[scope=row]")) return;
    labelTable(t);
    t.classList.add("stack");
    Array.prototype.forEach.call(t.tBodies, function (body) {
      if (window.MutationObserver) new MutationObserver(function () { labelTable(t); }).observe(body, { childList: true });
    });
  });
})();
