from labs.context import scoped
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from samples.models import Sample
from .forms import AssignTestForm, ResultEntryForm
from .models import SampleTest


@login_required
def assign_test(request, sample_pk):
    sample = get_object_or_404(scoped(Sample.objects, request), pk=sample_pk)
    if request.method == "POST":
        form = AssignTestForm(request.POST, sample=sample)
        if form.is_valid():
            sample_test = form.save()
            sample_test.assign(request.user)
            messages.success(request, f"{sample_test.test_method.name} assigned to sample {sample.sample_id}.")
        else:
            messages.error(request, "Could not assign test — check the form.")
    return redirect("samples:detail", pk=sample_pk)


@login_required
def assign_package(request, sample_pk):
    from catalog.models import TestPackage

    from .models import apply_package

    sample = get_object_or_404(scoped(Sample.objects, request), pk=sample_pk)
    if request.method == "POST":
        package = TestPackage.objects.filter(pk=request.POST.get("package"), active=True).first()
        if package is None or (package.lab_id and package.lab_id != sample.lab_id):
            messages.error(request, "Choose a test package.")
        else:
            created = apply_package(sample, package, request.user)
            if created:
                messages.success(request, f"{len(created)} test{'s' if len(created) != 1 else ''} from \u201c{package.name}\u201d assigned to {sample.sample_id}.")
            else:
                messages.info(request, f"Every test in \u201c{package.name}\u201d is already on {sample.sample_id}.")
    return redirect("samples:detail", pk=sample_pk)


@login_required
def enter_result(request, pk):
    from quality.models import QCRun, is_authorised, qc_status_for_method

    sample_test = get_object_or_404(scoped(SampleTest.objects.select_related("sample", "sample__lab", "test_method"), request, "sample__lab"), pk=pk)
    existing = sample_test.result
    lab = sample_test.sample.lab
    method = sample_test.test_method
    authorised = is_authorised(request.user, method)
    blocked = bool(lab and lab.require_authorisation and not authorised)
    qc = qc_status_for_method(lab, method) if lab else None
    if request.method == "POST":
        form = ResultEntryForm(request.POST, instance=existing, sample_test=sample_test)
        if blocked:
            messages.error(request, f"You aren't signed off to report {method.name}. Ask your lab manager (Quality \u2192 Staff training).")
            return redirect("labtests:enter_result", pk=pk)
        if form.is_valid():
            result = form.save(commit=False)
            result.sample_test = sample_test
            result.entered_by = request.user
            result.repeatability_exceeded = form.repeatability_exceeded
            result.raw_value = form.raw_value
            result.raw_inputs = form.raw_inputs
            if form.raw_inputs.get("plausibility_confirmed"):
                note = "Result outside the usual range for this test; confirmed as correct by the technician."
                if note not in (result.notes or ""):
                    result.notes = f"{result.notes}\n{note}".strip() if result.notes else note
            if form.repeatability_exceeded:
                note = f"Replicates exceeded repeatability limit; recorded anyway: {form.cleaned_data['override_reason']}"
                result.notes = f"{result.notes}\n{note}".strip() if result.notes else note
            result.record(request.user)
            verdict = result.pass_fail
            if verdict is False:
                messages.warning(request, f"Result recorded — OUT OF SPEC for {sample_test.test_method.name}.")
            else:
                messages.success(request, f"Result recorded for {sample_test.test_method.name}.")
            return redirect("samples:detail", pk=sample_test.sample_id)
    else:
        form = ResultEntryForm(instance=existing, sample_test=sample_test)
    return render(request, "labtests/result_form.html", {
        "form": form, "sample_test": sample_test, "blocked": blocked, "authorised": authorised,
        "qc": qc, "qc_out": bool(qc and qc.status == QCRun.STATUS_OUT),
    })


WORKLIST_VIEWS = [
    ("mine", "My tests"),
    ("all", "All open tests"),
    ("overdue", "Overdue"),
    ("unassigned", "Unassigned"),
]


@login_required
def my_worklist(request):
    """Open tests for the lab, in four views: mine, all, overdue, unassigned.

    Opens on "My tests" when the signed-in person has some, otherwise on
    "All open tests", so a lab manager with nothing assigned to them still
    sees the lab's work (and the dashboard's counts match what's listed).
    """
    from django.db.models import Q
    from django.utils import timezone

    today = timezone.localdate()
    open_tests = (
        scoped(SampleTest.objects, request, "sample__lab")
        .exclude(status=SampleTest.STATUS_COMPLETE)
        .select_related("sample", "sample__fuel_type", "test_method", "assigned_to")
    )
    overdue_q = Q(due_date__lt=today)
    counts = {
        "mine": open_tests.filter(assigned_to=request.user).count(),
        "all": open_tests.count(),
        "overdue": open_tests.filter(overdue_q).count(),
        "unassigned": open_tests.filter(assigned_to__isnull=True).count(),
    }
    view = request.GET.get("view")
    if view not in counts:
        view = "mine" if counts["mine"] else "all"
    tests = {
        "mine": open_tests.filter(assigned_to=request.user),
        "all": open_tests,
        "overdue": open_tests.filter(overdue_q),
        "unassigned": open_tests.filter(assigned_to__isnull=True),
    }[view]
    q = request.GET.get("q", "").strip()
    if q:
        tests = tests.filter(
            Q(sample__sample_id__icontains=q) | Q(test_method__name__icontains=q) | Q(sample__fuel_type__name__icontains=q)
            | Q(assigned_to__username__icontains=q) | Q(assigned_to__first_name__icontains=q)
            | Q(assigned_to__last_name__icontains=q)
        )
    tests = tests.order_by("due_date", "sample__sample_id")
    from dynamiclab.paging import paginate

    page, keep = paginate(request, tests)
    tabs = [{"key": k, "label": label, "count": counts[k], "active": k == view} for k, label in WORKLIST_VIEWS]
    return render(request, "labtests/worklist.html", {
        "tests": page.object_list, "page": page, "keep": keep, "q": q,
        "tabs": tabs, "view": view, "counts": counts, "today": today,
        "show_analyst": view != "mine",
    })
