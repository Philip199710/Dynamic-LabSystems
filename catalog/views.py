from django.contrib import messages
from labtests.models import prime_spec_limits
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from labs.context import scoped
from django.utils import timezone

from .forms import CalibrationRecordForm
from .models import Instrument


@login_required
def instrument_list(request):
    instruments = list(scoped(Instrument.objects.prefetch_related("test_methods"), request).order_by("name"))
    order = {"overdue": 0, "none": 1, "soon": 2, "out": 3, "ok": 4}
    instruments.sort(key=lambda i: (order[i.calibration_state], i.name.lower()))
    counts = {k: sum(1 for i in instruments if i.calibration_state == k) for k in order}
    return render(request, "catalog/instrument_list.html", {"instruments": instruments, "counts": counts})


@login_required
def instrument_detail(request, pk):
    instrument = get_object_or_404(scoped(Instrument.objects, request), pk=pk)
    records = instrument.calibration_records.select_related("performed_by").all()

    from quality.forms import MaintenanceForm

    mform = MaintenanceForm(initial={"performed_at": timezone.localdate()}, prefix="mt")
    if request.method == "POST" and "maintenance" in request.POST:
        if not request.user.has_perm("catalog.add_maintenancerecord"):
            messages.error(request, "You don't have permission to log maintenance.")
            return redirect("catalog:instrument_detail", pk=pk)
        mform = MaintenanceForm(request.POST, prefix="mt")
        if mform.is_valid():
            rec = mform.save(commit=False)
            rec.instrument, rec.recorded_by = instrument, request.user
            rec.save()
            if rec.out_of_service and instrument.status != Instrument.STATUS_OUT_OF_SERVICE:
                messages.warning(request, f"{rec.get_kind_display()} logged. {instrument.name} was marked unusable for this "
                                          "period: review results entered with it, and log a problem if any are affected.")
            else:
                messages.success(request, f"{rec.get_kind_display()} logged for {instrument.name}.")
            return redirect("catalog:instrument_detail", pk=pk)
        form = CalibrationRecordForm(initial={"performed_at": timezone.localdate()})
    elif request.method == "POST":
        if not request.user.has_perm("catalog.add_calibrationrecord"):
            messages.error(request, "You don't have permission to record a calibration.")
            return redirect("catalog:instrument_detail", pk=pk)
        form = CalibrationRecordForm(request.POST)
        if form.is_valid():
            record = form.save(commit=False)
            record.instrument = instrument
            record.performed_by = request.user
            record.save()
            messages.success(
                request,
                f"Calibration recorded for {instrument.name}"
                + (f" — next due {record.next_due_date}." if record.next_due_date else "."),
            )
            return redirect("catalog:instrument_detail", pk=pk)
        messages.error(request, "Could not record calibration — check the form.")
    else:
        form = CalibrationRecordForm(initial={"performed_at": timezone.localdate()})

    results_using = list(instrument.test_results.select_related(
        "sample_test__sample", "sample_test__test_method"
    ).order_by("-entered_at")[:20])
    prime_spec_limits(r.sample_test for r in results_using)

    return render(
        request,
        "catalog/instrument_detail.html",
        {
            "instrument": instrument,
            "records": records,
            "form": form,
            "results_using": results_using,
            "results_count": instrument.test_results.count(),
            "mform": mform,
            "maintenance": instrument.maintenance_records.select_related("recorded_by")[:30],
        },
    )



# ---------------------------------------------------------------- calibration certificates

def _point_rows(record):
    """Check points with numbers written to the precision they were entered with."""
    def dec(x):
        t = f"{x:.6f}".rstrip("0").rstrip(".")
        return len(t.split(".")[1]) if "." in t else 0

    def fmt(x, d):
        return f"{x:.{d}f}"

    rows = list(record.points.all())
    for p in rows:
        d = max(dec(p.reference_value), dec(p.measured_value))
        p.ref_display, p.measured_display = fmt(p.reference_value, d), fmt(p.measured_value, d)
        p.error_display = f"{p.error:+.{d}f}"
        p.tol_display = fmt(abs(p.tolerance), max(d, dec(p.tolerance))) if p.tolerance is not None else ""
    return rows


def _calibration_or_404(request, pk):
    from .models import CalibrationRecord

    return get_object_or_404(scoped(CalibrationRecord.objects.select_related("instrument", "performed_by", "issued_by"),
                                    request, "instrument__lab"), pk=pk)


def _point_initial(instrument):
    method = instrument.test_methods.order_by("pk").first()
    return [{"quantity": instrument.instrument_type or (method.name if method else ""),
             "unit": method.unit if method else ""}]


@login_required
def calibration_new(request, pk):
    """Record an in-house calibration with its check points (saved as a draft certificate)."""
    from .forms import InHouseCalibrationForm, calibration_point_formset
    from .models import CalibrationRecord

    instrument = get_object_or_404(scoped(Instrument.objects, request), pk=pk)
    if not request.user.has_perm("catalog.add_calibrationrecord"):
        messages.error(request, "Recording a calibration requires Lab Manager or QA access.")
        return redirect("catalog:instrument_detail", pk=pk)
    Points = calibration_point_formset(extra=5)
    record = CalibrationRecord(instrument=instrument, kind=CalibrationRecord.KIND_IN_HOUSE)
    if request.method == "POST":
        form = InHouseCalibrationForm(request.POST, instance=record)
        points = Points(request.POST, instance=record, prefix="pt")
        if form.is_valid() and points.is_valid():
            if not any(f.has_changed() and not f.cleaned_data.get("DELETE") for f in points.forms):
                messages.error(request, "Enter at least one check point: the reference value and what the instrument read.")
            else:
                record = form.save(commit=False)
                record.performed_by = request.user
                record.save()
                points.instance = record
                saved = points.save(commit=False)
                for i, p in enumerate(saved):
                    p.order = i
                    p.save()
                messages.success(request, "Calibration saved as a draft. Check it, then issue the certificate.")
                return redirect("catalog:calibration_detail", pk=record.pk)
    else:
        form = InHouseCalibrationForm(instance=record, initial={"performed_at": timezone.localdate()})
        points = Points(instance=record, prefix="pt", initial=_point_initial(instrument) * 5)
    return render(request, "catalog/calibration_form.html",
                  {"instrument": instrument, "form": form, "points": points, "record": None})


@login_required
def calibration_edit(request, pk):
    from .forms import InHouseCalibrationForm, calibration_point_formset

    record = _calibration_or_404(request, pk)
    if record.is_issued or not request.user.has_perm("catalog.add_calibrationrecord"):
        messages.error(request, "An issued calibration certificate can't be changed.")
        return redirect("catalog:calibration_detail", pk=pk)
    Points = calibration_point_formset(extra=2)
    if request.method == "POST":
        form = InHouseCalibrationForm(request.POST, instance=record)
        points = Points(request.POST, instance=record, prefix="pt")
        if form.is_valid() and points.is_valid():
            form.save()
            saved = points.save(commit=False)
            for obj in points.deleted_objects:
                obj.delete()
            start = record.points.count()
            for i, p in enumerate(saved):
                if p.pk is None:
                    p.order = start + i
                p.save()
            messages.success(request, "Calibration updated.")
            return redirect("catalog:calibration_detail", pk=pk)
    else:
        form = InHouseCalibrationForm(instance=record)
        points = Points(instance=record, prefix="pt")
    return render(request, "catalog/calibration_form.html",
                  {"instrument": record.instrument, "form": form, "points": points, "record": record})


@login_required
def calibration_detail(request, pk):
    record = _calibration_or_404(request, pk)
    rows = _point_rows(record)
    return render(request, "catalog/calibration_detail.html", {
        "record": record, "instrument": record.instrument, "points": rows,
        "failed": sum(1 for p in rows if p.passed is False),
        "can_issue": request.user.has_perm("catalog.add_calibrationrecord"),
    })


@login_required
def calibration_issue(request, pk):
    record = _calibration_or_404(request, pk)
    if request.method != "POST" or not request.user.has_perm("catalog.add_calibrationrecord"):
        return redirect("catalog:calibration_detail", pk=pk)
    if record.is_issued:
        messages.info(request, f"Certificate {record.certificate_number} was already issued.")
    elif not record.points.exists():
        messages.error(request, "Add at least one check point before issuing the certificate.")
    elif not record.reference_standard.strip():
        messages.error(request, "State the reference standards used before issuing the certificate.")
    else:
        record.issue(request.user)
        if record.outcome is False:
            messages.warning(request, f"Certificate {record.certificate_number} issued: the instrument FAILED calibration. "
                                      "Mark it out of service until it is fixed and calibrated again.")
        else:
            messages.success(request, f"Calibration certificate {record.certificate_number} issued.")
    return redirect("catalog:calibration_detail", pk=pk)


@login_required
def calibration_pdf(request, pk):
    from django.conf import settings
    from django.http import HttpResponse

    from reports.views import letterhead_context, render_pdf

    record = _calibration_or_404(request, pk)
    instrument = record.instrument
    rows = _point_rows(record)
    who = lambda u: (u.get_full_name() or u.get_username()) if u else ""
    ctx = letterhead_context(instrument.lab)
    ctx.update(record=record, instrument=instrument, points=rows,
               failed=sum(1 for p in rows if p.passed is False),
               performer=who(record.performed_by), issuer=who(record.issued_by),
               standards=", ".join(sorted({m.standard_reference for m in instrument.test_methods.all()})),
               draft_watermark=str(settings.BASE_DIR / "static" / "img" / "coa-draft-watermark.png"))
    pdf = render_pdf("catalog/calibration_pdf.html", ctx)
    if pdf is None:
        return HttpResponse("Error generating PDF", status=500)
    name = record.certificate_number or f"DRAFT-calibration-{instrument.pk}-{record.pk}"
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{name}.pdf"'
    return response
