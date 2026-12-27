from django.conf import settings
from django.db import models
from django.utils import timezone

from catalog.models import Instrument, SpecLimit, TestMethod
from samples.models import Sample


def prime_spec_limits(sample_tests):
    """Fill in spec_limit for many SampleTests from one query (avoids a query per row).

    There is at most one SpecLimit per (test method, fuel type), so a dict
    lookup gives exactly what SampleTest.spec_limit would have fetched.
    Pass SampleTests with their sample loaded (select_related) to keep it query-free.
    """
    sample_tests = list(sample_tests)
    if not sample_tests:
        return sample_tests
    limits = {(l.test_method_id, l.fuel_type_id): l for l in SpecLimit.objects.all()}
    for st in sample_tests:
        st._spec_limit = limits.get((st.test_method_id, st.sample.fuel_type_id))
    return sample_tests


class SampleTest(models.Model):
    STATUS_PENDING = "PENDING"
    STATUS_IN_PROGRESS = "IN_PROGRESS"
    STATUS_COMPLETE = "COMPLETE"
    STATUS_FAILED_RETEST = "FAILED_RETEST"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_IN_PROGRESS, "In progress"),
        (STATUS_COMPLETE, "Complete"),
        (STATUS_FAILED_RETEST, "Failed — retest"),
    ]

    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name="tests")
    test_method = models.ForeignKey(TestMethod, on_delete=models.PROTECT, related_name="sample_tests")
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_tests"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    due_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "created_at"]
        unique_together = ("sample", "test_method")

    def __str__(self):
        return f"{self.sample.sample_id} / {self.test_method.code}"

    @property
    def spec_limit(self):
        # Looked up once per test and remembered; prime_spec_limits() can fill
        # this in for a whole list from a single query.
        if not hasattr(self, "_spec_limit"):
            self._spec_limit = SpecLimit.objects.filter(
                test_method_id=self.test_method_id, fuel_type_id=self.sample.fuel_type_id
            ).first()
        return self._spec_limit

    @property
    def overdue(self):
        return bool(
            self.due_date
            and self.due_date < timezone.localdate()
            and self.status not in (self.STATUS_COMPLETE,)
        )

    @property
    def result(self):
        return getattr(self, "testresult", None)

    def assign(self, actor, notes=""):
        self.sample.log(
            actor,
            f"Test assigned: {self.test_method.name}",
            notes=notes or (f"Due {self.due_date}" if self.due_date else ""),
        )
        self.sample.recompute_status()


class TestResult(models.Model):
    sample_test = models.OneToOneField(SampleTest, on_delete=models.CASCADE, related_name="testresult")
    value = models.FloatField()
    replicate_values = models.CharField(
        max_length=200, blank=True, help_text="Optional comma-separated replicate readings, e.g. 0.812, 0.814, 0.813"
    )
    repeatability_exceeded = models.BooleanField(
        default=False, help_text="Replicates differed by more than the method's repeatability limit and were recorded anyway"
    )
    raw_value = models.FloatField(
        null=True, blank=True,
        help_text="Result before rounding to the reporting step (after any ASTM correction and averaging)",
    )
    raw_inputs = models.JSONField(
        default=dict, blank=True,
        help_text="Readings and inputs the technician entered, kept so the reported value can be traced",
    )
    instrument = models.ForeignKey(
        Instrument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="test_results",
        help_text="Which instrument produced this reading, if applicable",
    )
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    entered_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)
    supplier_value = models.FloatField(
        "Value on the supplier's certificate", null=True, blank=True,
        help_text="From the certificate of quality that came with the batch. The result is checked against it.",
    )

    class Meta:
        ordering = ["entered_at"]

    def __str__(self):
        return f"{self.sample_test} = {self.value}"

    @property
    def unit(self):
        return self.sample_test.test_method.unit

    @property
    def value_display(self):
        return self.sample_test.test_method.format_value(self.value)

    @property
    def working(self):
        """Plain-language trail from readings to reported value, for the sample page."""
        from catalog.astm import format_value, step_decimals

        d = self.raw_inputs or {}
        if not d or self.sample_test.test_method.is_choice:
            return ""
        unit = self.unit
        parts = []
        if d.get("water_ug") is not None:
            parts.append(f"{d['water_ug']:g} µg water in {d['sample_g']:g} g sample")
        readings = d.get("readings") or []
        if readings and d.get("water_ug") is None:
            word = "Readings" if len(readings) > 1 else "Reading"
            parts.append(f"{word} {', '.join(f'{r:g}' for r in readings)} {unit}")
        if d.get("pressure_kpa") is not None:
            parts.append(f"barometric {d['pressure_kpa']:g} kPa ({d.get('standard', '')} correction "
                         f"{d.get('correction', 0):+.2f} {unit})")
        if d.get("test_temperature_c") is not None:
            parts.append(f"tested at {d['test_temperature_c']:g} °C")
        if d.get("density_15") is not None:
            men = f", meniscus {d['meniscus_correction']:+g}" if d.get("meniscus_correction") else ""
            parts.append(f"hydrometer calibrated at {d['hydrometer_base_c']:g} °C{men}; glass-corrected "
                         f"{d['glass_corrected']:.2f}; {d['density_15']:.2f} kg/m³ at 15 °C "
                         f"(ASTM D1250 Table 54{d['table']}); converted to {d['reference_c']:g} °C")
        if self.raw_value is not None:
            avg = "average " if len(readings) > 1 else ""
            dec = step_decimals(self.sample_test.test_method.report_step)
            raw_txt = f"{self.raw_value:.{dec + 2}f}" if dec is not None else format_value(self.raw_value, None)
            parts.append(f"{avg}{raw_txt} → reported {self.value_display} {unit}")
        if d.get("not_converted"):
            parts.append("NOT converted to the reference temperature (outside the ASTM D1250 table): recorded as "
                         "entered at the technician's request")
        if d.get("plausibility_confirmed"):
            parts.append("outside the typo-check range, confirmed by the technician")
        return "; ".join(parts)

    @property
    def recert_difference(self):
        """Result minus the supplier's certificate value, or None."""
        if self.supplier_value is None or self.value is None:
            return None
        return self.value - self.supplier_value

    @property
    def recert_exceeded(self):
        """True when the result differs from the supplier's certificate by more than allowed."""
        tol = self.sample_test.test_method.recert_tolerance
        diff = self.recert_difference
        if tol is None or diff is None:
            return None
        return abs(diff) > abs(tol) + 1e-9

    @property
    def pass_fail(self):
        """True (pass), False (fail), or None (no spec limit defined)."""
        limit = self.sample_test.spec_limit
        if limit is None:
            return None
        return limit.evaluate(self.value)

    @property
    def instrument_in_calibration(self):
        """Was the recorded instrument in calibration at the moment this result was entered?

        True/False when there's a calibration history to check it against;
        None when no instrument was recorded, or no calibration record
        covers this result's entry date (so there's nothing to flag either
        way). Looks at the calibration record that was current *at the time
        the result was entered* — not the instrument's calibration status
        today — so this stays a correct point-in-time answer even after
        the instrument has since been recalibrated (or gone overdue since).
        """
        if not self.instrument_id or not self.entered_at:
            return None
        # Use the lab's local calendar date (settings.TIME_ZONE), not the UTC
        # date: calibration dates are local dates, and near midnight the two differ.
        entered_date = (
            timezone.localdate(self.entered_at) if hasattr(self.entered_at, "date") else self.entered_at
        )
        record = (
            self.instrument.calibration_records.filter(performed_at__lte=entered_date)
            .order_by("-performed_at", "-created_at")
            .first()
        )
        if record is None or record.next_due_date is None:
            return None
        return entered_date <= record.next_due_date

    def record(self, actor):
        """Persist the result and cascade status/chain-of-custody updates. Call instead of bare .save()."""
        previous = None
        if self.pk:
            previous = TestResult.objects.filter(pk=self.pk).values("value", "replicate_values", "notes").first()
        self.save()
        sample_test = self.sample_test
        verdict = self.pass_fail
        if verdict is False:
            sample_test.status = SampleTest.STATUS_FAILED_RETEST
        else:
            sample_test.status = SampleTest.STATUS_COMPLETE
        sample_test.save(update_fields=["status"])

        verdict_label = {True: "PASS", False: "OUT OF SPEC", None: "recorded (no spec on file)"}[verdict]
        if previous is None:
            sample_test.sample.log(
                actor,
                f"Result entered: {sample_test.test_method.name} = {self.value} {self.unit} ({verdict_label})",
            )
        else:
            # Amendments never overwrite history silently: the earlier value
            # stays on the sample's chain-of-custody log.
            changes = []
            for field, label in (("value", "value"), ("replicate_values", "replicates"), ("notes", "notes")):
                old_val, new_val = previous[field], getattr(self, field)
                if old_val != new_val:
                    changes.append(f"{label}: {old_val!r} -> {new_val!r}")
            sample_test.sample.log(
                actor,
                f"Result amended: {sample_test.test_method.name} = {self.value} {self.unit} ({verdict_label})",
                notes="; ".join(changes) or "Re-saved with no changes",
            )
        sample_test.sample.recompute_status()
        return self


def apply_package(sample, package, actor, assigned_to=None, due_date=None):
    """Assign every test in a package to a sample (skipping ones already on it). Returns the new SampleTests."""
    from django.utils import timezone

    due = due_date or (timezone.localdate() + timezone.timedelta(days=package.default_due_days))
    existing = set(sample.tests.values_list("test_method_id", flat=True))
    created = []
    for method in package.methods.filter(active=True):
        if method.id in existing:
            continue
        created.append(SampleTest.objects.create(sample=sample, test_method=method, assigned_to=assigned_to, due_date=due))
    if created:
        sample.log(actor, f"Test package assigned: {package.name}",
                   notes=", ".join(t.test_method.name for t in created) + f" · due {due}")
        sample.recompute_status()
    return created
