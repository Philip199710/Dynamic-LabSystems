import statistics
from collections import defaultdict

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone

from catalog.models import FuelType, Instrument, SpecLimit, TestMethod
from labtests.models import prime_spec_limits, SampleTest, TestResult
from samples.models import ChainOfCustodyEntry, Sample
from labs.context import scoped


def _dashboard_context(request):
    status_counts = {row["status"]: row["count"] for row in scoped(Sample.objects, request).values("status").annotate(count=Count("id"))}
    status_display = dict(Sample.STATUS_CHOICES)
    status_summary = [
        {"key": key, "label": label, "count": status_counts.get(key, 0)} for key, label in Sample.STATUS_CHOICES
    ]

    open_tests = (
        scoped(SampleTest.objects, request, "sample__lab").exclude(status=SampleTest.STATUS_COMPLETE)
        .select_related("sample", "test_method", "assigned_to")
        .order_by("due_date")
    )
    overdue_tests = [t for t in open_tests if t.overdue]

    workload = defaultdict(int)
    for t in open_tests:
        name = (t.assigned_to.get_full_name() or t.assigned_to.get_username()) if t.assigned_to else "Unassigned"
        workload[name] += 1
    workload = sorted(workload.items(), key=lambda kv: -kv[1])

    recent_activity = scoped(ChainOfCustodyEntry.objects.select_related("sample", "actor"), request, "sample__lab").order_by("-timestamp")[:15]

    results = list(scoped(
        TestResult.objects.select_related("sample_test__test_method", "sample_test__sample"),
        request, "sample_test__sample__lab",
    ))
    # Evaluate every result against its spec once, from one query of limits
    # (same rule as TestResult.pass_fail, without a query per result).
    limits = {(l.test_method_id, l.fuel_type_id): l for l in SpecLimit.objects.all()}
    for r in results:
        limit = limits.get((r.sample_test.test_method_id, r.sample_test.sample.fuel_type_id))
        r.verdict = limit.evaluate(r.value) if limit else None
    total_results = len(results)
    fail_count = sum(1 for r in results if r.verdict is False)
    pass_count = sum(1 for r in results if r.verdict is True)

    completed = scoped(Sample.objects, request).filter(status=Sample.STATUS_COMPLETE)
    turnaround_days = []
    for s in completed:
        days = (s.updated_at.date() - s.date_received).days
        if days >= 0:
            turnaround_days.append(days)
    avg_turnaround = round(statistics.mean(turnaround_days), 1) if turnaround_days else None

    instruments_due = scoped(Instrument.objects, request).filter(
        calibration_due_date__isnull=False, calibration_due_date__lt=timezone.localdate()
    )

    # ---- Premium dashboard extras -------------------------------------
    from datetime import timedelta

    from accounts.models import ClientProfile
    from reports.models import Certificate

    today = timezone.localdate()
    lab_samples = scoped(Sample.objects, request)

    # Intake over the last 30 days (one bar per day).
    start = today - timedelta(days=29)
    per_day = {
        row["date_received"]: row["n"]
        for row in lab_samples.filter(date_received__gte=start).values("date_received").annotate(n=Count("id"))
    }
    intake = [{"day": start + timedelta(days=i), "n": per_day.get(start + timedelta(days=i), 0)} for i in range(30)]
    peak = max((d["n"] for d in intake), default=0) or 1
    for d in intake:
        d["pct"] = round(d["n"] * 100 / peak)
    intake_total = sum(d["n"] for d in intake)
    spark = " ".join(f"{i * 100 / 29:.1f},{30 - d['n'] * 28 / peak:.1f}" for i, d in enumerate(intake))

    start90 = today - timedelta(days=89)
    per_day90 = {
        row["date_received"]: row["n"]
        for row in lab_samples.filter(date_received__gte=start90).values("date_received").annotate(n=Count("id"))
    }
    intake90 = [
        {"d": (start90 + timedelta(days=i)).isoformat(), "n": per_day90.get(start90 + timedelta(days=i), 0)}
        for i in range(90)
    ]

    month_start = today.replace(day=1)
    prev_month_end = month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)
    same_day_prev = min(today.day, prev_month_end.day)
    this_month = lab_samples.filter(date_received__gte=month_start).count()
    last_month_to_date = lab_samples.filter(
        date_received__gte=prev_month_start, date_received__lte=prev_month_start.replace(day=same_day_prev)
    ).count()
    month_delta = this_month - last_month_to_date

    judged = pass_count + fail_count
    pass_rate = round(pass_count * 100 / judged, 1) if judged else None
    ring = 2 * 3.14159 * 52
    pass_dash = round(ring * (pass_count / judged), 1) if judged else 0

    ready_to_issue = lab_samples.filter(status=Sample.STATUS_COMPLETE, certificate__isnull=True).count()
    awaiting_intake = lab_samples.filter(status=Sample.STATUS_REQUESTED).count()
    pending_clients = scoped(ClientProfile.objects.filter(is_approved=False), request, "client__lab").count()
    certs_month = scoped(Certificate.objects, request, "sample__lab").filter(issued_at__date__gte=month_start).count()

    pipeline_keys = [Sample.STATUS_REQUESTED, Sample.STATUS_RECEIVED, Sample.STATUS_IN_TESTING, Sample.STATUS_COMPLETE]
    pipeline_total = sum(status_counts.get(k, 0) for k in pipeline_keys) or 1
    pipeline = [
        {"key": k, "label": status_display[k], "count": status_counts.get(k, 0),
         "pct": round(status_counts.get(k, 0) * 100 / pipeline_total, 1)}
        for k in pipeline_keys
    ]

    tube_max = max((p["count"] for p in pipeline), default=0) or 1
    for p in pipeline:
        p["fill"] = round(p["count"] * 100 / tube_max) if p["count"] else 0

    products = list(
        lab_samples.values("fuel_type__name").annotate(n=Count("id")).order_by("-n")[:5]
    )
    top_product = products[0]["n"] if products else 1
    for p in products:
        p["pct"] = round(p["n"] * 100 / top_product)

    overdue_by = defaultdict(int)
    for t in overdue_tests:
        overdue_by[(t.assigned_to.get_full_name() or t.assigned_to.get_username()) if t.assigned_to else "Unassigned"] += 1
    workload_detail = {name: {"open": n, "overdue": overdue_by.get(name, 0)} for name, n in workload}
    top_load = workload[0][1] if workload else 1
    workload_rows = [{"name": n, "count": c, "pct": round(c * 100 / top_load)} for n, c in workload[:6]]

    instruments = list(scoped(Instrument.objects, request).order_by("name"))
    for inst in instruments:
        due = inst.calibration_due_date
        if inst.status != Instrument.STATUS_ACTIVE:
            inst.cal_state, inst.cal_text = "off", "Out of service"
        elif due is None:
            inst.cal_state, inst.cal_text = "unknown", "No calibration on file"
        elif due < today:
            inst.cal_state, inst.cal_text = "overdue", f"Overdue since {due:%d %b}"
        elif (due - today).days <= 30:
            inst.cal_state, inst.cal_text = "soon", f"Due {due:%d %b}"
        else:
            inst.cal_state, inst.cal_text = "ok", f"Due {due:%d %b %Y}"

    order = {"overdue": 0, "soon": 1, "unknown": 2, "off": 3, "ok": 4}
    instruments.sort(key=lambda i: (order[i.cal_state], i.name))
    instruments_more = max(0, len(instruments) - 6)
    instruments = instruments[:6]

    # Calibration window: where each instrument's due date sits on a
    # -30 … +90 day scale around today, for the little timeline per row.
    for inst in instruments:
        due = inst.calibration_due_date
        if due is not None and inst.cal_state != "off":
            days = (due - today).days
            inst.cal_days = days
            inst.cal_pos = round((max(-30, min(90, days)) + 30) * 100 / 120, 1)
        else:
            inst.cal_days = None
            inst.cal_pos = None

    viz = _lab_visuals(request, today, results, turnaround_days, lab_samples)

    hour = timezone.localtime().hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    attention = [
        {"label": "Overdue tests", "count": len(overdue_tests), "tone": "red", "href": "#overdue",
         "hint": "Past their due date"},
        {"label": "Ready for certificate", "count": ready_to_issue, "tone": "green",
         "href": reverse("samples:list") + "?status=COMPLETE", "hint": "Complete, COA not issued"},
        {"label": "Calibration overdue", "count": instruments_due.count(), "tone": "amber",
         "href": reverse("catalog:instrument_list"), "hint": "Instruments past due date"},
        {"label": "Requests awaiting intake", "count": awaiting_intake, "tone": "navy",
         "href": reverse("samples:list") + "?status=REQUESTED", "hint": "Booked by clients online"},
        {"label": "Client accounts to approve", "count": pending_clients, "tone": "navy",
         "href": reverse("accounts:pending_clients"), "hint": "Portal sign-ups"},
    ] + _quality_attention(getattr(request, "lab", None), today)

    # Plain-language "what needs doing" line for the header, one phrase per
    # non-zero item, instead of a single mixed total.
    attention_summary = _attention_summary(attention)

    context = {
        "attention_summary": attention_summary,
        "greeting": greeting,
        "intake90": intake90,
        "workload_detail": workload_detail,
        "now": timezone.localtime(),
        "y_ticks": [peak, round(peak / 2), 0] if intake_total else [],
        "dial_ticks": [{"angle": i * 9, "major": i % 5 == 0} for i in range(40)],
        "today": today,
        "intake": intake,
        "intake_total": intake_total,
        "intake_peak": peak if intake_total else 0,
        "spark": spark,
        "this_month": this_month,
        "month_delta": month_delta,
        "pass_rate": pass_rate,
        "ring": round(ring, 1),
        "pass_dash": pass_dash,
        "certs_month": certs_month,
        "pipeline": pipeline,
        "products": products,
        "workload_rows": workload_rows,
        "instruments": instruments,
        "instruments_more": instruments_more,
        "overdue_top": overdue_tests[:8],
        "overdue_more": max(0, len(overdue_tests) - 8),
        "attention": attention,
        "attention_total": sum(a["count"] for a in attention),
        "status_summary": status_summary,
        "total_samples": scoped(Sample.objects, request).count(),
        "open_tests_count": len(list(open_tests)),
        "overdue_tests": overdue_tests,
        "workload": workload,
        "recent_activity": recent_activity,
        "total_results": total_results,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "avg_turnaround": avg_turnaround,
        "instruments_due": instruments_due,
    }
    context.update(viz)
    return context


_SUMMARY_PHRASES = {
    "Overdue tests": ("overdue test", "overdue tests"),
    "Ready for certificate": ("sample ready for its COA", "samples ready for their COA"),
    "Calibration overdue": ("instrument past calibration", "instruments past calibration"),
    "Requests awaiting intake": ("client request to receive", "client requests to receive"),
    "Client accounts to approve": ("client account to approve", "client accounts to approve"),
    "QC out of control": ("QC check out of control", "QC checks out of control"),
    "Problems past due": ("problem past its due date", "problems past their due date"),
    "Expired stock": ("expired stock item", "expired stock items"),
    "Samples to dispose of": ("sample due for disposal", "samples due for disposal"),
}


def _quality_attention(lab, today):
    """Quality items for the dashboard's "Needs attention" list."""
    if not lab:
        return []
    from quality.models import Nonconformity, QCMaterial, QCRun, StockItem

    qc_out = 0
    for m in QCMaterial.objects.filter(lab=lab, active=True):
        last = m.runs.order_by("-run_at").first()
        qc_out += bool(last and last.status == QCRun.STATUS_OUT)
    ncs_overdue = Nonconformity.objects.filter(lab=lab, due_date__lt=today).exclude(status=Nonconformity.STATUS_CLOSED).count()
    stock_expired = StockItem.objects.filter(lab=lab, archived=False, expiry_date__lt=today).count()
    disposal = Sample.objects.filter(lab=lab, retain_until__lte=today).exclude(status=Sample.STATUS_DISPOSED).count()
    return [
        {"label": "QC out of control", "count": qc_out, "tone": "red", "href": reverse("quality:qc_list"),
         "hint": "Stop and fix before reporting"},
        {"label": "Problems past due", "count": ncs_overdue, "tone": "red", "href": reverse("quality:nc_list"),
         "hint": "Corrective actions overdue"},
        {"label": "Expired stock", "count": stock_expired, "tone": "amber", "href": reverse("quality:stock_list") + "?show=expired",
         "hint": "Reagents or standards past expiry"},
        {"label": "Samples to dispose of", "count": disposal, "tone": "navy", "href": reverse("samples:disposal"),
         "hint": "Retention period ended"},
    ]


def _attention_summary(attention):
    out = []
    for a in attention:
        if not a["count"]:
            continue
        one, many = _SUMMARY_PHRASES.get(a["label"], (a["label"].lower(), a["label"].lower()))
        out.append({"text": f"{a['count']} {one if a['count'] == 1 else many}", "tone": a["tone"], "href": a["href"]})
    return out


def _lab_visuals(request, today, results, turnaround_days, lab_samples):
    """Data for the technical charts: QC control chart, turnaround
    distribution, results by method, bench activity map and the
    telemetry strip. Everything comes from the lab's own records."""
    import math
    from datetime import timedelta

    local_day = lambda r: timezone.localtime(r.entered_at).date()  # noqa: E731

    # ---- Weekly QC control chart (p-chart of the pass rate) ----------
    this_monday = today - timedelta(days=today.weekday())
    weeks = []
    for i in range(11, -1, -1):
        start = this_monday - timedelta(weeks=i)
        weeks.append({"start": start, "n": 0, "pass": 0})
    first_start = weeks[0]["start"]
    for r in results:
        verdict = r.verdict
        if verdict is None:
            continue
        d = local_day(r)
        if d < first_start:
            continue
        idx = min(11, (d - first_start).days // 7)
        weeks[idx]["n"] += 1
        weeks[idx]["pass"] += 1 if verdict else 0
    # Trim leading empty weeks, but always keep at least 6 on the axis.
    while len(weeks) > 6 and weeks[0]["n"] == 0:
        weeks.pop(0)
    judged_n = sum(w["n"] for w in weeks)
    qc = None
    if judged_n:
        pbar = sum(w["pass"] for w in weeks) / judged_n
        lows = []
        for w in weeks:
            if w["n"]:
                w["p"] = w["pass"] * 100 / w["n"]
                sigma = math.sqrt(pbar * (1 - pbar) / w["n"]) * 100
                w["ucl"] = min(100.0, pbar * 100 + 3 * sigma)
                w["lcl"] = max(0.0, pbar * 100 - 3 * sigma)
                w["out"] = w["p"] < w["lcl"] - 1e-9 or w["p"] > w["ucl"] + 1e-9
                lows += [w["p"], w["lcl"]]
        y_min = max(0, math.floor((min(lows) - 2) / 10) * 10) if lows else 0
        y_min = min(y_min, 80)
        W, H, PADL, PADR, PADT, PADB = 600, 220, 40, 14, 12, 26
        span = len(weeks) - 1 or 1

        def X(i):
            return round(PADL + i * (W - PADL - PADR) / span, 1)

        def Y(v):
            return round(PADT + (100 - v) * (H - PADT - PADB) / (100 - y_min), 1)

        pts, ucl_pts, lcl_pts = [], [], []
        for i, w in enumerate(weeks):
            w["x"] = X(i)
            w["label"] = w["start"].strftime("%d %b")
            if w["n"]:
                w["y"] = Y(w["p"])
                w["p"] = round(w["p"], 1)
                pts.append(f"{w['x']},{w['y']}")
                ucl_pts.append(f"{w['x']},{Y(w['ucl'])}")
                lcl_pts.append(f"{w['x']},{Y(w['lcl'])}")
                w["ucl"] = round(w["ucl"], 1)
                w["lcl"] = round(w["lcl"], 1)
        band = " ".join(ucl_pts + list(reversed(lcl_pts)))
        grid = [{"v": v, "y": Y(v)} for v in range(int(y_min), 101, 10 if 100 - y_min <= 50 else 20)]
        qc = {
            "weeks": weeks, "line": " ".join(pts), "ucl": " ".join(ucl_pts), "lcl": " ".join(lcl_pts),
            "band": band, "center": round(pbar * 100, 1), "center_y": Y(pbar * 100), "grid": grid,
            "w": W, "h": H, "left": PADL, "right": W - PADR, "bottom": H - PADB,
            "signals": sum(1 for w in weeks if w.get("out")), "n": judged_n,
        }

    # ---- Turnaround distribution --------------------------------------
    bins = [(0, 2, "0–2"), (3, 5, "3–5"), (6, 9, "6–9"), (10, 14, "10–14"), (15, 21, "15–21"), (22, 10_000, "22+")]
    tat_bins = [{"label": lab, "n": sum(1 for d in turnaround_days if lo <= d <= hi)} for lo, hi, lab in bins]
    tat_peak = max((b["n"] for b in tat_bins), default=0) or 1
    for b in tat_bins:
        b["pct"] = round(b["n"] * 100 / tat_peak)
    tat_sorted = sorted(turnaround_days)

    def pct_rank(q):
        if not tat_sorted:
            return None
        k = max(0, math.ceil(q * len(tat_sorted)) - 1)
        return tat_sorted[k]

    tat = {
        "bins": tat_bins, "n": len(tat_sorted), "median": pct_rank(0.5), "p90": pct_rank(0.9),
        "fastest": tat_sorted[0] if tat_sorted else None, "slowest": tat_sorted[-1] if tat_sorted else None,
    }

    # ---- Results by test method (pass / out of spec / no spec) --------
    by_method = defaultdict(lambda: {"pass": 0, "fail": 0, "none": 0, "code": "", "std": ""})
    for r in results:
        m = r.sample_test.test_method
        row = by_method[m.name]
        row["code"], row["std"] = m.code, m.standard_reference
        v = r.verdict
        row["pass" if v is True else "fail" if v is False else "none"] += 1
    methods = sorted(
        ({"name": k, **v, "total": v["pass"] + v["fail"] + v["none"]} for k, v in by_method.items()),
        key=lambda m: (-m["fail"], -m["total"]),
    )[:7]
    method_max = max((m["total"] for m in methods), default=0) or 1
    for m in methods:
        m["w_pass"] = round(m["pass"] * 100 / method_max, 1)
        m["w_fail"] = round(m["fail"] * 100 / method_max, 1)
        m["w_none"] = round(m["none"] * 100 / method_max, 1)
        judged = m["pass"] + m["fail"]
        m["fail_rate"] = round(m["fail"] * 100 / judged) if judged else None

    # ---- Bench activity map: results entered per day, 12 weeks --------
    grid_start = this_monday - timedelta(weeks=11)
    per_day = defaultdict(int)
    for r in results:
        d = local_day(r)
        if d >= grid_start:
            per_day[d] += 1
    heat_peak = max(per_day.values(), default=0)
    heat_cols = []
    for c in range(12):
        col = []
        for row in range(7):
            d = grid_start + timedelta(weeks=c, days=row)
            n = per_day.get(d, 0)
            level = 0 if not n else min(4, 1 + int(3 * n / heat_peak)) if heat_peak else 0
            col.append({"d": d, "n": n, "level": level, "future": d > today})
        heat_cols.append({"label": (grid_start + timedelta(weeks=c)).strftime("%d %b") if c % 3 == 0 else "", "days": col})
    heat_total = sum(per_day.values())
    busiest = max(per_day.items(), key=lambda kv: kv[1]) if per_day else None

    # ---- Telemetry strip ---------------------------------------------
    instruments_all = list(scoped(Instrument.objects, request))
    online = sum(1 for i in instruments_all if i.status == Instrument.STATUS_ACTIVE)
    since = timezone.now() - timedelta(hours=24)
    telemetry = [
        {"k": "In system", "v": lab_samples.exclude(status=Sample.STATUS_COMPLETE).count(), "u": "samples"},
        {"k": "Results 24h", "v": sum(1 for r in results if r.entered_at >= since), "u": "entries"},
        {"k": "Instruments", "v": f"{online}/{len(instruments_all)}", "u": "online"},
        {"k": "Methods", "v": TestMethod.objects.filter(active=True).count(), "u": "active"},
    ]

    return {
        "qc": qc, "tat": tat, "methods_qc": methods, "heat_cols": heat_cols, "heat_total": heat_total,
        "heat_busiest": busiest, "telemetry": telemetry,
        "weekday_labels": ["Mon", "", "Wed", "", "Fri", "", "Sun"],
    }


def _hero_trends(request, c):
    """Small series for the charts on the four hero cards (all real data)."""
    from datetime import timedelta

    today = timezone.localdate()
    monday = today - timedelta(days=today.weekday())
    # When the open tests are due, week by week: five past weeks, this week,
    # four weeks ahead. Weeks before this one are overdue.
    open_due = scoped(SampleTest.objects, request, "sample__lab").exclude(status=SampleTest.STATUS_COMPLETE).values_list("due_date", flat=True)
    weeks = []
    for k in range(-5, 5):
        start = monday + timedelta(weeks=k)
        n = sum(1 for d in open_due if d and start <= d < start + timedelta(days=7))
        weeks.append({"label": start.strftime("%d %b"), "n": n, "late": k < 0, "now": k == 0})
    no_date = sum(1 for d in open_due if not d)
    qc = c.get("qc") or {}
    return {
        "intake": [d["n"] for d in c["intake"]],
        "due": weeks,
        "due_none": no_date,
        "pass": [{"label": w["label"], "p": w.get("p")} for w in qc.get("weeks", []) if w.get("n")],
        "tat": [{"label": b["label"], "n": b["n"]} for b in c["tat"]["bins"]],
    }


@login_required
def home(request):
    context = _dashboard_context(request)
    context["dash_json"] = {
        "intake": context["intake90"],
        "workload": context["workload_detail"],
        "hero": _hero_trends(request, context),
    }
    template = "dashboard/home.html"  # the alternative "analyzer console" design (?look=b) was retired
    return render(request, template, context)


@login_required
def live(request):
    """Small JSON snapshot the dashboard polls to stay current without reloading."""
    from django.http import JsonResponse

    c = _dashboard_context(request)
    return JsonResponse({
        "updated": c["now"].strftime("%H:%M"),
        "readouts": {
            "this_month": c["this_month"],
            "open_tests": c["open_tests_count"],
            "overdue": len(c["overdue_tests"]),
            "pass_rate": c["pass_rate"],
            "avg_turnaround": c["avg_turnaround"],
        },
        "alerts": {a["label"]: a["count"] for a in c["attention"]},
        "attention_total": c["attention_total"],
        "summary": [x["text"] for x in c["attention_summary"]],
        "today": c["intake"][-1]["n"],
    })


@login_required
def analytics_index(request):
    methods = TestMethod.objects.filter(active=True).order_by("name")
    method_counts = {
        row["sample_test__test_method"]: row["n"]
        for row in scoped(TestResult.objects, request, "sample_test__sample__lab").values("sample_test__test_method").annotate(n=Count("id"))
    }

    # Last-N values per method (chronological) for the index-page sparkline,
    # plus a pass-rate so the list surfaces which methods need attention
    # without opening each one.
    method_ids = [m.id for m in methods if method_counts.get(m.id, 0)]
    results_by_method = defaultdict(list)
    recent_results = (
        scoped(TestResult.objects, request, "sample_test__sample__lab").filter(sample_test__test_method_id__in=method_ids)
        .select_related("sample_test__sample")
        .order_by("entered_at")
    )
    recent_results = list(recent_results)
    prime_spec_limits(r.sample_test for r in recent_results)
    for r in recent_results:
        results_by_method[r.sample_test.test_method_id].append(r)

    for m in methods:
        rows = results_by_method.get(m.id, [])
        m.result_count = len(rows)
        m.sparkline = [r.value for r in rows[-12:]]
        pass_n = sum(1 for r in rows if r.pass_fail is True)
        fail_n = sum(1 for r in rows if r.pass_fail is False)
        graded = pass_n + fail_n
        m.pass_rate = round(100 * pass_n / graded) if graded else None
        m.fail_count = fail_n
        m.last_verdict = rows[-1].pass_fail if rows else None

    return render(request, "dashboard/analytics_index.html", {"methods": methods})


@login_required
def analytics_trend(request, method_id):
    method = get_object_or_404(TestMethod, pk=method_id)
    all_spec_limits = list(method.spec_limits.select_related("fuel_type").all())

    # A TestMethod can be shared across fuel types with very different
    # acceptance ranges (e.g. Density at 15C spans ~500-1010 kg/m3 across
    # LPG through residual fuel oil) — pooling every result into one
    # mean/stdev/control-chart regardless of fuel type mixes populations
    # that aren't comparable. Trend by fuel type instead, defaulting to
    # whichever fuel type actually has the most results on file.
    fuel_result_counts = {
        row["sample_test__sample__fuel_type"]: row["n"]
        for row in scoped(TestResult.objects, request, "sample_test__sample__lab").filter(sample_test__test_method=method)
        .values("sample_test__sample__fuel_type")
        .annotate(n=Count("id"))
    }
    fuel_types_with_data = list(FuelType.objects.filter(id__in=fuel_result_counts.keys()).order_by("name"))

    selected_fuel = None
    fuel_code = request.GET.get("fuel")
    if fuel_code:
        selected_fuel = next((f for f in fuel_types_with_data if f.code == fuel_code), None)
    if selected_fuel is None and fuel_types_with_data:
        selected_fuel = max(fuel_types_with_data, key=lambda f: fuel_result_counts.get(f.id, 0))

    results_qs = scoped(TestResult.objects, request, "sample_test__sample__lab").filter(sample_test__test_method=method)
    if selected_fuel is not None:
        results_qs = results_qs.filter(sample_test__sample__fuel_type=selected_fuel)
    results = list(results_qs.select_related("sample_test__sample").order_by("entered_at"))
    prime_spec_limits(r.sample_test for r in results)

    points = []
    values = []
    for r in results:
        values.append(r.value)
        points.append(
            {
                "label": r.sample_test.sample.sample_id,
                "date": timezone.localtime(r.entered_at).strftime("%Y-%m-%d"),
                "value": r.value,
                "pass_fail": r.pass_fail,
            }
        )

    mean = round(statistics.mean(values), 4) if values else None
    stdev = round(statistics.pstdev(values), 4) if len(values) > 1 else 0

    spec = None
    if selected_fuel is not None:
        spec = SpecLimit.objects.filter(test_method=method, fuel_type=selected_fuel).first()

    context = {
        "method": method,
        "points": points,
        "mean": mean,
        "stdev": stdev,
        "ucl2": round(mean + 2 * stdev, 4) if mean is not None else None,
        "lcl2": round(mean - 2 * stdev, 4) if mean is not None else None,
        "ucl3": round(mean + 3 * stdev, 4) if mean is not None else None,
        "lcl3": round(mean - 3 * stdev, 4) if mean is not None else None,
        "spec_min": spec.min_value if spec else None,
        "spec_max": spec.max_value if spec else None,
        "fuel_types": all_spec_limits,
        "fuel_types_with_data": fuel_types_with_data,
        "selected_fuel": selected_fuel,
        "pass_count": sum(1 for p in points if p["pass_fail"] is True),
        "fail_count": sum(1 for p in points if p["pass_fail"] is False),
    }
    return render(request, "dashboard/analytics_trend.html", context)
