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
def enter_result(request, pk):
    sample_test = get_object_or_404(scoped(SampleTest.objects.select_related("sample", "test_method"), request, "sample__lab"), pk=pk)
    existing = sample_test.result
    if request.method == "POST":
        form = ResultEntryForm(request.POST, instance=existing, sample_test=sample_test)
        if form.is_valid():
            result = form.save(commit=False)
            result.sample_test = sample_test
            result.entered_by = request.user
            result.record(request.user)
            verdict = result.pass_fail
            if verdict is False:
                messages.warning(request, f"Result recorded — OUT OF SPEC for {sample_test.test_method.name}.")
            else:
                messages.success(request, f"Result recorded for {sample_test.test_method.name}.")
            return redirect("samples:detail", pk=sample_test.sample_id)
    else:
        form = ResultEntryForm(instance=existing, sample_test=sample_test)
    return render(request, "labtests/result_form.html", {"form": form, "sample_test": sample_test})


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
