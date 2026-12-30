"""Weekly and monthly reports: one per lab, and one across every lab for Dynamic APAC.

Periods run Monday to Sunday (weeks) or the 1st to the last day (months), in
the site's time zone. The emailed copies go out with the daily jobs: on a
Monday for the week before, on the 1st for the month before.
"""

import logging
from datetime import date, timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

WEEK, MONTH = "week", "month"


# ------------------------------------------------------------------ periods

def _month_start(d):
    return d.replace(day=1)


def _next_month(d):
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def bounds(kind, value=None, today=None):
    """The period to report on: {kind, start, end (exclusive), last, prev_start, value, title, label}."""
    today = today or timezone.localdate()
    kind = WEEK if kind == WEEK else MONTH
    if kind == WEEK:
        start = None
        if value and "-W" in value:
            try:
                y, w = value.split("-W")
                start = date.fromisocalendar(int(y), int(w), 1)
            except ValueError:
                start = None
        start = start or today - timedelta(days=today.weekday())
        end = start + timedelta(days=7)
        prev_start = start - timedelta(days=7)
        y, w, _ = start.isocalendar()
        value = f"{y}-W{w:02d}"
        last = end - timedelta(days=1)
        title = f"Weekly report · week {w}, {y}"
        label = (f"{start:%-d %b} – {last:%-d %b %Y}" if start.year == last.year
                 else f"{start:%-d %b %Y} – {last:%-d %b %Y}")
    else:
        start = None
        if value:
            try:
                y, m = (int(p) for p in value.split("-"))
                start = date(y, m, 1)
            except ValueError:
                start = None
        start = start or _month_start(today)
        end = _next_month(start)
        prev_start = _month_start(start - timedelta(days=1))
        value = f"{start:%Y-%m}"
        last = end - timedelta(days=1)
        title = f"Monthly report · {start:%B %Y}"
        label = f"{start:%-d %b} – {last:%-d %b %Y}"
    return {"kind": kind, "start": start, "end": end, "last": last, "prev_start": prev_start,
            "value": value, "title": title, "label": label,
            "noun": "week" if kind == WEEK else "month", "in_progress": start <= today < end}


def choices(kind, count=12, today=None):
    """Recent periods for the picker, newest first: [(value, text)]."""
    today = today or timezone.localdate()
    out = []
    b = bounds(kind, today=today)
    for _ in range(count):
        text = (f"Week {b['start'].isocalendar()[1]} · {b['label']}" if kind == WEEK else f"{b['start']:%B %Y}")
        out.append((b["value"], text))
        b = bounds(kind, (b["prev_start"].strftime("%G-W%V") if kind == WEEK else f"{b['prev_start']:%Y-%m}"), today)
    return out


def previous_complete(kind, today=None):
    """The last full week (or month) before today."""
    today = today or timezone.localdate()
    if kind == WEEK:
        start = today - timedelta(days=today.weekday() + 7)
        return bounds(WEEK, start.strftime("%G-W%V"), today)
    start = _month_start(_month_start(today) - timedelta(days=1))
    return bounds(MONTH, f"{start:%Y-%m}", today)


# ------------------------------------------------------------------ figures

def _pct(a, b):
    return round(100 * a / b, 1) if b else None


def access_figures(lab, start, end):
    """Sign-ins for one lab (or all labs when lab is None) in [start, end)."""
    from labs.models import LoginEvent

    ev = LoginEvent.objects.filter(created_at__date__gte=start, created_at__date__lt=end)
    if lab is not None:
        ev = ev.filter(lab=lab)
    ok = ev.filter(outcome=LoginEvent.OUTCOME_OK)
    return {
        "signins": ok.count(),
        "active_users": ok.exclude(user=None).values("user").distinct().count(),
        "blocked": ev.filter(outcome=LoginEvent.OUTCOME_BLOCKED).count(),
        "failed": ev.filter(outcome=LoginEvent.OUTCOME_FAILED).count(),
        "new_pcs": ev.filter(outcome=LoginEvent.OUTCOME_PENDING).count(),
        "new_networks": ev.filter(new_network=True).count(),
    }


def health_now(lab, today=None):
    """Things that need attention today (not tied to the period)."""
    from catalog.models import Instrument
    from labtests.models import SampleTest

    from .models import Nonconformity, QCMaterial, StockItem

    today = today or timezone.localdate()
    open_tests = SampleTest.objects.filter(sample__lab=lab).exclude(status=SampleTest.STATUS_COMPLETE)
    qc_out = 0
    for mat in QCMaterial.objects.filter(lab=lab):
        last = mat.runs.order_by("-run_at").first() if hasattr(mat, "runs") else None
        qc_out += bool(last and last.status == "OUT")
    return {
        "open_tests": open_tests.count(),
        "overdue_tests": open_tests.filter(due_date__lt=today).count(),
        "qc_out": qc_out,
        "nc_open": Nonconformity.objects.filter(lab=lab).exclude(status=Nonconformity.STATUS_CLOSED).count(),
        "cal_overdue": Instrument.objects.filter(lab=lab, status=Instrument.STATUS_ACTIVE,
                                                 calibration_due_date__lt=today).count(),
        "stock_expired": StockItem.objects.filter(lab=lab, archived=False, expiry_date__lt=today).count(),
    }


def lab_report(lab, b):
    from .views import month_figures

    cur = month_figures(lab, b["start"], b["end"])
    prev = month_figures(lab, b["prev_start"], b["start"])
    cur["oos_rate"], prev["oos_rate"] = _pct(cur["out_of_spec"], cur["graded"]), _pct(prev["out_of_spec"], prev["graded"])
    acc, acc_prev = access_figures(lab, b["start"], b["end"]), access_figures(lab, b["prev_start"], b["start"])
    kpis = [
        ("Samples received", cur["received"], prev["received"], False),
        ("Results entered", cur["results"], prev["results"], False),
        ("Out of spec.", cur["out_of_spec"], prev["out_of_spec"], True),
        ("Certificates", cur["certificates"], prev["certificates"], False),
        ("Turnaround (days)", cur["tat_median"], prev["tat_median"], True),
        ("Sign-ins", acc["signins"], acc_prev["signins"], False),
    ]
    return {
        "lab": lab, "period": b, "cur": cur, "prev": prev, "kpis": kpis,
        "access": acc, "access_prev": acc_prev,
        "health": health_now(lab),
        "max_test": max([t["n"] for t in cur["top_tests"]] or [1]),
        "generated_at": timezone.localtime(),
    }


def limits_note(lab):
    """Plain-language note when a lab's licence limits are relaxed."""
    from labs.models import Lab

    notes = []
    if lab.location_lock == Lab.LOCK_OFF:
        notes.append("location check off")
    if lab.devices_per_login > 1:
        notes.append(f"{lab.devices_per_login} PCs per login")
    return notes


def admin_report(b):
    """Every active lab, side by side, plus totals."""
    from labs.models import Device, Lab

    from .views import month_figures

    today = timezone.localdate()
    rows = []
    for lab in Lab.objects.filter(is_active=True).order_by("name"):
        cur = month_figures(lab, b["start"], b["end"])
        prev = month_figures(lab, b["prev_start"], b["start"])
        acc, acc_prev = access_figures(lab, b["start"], b["end"]), access_figures(lab, b["prev_start"], b["start"])
        expires = getattr(lab, "licence_expires", None)
        rows.append({
            "lab": lab, "cur": cur, "prev": prev, "oos_rate": _pct(cur["out_of_spec"], cur["graded"]),
            "access": acc, "access_prev": acc_prev, "health": health_now(lab, today),
            "logins": lab.members.filter(user__is_active=True).count(),
            "pcs": Device.objects.filter(user__lab_membership__lab=lab, status=Device.STATUS_APPROVED).count(),
            "pending_pcs": Device.objects.filter(user__lab_membership__lab=lab, status=Device.STATUS_PENDING).count(),
            "limits": limits_note(lab),
            "expires": expires,
            "expiring": bool(expires and expires <= today + timedelta(days=30)),
            "quiet": acc["signins"] == 0,
        })
    keys_cur = ["received", "results", "certificates", "out_of_spec", "graded"]
    total = {k: sum(r["cur"][k] for r in rows) for k in keys_cur}
    total["prev_received"] = sum(r["prev"]["received"] for r in rows)
    total["prev_certificates"] = sum(r["prev"]["certificates"] for r in rows)
    total["oos_rate"] = _pct(total["out_of_spec"], total["graded"])
    for k in ["signins", "active_users", "blocked", "failed", "new_pcs"]:
        total[k] = sum(r["access"][k] for r in rows)
        total["prev_" + k] = sum(r["access_prev"][k] for r in rows)
    for k in ["open_tests", "overdue_tests", "qc_out", "nc_open", "cal_overdue", "stock_expired"]:
        total[k] = sum(r["health"][k] for r in rows)
    attention = []
    for r in rows:
        name = r["lab"].name
        if r["limits"]:
            attention.append(f"{name}: licence limits relaxed ({', '.join(r['limits'])}).")
        if r["expiring"]:
            attention.append(f"{name}: licence expires {r['expires']:%-d %b %Y}.")
        if r["access"]["blocked"]:
            attention.append(f"{name}: {r['access']['blocked']} blocked sign-in{'s' if r['access']['blocked'] != 1 else ''}.")
        if r["pending_pcs"]:
            attention.append(f"{name}: {r['pending_pcs']} PC{'s' if r['pending_pcs'] != 1 else ''} waiting for approval.")
        if r["quiet"]:
            attention.append(f"{name}: nobody signed in this {b['noun']}.")
        if r["health"]["cal_overdue"]:
            attention.append(f"{name}: {r['health']['cal_overdue']} calibration{'s' if r['health']['cal_overdue'] != 1 else ''} overdue.")
    return {"period": b, "rows": rows, "total": total, "attention": attention, "generated_at": timezone.localtime()}


# ------------------------------------------------------------------ PDFs and email

def lab_pdf(lab, b):
    from reports.views import letterhead_context, render_pdf

    ctx = letterhead_context(lab)
    ctx.update(lab_report(lab, b))
    return render_pdf("quality/period_report_pdf.html", ctx)


def admin_pdf(b):
    from reports.views import letterhead_context, render_pdf

    ctx = letterhead_context(None)
    ctx.update(admin_report(b))
    return render_pdf("labs/period_report_pdf.html", ctx)


def lab_recipients(lab):
    emails = [lab.contact_email] if lab.contact_email else []
    for m in lab.members.select_related("user").filter(user__is_active=True):
        u = m.user
        if u.email and u.groups.filter(name="Lab Manager").exists():
            emails.append(u.email)
    seen, out = set(), []
    for e in emails:
        if e.lower() not in seen:
            seen.add(e.lower())
            out.append(e)
    return out


def _filename(prefix, b):
    return f"{prefix}-{'weekly' if b['kind'] == WEEK else 'monthly'}-report-{b['value']}.pdf"


def send_lab_report(lab, b):
    to = lab_recipients(lab)
    if not to:
        return False
    data = lab_pdf(lab, b)
    rep = lab_report(lab, b)
    cur, acc = rep["cur"], rep["access"]
    base = getattr(settings, "SITE_URL", "").rstrip("/")
    lines = [
        f"{rep['period']['title']} for {lab.name} ({b['label']}).", "",
        f"Samples received: {cur['received']}",
        f"Results entered: {cur['results']} ({cur['out_of_spec']} out of specification)",
        f"Certificates issued: {cur['certificates']}",
        f"Sign-ins: {acc['signins']} by {acc['active_users']} user{'s' if acc['active_users'] != 1 else ''}",
        f"Open tests today: {rep['health']['open_tests']} ({rep['health']['overdue_tests']} overdue)", "",
        "The full report is attached as a PDF.",
    ]
    if base:
        lines.append(f"See it online: {base}/quality/report/?period={b['kind']}&{b['kind']}={b['value']}")
    lines.append("This is an automated report from Dynamic LabSystems.")
    msg = EmailMessage(f"[{settings.SITE_NAME}] {lab.name} · {b['title']}", "\n".join(lines),
                       settings.DEFAULT_FROM_EMAIL, to)
    if data:
        msg.attach(_filename(lab.code.lower(), b), data, "application/pdf")
    try:
        msg.send()
        return True
    except Exception:
        logger.exception("Report email failed for %s", lab)
        return False


def send_admin_report(b):
    to = getattr(settings, "DMS_NOTIFICATION_EMAIL", "")
    if not to:
        return False
    rep = admin_report(b)
    t = rep["total"]
    lines = [f"Dynamic LabSystems · {b['title']} ({b['label']}), all labs.", "",
             f"Labs: {len(rep['rows'])}",
             f"Samples received: {t['received']} · results: {t['results']} · certificates: {t['certificates']}",
             f"Sign-ins: {t['signins']} · blocked: {t['blocked']} · wrong password: {t['failed']} · new PCs: {t['new_pcs']}",
             ""]
    if rep["attention"]:
        lines.append("Needs attention")
        lines += [f"  - {a}" for a in rep["attention"]]
        lines.append("")
    lines.append("The full report is attached as a PDF.")
    msg = EmailMessage(f"[{settings.SITE_NAME}] All labs · {b['title']}", "\n".join(lines),
                       settings.DEFAULT_FROM_EMAIL, [to])
    data = admin_pdf(b)
    if data:
        msg.attach(_filename("all-labs", b), data, "application/pdf")
    try:
        msg.send()
        return True
    except Exception:
        logger.exception("Admin report email failed")
        return False


def _claim(name):
    """True once per name, across workers (uses the DailyJob table)."""
    from .models import DailyJob

    today = timezone.localdate()
    with transaction.atomic():
        job, created = DailyJob.objects.select_for_update().get_or_create(name=name[:60])
        if not created and job.last_run is not None:
            return False
        job.last_run = today
        job.save(update_fields=["last_run"])
    return True


def run_scheduled(today=None):
    """Mondays: last week's reports. The 1st: last month's. Returns the number of emails sent."""
    from labs.models import Lab

    today = today or timezone.localdate()
    due = []
    if today.weekday() == 0:
        due.append(previous_complete(WEEK, today))
    if today.day == 1:
        due.append(previous_complete(MONTH, today))
    sent = 0
    for b in due:
        if not _claim(f"report-{b['kind']}-{b['value']}"):
            continue
        for lab in Lab.objects.filter(is_active=True):
            sent += send_lab_report(lab, b)
        sent += send_admin_report(b)
    return sent
