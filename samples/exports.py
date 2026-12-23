"""Download the lab's samples and results as CSV files that open in Excel."""

import csv
from collections import defaultdict
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.utils import timezone

from labs.context import scoped
from labtests.models import SampleTest, TestResult, prime_spec_limits

from .views import _filtered_samples


def _csv_response(name):
    stamp = timezone.localdate().isoformat()
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{name}-{stamp}.csv"'
    response.write("\ufeff")  # tells Excel the file is UTF-8 (keeps °C, ≤, names in other scripts)
    return response


class _SafeWriter:
    """csv.writer that stops text cells being read as Excel formulas.

    Text typed into the system (a sample source, a client name) that starts
    with = + - @ would otherwise run as a formula when the file is opened.
    """

    def __init__(self, response):
        self._w = csv.writer(response)

    def writerow(self, row):
        self._w.writerow([("'" + c) if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in row])


def _verdict(v):
    return "Pass" if v is True else "Out of spec" if v is False else "No spec"


@login_required
def samples_csv(request):
    """Every sample in the current list view (same status tab and search), one row each."""
    samples, _, _ = _filtered_samples(request)
    samples = list(samples.select_related("certificate"))
    tests_by_sample = defaultdict(list)
    sample_tests = prime_spec_limits(
        SampleTest.objects.filter(sample__in=samples).select_related("sample", "testresult")
    )
    for t in sample_tests:
        tests_by_sample[t.sample_id].append(t)

    response = _csv_response("samples")
    w = _SafeWriter(response)
    w.writerow(["Sample ID", "Fuel type", "Source", "Client", "Received", "Received by", "Status",
                "Tests", "Tests complete", "Results out of spec", "Certificate"])
    for s in samples:
        tests = tests_by_sample.get(s.pk, [])
        results = [t.result for t in tests if t.result]
        w.writerow([
            s.sample_id, s.fuel_type.name, s.source, s.client.name if s.client else "",
            s.date_received.isoformat() if s.date_received else "",
            (s.received_by.get_full_name() or s.received_by.get_username()) if s.received_by else "",
            s.get_status_display(), len(tests), sum(1 for t in tests if t.status == SampleTest.STATUS_COMPLETE),
            sum(1 for r in results if r.pass_fail is False),
            getattr(getattr(s, "certificate", None), "certificate_number", ""),
        ])
    return response


def _date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


@login_required
def results_csv(request):
    """Every test result (optionally between two dates), one row each — for QC review and audits."""
    results = scoped(TestResult.objects, request, "sample_test__sample__lab").select_related(
        "sample_test__sample__fuel_type", "sample_test__sample__client", "sample_test__test_method",
        "instrument", "entered_by",
    ).order_by("entered_at")
    start, end = _date(request.GET.get("from")), _date(request.GET.get("to"))
    if start:
        results = results.filter(entered_at__date__gte=start)
    if end:
        results = results.filter(entered_at__date__lte=end)
    results = list(results)
    prime_spec_limits(r.sample_test for r in results)

    response = _csv_response("results")
    w = _SafeWriter(response)
    w.writerow(["Sample ID", "Fuel type", "Client", "Test", "Method code", "Result", "Unit", "Spec min", "Spec max",
                "Verdict", "Instrument", "Entered by", "Entered at"])
    for r in results:
        st, sample = r.sample_test, r.sample_test.sample
        limit = st.spec_limit
        w.writerow([
            sample.sample_id, sample.fuel_type.name, sample.client.name if sample.client else "",
            st.test_method.name, st.test_method.code, r.value, st.test_method.unit,
            "" if not limit or limit.min_value is None else limit.min_value,
            "" if not limit or limit.max_value is None else limit.max_value,
            _verdict(limit.evaluate(r.value) if limit else None),
            r.instrument.name if r.instrument else "",
            (r.entered_by.get_full_name() or r.entered_by.get_username()) if r.entered_by else "",
            timezone.localtime(r.entered_at).strftime("%Y-%m-%d %H:%M") if r.entered_at else "",
        ])
    return response
