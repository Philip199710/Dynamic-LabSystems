from django.conf import settings
from django.db import models
from django.db.models import Max
from django.utils import timezone

from catalog.models import FuelType


class Sample(models.Model):
    STATUS_REQUESTED = "REQUESTED"
    STATUS_RECEIVED = "RECEIVED"
    STATUS_IN_TESTING = "IN_TESTING"
    STATUS_COMPLETE = "COMPLETE"
    STATUS_DISPOSED = "DISPOSED"
    STATUS_CHOICES = [
        (STATUS_REQUESTED, "Requested"),
        (STATUS_RECEIVED, "Received"),
        (STATUS_IN_TESTING, "In testing"),
        (STATUS_COMPLETE, "Complete"),
        (STATUS_DISPOSED, "Disposed"),
    ]

    SOURCE_TYPE_TANK = "TANK"
    SOURCE_TYPE_ROAD_TANKER = "ROAD_TANKER"
    SOURCE_TYPE_CHOICES = [
        (SOURCE_TYPE_TANK, "Storage tank"),
        (SOURCE_TYPE_ROAD_TANKER, "Road tanker"),
    ]

    sample_id = models.CharField(max_length=20, unique=True, editable=False)
    lab = models.ForeignKey("labs.Lab", on_delete=models.PROTECT, null=True, blank=True, related_name="samples")
    fuel_type = models.ForeignKey(FuelType, on_delete=models.PROTECT, related_name="samples")
    source = models.CharField(max_length=150, help_text="Client, site, or submitter")
    source_type = models.CharField(
        max_length=20,
        choices=SOURCE_TYPE_CHOICES,
        blank=True,
        verbose_name="Drawn from",
        help_text="What the sample was physically drawn from.",
    )
    tank_or_tanker_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Tank / tanker ID",
        help_text="The storage tank number or road tanker's fleet/unit ID.",
    )
    tanker_plate_number = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="Road tanker plate number",
        help_text="Required if drawn from a road tanker.",
    )
    origin = models.CharField(
        max_length=150, blank=True, help_text="Where the fuel originated — refinery, depot, terminal, etc."
    )
    destination_port = models.CharField(max_length=150, blank=True, help_text="Destination port or delivery point.")
    client = models.ForeignKey(
        "accounts.Client",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="samples",
        help_text="Link to a client-portal account so this sample (and its certificate) shows up in their portal.",
    )
    date_received = models.DateField(default=timezone.localdate)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="samples_received"
    )
    storage_location = models.CharField(max_length=100, blank=True)
    retain_until = models.DateField(
        null=True, blank=True, help_text="Keep the retained sample until this date; after it, it's due for disposal"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.sample_id

    def save(self, *args, **kwargs):
        if not self.sample_id:
            self.sample_id = self._generate_sample_id()
        if self.retain_until is None and self.date_received:
            days = self.lab.retention_days if self.lab_id and self.lab else 90
            self.retain_until = self.date_received + timezone.timedelta(days=days)
        super().save(*args, **kwargs)

    @property
    def disposal_due(self):
        """Retention period over and the sample hasn't been disposed of yet."""
        return bool(
            self.retain_until and self.retain_until <= timezone.localdate() and self.status != self.STATUS_DISPOSED
        )

    def _generate_sample_id(self):
        year = timezone.localdate().year
        prefix = f"FS-{year}-"
        last = (
            Sample.objects.filter(sample_id__startswith=prefix)
            .aggregate(Max("sample_id"))
            .get("sample_id__max")
        )
        next_n = 1
        if last:
            try:
                next_n = int(last.split("-")[-1]) + 1
            except ValueError:
                next_n = Sample.objects.filter(sample_id__startswith=prefix).count() + 1
        return f"{prefix}{next_n:04d}"

    def recompute_status(self):
        """Roll the sample status up from its tests. Called after test/result changes."""
        # A client-submitted request sits untouched until a staff member
        # confirms intake (samples:confirm_intake) — don't let test/result
        # activity (there shouldn't be any yet) move it out of that state.
        if self.status in (self.STATUS_DISPOSED, self.STATUS_REQUESTED):
            return
        tests = list(self.tests.all())
        resolved_statuses = ("COMPLETE", "FAILED_RETEST")
        if not tests:
            new_status = self.STATUS_RECEIVED
        elif all(t.status in resolved_statuses for t in tests):
            new_status = self.STATUS_COMPLETE
        else:
            new_status = self.STATUS_IN_TESTING
        if new_status != self.status:
            self.status = new_status
            self.save(update_fields=["status", "updated_at"])
            if new_status == self.STATUS_COMPLETE:
                # Every test is resolved — stream the full result set to DMS.
                from . import dms

                dms.sample_tested(self)

    def log(self, actor, action, notes=""):
        return ChainOfCustodyEntry.objects.create(sample=self, actor=actor, action=action, notes=notes)


class ChainOfCustodyEntry(models.Model):
    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name="custody_log")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["timestamp"]
        verbose_name_plural = "Chain of custody entries"

    def __str__(self):
        return f"{self.sample.sample_id}: {self.action}"
