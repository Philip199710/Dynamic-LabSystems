from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.safestring import mark_safe

from labs.context import scoped
from labtests.models import prime_spec_limits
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
    if q:
        exact = scoped(Sample.objects, request).filter(sample_id__iexact=q).first()
        if exact:
            return redirect("samples:detail", pk=exact.pk)
    page, keep = paginate(request, samples)
    _attach_test_progress(page.object_list)
    return render(
        request,
        "samples/sample_list.html",
        {"samples": page.object_list, "page": page, "keep": keep, "total": page.paginator.count,
         "status_choices": Sample.STATUS_CHOICES, "current_status": status, "q": q},
    )


def _attach_test_progress(samples):
    """Give each listed sample t_total / t_done / t_fail (tests, results entered, out of spec)."""
    from labtests.models import SampleTest

    samples = list(samples)
    by_id = {s.pk: s for s in samples}
    for s in samples:
        s.t_total = s.t_done = s.t_fail = 0
    if not by_id:
        return
    tests = prime_spec_limits(SampleTest.objects.filter(sample_id__in=by_id)
                              .select_related("sample", "test_method", "testresult"))
    for t in tests:
        s = by_id[t.sample_id]
        s.t_total += 1
        if t.result is not None:
            s.t_done += 1
            if t.result.pass_fail is False:
                s.t_fail += 1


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
            package = form.cleaned_data.get("test_package")
            if package:
                from labtests.models import apply_package

                created = apply_package(sample, package, request.user)
                messages.success(request, f"Sample {sample.sample_id} registered with {len(created)} tests from “{package.name}”.")
                return redirect("samples:detail", pk=sample.pk)
            messages.success(request, f"Sample {sample.sample_id} registered.")
            return redirect("samples:detail", pk=sample.pk)
    else:
        form = SampleForm(lab=request.lab)
    return render(request, "samples/sample_form.html", {"form": form})


@login_required
def sample_detail(request, pk):
    sample = get_object_or_404(scoped(Sample.objects.select_related("fuel_type", "received_by"), request), pk=pk)
    tests = prime_spec_limits(sample.tests.select_related("sample", "test_method", "assigned_to", "testresult", "testresult__instrument",
                                                      "testresult__entered_by").all())
    for t in tests:
        limit, result = t.spec_limit, t.result
        t.spec_pos = limit.position(result.value) if (limit is not None and result is not None) else None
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
            "packages": _packages_for(sample),
            "tests_total": len(tests),
            "tests_done": sum(1 for t in tests if t.result is not None),
            "tests_failed": sum(1 for t in tests if t.result is not None and t.result.pass_fail is False),
            "next_open": next((t for t in tests if t.result is None), None),
            "all_done": bool(tests) and all(t.result is not None for t in tests),
        },
    )


def _packages_for(sample):
    from django.db.models import Q

    from catalog.models import TestPackage

    return (TestPackage.objects.filter(active=True).filter(Q(lab=sample.lab) | Q(lab__isnull=True))
            .filter(Q(fuel_type=sample.fuel_type) | Q(fuel_type__isnull=True)).prefetch_related("methods"))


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


@login_required
def sample_label(request, pk):
    """Printable label(s) with a QR code that opens the sample. ?copies=N for several."""
    sample = get_object_or_404(scoped(Sample.objects.select_related("fuel_type", "client", "lab"), request), pk=pk)
    try:
        copies = max(1, min(int(request.GET.get("copies", 1)), 12))
    except ValueError:
        copies = 1
    return render(request, "samples/labels.html", {"labels": [_label(request, sample)] * copies, "single": sample})


@login_required
def sample_labels(request):
    """Labels for several samples at once: ?ids=1,2,3 (or the current list filter)."""
    ids = [int(i) for i in request.GET.get("ids", "").split(",") if i.strip().isdigit()]
    samples = scoped(Sample.objects.select_related("fuel_type", "client", "lab"), request)
    samples = samples.filter(pk__in=ids) if ids else _filtered_samples(request)[0][:60]
    return render(request, "samples/labels.html", {"labels": [_label(request, s) for s in samples]})


def _label(request, sample):
    import qrcode
    import qrcode.image.svg

    from reports.verify import label_coa_url

    url = label_coa_url(sample, request)
    svg = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=0,
                      error_correction=qrcode.constants.ERROR_CORRECT_M).to_string(encoding="unicode")
    svg = svg.split("?>", 1)[-1]
    return {"sample": sample, "qr": mark_safe(svg), "url": url}


@login_required
def disposal_due(request):
    """Retained samples whose keep-until date has passed, ready to dispose of."""
    today = timezone.localdate()
    due = (scoped(Sample.objects.select_related("fuel_type"), request)
           .filter(retain_until__lte=today).exclude(status=Sample.STATUS_DISPOSED).order_by("retain_until"))
    soon = (scoped(Sample.objects.select_related("fuel_type"), request)
            .filter(retain_until__gt=today, retain_until__lte=today + timezone.timedelta(days=14))
            .exclude(status=Sample.STATUS_DISPOSED).order_by("retain_until"))
    if request.method == "POST":
        ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
        n = 0
        for s in due.filter(pk__in=ids):
            s.status = Sample.STATUS_DISPOSED
            s.save(update_fields=["status", "updated_at"])
            s.log(request.user, "Sample disposed", notes="Retention period ended")
            n += 1
        messages.success(request, f"{n} sample{'s' if n != 1 else ''} marked disposed.")
        return redirect("samples:disposal")
    return render(request, "samples/disposal.html", {"due": due, "soon": soon, "today": today})
