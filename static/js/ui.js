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
})();
