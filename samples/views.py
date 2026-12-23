from django.contrib import messages
from labtests.models import prime_spec_limits
from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from labs.context import scoped
from labtests.forms import AssignTestForm, assignable_methods
from . import dms
from .forms import SampleForm
from .models import Sample


def _filtered_samples(request):
    """Samples for this lab, narrowed by the list's status tab and search box."""
    from django.db.models import Q

    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    samples = scoped(Sample.objects.select_related("fuel_type", "received_by", "client"), request)
    if status:
        samples = samples.filter(status=status)
    if q:
        samples = samples.filter(
            Q(sample_id__icontains=q) | Q(fuel_type__name__icontains=q) | Q(source__icontains=q)
            | Q(client__name__icontains=q)
        )
    return samples, status, q


@login_required
def sample_list(request):
    from dynamiclab.paging import paginate

    samples, status, q = _filtered_samples(request)
    page, keep = paginate(request, samples)
    return render(
        request,
        "samples/sample_list.html",
        {"samples": page.object_list, "page": page, "keep": keep, "total": page.paginator.count,
         "status_choices": Sample.STATUS_CHOICES, "current_status": status, "q": q},
    )


@login_required
def sample_create(request):
    if request.method == "POST":
        form = SampleForm(request.POST, lab=request.lab)
        if form.is_valid():
            sample = form.save(commit=False)
            sample.received_by = request.user
            sample.lab = request.lab
            sample.save()
            sample.log(request.user, "Sample received", notes=f"Source: {sample.source}")
            dms.sample_registered(sample)
            messages.success(request, f"Sample {sample.sample_id} registered.")
            return redirect("samples:detail", pk=sample.pk)
    else:
        form = SampleForm(lab=request.lab)
    return render(request, "samples/sample_form.html", {"form": form})


@login_required
def sample_detail(request, pk):
    sample = get_object_or_404(scoped(Sample.objects.select_related("fuel_type", "received_by"), request), pk=pk)
    tests = prime_spec_limits(sample.tests.select_related("sample", "test_method", "assigned_to", "testresult", "testresult__instrument").all())
    custody_log = sample.custody_log.select_related("actor").all()
    assign_form = AssignTestForm(sample=sample)
    # Only offer methods that actually have a spec limit on file for this
    # sample's fuel type — e.g. Freezing Point (D2386) shouldn't show up as
    # assignable on a gasoline sample.
    available_methods = assignable_methods(sample.fuel_type, sample.lab).exclude(
        id__in=[t.test_method_id for t in tests]
    )
    return render(
        request,
        "samples/sample_detail.html",
        {
            "sample": sample,
            "tests": tests,
            "custody_log": custody_log,
            "assign_form": assign_form,
            "available_methods": available_methods,
        },
    )


@login_required
def sample_confirm_intake(request, pk):
    """Staff confirms physical receipt of a sample a client requested online.

    Moves a Sample.STATUS_REQUESTED record into the normal workflow
    (STATUS_RECEIVED) — this is the point where the lab actually takes
    custody, so it stamps received_by/date_received here rather than at
    request time, and records an optional storage location.
    """
    sample = get_object_or_404(scoped(Sample.objects, request), pk=pk)
    if request.method == "POST" and sample.status == Sample.STATUS_REQUESTED:
        storage_location = request.POST.get("storage_location", "").strip()
        sample.status = Sample.STATUS_RECEIVED
        sample.received_by = request.user
        sample.date_received = timezone.localdate()
        if storage_location:
            sample.storage_location = storage_location
        sample.save(update_fields=["status", "received_by", "date_received", "storage_location", "updated_at"])
        sample.log(request.user, "Intake confirmed", notes=f"Storage location: {storage_location or '—'}")
        dms.sample_registered(sample)
        messages.success(request, f"Intake confirmed for {sample.sample_id} — ready to assign tests.")
    return redirect("samples:detail", pk=pk)


@login_required
def sample_dispose(request, pk):
    sample = get_object_or_404(scoped(Sample.objects, request), pk=pk)
    if request.method == "POST":
        sample.status = Sample.STATUS_DISPOSED
        sample.save(update_fields=["status", "updated_at"])
        sample.log(request.user, "Sample disposed")
        messages.success(request, f"Sample {sample.sample_id} marked disposed.")
    return redirect("samples:detail", pk=pk)


@login_required
@permission_required("samples.delete_sample", raise_exception=True)
def sample_delete(request, pk):
    """Permanently remove a sample and its tests/results/custody log.

    Restricted to users with the samples.delete_sample permission (Lab
    Manager / QA by default) — Analysts can register and update samples but
    cannot erase records. For routine end-of-life, prefer "Mark disposed"
    (samples:dispose), which keeps the record and its audit trail; this is
    for removing erroneous or duplicate entries.
    """
    sample = get_object_or_404(scoped(Sample.objects, request), pk=pk)
    if request.method == "POST":
        sample_id = sample.sample_id
        sample.delete()
        messages.success(request, f"Sample {sample_id} permanently deleted.")
        return redirect("samples:list")
    return redirect("samples:detail", pk=pk)
