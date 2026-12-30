"""Quality pages: QC checks, problems & corrective actions, staff training,
stock, test packages, lab settings and the monthly report."""

import statistics
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalog.models import Instrument, MaintenanceRecord, TestMethod, TestPackage

from .forms import (CompetenceForm, LabSettingsForm, NonconformityForm, QCMaterialForm, QCRunForm, StockItemForm,
                    StockUseForm, TestPackageForm, lab_staff)
from .models import Competence, Nonconformity, QCMaterial, QCRun, StockItem, StockMovement


def _lab(request):
    lab = getattr(request, "lab", None)
    if not lab:
        raise PermissionDenied("No lab selected.")
    return lab


def _need(request, perm):
    if not request.user.has_perm(perm):
        raise PermissionDenied


def can_manage(user):
    return user.has_perm("quality.change_qcmaterial")


# ------------------------------------------------------------------ hub

@login_required
def hub(request):
    lab = _lab(request)
    today = timezone.localdate()
    materials = list(QCMaterial.objects.filter(lab=lab, active=True).select_related("test_method"))
    qc_out = [m for m in materials if (r := m.last_run) and r.status == QCRun.STATUS_OUT]
    qc_due = [m for m in materials if m.run_due]
    ncs = Nonconformity.objects.filter(lab=lab).exclude(status=Nonconformity.STATUS_CLOSED)
    stock = [s for s in StockItem.objects.filter(lab=lab, archived=False) if s.state != "ok"]
    from samples.models import Sample

    disposal_due = Sample.objects.filter(lab=lab, retain_until__lte=today).exclude(status=Sample.STATUS_DISPOSED).count()
    maint_due = MaintenanceRecord.objects.filter(instrument__lab=lab, next_due_date__lte=today + timedelta(days=14))
    maint_due = [m for m in maint_due if m == m.instrument.maintenance_records.filter(kind=m.kind).first()]
    reviews_due = Competence.objects.filter(lab=lab, status=Competence.STATUS_AUTHORISED, review_due__lte=today).count()
    return render(request, "quality/hub.html", {
        "lab": lab, "materials": materials, "qc_out": qc_out, "qc_due": qc_due,
        "nc_open": ncs.count(), "nc_overdue": sum(1 for n in ncs if n.overdue), "stock_alerts": stock,
        "disposal_due": disposal_due, "maint_due": maint_due, "reviews_due": reviews_due,
        "packages": TestPackage.objects.filter(Q(lab=lab) | Q(lab__isnull=True), active=True).count(),
        "can_manage": can_manage(request.user),
    })


# ------------------------------------------------------------------- QC

def _qc_chart(material, runs):
    """Geometry for a simple control chart (SVG, 640x220)."""
    runs = list(reversed(runs[:30]))
    if not runs:
        return None
    t, s = material.target, material.sd
    lo = min([t - 3.6 * s] + [r.value for r in runs])
    hi = max([t + 3.6 * s] + [r.value for r in runs])
    W, H, L, R, T, B = 640, 220, 84, 12, 10, 14
    def y(v):
        return T + (hi - v) / (hi - lo) * (H - T - B) if hi > lo else H / 2
    n = len(runs)
    def x(i):
        return L + (i * (W - L - R) / (n - 1) if n > 1 else (W - L - R) / 2)
    lines = [(t, "target", f"Target {t:g}")]  # labels sit in the left margin
    for k, cls in ((2, "warn"), (3, "action")):
        lines += [(t + k * s, cls, f"+{k} SD"), (t - k * s, cls, f"\u2212{k} SD")]
    return {
        "w": W, "h": H, "left": L, "right": W - R,
        "lines": [{"y": round(y(v), 1), "cls": c, "label": lab} for v, c, lab in lines],
        "points": [{"x": round(x(i), 1), "y": round(y(r.value), 1), "status": r.status.lower(), "value": r.value,
                    "when": timezone.localtime(r.run_at).strftime("%d %b %H:%M")} for i, r in enumerate(runs)],
        "path": " ".join(f"{round(x(i), 1)},{round(y(r.value), 1)}" for i, r in enumerate(runs)),
    }


@login_required
def qc_list(request):
    lab = _lab(request)
    materials = QCMaterial.objects.filter(lab=lab).select_related("test_method").order_by("-active", "test_method__name")
    return render(request, "quality/qc_list.html", {"materials": materials, "can_manage": can_manage(request.user)})


@login_required
def qc_edit(request, pk=None):
    lab = _lab(request)
    _need(request, "quality.add_qcmaterial" if pk is None else "quality.change_qcmaterial")
    material = get_object_or_404(QCMaterial, pk=pk, lab=lab) if pk else None
    form = QCMaterialForm(request.POST or None, instance=material, lab=lab)
    if request.method == "POST" and form.is_valid():
        m = form.save(commit=False)
        m.lab = lab
        m.save()
        messages.success(request, f"QC check sample \u201c{m.name}\u201d saved.")
        return redirect("quality:qc_detail", pk=m.pk)
    return render(request, "quality/form.html", {
        "form": form, "title": "Edit QC check sample" if material else "New QC check sample",
        "intro": "A sample with a known value that you test regularly to prove the method is working.",
        "back": "quality:qc_list",
    })


@login_required
def qc_detail(request, pk):
    lab = _lab(request)
    material = get_object_or_404(QCMaterial.objects.select_related("test_method"), pk=pk, lab=lab)
    form = QCRunForm(request.POST or None, material=material, initial={"run_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M")})
    if request.method == "POST":
        _need(request, "quality.add_qcrun")
        if form.is_valid():
            run = form.save(commit=False)
            run.material, run.entered_by = material, request.user
            run.save()
            if run.status == QCRun.STATUS_OUT:
                messages.error(request, f"Out of control: {run.rule}. Stop reporting {material.test_method.name} "
                                        "results until the cause is found. Log it under Problems.")
            elif run.status == QCRun.STATUS_WARN:
                messages.warning(request, f"Warning: {run.rule}. Results can be reported; watch the next run.")
            else:
                messages.success(request, "QC run recorded: in control.")
            return redirect("quality:qc_detail", pk=pk)
    runs = list(material.runs.select_related("entered_by", "instrument")[:60])
    values = [r.value for r in runs[:20]]
    stats = {
        "n": len(values), "mean": statistics.mean(values) if values else None,
        "sd": statistics.stdev(values) if len(values) > 1 else None,
    }
    return render(request, "quality/qc_detail.html", {
        "m": material, "runs": runs, "form": form, "chart": _qc_chart(material, runs), "stats": stats,
        "limits": material.limits(), "can_manage": can_manage(request.user),
    })


# -------------------------------------------------------- problems / CAPA

@login_required
def nc_list(request):
    lab = _lab(request)
    show = request.GET.get("show", "open")
    ncs = Nonconformity.objects.filter(lab=lab).select_related("owner", "sample")
    if show == "open":
        ncs = ncs.exclude(status=Nonconformity.STATUS_CLOSED)
    elif show == "closed":
        ncs = ncs.filter(status=Nonconformity.STATUS_CLOSED)
    counts = Nonconformity.objects.filter(lab=lab).aggregate(
        open=Count("id", filter=~Q(status=Nonconformity.STATUS_CLOSED)),
        closed=Count("id", filter=Q(status=Nonconformity.STATUS_CLOSED)), all=Count("id"),
    )
    return render(request, "quality/nc_list.html", {"ncs": ncs, "show": show, "counts": counts})


@login_required
def nc_edit(request, pk=None):
    lab = _lab(request)
    nc = get_object_or_404(Nonconformity, pk=pk, lab=lab) if pk else None
    if nc is None:
        _need(request, "quality.add_nonconformity")
    elif not request.user.has_perm("quality.change_nonconformity") and nc.raised_by_id != request.user.id:
        raise PermissionDenied
    initial = {}
    if nc is None:
        for key in ("sample", "instrument", "kind", "title"):
            if request.GET.get(key):
                initial[key] = request.GET[key]
    form = NonconformityForm(request.POST or None, instance=nc, lab=lab, initial=initial)
    if not request.user.has_perm("quality.change_nonconformity"):
        # Analysts raise problems; closing them is for Lab Manager / QA.
        form.fields["status"].choices = [c for c in form.fields["status"].choices if c[0] != Nonconformity.STATUS_CLOSED]
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.lab = lab
        if obj.pk is None:
            obj.raised_by = request.user
        if obj.status == Nonconformity.STATUS_CLOSED and not obj.closed_at:
            obj.closed_at, obj.closed_by = timezone.now(), request.user
        elif obj.status != Nonconformity.STATUS_CLOSED:
            obj.closed_at, obj.closed_by = None, None
        obj.save()
        if obj.sample_id:
            obj.sample.log(request.user, f"Problem logged: {obj.number}", notes=obj.title)
        messages.success(request, f"{obj.number} saved.")
        return redirect("quality:nc_list")
    return render(request, "quality/nc_form.html", {"form": form, "nc": nc})


# ------------------------------------------------------- staff training

@login_required
def training(request):
    lab = _lab(request)
    staff = list(lab_staff(lab))
    methods = list(TestMethod.objects.filter(active=True, instruments__lab=lab).distinct().order_by("name")) or \
        list(TestMethod.objects.filter(active=True).order_by("name"))
    comps = {(c.user_id, c.test_method_id): c for c in Competence.objects.filter(lab=lab)}
    grid = [{"user": u, "cells": [{"method": m, "c": comps.get((u.pk, m.pk))} for m in methods]} for u in staff]
    return render(request, "quality/training.html", {
        "lab": lab, "methods": methods, "grid": grid, "can_manage": request.user.has_perm("quality.change_competence"),
        "today": timezone.localdate(),
    })


@login_required
def training_edit(request, user_id, method_id):
    lab = _lab(request)
    _need(request, "quality.change_competence")
    person = get_object_or_404(get_user_model(), pk=user_id, lab_membership__lab=lab)
    method = get_object_or_404(TestMethod, pk=method_id)
    comp = Competence.objects.filter(user=person, test_method=method).first() or Competence(lab=lab, user=person, test_method=method)
    form = CompetenceForm(request.POST or None, instance=comp)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        if c.status == Competence.STATUS_AUTHORISED and (not c.authorised_on or "status" in form.changed_data):
            c.authorised_on, c.authorised_by = timezone.localdate(), request.user
            if not c.review_due:
                c.review_due = timezone.localdate() + timedelta(days=365)
        c.save()
        messages.success(request, f"{person.get_full_name() or person.username}: {method.name} \u2192 {c.get_status_display()}.")
        return redirect("quality:training")
    return render(request, "quality/form.html", {
        "form": form, "title": f"{person.get_full_name() or person.username} \u00b7 {method.name}",
        "intro": "Authorised staff may report this test. Record the training and the evidence (witnessed runs, "
                 "proficiency results). Authorising sets a review in 12 months unless you choose a date.",
        "back": "quality:training",
    })


# ------------------------------------------------------------- stock

@login_required
def stock_list(request):
    lab = _lab(request)
    show = request.GET.get("show", "")
    items = list(StockItem.objects.filter(lab=lab, archived=(show == "archived")))
    if show in ("expired", "expiring", "low"):
        items = [i for i in items if i.state == show]
    counts = {k: 0 for k in ("expired", "expiring", "low")}
    for i in StockItem.objects.filter(lab=lab, archived=False):
        if i.state in counts:
            counts[i.state] += 1
    return render(request, "quality/stock_list.html", {
        "items": items, "show": show, "counts": counts, "can_manage": request.user.has_perm("quality.change_stockitem"),
    })


@login_required
def stock_edit(request, pk=None):
    lab = _lab(request)
    _need(request, "quality.add_stockitem" if pk is None else "quality.change_stockitem")
    item = get_object_or_404(StockItem, pk=pk, lab=lab) if pk else None
    form = StockItemForm(request.POST or None, instance=item, initial={"received_on": timezone.localdate()} if not item else None)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.lab = lab
        obj.save()
        if item is None and obj.quantity:
            StockMovement.objects.create(item=obj, change=obj.quantity, reason="Received (opening stock)", by=request.user)
        messages.success(request, f"{obj.name} saved.")
        return redirect("quality:stock_detail", pk=obj.pk)
    return render(request, "quality/form.html", {
        "form": form, "title": f"Edit {item.name}" if item else "Add a stock item", "back": "quality:stock_list",
        "intro": "Reagents, reference materials, calibration standards, solvents and consumables. "
                 "You'll be warned 30 days before expiry and when the quantity reaches the reorder level.",
    })


@login_required
def stock_detail(request, pk):
    lab = _lab(request)
    item = get_object_or_404(StockItem, pk=pk, lab=lab)
    form = StockUseForm(request.POST or None)
    if request.method == "POST":
        _need(request, "quality.add_stockmovement")
        if form.is_valid():
            d = form.cleaned_data
            change = {"use": -d["amount"], "receive": d["amount"], "adjust": d["amount"] - item.quantity}[d["action"]]
            if d["action"] == "use" and d["amount"] > item.quantity:
                form.add_error("amount", f"Only {item.quantity:g} {item.unit} left.")
            else:
                item.quantity += change
                item.save(update_fields=["quantity"])
                StockMovement.objects.create(item=item, change=change, by=request.user,
                                             reason=d["reason"] or dict(form.ACTIONS)[d["action"]])
                messages.success(request, f"{item.name}: {item.quantity:g} {item.unit} now in stock.")
                return redirect("quality:stock_detail", pk=pk)
    return render(request, "quality/stock_detail.html", {
        "item": item, "form": form, "moves": item.movements.select_related("by")[:50],
        "can_manage": request.user.has_perm("quality.change_stockitem"),
    })


# ------------------------------------------------------- test packages

@login_required
def packages(request):
    lab = _lab(request)
    pkgs = TestPackage.objects.filter(Q(lab=lab) | Q(lab__isnull=True)).prefetch_related("methods").select_related("fuel_type")
    return render(request, "quality/packages.html", {"packages": pkgs, "can_manage": request.user.has_perm("catalog.change_testpackage")})


@login_required
def package_edit(request, pk=None):
    lab = _lab(request)
    _need(request, "catalog.add_testpackage" if pk is None else "catalog.change_testpackage")
    pkg = get_object_or_404(TestPackage, pk=pk, lab=lab) if pk else None
    form = TestPackageForm(request.POST or None, instance=pkg)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.lab = lab
        obj.save()
        form.save_m2m()
        messages.success(request, f"Package \u201c{obj.name}\u201d saved with {obj.methods.count()} tests.")
        return redirect("quality:packages")
    return render(request, "quality/form.html", {
        "form": form, "title": f"Edit {pkg.name}" if pkg else "New test package", "back": "quality:packages",
        "intro": "A set of tests you often assign together, for example a full product specification. "
                 "On a sample, choose the package to assign all of its tests in one go.",
    })


# -------------------------------------------------------- lab settings

@login_required
def lab_settings(request):
    lab = _lab(request)
    if not (request.user.has_perm("quality.change_competence") or request.user.is_superuser):
        raise PermissionDenied
    form = LabSettingsForm(request.POST or None, request.FILES or None, instance=lab)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Lab settings saved. New certificates use them straight away.")
        return redirect("quality:settings")
    return render(request, "quality/settings.html", {"form": form, "lab": lab})


# ------------------------------------------------------ monthly report

def _month_bounds(value):
    today = timezone.localdate()
    try:
        y, m = (int(p) for p in (value or "").split("-"))
        start = date(y, m, 1)
    except ValueError:
        start = today.replace(day=1)
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, end


def month_figures(lab, start, end):
    from labtests.models import SampleTest, TestResult, prime_spec_limits
    from reports.models import Certificate
    from samples.models import Sample

    samples = Sample.objects.filter(lab=lab)
    received = samples.filter(date_received__gte=start, date_received__lt=end)
    certs = Certificate.objects.filter(sample__lab=lab, issued_at__date__gte=start, issued_at__date__lt=end).select_related("sample")
    turnaround = sorted(max(0, (timezone.localtime(c.issued_at).date() - c.sample.date_received).days) for c in certs)
    results = list(TestResult.objects.filter(sample_test__sample__lab=lab, entered_at__date__gte=start, entered_at__date__lt=end)
                   .select_related("sample_test__sample", "sample_test__test_method"))
    prime_spec_limits(r.sample_test for r in results)
    verdicts = [r.pass_fail for r in results]
    by_test = {}
    for r in results:
        name = r.sample_test.test_method.name
        row = by_test.setdefault(name, {"name": name, "n": 0, "out": 0})
        row["n"] += 1
        row["out"] += r.pass_fail is False
    by_fuel = list(received.values("fuel_type__name").annotate(n=Count("id")).order_by("-n"))
    qc_runs = QCRun.objects.filter(material__lab=lab, run_at__date__gte=start, run_at__date__lt=end)
    ncs_raised = Nonconformity.objects.filter(lab=lab, raised_at__date__gte=start, raised_at__date__lt=end)
    ncs_closed = Nonconformity.objects.filter(lab=lab, closed_at__date__gte=start, closed_at__date__lt=end)
    open_tests = SampleTest.objects.filter(sample__lab=lab).exclude(status=SampleTest.STATUS_COMPLETE)
    p90 = turnaround[max(0, int(round(0.9 * len(turnaround))) - 1)] if turnaround else None
    return {
        "received": received.count(),
        "certificates": certs.count(),
        "results": len(results),
        "out_of_spec": sum(1 for v in verdicts if v is False),
        "graded": sum(1 for v in verdicts if v is not None),
        "tat_median": statistics.median(turnaround) if turnaround else None,
        "tat_p90": p90,
        "top_tests": sorted(by_test.values(), key=lambda r: -r["n"])[:8],
        "by_fuel": by_fuel,
        "qc_runs": qc_runs.count(),
        "qc_out": qc_runs.filter(status=QCRun.STATUS_OUT).count(),
        "qc_warn": qc_runs.filter(status=QCRun.STATUS_WARN).count(),
        "nc_raised": ncs_raised.count(),
        "nc_closed": ncs_closed.count(),
        "nc_open_now": Nonconformity.objects.filter(lab=lab).exclude(status=Nonconformity.STATUS_CLOSED).count(),
        "complaints": ncs_raised.filter(kind=Nonconformity.KIND_COMPLAINT).count(),
        "calibrations": Instrument.objects.filter(lab=lab, calibration_records__performed_at__gte=start,
                                                  calibration_records__performed_at__lt=end).distinct().count(),
        "cal_overdue_now": Instrument.objects.filter(lab=lab, status=Instrument.STATUS_ACTIVE,
                                                     calibration_due_date__lt=timezone.localdate()).count(),
        "maintenance": MaintenanceRecord.objects.filter(instrument__lab=lab, performed_at__gte=start, performed_at__lt=end).count(),
        "open_tests_now": open_tests.count(),
        "disposed": samples.filter(status=Sample.STATUS_DISPOSED, updated_at__date__gte=start, updated_at__date__lt=end).count(),
    }


@login_required
def monthly_report(request):
    """Weekly or monthly report for the signed-in lab (?period=week|month)."""
    from . import periodic

    lab = _lab(request)
    kind = periodic.WEEK if request.GET.get("period") == periodic.WEEK else periodic.MONTH
    value = request.GET.get(kind) or (request.GET.get("month") if kind == periodic.MONTH else None)
    b = periodic.bounds(kind, value) if value or kind == periodic.MONTH else periodic.previous_complete(kind)
    ctx = periodic.lab_report(lab, b)
    ctx.update({"choices": periodic.choices(kind), "kind": kind})
    return render(request, "quality/monthly_report.html", ctx)


@login_required
def report_pdf(request):
    from django.http import HttpResponse

    from . import periodic

    lab = _lab(request)
    kind = periodic.WEEK if request.GET.get("period") == periodic.WEEK else periodic.MONTH
    b = periodic.bounds(kind, request.GET.get(kind))
    data = periodic.lab_pdf(lab, b)
    if not data:
        messages.error(request, "The PDF could not be made. Please try again.")
        return redirect(f"{request.path.rsplit('pdf/', 1)[0]}?period={kind}&{kind}={b['value']}")
    resp = HttpResponse(data, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{periodic._filename(lab.code.lower(), b)}"'
    return resp