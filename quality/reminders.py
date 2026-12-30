"""Once-a-day reminder emails: calibration and maintenance coming due.

There's no scheduler on the hosting plan, so the first request of each day
starts this in the background (see quality.middleware). A DailyJob row
makes sure only one server worker sends the emails each day.
"""

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import close_old_connections, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)
JOB = "equipment-reminders"
LOOKAHEAD_DAYS = 14
_last_checked = {"date": None}


def due_items(lab, today):
    from catalog.models import Instrument

    soon = today + timedelta(days=LOOKAHEAD_DAYS)
    cal = list(Instrument.objects.filter(lab=lab, status=Instrument.STATUS_ACTIVE, calibration_due_date__lte=soon)
               .order_by("calibration_due_date"))
    maint = []
    for inst in Instrument.objects.filter(lab=lab, status=Instrument.STATUS_ACTIVE).prefetch_related("maintenance_records"):
        latest = {}
        for rec in inst.maintenance_records.all():  # newest first
            latest.setdefault(rec.kind, rec)
        maint += [r for r in latest.values() if r.next_due_date and r.next_due_date <= soon]
    return cal, sorted(maint, key=lambda r: r.next_due_date)


def send_for_lab(lab, today):
    if not lab.contact_email:
        return False
    cal, maint = due_items(lab, today)
    if not cal and not maint:
        return False
    lines = [f"Equipment reminders for {lab.name} ({today:%d %b %Y}):", ""]
    if cal:
        lines.append("Calibration")
        for i in cal:
            state = "OVERDUE since" if i.calibration_due_date < today else "due"
            lines.append(f"  - {i.name}: {state} {i.calibration_due_date:%d %b %Y}")
        lines.append("")
    if maint:
        lines.append("Maintenance")
        for r in maint:
            state = "OVERDUE since" if r.next_due_date < today else "due"
            lines.append(f"  - {r.instrument.name} ({r.get_kind_display().lower()}): {state} {r.next_due_date:%d %b %Y}")
        lines.append("")
    base = getattr(settings, "SITE_URL", "").rstrip("/")
    if base:
        lines.append(f"Open the instruments list: {base}/catalog/instruments/")
    lines.append("This is an automated daily reminder from Dynamic LabSystems.")
    try:
        send_mail(f"[{settings.SITE_NAME}] Equipment due: {len(cal)} calibration, {len(maint)} maintenance",
                  "\n".join(lines), settings.DEFAULT_FROM_EMAIL, [lab.contact_email])
        return True
    except Exception:
        logger.exception("Equipment reminder email failed for %s", lab)
        return False


def run_if_due(today=None):
    """Send today's reminders unless another worker already has. Returns the number of labs emailed."""
    from labs.models import Lab

    from .models import DailyJob

    today = today or timezone.localdate()
    with transaction.atomic():
        job, _ = DailyJob.objects.select_for_update().get_or_create(name=JOB)
        if job.last_run == today:
            return 0
        job.last_run = today
        job.save(update_fields=["last_run"])
    return sum(send_for_lab(lab, today) for lab in Lab.objects.filter(is_active=True))


def kick(today=None):
    """Called on requests: cheap after the first call of the day."""
    today = today or timezone.localdate()
    if _last_checked["date"] == today:
        return
    _last_checked["date"] = today
    if not getattr(settings, "DAILY_JOBS_ENABLED", True):
        return

    def work():
        try:
            run_if_due(today)
            from .periodic import run_scheduled
            run_scheduled(today)
        except Exception:
            logger.exception("Daily reminder job failed")
        finally:
            close_old_connections()

    threading.Thread(target=work, daemon=True).start()
