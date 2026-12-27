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
                note = ("Result recorded without ASTM D1250 conversion (outside the table); confirmed by the technician."
                        if form.raw_inputs.get("not_converted") else
                        "Result outside the usual checks for this test; confirmed as correct by the technician.")
                if note not in (result.notes or ""):
                    result.notes = f"{result.notes}\n{note}".strip() if result.notes else note
            if form.repeatability_exceeded:
                note = f"Replicates exceeded repeatability limit; recorded anyway: {form.cleaned_data['override_reason']}"
                result.notes = f"{result.notes}\n{note}".strip() if result.notes else note
            result.record(request.user)
            verdict = result.pass_fail
            shown = f"{result.value_display} {method.unit}"
            if verdict is False:
                messages.warning(request, f"Result recorded: {method.name} {shown}, OUT OF SPEC.")
            else:
                messages.success(request, f"Result recorded: {method.name} {shown}.")
            if request.POST.get("then") == "next":
                nxt = _next_open_test(request, sample_test)
                if nxt is not None:
                    return redirect("labtests:enter_result", pk=nxt.pk)
                messages.info(request, "No more open tests: your worklist is clear.")
                return redirect("labtests:my_worklist")
            return redirect("samples:detail", pk=sample_test.sample_id)
    else:
        form = ResultEntryForm(instance=existing, sample_test=sample_test)
    return render(request, "labtests/result_form.html", {
        "form": form, "sample_test": sample_test, "blocked": blocked, "authorised": authorised,
        "qc": qc, "qc_out": bool(qc and qc.status == QCRun.STATUS_OUT),
        "has_next": _next_open_test(request, sample_test) is not None,
    })


def _next_open_test(request, current):
    """The test to enter next: the next open one on the same sample, else the next on my worklist."""
    open_tests = (scoped(SampleTest.objects, request, "sample__lab")
                  .filter(testresult__isnull=True).exclude(pk=current.pk)
                  .exclude(sample__status=Sample.STATUS_DISPOSED))
    same = open_tests.filter(sample_id=current.sample_id).order_by("pk").first()
    if same is not None:
        return same
    return open_tests.filter(assigned_to=request.user).order_by("due_date", "pk").first()


@login_required
def preview_result(request, pk):
    """What the typed readings would be reported as, without saving (for the live preview)."""
    from django.http import JsonResponse

    sample_test = get_object_or_404(scoped(SampleTest.objects.select_related("sample", "sample__fuel_type", "test_method"),
                                           request, "sample__lab"), pk=pk)
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    method = sample_test.test_method
    form = ResultEntryForm(request.POST, instance=sample_test.result, sample_test=sample_test)
    data = {"ok": False, "unit": method.unit}
    if form.is_valid() and form.raw_value is not None:
        reported = form.cleaned_data["value"]
        limit = sample_test.spec_limit
        verdict = limit.evaluate(reported) if limit is not None else None
        data.update(
            ok=True, reported=method.format_value(reported), raw=form.raw_value, choice=method.is_choice,
            raw_display=f"{form.raw_value:.6g}",
            verdict={True: "pass", False: "fail", None: "none"}[verdict],
            spec=(limit.range_display() if limit is not None and limit.has_bounds else ""),
            readings=len(form.raw_inputs.get("readings") or []),
            repeatability_exceeded=form.repeatability_exceeded,
            corrected=any(k in form.raw_inputs for k in ("pressure_kpa", "density_15", "water_ug")),
        )
    else:
        msgs = [str(e) for errs in form.errors.values() for e in errs
                if "required" not in str(e).lower() and str(e) != "Enter the result."]
        data["message"] = msgs[0] if msgs else ""
    inst = form.cleaned_data.get("instrument") if hasattr(form, "cleaned_data") else None
    if inst is not None and inst.calibration_state in ("overdue", "none"):
        data["instrument_warning"] = f"{inst.name}: {inst.calibration_label.lower()}."
    return JsonResponse(data)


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
