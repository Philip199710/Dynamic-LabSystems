from django.conf import settings
from django.db import models

from .astm import CALC_CHOICES, DENSITY_TABLE_CHOICES, TABLE_PRODUCTS


class FuelType(models.Model):
    """A fuel grade/product the lab tests, e.g. Gasoline (RON 95), Diesel, Jet A-1."""

    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, unique=True, help_text="Short code, e.g. GAS95, DIESEL, JETA1")
    description = models.TextField(blank=True)
    density_table = models.CharField(
        "Density conversion table", max_length=4, choices=DENSITY_TABLE_CHOICES, default=TABLE_PRODUCTS,
        help_text="Which ASTM D1250 table converts this product's hydrometer density to the reference temperature.",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class TestMethod(models.Model):
    """A test/analysis the lab can run, tied to a standard method."""

    code = models.CharField(max_length=20, unique=True, help_text="Short internal code, e.g. FLASH-D93")
    name = models.CharField(max_length=150, help_text="e.g. Flash Point (Pensky-Martens Closed Cup)")
    standard_reference = models.CharField(max_length=100, help_text="e.g. ASTM D93 / IP 34")
    unit = models.CharField(max_length=30, help_text="e.g. °C, kg/m³, mg/kg, kPa, mm²/s")
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    repeatability_limit = models.FloatField(
        "Repeatability limit (r)", null=True, blank=True,
        help_text="Largest allowed difference between duplicate readings by the same analyst, in the test's unit "
                  "(from the standard's precision section). Leave blank if the method has none.",
    )
    repeatability_slope = models.FloatField(
        "Repeatability: part per unit of result (b)", null=True, blank=True,
        help_text="For methods whose r depends on the result level: r = a + b × X^c, where a is the limit above "
                  "and X the average result. E.g. 0.029 when the standard gives r = 0.029X.",
    )
    repeatability_power = models.FloatField(
        "Repeatability: power of the result (c)", null=True, blank=True,
        help_text="Leave blank for 1 (r proportional to X). Use the exponent from the standard, e.g. 0.6.",
    )
    report_step = models.FloatField(
        "Reporting step", null=True, blank=True,
        help_text="Results are rounded to this step (ASTM E29, halves up) before they are judged against the "
                  "specification, e.g. 0.5 for °C in ASTM D86/D93, 0.1 for kg/m³. Blank = as entered.",
    )
    plausible_min = models.FloatField(
        "Typo check: lowest plausible result", null=True, blank=True,
        help_text="A result outside the plausible range must be confirmed by the technician before saving.",
    )
    plausible_max = models.FloatField("Typo check: highest plausible result", null=True, blank=True)
    calculation = models.CharField(
        "Calculation on entry", max_length=20, blank=True, default="",
        choices=CALC_CHOICES,
        help_text="Correction the system applies to the technician's readings for this standard.",
    )
    hydrometer_base_c = models.FloatField(
        "Hydrometers calibrated at (\u00b0C)", default=15.0, choices=[(15.0, "15 \u00b0C"), (20.0, "20 \u00b0C")],
        help_text="For density by hydrometer: the reference temperature printed on the lab's hydrometers. Set once "
                  "here so technicians don't have to choose it for every test.",
    )
    reference_temperature = models.FloatField(
        "Reference temperature (\u00b0C)", null=True, blank=True,
        help_text="For density by hydrometer: the temperature the result is reported at, e.g. 15 or 20.",
    )
    uncertainty = models.FloatField(
        "Measurement uncertainty (±)", null=True, blank=True,
        help_text="Expanded uncertainty U, in the test's unit. Printed on certificates as result ± U.",
    )
    uncertainty_basis = models.CharField(
        max_length=80, blank=True, default="k = 2, approx. 95% confidence",
        help_text="How U was stated, e.g. k = 2, approx. 95% confidence",
    )
    result_options = models.TextField(
        "Result choices", blank=True, default="",
        help_text="For tests answered by choosing, not by a number. One choice per line as number = label, "
                  "e.g. 1 = Clear and bright / 0 = Not clear and bright. The specification limits use the numbers.",
    )
    needs_instrument = models.BooleanField(
        default=True,
        help_text="Untick for visual checks and test kits: the test is then offered even with no instrument linked.",
    )
    recert_tolerance = models.FloatField(
        "Recertification: allowed difference from the supplier's certificate", null=True, blank=True,
        help_text="When set, the technician can enter the value on the supplier's certificate of quality and the "
                  "result is flagged if it differs by more than this (EI/JIG 1530 recertification).",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.standard_reference})"

    def round_result(self, value):
        from .astm import round_to_step
        return round_to_step(value, self.report_step)

    def option_map(self):
        """{number: label} for tests answered by choosing (see result_options)."""
        out = {}
        for line in (self.result_options or "").splitlines():
            num, sep, label = line.partition("=")
            if not sep:
                continue
            try:
                out[float(num.strip())] = label.strip()
            except ValueError:
                continue
        return out

    @property
    def is_choice(self):
        return bool(self.option_map())

    def format_value(self, value):
        options = self.option_map()
        if options and value is not None:
            return options.get(float(value), f"{value:g}")
        from .astm import format_value
        return format_value(value, self.report_step)

    def repeatability_at(self, level):
        from .astm import repeatability_at
        return repeatability_at(self, level)

    @property
    def repeatability_display(self):
        from .astm import describe_repeatability
        return describe_repeatability(self)


class SpecLimit(models.Model):
    """Acceptable result range for a test method, per fuel type."""

    test_method = models.ForeignKey(TestMethod, on_delete=models.CASCADE, related_name="spec_limits")
    fuel_type = models.ForeignKey(FuelType, on_delete=models.CASCADE, related_name="spec_limits")
    min_value = models.FloatField(null=True, blank=True, help_text="Leave blank if there is no minimum")
    max_value = models.FloatField(null=True, blank=True, help_text="Leave blank if there is no maximum")
    retired = models.BooleanField(
        "Not used for new samples", default=False,
        help_text="The test is no longer offered for this product, but earlier results keep their verdict.",
    )

    class Meta:
        unique_together = ("test_method", "fuel_type")
        ordering = ["fuel_type__name", "test_method__name"]

    def __str__(self):
        return f"{self.test_method.code} / {self.fuel_type.code}: [{self.min_value}, {self.max_value}]"

    def evaluate(self, value):
        """Return True if value is within spec, False if out of spec, None if unknown.

        A SpecLimit with both bounds blank isn't really a spec — it exists only
        to make a test method assignable/recordable for a fuel type that has no
        formal acceptance range on file for it yet. Treat that case as "no spec"
        (None) rather than an automatic pass.
        """
        if value is None:
            return None
        if self.min_value is None and self.max_value is None:
            return None
        eps = 1e-9 * max(1.0, abs(value))
        if self.min_value is not None and value < self.min_value - eps:
            return False
        if self.max_value is not None and value > self.max_value + eps:
            return False
        return True

    def position(self, value):
        """Where a result sits against this limit, for a small spec bar.

        Returns {"band_left", "band_width", "mark", "clipped"} in percent of the
        bar's width, or None when there is no limit or no value. Two-sided limits
        show the band with a quarter of its width as margin on each side; a
        one-sided limit shows the acceptable side as the band, scaled so the
        result and the limit both fit.
        """
        if value is None or not self.has_bounds or (self.test_method_id and self.test_method.is_choice):
            return None
        lo, hi = self.min_value, self.max_value
        if lo is not None and hi is not None:
            span = (hi - lo) or abs(hi) or 1.0
            a, b = lo - span * 0.25, hi + span * 0.25
            band = (lo, hi)
        else:
            limit = hi if hi is not None else lo
            d = max(abs(value - limit) * 1.6, abs(limit) * 0.15, 1e-9)
            if hi is not None:
                a, b = limit - d, limit + d * 0.4
                band = (a, limit)
            else:
                a, b = limit - d * 0.4, limit + d
                band = (limit, b)
        pos = lambda v: (v - a) / (b - a) * 100.0
        mark = pos(value)
        return {
            "band_left": round(max(0.0, pos(band[0])), 1),
            "band_width": round(min(100.0, pos(band[1])) - max(0.0, pos(band[0])), 1),
            "mark": round(min(98.5, max(1.5, mark)), 1),
            "clipped": mark < 0 or mark > 100,
        }

    @property
    def has_bounds(self):
        return self.min_value is not None or self.max_value is not None

    def range_display(self):
        options = self.test_method.option_map() if self.test_method_id else {}
        if options and self.has_bounds:
            ok = [label for num, label in sorted(options.items())
                  if (self.min_value is None or num >= self.min_value - 1e-9)
                  and (self.max_value is None or num <= self.max_value + 1e-9)]
            return " or ".join(ok) or "—"
        if self.min_value is not None and self.max_value is not None:
            return f"{self.min_value} – {self.max_value}"
        if self.min_value is not None:
            return f"≥ {self.min_value}"
        if self.max_value is not None:
            return f"≤ {self.max_value}"
        return "—"


class Instrument(models.Model):
    """Simple lab instrument/equipment registry."""

    STATUS_ACTIVE = "ACTIVE"
    STATUS_OUT_OF_SERVICE = "OUT_OF_SERVICE"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_OUT_OF_SERVICE, "Out of service"),
    ]

    lab = models.ForeignKey("labs.Lab", on_delete=models.PROTECT, null=True, blank=True, related_name="instruments")
    name = models.CharField(max_length=150)
    model_number = models.CharField(max_length=60, blank=True, help_text="Manufacturer model, e.g. KFT-40VC")
    instrument_type = models.CharField(max_length=100, blank=True, help_text="e.g. Gas Chromatograph, Densitometer")
    temperature_range = models.CharField(max_length=60, blank=True, help_text="Operating range, e.g. Ambient to -70°C")
    test_methods = models.ManyToManyField(
        TestMethod,
        blank=True,
        related_name="instruments",
        help_text="Test methods (ASTM standards) this instrument is used for",
    )
    serial_number = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    # Both of these are a cache of the latest CalibrationRecord below, kept
    # in sync by CalibrationRecord.save() — they exist as real columns (not
    # just a property) so the dashboard's "overdue" query stays a plain
    # QuerySet filter. Hand-editing them directly (e.g. in /admin) still
    # works, but recording a calibration is the real, auditable way to move
    # them — see sync_calibration_cache().
    last_calibrated_at = models.DateField(null=True, blank=True)
    calibration_due_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def calibration_overdue(self):
        from django.utils import timezone

        return bool(self.calibration_due_date and self.calibration_due_date < timezone.localdate())

    CAL_DUE_SOON_DAYS = 30

    @property
    def calibration_state(self):
        """One of: out (out of service), overdue, none (no calibration on record), soon (due within 30 days), ok."""
        from django.utils import timezone

        if self.status == self.STATUS_OUT_OF_SERVICE:
            return "out"
        if self.calibration_overdue:
            return "overdue"
        if not self.last_calibrated_at:
            return "none"
        if self.calibration_due_date and (self.calibration_due_date - timezone.localdate()).days <= self.CAL_DUE_SOON_DAYS:
            return "soon"
        return "ok"

    @property
    def calibration_label(self):
        state = self.calibration_state
        if state == "out":
            return "Out of service"
        if state == "overdue":
            return f"Overdue since {self.calibration_due_date.day} {self.calibration_due_date:%b %Y}"
        if state == "none":
            return "No calibration on record"
        if state == "soon":
            return f"Due {self.calibration_due_date.day} {self.calibration_due_date:%b %Y}"
        if self.calibration_due_date:
            return f"Calibrated until {self.calibration_due_date.day} {self.calibration_due_date:%b %Y}"
        return f"Calibrated {self.last_calibrated_at.day} {self.last_calibrated_at:%b %Y}"

    def sync_calibration_cache(self):
        """Refresh last_calibrated_at/calibration_due_date from calibration history.

        Uses the most recently *performed* record (not most recently
        entered) so backdating or correcting an earlier calibration entry
        still resolves to the right cached values.
        """
        # An in-house calibration only counts once its certificate has been issued;
        # a draft (possibly still waiting for readings) does not make the instrument "calibrated".
        latest = (self.calibration_records.exclude(kind="IN_HOUSE", certificate_number__isnull=True)
                  .order_by("-performed_at", "-created_at").first())
        self.last_calibrated_at = latest.performed_at if latest else None
        self.calibration_due_date = latest.next_due_date if latest else None
        self.save(update_fields=["last_calibrated_at", "calibration_due_date"])


class CalibrationRecord(models.Model):
    """One logged calibration event for an instrument.

    This is the real audit trail: rather than one hand-edited due-date
    field on Instrument, every calibration performed gets its own row here
    (who did it, when, against what certificate/work order, and when it's
    next due). Instrument.last_calibrated_at/calibration_due_date are kept
    as a denormalized cache of the latest record for fast dashboard
    queries — see sync_calibration_cache().
    """

    instrument = models.ForeignKey(Instrument, on_delete=models.CASCADE, related_name="calibration_records")
    performed_at = models.DateField(help_text="Date the calibration was actually performed")
    next_due_date = models.DateField(
        null=True, blank=True, help_text="Leave blank if this instrument doesn't need recurring calibration"
    )
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="calibrations_performed",
    )
    certificate_reference = models.CharField(
        "Outside certificate no.", max_length=100, blank=True,
        help_text="If an outside company calibrated it: the number on their certificate.",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # In-house calibration with a certificate issued by this system.
    KIND_IN_HOUSE = "IN_HOUSE"
    KIND_EXTERNAL = "EXTERNAL"
    KIND_CHOICES = [(KIND_IN_HOUSE, "Calibrated by our lab"), (KIND_EXTERNAL, "Calibrated by an outside company")]
    kind = models.CharField("Who calibrated it", max_length=10, choices=KIND_CHOICES, default=KIND_EXTERNAL)
    procedure = models.CharField(
        "Procedure / method", max_length=200, blank=True,
        help_text="e.g. Checked against certified reference hydrometers, lab procedure DAPAC-CAL-01",
    )
    reference_standard = models.TextField(
        "Reference standards used", blank=True,
        help_text="Each reference used, with its certificate number and expiry, e.g. "
                  "\u201cReference thermometer RT-01, cert. NIMT-12345, valid to Mar 2027\u201d.",
    )
    ambient_temperature = models.FloatField("Room temperature (\u00b0C)", null=True, blank=True)
    ambient_humidity = models.FloatField("Relative humidity (%)", null=True, blank=True)
    ADJUSTED_NO = "NO"
    ADJUSTED_YES = "YES"
    ADJUSTED_CHOICES = [(ADJUSTED_NO, "No: readings as found"), (ADJUSTED_YES, "Yes: readings shown after adjustment")]
    adjusted = models.CharField(
        "Adjusted during calibration?", max_length=3, choices=ADJUSTED_CHOICES, default=ADJUSTED_NO,
        help_text="If the instrument was adjusted, enter the readings taken after the adjustment.",
    )
    uncertainty_note = models.CharField(
        "Uncertainty of calibration", max_length=200, blank=True,
        help_text="Optional, e.g. \u00b10.2 \u00b0C (k = 2)",
    )
    certificate_number = models.CharField(max_length=32, unique=True, null=True, blank=True, editable=False)
    issued_at = models.DateTimeField(null=True, blank=True, editable=False)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="calibrations_issued",
        editable=False,
    )

    class Meta:
        ordering = ["-performed_at", "-created_at"]

    revision = models.PositiveIntegerField(default=0, editable=False,
                                           help_text="0 = as first issued; goes up by one each time an administrator amends it")
    amended_at = models.DateTimeField(null=True, blank=True, editable=False)
    amended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", editable=False,
    )
    amendment_reason = models.CharField(max_length=300, blank=True, editable=False)

    def __str__(self):
        return f"{self.instrument.name} calibrated {self.performed_at}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.instrument.sync_calibration_cache()

    @property
    def is_issued(self):
        return bool(self.certificate_number)

    @property
    def outcome(self):
        """True when every check point is within tolerance, False if any is out.

        None when there are no points, or some points are still waiting for readings."""
        pts = list(self.points.all())
        if any(not p.complete for p in pts):
            return None
        verdicts = [p.passed for p in pts if p.passed is not None]
        if not verdicts:
            return None
        return all(verdicts)

    @property
    def awaiting_readings(self):
        """Number of check points still missing a reference value or an instrument reading."""
        return sum(1 for p in self.points.all() if not p.complete)

    def amend(self, user, reason):
        """Record that an administrator changed this issued certificate (same number, next revision)."""
        from django.utils import timezone

        self.revision += 1
        self.amended_at = timezone.now()
        self.amended_by = user
        self.amendment_reason = reason[:300]
        self.save(update_fields=["revision", "amended_at", "amended_by", "amendment_reason"])
        CalibrationCertificateLog.objects.create(
            certificate_number=self.certificate_number, action=CalibrationCertificateLog.AMENDED,
            revision=self.revision, reason=reason[:300], by=user, lab=self.instrument.lab,
            instrument_name=self.instrument.name)

    def delete_certificate(self, user, reason):
        """Delete this record; an issued certificate's number is logged as withdrawn first."""
        instrument = self.instrument
        if self.certificate_number:
            CalibrationCertificateLog.objects.create(
                certificate_number=self.certificate_number, action=CalibrationCertificateLog.DELETED,
                revision=self.revision, reason=reason[:300], by=user, lab=instrument.lab,
                instrument_name=instrument.name)
        self.delete()
        instrument.sync_calibration_cache()

    def issue(self, user):
        from django.db.models import Max
        from django.utils import timezone

        if self.certificate_number:
            return
        year = timezone.localdate().year
        prefix = f"CAL-{year}-"
        used = [CalibrationRecord.objects.filter(certificate_number__startswith=prefix)
                .aggregate(m=Max("certificate_number"))["m"],
                # numbers of deleted certificates are never given out again
                CalibrationCertificateLog.objects.filter(certificate_number__startswith=prefix)
                .aggregate(m=Max("certificate_number"))["m"]]
        used = [u for u in used if u]
        n = max(int(u.split("-")[-1]) for u in used) + 1 if used else 1
        self.certificate_number = f"{prefix}{n:04d}"
        self.issued_at = timezone.now()
        self.issued_by = user
        self.save(update_fields=["certificate_number", "issued_at", "issued_by"])


class CalibrationCertificateLog(models.Model):
    """Every amendment or deletion of an issued calibration certificate, kept after the record is gone."""

    AMENDED = "AMENDED"
    DELETED = "DELETED"
    ACTION_CHOICES = [(AMENDED, "Amended"), (DELETED, "Deleted (withdrawn)")]

    certificate_number = models.CharField(max_length=32, db_index=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    revision = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=300)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    at = models.DateTimeField(auto_now_add=True)
    lab = models.ForeignKey("labs.Lab", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    instrument_name = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.certificate_number} {self.get_action_display().lower()}"


class CalibrationPoint(models.Model):
    """One check point: the reference value, what the instrument read, and the allowed tolerance."""

    record = models.ForeignKey(CalibrationRecord, on_delete=models.CASCADE, related_name="points")
    quantity = models.CharField("What was checked", max_length=80, help_text="e.g. Density, Temperature, Water")
    unit = models.CharField(max_length=20, blank=True)
    reference_value = models.FloatField("Reference value", null=True, blank=True)
    measured_value = models.FloatField("Instrument reading", null=True, blank=True)
    tolerance = models.FloatField("Tolerance (\u00b1)", null=True, blank=True,
                                  help_text="Largest error allowed. Blank = recorded only, not judged.")
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return f"{self.quantity} {self.reference_value} -> {self.measured_value}"

    @property
    def complete(self):
        return self.reference_value is not None and self.measured_value is not None

    @property
    def error(self):
        if not self.complete:
            return None
        return self.measured_value - self.reference_value

    @property
    def passed(self):
        if self.tolerance is None or not self.complete:
            return None
        return abs(self.error) <= abs(self.tolerance) + 1e-9


class TestPackage(models.Model):
    """A named set of tests assigned together, e.g. "EN 590 diesel full spec"."""

    lab = models.ForeignKey("labs.Lab", on_delete=models.CASCADE, null=True, blank=True, related_name="test_packages")
    name = models.CharField(max_length=120)
    fuel_type = models.ForeignKey(
        FuelType, on_delete=models.SET_NULL, null=True, blank=True, related_name="test_packages",
        help_text="Leave blank if the package suits any product.",
    )
    description = models.CharField(max_length=250, blank=True)
    methods = models.ManyToManyField(TestMethod, related_name="packages")
    default_due_days = models.PositiveIntegerField(
        default=3, help_text="Tests from this package are due this many days after they're assigned."
    )
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class MaintenanceRecord(models.Model):
    """Routine maintenance, repairs and checks on an instrument (separate from calibration)."""

    KIND_PREVENTIVE = "PREVENTIVE"
    KIND_REPAIR = "REPAIR"
    KIND_CHECK = "CHECK"
    KIND_CLEANING = "CLEANING"
    KIND_CHOICES = [
        (KIND_PREVENTIVE, "Preventive maintenance"),
        (KIND_REPAIR, "Repair / breakdown"),
        (KIND_CHECK, "Performance check"),
        (KIND_CLEANING, "Cleaning"),
    ]

    instrument = models.ForeignKey(Instrument, on_delete=models.CASCADE, related_name="maintenance_records")
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default=KIND_PREVENTIVE)
    performed_at = models.DateField()
    description = models.TextField(help_text="What was done, parts replaced, findings")
    performed_by = models.CharField(max_length=120, blank=True, help_text="Person or service company")
    next_due_date = models.DateField(null=True, blank=True, help_text="When the next maintenance of this kind is due")
    out_of_service = models.BooleanField(
        default=False, help_text="Tick if the instrument was unusable (results during this time should be reviewed)"
    )
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-performed_at", "-created_at"]

    def __str__(self):
        return f"{self.instrument} · {self.get_kind_display()} · {self.performed_at}"
