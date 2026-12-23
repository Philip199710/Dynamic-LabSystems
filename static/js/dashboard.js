// Dynamic LabSystems — dashboard interactions.
// Everything here is an enhancement: the page is complete without JavaScript.
(function () {
  "use strict";
  var root = document.querySelector(".lx");
  if (!root) return;
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var dataEl = document.getElementById("lx-data");
  var data = dataEl ? JSON.parse(dataEl.textContent) : { intake: [], workload: {} };
  var script = document.querySelector("script[data-live]");
  var liveUrl = script ? script.getAttribute("data-live") : null;

  /* ---------- Tooltip ---------- */
  var tip = document.getElementById("lx-tip");
  function showTip(el, html) {
    if (!tip) return;
    tip.innerHTML = html;
    tip.hidden = false;
    var r = el.getBoundingClientRect();
    var t = tip.getBoundingClientRect();
    var x = r.left + r.width / 2 - t.width / 2;
    x = Math.max(8, Math.min(x, window.innerWidth - t.width - 8));
    var y = r.top - t.height - 10;
    if (y < 8) y = r.bottom + 10;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }
  function hideTip() { if (tip) tip.hidden = true; }
  function esc(s) { var d = document.createElement("div"); d.textContent = s; return d.innerHTML; }
  function bindTip(el, getHtml) {
    el.addEventListener("mouseenter", function () { showTip(el, getHtml()); });
    el.addEventListener("focus", function () { showTip(el, getHtml()); });
    el.addEventListener("mouseleave", hideTip);
    el.addEventListener("blur", hideTip);
  }
  root.querySelectorAll("[data-tip]").forEach(function (el) {
    bindTip(el, function () { return esc(el.getAttribute("data-tip")); });
  });
  root.querySelectorAll("[data-worker]").forEach(function (el) {
    var name = el.getAttribute("data-worker");
    var w = data.workload[name] || { open: 0, overdue: 0 };
    bindTip(el, function () {
      return "<strong>" + esc(name) + "</strong><br>" + w.open + " open test" + (w.open === 1 ? "" : "s") +
        " · <span class='" + (w.overdue ? "tip-red" : "") + "'>" + w.overdue + " overdue</span>";
    });
  });
  window.addEventListener("scroll", hideTip, { passive: true });

  /* ---------- Hero card trend charts (split hero) ---------- */
  (function () {
    var h = data.hero; if (!h) return;
    var NS = "http://www.w3.org/2000/svg";
    function el(tag, a, p) { var e = document.createElementNS(NS, tag); for (var k in a) e.setAttribute(k, a[k]); p.appendChild(e); return e; }
    function tipOn(node, text) { bindTip(node, function () { return esc(text); }); }
    function line(svg, vals, labels, fmt, color) {
      var pts = vals.filter(function (v) { return v !== null && v !== undefined; });
      if (pts.length < 2) { svg.classList.add("is-empty"); return; }
      var lo = Math.min.apply(null, pts), hi = Math.max.apply(null, pts), span = (hi - lo) || 1, n = vals.length;
      var X = function (i) { return n > 1 ? i * 116 / (n - 1) + 2 : 60; }, Y = function (v) { return 50 - (v - lo) * 42 / span; };
      var xy = []; vals.forEach(function (v, i) { if (v !== null && v !== undefined) xy.push([X(i), Y(v), v, labels[i]]); });
      el("polygon", { points: xy[0][0] + ",54 " + xy.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" ") + " " + xy[xy.length - 1][0] + ",54", class: "sp-area" }, svg);
      el("polyline", { points: xy.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" "), class: "sp-line" }, svg);
      var last = xy[xy.length - 1]; el("circle", { cx: last[0], cy: last[1], r: 3, class: "sp-dot" }, svg);
      xy.forEach(function (p) { var hit = el("rect", { x: p[0] - 116 / (2 * Math.max(1, n - 1)), y: 0, width: 116 / Math.max(1, n - 1), height: 56, class: "sp-hit" }, svg); tipOn(hit, p[3] + ": " + fmt(p[2])); });
    }
    function bars(svg, items, fmt, red) {
      var max = Math.max.apply(null, items.map(function (b) { return b.n; })) || 1, n = items.length, w = 120 / n;
      if (!items.some(function (b) { return b.n; })) { svg.classList.add("is-empty"); }
      items.forEach(function (b, i) {
        var hgt = b.n ? Math.max(3, b.n * 48 / max) : 1.5;
        var r = el("rect", { x: i * w + 1.5, y: 54 - hgt, width: w - 3, height: hgt, rx: 1.5, class: "sp-bar" + (red && red(b) ? " is-red" : "") + (b.now ? " is-now" : "") }, svg);
        var hit = el("rect", { x: i * w, y: 0, width: w, height: 56, class: "sp-hit" }, svg); tipOn(hit, fmt(b));
      });
    }
    var q = function (k) { return root.querySelector('[data-chart="' + k + '"]'); };
    var days = data.intake.slice(-30);
    if (q("intake")) line(q("intake"), h.intake, days.map(function (d) { var p = d.d.split("-"); return +p[2] + " " + ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][+p[1] - 1]; }), function (v) { return v + " sample" + (v === 1 ? "" : "s"); });
    if (q("due")) bars(q("due"), h.due, function (b) { return "Week of " + b.label + ": " + b.n + " test" + (b.n === 1 ? "" : "s") + (b.late && b.n ? " (overdue)" : b.now ? " (this week)" : ""); }, function (b) { return b.late; });
    if (q("pass")) line(q("pass"), h.pass.map(function (w) { return w.p; }), h.pass.map(function (w) { return "Week of " + w.label; }), function (v) { return v + "% passed"; });
    if (q("tat")) bars(q("tat"), h.tat, function (b) { return b.n + " sample" + (b.n === 1 ? "" : "s") + " took " + b.label + " days"; });
  })();

  /* ---------- Count-up readouts ---------- */
  function fmt(v, dec) { return dec ? v.toFixed(dec) : String(Math.round(v)); }
  function animateTo(el, to) {
    var dec = parseInt(el.getAttribute("data-decimals") || "0", 10);
    var from = parseFloat(el.getAttribute("data-shown") || "0");
    el.setAttribute("data-shown", to);
    if (reduce || from === to) { el.textContent = fmt(to, dec); return; }
    var start = null, dur = 650;
    function step(ts) {
      if (!start) start = ts;
      var p = Math.min(1, (ts - start) / dur);
      var e = 1 - Math.pow(1 - p, 3);
      el.textContent = fmt(from + (to - from) * e, dec);
      if (p < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }
  root.querySelectorAll(".lx-val").forEach(function (el) {
    el.setAttribute("data-shown", "0");
    animateTo(el, parseFloat(el.getAttribute("data-value")));
  });

  /* ---------- Intake chart with range switch ---------- */
  var bars = document.getElementById("lx-bars");
  var yaxis = document.getElementById("lx-yaxis");
  var xaxis = document.getElementById("lx-xaxis");
  var stats = document.getElementById("lx-intake-stats");
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  function parseDay(s) { var p = s.split("-"); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function short(d) { return d.getDate() + " " + MONTHS[d.getMonth()]; }

  function renderIntake(days) {
    if (!bars || !data.intake.length) return;
    var series = data.intake.slice(-days);
    var peak = Math.max.apply(null, series.map(function (d) { return d.n; })) || 1;
    var total = series.reduce(function (a, d) { return a + d.n; }, 0);
    bars.innerHTML = "";
    bars.style.gap = days > 30 ? "1px" : days > 7 ? "3px" : "10px";
    series.forEach(function (d, i) {
      var day = parseDay(d.d);
      var b = document.createElement("div");
      b.className = "lx-bar" + (i === series.length - 1 ? " is-today" : "");
      b.tabIndex = i === series.length - 1 ? 0 : -1;
      b.setAttribute("role", "img");
      b.setAttribute("aria-label", DAYS[day.getDay()] + " " + short(day) + ": " + d.n + " samples");
      var s = document.createElement("span");
      s.style.height = d.n ? (d.n * 100 / peak) + "%" : "1px";
      if (!reduce) { s.style.transform = "scaleY(0)"; s.style.transitionDelay = (i * (300 / series.length)) + "ms"; }
      b.appendChild(s);
      bindTip(b, function () {
        return "<strong>" + DAYS[day.getDay()] + " " + short(day) + "</strong><br>" + d.n + " sample" + (d.n === 1 ? "" : "s") + " received";
      });
      b.addEventListener("keydown", function (e) {
        var next = e.key === "ArrowRight" ? b.nextElementSibling : e.key === "ArrowLeft" ? b.previousElementSibling : null;
        if (next) { e.preventDefault(); b.tabIndex = -1; next.tabIndex = 0; next.focus(); }
      });
      bars.appendChild(b);
    });
    // 7-day moving average drawn over the bars, like a smoothed signal trace.
    var all = data.intake, offset = all.length - series.length, pts = [];
    series.forEach(function (d, i) {
      var j = offset + i, from = Math.max(0, j - 6), sum = 0;
      for (var k = from; k <= j; k++) sum += all[k].n;
      var avg = sum / (j - from + 1);
      pts.push(((i + 0.5) * 100 / series.length).toFixed(2) + "," + (100 - avg * 100 / peak).toFixed(2));
    });
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "lx-avg");
    svg.setAttribute("viewBox", "0 0 100 100");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    ["line"].forEach(function (cls) {
      var pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      pl.setAttribute("points", pts.join(" "));
      pl.setAttribute("class", cls);
      svg.appendChild(pl);
    });
    bars.appendChild(svg);
    if (!reduce) requestAnimationFrame(function () {
      requestAnimationFrame(function () { bars.querySelectorAll(".lx-bar span").forEach(function (s) { s.style.transform = ""; }); });
    });
    bars.setAttribute("role", "group");
    bars.setAttribute("aria-label", "Samples received per day over the last " + days + " days, " + total + " in total");
    if (yaxis) yaxis.innerHTML = "<span>" + peak + "</span><span>" + Math.round(peak / 2) + "</span><span>0</span>";
    if (xaxis) {
      var first = parseDay(series[0].d), mid = parseDay(series[Math.floor(series.length / 2)].d);
      xaxis.innerHTML = "<span>" + short(first) + "</span><span>" + short(mid) + "</span><span>Today</span>";
    }
    if (stats) {
      stats.querySelector('[data-stat="total"]').textContent = total;
      stats.querySelector('[data-stat="avg"]').textContent = (total / days).toFixed(1);
      stats.querySelector('[data-stat="peak"]').textContent = peak;
      stats.querySelector('[data-stat="today"]').textContent = series[series.length - 1].n;
    }
  }
  document.querySelectorAll("[data-range]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.querySelectorAll("[data-range]").forEach(function (b) { b.setAttribute("aria-pressed", b === btn ? "true" : "false"); });
      renderIntake(parseInt(btn.getAttribute("data-range"), 10));
      try { localStorage.setItem("lx-range", btn.getAttribute("data-range")); } catch (e) {}
    });
  });
  var savedRange = null;
  try { savedRange = localStorage.getItem("lx-range"); } catch (e) {}
  var startBtn = document.querySelector('[data-range="' + (savedRange || "30") + '"]');
  if (startBtn) startBtn.click(); else renderIntake(30);

  /* ---------- Lab clock (lab's local time, ticking) ---------- */
  var clock = document.getElementById("lx-clock");
  if (clock) {
    var skew = parseInt(clock.getAttribute("data-epoch"), 10) * 1000 - Date.now();
    var tz = parseInt(clock.getAttribute("data-tz-offset"), 10) * 1000;
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    var tick = function () {
      var t = new Date(Date.now() + skew + tz);
      clock.textContent = pad(t.getUTCHours()) + ":" + pad(t.getUTCMinutes()) + ":" + pad(t.getUTCSeconds());
    };
    tick();
    setInterval(tick, 1000);
  }

  /* ---------- Instrument filter ---------- */
  var instClear = document.getElementById("lx-inst-clear");
  document.querySelectorAll("[data-inst]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var mode = btn.getAttribute("data-inst");
      document.querySelectorAll("[data-inst]").forEach(function (b) { b.setAttribute("aria-pressed", b === btn ? "true" : "false"); });
      var shown = 0;
      root.querySelectorAll(".lx-rack li[data-cal]").forEach(function (li) {
        var st = li.getAttribute("data-cal");
        var show = mode === "all" || st === "overdue" || st === "soon" || st === "unknown";
        li.hidden = !show;
        if (show) shown++;
      });
      if (instClear) instClear.hidden = shown > 0;
    });
  });

  /* ---------- Overdue table: filter and sort ---------- */
  var filter = document.getElementById("lx-filter");
  var table = root.querySelector(".lx-table tbody");
  var none = document.getElementById("lx-filter-none");
  if (filter && table) {
    filter.addEventListener("input", function () {
      var q = filter.value.trim().toLowerCase(), shown = 0;
      table.querySelectorAll("tr").forEach(function (tr) {
        var hit = !q || tr.textContent.toLowerCase().indexOf(q) !== -1;
        tr.hidden = !hit;
        if (hit) shown++;
      });
      if (none) none.hidden = shown > 0;
    });
  }
  var sortBtn = document.getElementById("lx-sort-due");
  if (sortBtn && table) {
    var asc = true;
    sortBtn.addEventListener("click", function () {
      asc = !asc;
      var rows = Array.prototype.slice.call(table.querySelectorAll("tr"));
      rows.sort(function (a, b) { var x = a.getAttribute("data-due"), y = b.getAttribute("data-due"); return asc ? (x < y ? -1 : 1) : (x < y ? 1 : -1); });
      rows.forEach(function (r) { table.appendChild(r); });
      sortBtn.setAttribute("aria-label", "Sort by due date, " + (asc ? "oldest first" : "newest first"));
    });
  }

  /* ---------- Live refresh ---------- */
  if (!liveUrl) return;
  var updated = document.getElementById("lx-updated");
  var attnLine = document.getElementById("lx-attn-line");
  function flash(el) { if (reduce) return; el.classList.remove("lx-flash"); void el.offsetWidth; el.classList.add("lx-flash"); }
  function refresh() {
    if (document.hidden) return;
    fetch(liveUrl, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        root.classList.remove("is-stale");
        if (updated) updated.textContent = d.updated;
        root.querySelectorAll(".lx-val").forEach(function (el) {
          var v = d.readouts[el.getAttribute("data-key")];
          if (v === null || v === undefined) return;
          if (parseFloat(el.getAttribute("data-shown")) !== v) { animateTo(el, v); flash(el.closest(".lx-readout") || el); }
        });
        root.querySelectorAll("[data-alert]").forEach(function (el) {
          var v = d.alerts[el.getAttribute("data-alert")];
          if (v === undefined || String(v) === el.textContent) return;
          el.textContent = v;
          var row = el.closest(".lx-alert");
          if (row) { row.classList.toggle("is-clear", !v); flash(row); }
        });
        if (attnLine && attnLine.getAttribute("data-mode") === "list") {
          var chips = attnLine.querySelectorAll(".lxa-chip");
          var now = (d.summary || []).join("|"), was = Array.prototype.map.call(chips, function (c) { return c.textContent; }).join("|");
          if (now !== was && d.summary) {
            if (!d.summary.length) attnLine.innerHTML = '<span class="lxa-allclear">Nothing waiting. All work is on schedule.</span>';
            else if (chips.length === d.summary.length) chips.forEach(function (c, i) { c.textContent = d.summary[i]; });
            flash(attnLine);
          }
        } else if (attnLine) attnLine.innerHTML = d.attention_total
          ? "<strong>" + d.attention_total + " item" + (d.attention_total === 1 ? "" : "s") + "</strong> need" + (d.attention_total === 1 ? "s" : "") + " attention"
          : "all systems normal";
      })
      .catch(function () { root.classList.add("is-stale"); });
  }
  setInterval(refresh, 60000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
})();
