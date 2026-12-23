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
