"""Quality records: QC check samples, corrective actions, staff training and lab stock."""

from django.conf import settings
from django.db import models
from django.db.models import Max
from django.utils import timezone

from catalog.models import Instrument, TestMethod


# ---------------------------------------------------------------- QC checks

class QCMaterial(models.Model):
    """A check sample with a known value, run regularly to prove a test is working.

    Typically a certified reference material or a large retained sample whose
    value is well established. Results within ±2 SD are in control, 2–3 SD is
    a warning, beyond 3 SD (or two warnings in a row on the same side) means
    the test is out of control.
    """

    lab = models.ForeignKey("labs.Lab", on_delete=models.CASCADE, related_name="qc_materials")
    name = models.CharField(max_length=150, help_text="e.g. Diesel check sample, lot 2026-11")
    test_method = models.ForeignKey(TestMethod, on_delete=models.PROTECT, related_name="qc_materials")
    target = models.FloatField(help_text="Known / assigned value, in the test's unit")
    sd = models.FloatField("Standard deviation", help_text="Expected spread (1 SD), in the test's unit")
    lot_number = models.CharField(max_length=80, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    frequency_days = models.PositiveIntegerField(
        "Run every (days)", default=7, help_text="How often this check should be run"
    )
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["test_method__name", "name"]

    def __str__(self):
        return f"{self.name} ({self.test_method.name})"

    @property
    def two_sd(self):
        return 2 * self.sd

    def limits(self):
        t, s = self.target, self.sd
        return {"warn_low": t - 2 * s, "warn_high": t + 2 * s, "action_low": t - 3 * s, "action_high": t + 3 * s}

    @property
    def last_run(self):
        return self.runs.order_by("-run_at").first()

    @property
    def run_due(self):
        last = self.last_run
        if last is None:
            return True
        return (timezone.now() - last.run_at).days >= self.frequency_days


class QCRun(models.Model):
    STATUS_OK = "OK"
    STATUS_WARN = "WARN"
    STATUS_OUT = "OUT"
    STATUS_CHOICES = [(STATUS_OK, "In control"), (STATUS_WARN, "Warning"), (STATUS_OUT, "Out of control")]

    material = models.ForeignKey(QCMaterial, on_delete=models.CASCADE, related_name="runs")
    value = models.FloatField()
    run_at = models.DateTimeField(default=timezone.now)
    instrument = models.ForeignKey(Instrument, on_delete=models.SET_NULL, null=True, blank=True, related_name="qc_runs")
    status = models.CharField(max_length=4, choices=STATUS_CHOICES, editable=False)
    rule = models.CharField(max_length=80, blank=True, editable=False, help_text="Why it was flagged")
    notes = models.CharField(max_length=250, blank=True)
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-run_at"]

    def __str__(self):
        return f"{self.material} · {self.value} · {self.get_status_display()}"

    @property
    def z(self):
        return (self.value - self.material.target) / self.material.sd if self.material.sd else 0.0

    def evaluate(self):
        """Simple Westgard rules: 1-3s (out), 2-2s (out), 1-2s (warning)."""
        z = self.z
        if abs(z) > 3:
            return self.STATUS_OUT, "More than 3 SD from target"
        if abs(z) > 2:
            previous = (
                QCRun.objects.filter(material=self.material, run_at__lt=self.run_at).exclude(pk=self.pk)
                .order_by("-run_at").first()
            )
            if previous and abs(previous.z) > 2 and (previous.z > 0) == (z > 0):
                return self.STATUS_OUT, "Two runs in a row more than 2 SD on the same side"
            return self.STATUS_WARN, "Between 2 and 3 SD from target"
        return self.STATUS_OK, ""

    def save(self, *args, **kwargs):
        self.status, self.rule = self.evaluate()
        super().save(*args, **kwargs)


def qc_status_for_method(lab, test_method):
    """Latest QC verdict for a test in a lab: None (no QC set up), or the latest run's status."""
    run = (
        QCRun.objects.filter(material__lab=lab, material__test_method=test_method, material__active=True)
        .order_by("-run_at").select_related("material").first()
    )
    return run


# ------------------------------------------------- problems / corrective actions

class Nonconformity(models.Model):
    KIND_WORK = "WORK"
    KIND_COMPLAINT = "COMPLAINT"
    KIND_AUDIT = "AUDIT"
    KIND_EQUIPMENT = "EQUIPMENT"
    KIND_QC = "QC"
    KIND_OTHER = "OTHER"
    KIND_CHOICES = [
        (KIND_WORK, "Nonconforming work"),
        (KIND_COMPLAINT, "Customer complaint"),
        (KIND_AUDIT, "Audit finding"),
        (KIND_EQUIPMENT, "Equipment problem"),
        (KIND_QC, "QC out of control"),
        (KIND_OTHER, "Other"),
    ]
    SEV_MINOR = "MINOR"
    SEV_MAJOR = "MAJOR"
    SEV_CHOICES = [(SEV_MINOR, "Minor"), (SEV_MAJOR, "Major")]
    STATUS_OPEN = "OPEN"
    STATUS_ACTION = "ACTION"
    STATUS_CLOSED = "CLOSED"
    STATUS_CHOICES = [(STATUS_OPEN, "Open"), (STATUS_ACTION, "Action in progress"), (STATUS_CLOSED, "Closed")]

    lab = models.ForeignKey("labs.Lab", on_delete=models.CASCADE, related_name="nonconformities")
    number = models.CharField(max_length=20, unique=True, editable=False)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_WORK)
    severity = models.CharField(max_length=5, choices=SEV_CHOICES, default=SEV_MINOR)
    title = models.CharField(max_length=200)
    description = models.TextField(help_text="What happened, where and when")
    sample = models.ForeignKey("samples.Sample", on_delete=models.SET_NULL, null=True, blank=True, related_name="nonconformities")
    instrument = models.ForeignKey(Instrument, on_delete=models.SET_NULL, null=True, blank=True, related_name="nonconformities")
    client = models.ForeignKey("accounts.Client", on_delete=models.SET_NULL, null=True, blank=True, related_name="nonconformities")
    correction = models.TextField("Immediate fix", blank=True, help_text="What was done straight away to contain it")
    root_cause = models.TextField(blank=True, help_text="Why it happened")
    corrective_action = models.TextField(blank=True, help_text="What will stop it happening again")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="owned_ncs")
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=6, choices=STATUS_CHOICES, default=STATUS_OPEN)
    effectiveness = models.TextField("Effectiveness check", blank=True, help_text="How you confirmed the action worked")
    raised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    raised_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-raised_at"]
        verbose_name = "problem / corrective action"

    def __str__(self):
        return f"{self.number} {self.title}"

    @property
    def overdue(self):
        return bool(self.due_date and self.status != self.STATUS_CLOSED and self.due_date < timezone.localdate())

    def save(self, *args, **kwargs):
        if not self.number:
            year = timezone.localdate().year
            prefix = f"NC-{year}-"
            last = Nonconformity.objects.filter(number__startswith=prefix).aggregate(m=Max("number"))["m"]
            n = int(last.rsplit("-", 1)[-1]) + 1 if last else 1
            self.number = f"{prefix}{n:03d}"
        super().save(*args, **kwargs)


# ---------------------------------------------------------- staff training

class Competence(models.Model):
    STATUS_TRAINING = "TRAINING"
    STATUS_AUTHORISED = "AUTHORISED"
    STATUS_SUSPENDED = "SUSPENDED"
    STATUS_CHOICES = [
        (STATUS_TRAINING, "In training"),
        (STATUS_AUTHORISED, "Authorised"),
        (STATUS_SUSPENDED, "Suspended"),
    ]

    lab = models.ForeignKey("labs.Lab", on_delete=models.CASCADE, related_name="competences")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="competences")
    test_method = models.ForeignKey(TestMethod, on_delete=models.CASCADE, related_name="competences")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_TRAINING)
    authorised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    authorised_on = models.DateField(null=True, blank=True)
    review_due = models.DateField(null=True, blank=True, help_text="When this sign-off should be re-checked")
    evidence = models.TextField(blank=True, help_text="Training done, witnessed runs, proficiency results")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["user__username", "test_method__name"]
        unique_together = [("user", "test_method")]

    def __str__(self):
        return f"{self.user} · {self.test_method.name} · {self.get_status_display()}"

    @property
    def review_overdue(self):
        return bool(self.review_due and self.review_due < timezone.localdate() and self.status == self.STATUS_AUTHORISED)


def is_authorised(user, test_method):
    return Competence.objects.filter(user=user, test_method=test_method, status=Competence.STATUS_AUTHORISED).exists()


# --------------------------------------------------------------- lab stock

class StockItem(models.Model):
    CAT_REAGENT = "REAGENT"
    CAT_REFERENCE = "REFERENCE"
    CAT_CALIBRANT = "CALIBRANT"
    CAT_SOLVENT = "SOLVENT"
    CAT_CONSUMABLE = "CONSUMABLE"
    CATEGORY_CHOICES = [
        (CAT_REAGENT, "Reagent"),
        (CAT_REFERENCE, "Reference material"),
        (CAT_CALIBRANT, "Calibration standard"),
        (CAT_SOLVENT, "Solvent"),
        (CAT_CONSUMABLE, "Consumable"),
    ]

    lab = models.ForeignKey("labs.Lab", on_delete=models.CASCADE, related_name="stock_items")
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default=CAT_REAGENT)
    supplier = models.CharField(max_length=120, blank=True)
    catalogue_number = models.CharField(max_length=80, blank=True)
    lot_number = models.CharField(max_length=80, blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    unit = models.CharField(max_length=20, default="mL", help_text="e.g. mL, g, bottles, pcs")
    reorder_level = models.DecimalField(
        max_digits=12, decimal_places=3, default=0, help_text="Warn when stock falls to or below this"
    )
    received_on = models.DateField(null=True, blank=True)
    opened_on = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    location = models.CharField(max_length=100, blank=True, help_text="Cabinet, fridge, shelf")
    certificate_ref = models.CharField("Certificate / CoA ref.", max_length=120, blank=True)
    notes = models.TextField(blank=True)
    archived = models.BooleanField(default=False, help_text="Used up or thrown away; kept for the record")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "expiry_date"]

    def __str__(self):
        return f"{self.name}{f' (lot {self.lot_number})' if self.lot_number else ''}"

    EXPIRY_WARNING_DAYS = 30

    @property
    def state(self):
        """'expired' | 'expiring' | 'low' | 'ok' — the most urgent one."""
        today = timezone.localdate()
        if self.expiry_date and self.expiry_date < today:
            return "expired"
        if self.expiry_date and (self.expiry_date - today).days <= self.EXPIRY_WARNING_DAYS:
            return "expiring"
        if self.reorder_level and self.quantity <= self.reorder_level:
            return "low"
        return "ok"


class StockMovement(models.Model):
    item = models.ForeignKey(StockItem, on_delete=models.CASCADE, related_name="movements")
    change = models.DecimalField(max_digits=12, decimal_places=3, help_text="Negative when used, positive when received")
    reason = models.CharField(max_length=200, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]


# ------------------------------------------------------------ daily jobs

class DailyJob(models.Model):
    """Remembers when a once-a-day job (reminder emails) last ran, so it runs once a day across workers."""

    name = models.CharField(max_length=60, unique=True)
    last_run = models.DateField(null=True, blank=True)
