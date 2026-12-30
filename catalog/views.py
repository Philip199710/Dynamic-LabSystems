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
            "calibration_addon": calibration_allowed(request.user, instrument.lab),
            "can_record_inhouse": calibration_allowed(request.user, instrument.lab)
            and (request.user.has_perm("catalog.add_calibrationrecord") or _is_admin(request.user)),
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
        have = [x for x in (p.reference_value, p.measured_value) if x is not None]
        d = max([dec(x) for x in have] + [0])
        p.ref_display = fmt(p.reference_value, d) if p.reference_value is not None else ""
        p.measured_display = fmt(p.measured_value, d) if p.measured_value is not None else ""
        p.error_display = f"{p.error:+.{d}f}" if p.complete else ""
        tol_d = max(d, dec(p.tolerance)) if p.tolerance is not None else 0
        p.tol_display = fmt(abs(p.tolerance), tol_d) if p.tolerance is not None else ""
    return rows


def _is_admin(user):
    from accounts.roles import is_dynamic_admin

    return is_dynamic_admin(user)


def calibration_allowed(user, lab):
    """In-house calibration is a paid add-on per lab. Dynamic APAC administrators can
    always use it; a lab's own staff only when the lab has the add-on."""
    if _is_admin(user):
        return True
    return bool(lab and lab.calibration_addon)


ADDON_MESSAGE = ("In-house calibration certificates are an add-on that isn't included in your lab's licence. "
                 "Contact Dynamic APAC to add it.")


def _addon_refused(request, instrument, record=None):
    if record is not None and record.kind != "IN_HOUSE":
        return None  # an outside company's calibration is part of the basic licence
    if calibration_allowed(request.user, instrument.lab):
        return None
    messages.info(request, ADDON_MESSAGE)
    return redirect("catalog:instrument_detail", pk=instrument.pk)


def _calibration_or_404(request, pk):
    from .models import CalibrationRecord

    return get_object_or_404(scoped(CalibrationRecord.objects.select_related("instrument", "performed_by", "issued_by"),
                                    request, "instrument__lab"), pk=pk)


def _point_initial(instrument):
    """Rows to pre-fill: the suggested plan for this kind of instrument, then spare rows."""
    from .calibration_plans import plan_for

    method = instrument.test_methods.order_by("pk").first()
    spare = {"quantity": instrument.instrument_type or (method.name if method else ""),
             "unit": method.unit if method else ""}
    plan = plan_for(instrument)
    rows = []
    for point in (plan["points"] if plan else []):
        q, u, t = point[:3]
        row = {"quantity": q, "unit": u, "tolerance": t}
        if len(point) > 3 and point[3] is not None:
            row["reference_value"] = point[3]  # textbook / nominal reference value
        rows.append(row)
    return rows + [spare] * max(1, 5 - len(rows))


@login_required
def calibration_new(request, pk):
    """Record an in-house calibration with its check points (saved as a draft certificate)."""
    from .forms import InHouseCalibrationForm, calibration_point_formset
    from .models import CalibrationRecord

    instrument = get_object_or_404(scoped(Instrument.objects, request), pk=pk)
    refused = _addon_refused(request, instrument)
    if refused:
        return refused
    if not request.user.has_perm("catalog.add_calibrationrecord") and not _is_admin(request.user):
        messages.error(request, "Recording a calibration requires Lab Manager or QA access.")
        return redirect("catalog:instrument_detail", pk=pk)
    from .calibration_plans import plan_for

    initial_rows = _point_initial(instrument)
    Points = calibration_point_formset(extra=len(initial_rows))
    record = CalibrationRecord(instrument=instrument, kind=CalibrationRecord.KIND_IN_HOUSE)
    if request.method == "POST":
        form = InHouseCalibrationForm(request.POST, instance=record)
        points = Points(request.POST, instance=record, prefix="pt")
        if form.is_valid() and points.is_valid():
            if not any(f.has_changed() and not f.cleaned_data.get("DELETE") for f in points.forms):
                messages.error(request, "Enter at least one check point.")
            else:
                record = form.save(commit=False)
                record.save()
                points.instance = record
                saved = points.save(commit=False)
                for i, p in enumerate(saved):
                    p.order = i
                    p.save()
                # Whoever enters the readings carried out the calibration. A draft prepared
                # in advance (no readings yet) gets its person when the readings are entered.
                if not record.awaiting_readings:
                    record.performed_by = request.user
                    record.save(update_fields=["performed_by"])
                if record.awaiting_readings:
                    messages.success(request, "Calibration saved as a draft. Enter the readings for each point "
                                              "(Edit), then issue the certificate.")
                elif _is_admin(request.user):
                    messages.success(request, "Calibration saved as a draft. Check it, then issue the certificate.")
                else:
                    messages.success(request, "Calibration saved as a draft. A Dynamic APAC administrator will issue the certificate.")
                return redirect("catalog:calibration_detail", pk=record.pk)
    else:
        today = timezone.localdate()
        plan = plan_for(instrument)
        try:
            due = today.replace(year=today.year + 1)
        except ValueError:  # 29 February
            due = today.replace(year=today.year + 1, day=28)
        form = InHouseCalibrationForm(instance=record, initial={
            "performed_at": today, "next_due_date": due, "procedure": plan["procedure"] if plan else ""})
        points = Points(instance=record, prefix="pt", initial=initial_rows)
    return render(request, "catalog/calibration_form.html",
                  {"instrument": instrument, "form": form, "points": points, "record": None})


@login_required
def calibration_edit(request, pk):
    from .forms import InHouseCalibrationForm, calibration_point_formset

    record = _calibration_or_404(request, pk)
    refused = _addon_refused(request, record.instrument, record)
    if refused:
        return refused
    admin = _is_admin(request.user)
    if record.is_issued and not admin:
        messages.error(request, "An issued calibration certificate can only be changed by a Dynamic APAC administrator.")
        return redirect("catalog:calibration_detail", pk=pk)
    if not (request.user.has_perm("catalog.add_calibrationrecord") or admin):
        messages.error(request, "Changing a calibration requires Lab Manager or QA access.")
        return redirect("catalog:calibration_detail", pk=pk)
    Points = calibration_point_formset(extra=0 if record.is_issued else 2)
    amend_reason = (request.POST.get("amend_reason") or "").strip()
    if request.method == "POST":
        form = InHouseCalibrationForm(request.POST, instance=record)
        points = Points(request.POST, instance=record, prefix="pt")
        if record.is_issued and not amend_reason:
            form.add_error(None, "Give the reason for changing this issued certificate. It is printed on the "
                                 "amended certificate and kept in the record.")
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
            if record.performed_by_id is None and record.points.exists() and not record.awaiting_readings:
                record.performed_by = request.user
                record.save(update_fields=["performed_by"])
            if record.is_issued:
                record.amend(request.user, amend_reason)
                messages.success(request, f"Certificate {record.certificate_number} amended (revision {record.revision}). "
                                          "Download it again and send the new copy to anyone who had the old one.")
            else:
                messages.success(request, "Calibration updated.")
            return redirect("catalog:calibration_detail", pk=pk)
    else:
        form = InHouseCalibrationForm(instance=record)
        points = Points(instance=record, prefix="pt")
    return render(request, "catalog/calibration_form.html",
                  {"instrument": record.instrument, "form": form, "points": points, "record": record,
                   "amend_reason": amend_reason})


@login_required
def calibration_delete(request, pk):
    """Delete a calibration. Issued certificates: administrators only, with a reason; the number is kept as withdrawn."""
    record = _calibration_or_404(request, pk)
    admin = _is_admin(request.user)
    allowed = admin if record.is_issued else (admin or request.user.has_perm("catalog.add_calibrationrecord"))
    if not allowed:
        messages.error(request, "Only a Dynamic APAC administrator can delete an issued calibration certificate."
                       if record.is_issued else "Deleting a calibration requires Lab Manager or QA access.")
        return redirect("catalog:calibration_detail", pk=pk)
    reason = (request.POST.get("reason") or "").strip()
    error = ""
    if request.method == "POST":
        if record.is_issued and not reason:
            error = "Give the reason for deleting this certificate."
        elif record.is_issued and request.POST.get("confirm_number", "").strip().upper() != record.certificate_number:
            error = f"Type the certificate number {record.certificate_number} to confirm."
        else:
            instrument, number = record.instrument, record.certificate_number
            record.delete_certificate(request.user, reason or "Draft deleted")
            messages.success(request, f"Certificate {number} deleted. Anyone scanning its QR code is told it was withdrawn."
                             if number else "Calibration draft deleted.")
            return redirect("catalog:instrument_detail", pk=instrument.pk)
    return render(request, "catalog/calibration_delete.html",
                  {"record": record, "instrument": record.instrument, "reason": reason, "error": error})


@login_required
def calibration_detail(request, pk):
    record = _calibration_or_404(request, pk)
    refused = _addon_refused(request, record.instrument, record)
    if refused:
        return refused
    rows = _point_rows(record)
    return render(request, "catalog/calibration_detail.html", {
        "record": record, "instrument": record.instrument, "points": rows,
        "failed": sum(1 for p in rows if p.passed is False),
        "can_edit": request.user.has_perm("catalog.add_calibrationrecord") or _is_admin(request.user),
        "can_issue": _is_admin(request.user),
        "is_admin": _is_admin(request.user),
        "history": _certificate_history(record),
    })


def _certificate_history(record):
    from .models import CalibrationCertificateLog

    if not record.certificate_number:
        return []
    return list(CalibrationCertificateLog.objects.filter(certificate_number=record.certificate_number)
                .select_related("by"))


@login_required
def calibration_issue(request, pk):
    from accounts.roles import is_dynamic_admin

    record = _calibration_or_404(request, pk)
    refused = _addon_refused(request, record.instrument, record)
    if refused:
        return refused
    if request.method != "POST":
        return redirect("catalog:calibration_detail", pk=pk)
    if not is_dynamic_admin(request.user):
        messages.error(request, "Only an administrator can issue a calibration certificate.")
        return redirect("catalog:calibration_detail", pk=pk)
    if record.is_issued:
        messages.info(request, f"Certificate {record.certificate_number} was already issued.")
    elif not record.points.exists():
        messages.error(request, "Add at least one check point before issuing the certificate.")
    elif record.awaiting_readings:
        n = record.awaiting_readings
        messages.error(request, f"{n} check point{'s' if n != 1 else ''} still need{'' if n != 1 else 's'} the reference "
                                "value and the instrument reading. Enter them (Edit) before issuing the certificate.")
    elif not record.reference_standard.strip():
        messages.error(request, "State the reference standards used before issuing the certificate.")
    else:
        record.issue(request.user)
        record.instrument.sync_calibration_cache()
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
    refused = _addon_refused(request, record.instrument, record)
    if refused:
        return refused
    instrument = record.instrument
    rows = _point_rows(record)
    who = lambda u: (u.get_full_name() or u.get_username()) if u else ""
    ctx = letterhead_context(instrument.lab)
    ctx.update(record=record, instrument=instrument, points=rows,
               failed=sum(1 for p in rows if p.passed is False),
               performer=who(record.performed_by), issuer=who(record.issued_by),
               standards=", ".join(sorted({m.standard_reference for m in instrument.test_methods.all()})),
               methods=list(instrument.test_methods.filter(active=True).order_by("standard_reference", "name")),
               form_ref=getattr(settings, "CALIBRATION_FORM_REF", "DLS-CAL-F01 Rev 1"),
               interval_months=(round((record.next_due_date - record.performed_at).days / 30.44)
                                if record.next_due_date and record.performed_at else None),
               draft_watermark=str(settings.BASE_DIR / "static" / "img" / "coa-draft-watermark.png"))
    if record.is_issued:
        from django.urls import reverse

        from reports.verify import qr_png_data_uri, token

        path = reverse("verify_certificate", args=[record.certificate_number, token(record.certificate_number)])
        base = (getattr(settings, "SITE_URL", "") or "").rstrip("/") or request.build_absolute_uri("/").rstrip("/")
        ctx["verify_url"] = base + path
        ctx["verify_qr"] = qr_png_data_uri(ctx["verify_url"])
    pdf = render_pdf("catalog/calibration_pdf.html", ctx)
    if pdf is None:
        return HttpResponse("Error generating PDF", status=500)
    name = record.certificate_number or f"DRAFT-calibration-{instrument.pk}-{record.pk}"
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{name}.pdf"'
    return response
