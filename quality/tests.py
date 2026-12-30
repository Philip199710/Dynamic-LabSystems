"""Tests for the certificate layout and the Quality features (items 2-11, 14)."""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import FuelType, Instrument, MaintenanceRecord, SpecLimit, TestMethod, TestPackage
from labs.testing import default_lab, login_lab_user, make_lab_user
from labtests.models import SampleTest, TestResult
from reports.models import Certificate
from samples.models import Sample

from .models import Competence, DailyJob, Nonconformity, QCMaterial, QCRun, StockItem
from .roles import grant_role_permissions

User = get_user_model()
PW = "Lab-pass-2026!"


def role(user, name):
    grant_role_permissions()
    user.groups.add(Group.objects.get_or_create(name=name)[0])
    grant_role_permissions()
    return User.objects.get(pk=user.pk)  # fresh permission cache


class Base(TestCase):
    def setUp(self):
        self.lab = default_lab()
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.density = TestMethod.objects.create(code="DENS-X", name="Density X", standard_reference="ASTM D4052",
                                                 unit="kg/m\u00b3", repeatability_limit=0.5, uncertainty=0.5)
        self.flash = TestMethod.objects.create(code="FLASH-X", name="Flash X", standard_reference="ASTM D93", unit="\u00b0C")
        SpecLimit.objects.create(test_method=self.density, fuel_type=self.fuel, min_value=820, max_value=845)
        self.mgr = role(make_lab_user("mgr", password=PW, first_name="Lena", last_name="Ramirez"), "Lab Manager")
        self.analyst = role(make_lab_user("ana", password=PW), "Analyst")
        self.sample = Sample.objects.create(fuel_type=self.fuel, source="Tank 4", lab=self.lab)

    def as_user(self, user):
        self.client.logout()
        login_lab_user(self.client, user)


@override_settings(GEOIP_LOOKUP=False)
class CertificateLayoutTests(Base):
    def test_certificate_has_letterhead_uncertainty_and_signature(self):
        self.lab.address, self.lab.phone = "Plot 14\nJuba", "+211 900"
        self.lab.save()
        st = SampleTest.objects.create(sample=self.sample, test_method=self.density)
        TestResult.objects.create(sample_test=st, value=835.234, entered_by=self.analyst)
        Sample.objects.filter(pk=self.sample.pk).update(status=Sample.STATUS_COMPLETE)
        Certificate.objects.create(sample=self.sample, issued_by=self.mgr)
        self.as_user(self.mgr)
        html = self.client.get(reverse("reports:coa_preview", args=[self.sample.pk])).content.decode()
        for text in ("CERTIFICATE OF ANALYSIS", self.lab.name, "Plot 14", "Tel +211 900", "835.2", "&plusmn; 0.5",
                     "Within specification", "Conforms to specification",
                     "Page <pdf:pagenumber> of <pdf:pagecount>"):
            self.assertIn(text, html)
        for text in ("Authorisation", "Laboratory stamp", "Signature"):
            self.assertNotIn(text, html)
        pdf = self.client.get(reverse("reports:coa_pdf", args=[self.sample.pk]))
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_draft_is_marked_and_out_of_spec_summarised(self):
        st = SampleTest.objects.create(sample=self.sample, test_method=self.density)
        TestResult.objects.create(sample_test=st, value=900, entered_by=self.analyst)
        self.as_user(self.mgr)
        html = self.client.get(reverse("reports:coa_preview", args=[self.sample.pk])).content.decode()
        self.assertIn("DRAFT", html)
        self.assertIn("Does not conform to specification: 1 result out of specification", html)

    def test_uploaded_logo_is_used(self):
        import base64
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (40, 40), "red").save(buf, format="PNG")
        buf.seek(0)
        buf.name = "logo.png"
        self.as_user(self.mgr)
        resp = self.client.post(reverse("quality:settings"), {"logo": buf, "retention_days": 120, "address": "X"})
        self.assertEqual(resp.status_code, 302)
        self.lab.refresh_from_db()
        self.assertTrue(self.lab.logo_data)
        from reports.views import coa_context
        self.assertTrue(coa_context(self.sample)["logo_data_uri"].startswith("data:image/png;base64," + self.lab.logo_data[:20]))
        self.assertTrue(base64.b64decode(self.lab.logo_data).startswith(b"\x89PNG"))

    def test_superscript_units_survive_in_pdf_html(self):
        from reports.views import _pdf_safe_html
        self.assertEqual(_pdf_safe_html("kg/m\u00b3 mm\u00b2/s"), "kg/m<sup>3</sup> mm<sup>2</sup>/s")


@override_settings(GEOIP_LOOKUP=False)
class RepeatabilityAndSignOffTests(Base):
    def setUp(self):
        super().setUp()
        self.st = SampleTest.objects.create(sample=self.sample, test_method=self.density)
        self.url = reverse("labtests:enter_result", args=[self.st.pk])

    def test_replicates_too_far_apart_need_a_retest(self):
        self.as_user(self.analyst)
        resp = self.client.post(self.url, {"replicate_values": "835.0, 835.9"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "more than this method allows")
        self.assertFalse(TestResult.objects.filter(sample_test=self.st).exists())

    def test_record_anyway_needs_a_reason_and_is_flagged(self):
        self.as_user(self.analyst)
        resp = self.client.post(self.url, {"replicate_values": "835.0, 835.9", "record_anyway": "on"})
        self.assertContains(resp, "Say why")
        self.client.post(self.url, {"replicate_values": "835.0, 835.9", "record_anyway": "on",
                                    "override_reason": "Sample used up"})
        r = TestResult.objects.get(sample_test=self.st)
        self.assertTrue(r.repeatability_exceeded)
        self.assertIn("Sample used up", r.notes)

    def test_replicates_within_limit_are_fine(self):
        self.as_user(self.analyst)
        self.client.post(self.url, {"replicate_values": "835.0; 835.3"})
        self.assertFalse(TestResult.objects.get(sample_test=self.st).repeatability_exceeded)

    def test_unauthorised_analyst_is_blocked_only_when_the_lab_enforces_it(self):
        self.as_user(self.analyst)
        self.lab.require_authorisation = True
        self.lab.save()
        resp = self.client.post(self.url, {"value": 835.1}, follow=True)
        self.assertContains(resp, "signed off")
        self.assertFalse(TestResult.objects.filter(sample_test=self.st).exists())
        Competence.objects.create(lab=self.lab, user=self.analyst, test_method=self.density, status=Competence.STATUS_AUTHORISED)
        self.client.post(self.url, {"value": 835.1})
        self.assertTrue(TestResult.objects.filter(sample_test=self.st).exists())

    def test_result_page_warns_when_qc_is_out_of_control(self):
        m = QCMaterial.objects.create(lab=self.lab, name="Check", test_method=self.density, target=835, sd=0.2)
        QCRun.objects.create(material=m, value=836)  # 5 SD
        self.as_user(self.analyst)
        self.assertContains(self.client.get(self.url), "QC for this test is out of control")


class QCRulesTests(Base):
    def test_westgard_rules(self):
        m = QCMaterial.objects.create(lab=self.lab, name="Check", test_method=self.density, target=100, sd=1)
        now = timezone.now()
        ok = QCRun.objects.create(material=m, value=101.5, run_at=now - timedelta(days=3))
        warn = QCRun.objects.create(material=m, value=102.5, run_at=now - timedelta(days=2))
        out_22s = QCRun.objects.create(material=m, value=102.2, run_at=now - timedelta(days=1))
        out_13s = QCRun.objects.create(material=m, value=96.5, run_at=now)
        self.assertEqual([ok.status, warn.status, out_22s.status, out_13s.status],
                         [QCRun.STATUS_OK, QCRun.STATUS_WARN, QCRun.STATUS_OUT, QCRun.STATUS_OUT])
        self.assertIn("Two runs", out_22s.rule)

    @override_settings(GEOIP_LOOKUP=False)
    def test_recording_runs_and_permissions(self):
        self.as_user(self.analyst)
        self.assertEqual(self.client.get(reverse("quality:qc_new")).status_code, 403)
        self.as_user(self.mgr)
        self.client.post(reverse("quality:qc_new"), {"name": "Diesel check", "test_method": self.density.pk, "target": 835,
                                                     "sd": 0.25, "frequency_days": 7, "active": "on"})
        m = QCMaterial.objects.get(name="Diesel check")
        self.as_user(self.analyst)
        resp = self.client.post(reverse("quality:qc_detail", args=[m.pk]),
                                {"value": 836.0, "run_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M")}, follow=True)
        self.assertContains(resp, "Out of control")
        self.assertContains(resp, "<svg class=\"qc-chart\"", html=False)


@override_settings(GEOIP_LOOKUP=False)
class ProblemsTests(Base):
    def test_numbering_and_closing_rules(self):
        self.as_user(self.analyst)
        self.client.post(reverse("quality:nc_new"), {"kind": "COMPLAINT", "severity": "MINOR", "title": "Late certificate",
                                                     "description": "Client chased", "status": "OPEN"})
        nc = Nonconformity.objects.get()
        self.assertTrue(nc.number.startswith(f"NC-{timezone.localdate().year}-001"))
        self.assertEqual(nc.raised_by, self.analyst)
        # Analysts can't close; managers need cause, action and effectiveness.
        page = self.client.get(reverse("quality:nc_edit", args=[nc.pk])).content.decode()
        self.assertNotIn('value="CLOSED"', page)
        self.as_user(self.mgr)
        resp = self.client.post(reverse("quality:nc_edit", args=[nc.pk]), {"kind": "COMPLAINT", "severity": "MINOR",
                                "title": "Late certificate", "description": "Client chased", "status": "CLOSED"})
        self.assertContains(resp, "To close it")
        self.client.post(reverse("quality:nc_edit", args=[nc.pk]), {
            "kind": "COMPLAINT", "severity": "MINOR", "title": "Late certificate", "description": "Client chased",
            "status": "CLOSED", "root_cause": "Reviewer away", "corrective_action": "Backup reviewer named",
            "effectiveness": "No late certificates for a month"})
        nc.refresh_from_db()
        self.assertEqual(nc.status, Nonconformity.STATUS_CLOSED)
        self.assertEqual(nc.closed_by, self.mgr)

    def test_problem_linked_to_a_sample_is_logged_on_it(self):
        self.as_user(self.analyst)
        self.client.post(reverse("quality:nc_new"), {"kind": "WORK", "severity": "MINOR", "title": "Wrong bottle",
                                                     "description": "x", "status": "OPEN", "sample": self.sample.pk})
        self.assertTrue(self.sample.custody_log.filter(action__startswith="Problem logged").exists())


@override_settings(GEOIP_LOOKUP=False)
class TrainingStockPackagesTests(Base):
    def test_authorising_sets_date_and_review(self):
        self.as_user(self.mgr)
        self.client.post(reverse("quality:training_edit", args=[self.analyst.pk, self.density.pk]), {"status": "AUTHORISED", "evidence": "3 witnessed runs"})
        c = Competence.objects.get(user=self.analyst, test_method=self.density)
        self.assertEqual(c.authorised_on, timezone.localdate())
        self.assertEqual(c.review_due, timezone.localdate() + timedelta(days=365))
        self.assertContains(self.client.get(reverse("quality:training")), "tr-authorised")

    def test_stock_states_and_use(self):
        today = timezone.localdate()
        item = StockItem.objects.create(lab=self.lab, name="Toluene", quantity=10, unit="L", reorder_level=2)
        self.assertEqual(item.state, "ok")
        self.as_user(self.analyst)
        resp = self.client.post(reverse("quality:stock_detail", args=[item.pk]), {"action": "use", "amount": 12})
        self.assertContains(resp, "Only 10")
        self.client.post(reverse("quality:stock_detail", args=[item.pk]), {"action": "use", "amount": 8.5, "reason": "Cleaning"})
        item.refresh_from_db()
        self.assertEqual(float(item.quantity), 1.5)
        self.assertEqual(item.state, "low")
        item.expiry_date = today + timedelta(days=10)
        self.assertEqual(item.state, "expiring")
        item.expiry_date = today - timedelta(days=1)
        self.assertEqual(item.state, "expired")

    def test_package_assigns_tests_and_skips_existing(self):
        pkg = TestPackage.objects.create(lab=self.lab, name="Full spec", default_due_days=2)
        pkg.methods.set([self.density, self.flash])
        SampleTest.objects.create(sample=self.sample, test_method=self.density)
        self.as_user(self.analyst)
        self.client.post(reverse("labtests:assign_package", args=[self.sample.pk]), {"package": pkg.pk})
        tests = SampleTest.objects.filter(sample=self.sample)
        self.assertEqual(tests.count(), 2)
        self.assertEqual(tests.get(test_method=self.flash).due_date, timezone.localdate() + timedelta(days=2))

    def test_package_chosen_at_registration(self):
        pkg = TestPackage.objects.create(lab=self.lab, name="Quick", default_due_days=1)
        pkg.methods.set([self.density, self.flash])
        self.as_user(self.analyst)
        self.client.post(reverse("samples:create"), {"fuel_type": self.fuel.pk, "source": "Gate", "date_received": timezone.localdate(),
                                                     "test_package": pkg.pk})
        s = Sample.objects.get(source="Gate")
        self.assertEqual(s.tests.count(), 2)

    def test_other_labs_packages_are_refused(self):
        from labs.models import Lab
        other = Lab.objects.create(name="Other", code="OTH")
        pkg = TestPackage.objects.create(lab=other, name="Theirs")
        pkg.methods.set([self.flash])
        self.as_user(self.analyst)
        self.client.post(reverse("labtests:assign_package", args=[self.sample.pk]), {"package": pkg.pk})
        self.assertFalse(SampleTest.objects.filter(sample=self.sample).exists())


@override_settings(GEOIP_LOOKUP=False)
class SampleToolsTests(Base):
    def test_retention_date_and_disposal_list(self):
        self.assertEqual(self.sample.retain_until, self.sample.date_received + timedelta(days=self.lab.retention_days))
        old = Sample.objects.create(fuel_type=self.fuel, source="Old", lab=self.lab,
                                    date_received=timezone.localdate() - timedelta(days=200))
        self.assertTrue(old.disposal_due)
        self.as_user(self.mgr)
        page = self.client.get(reverse("samples:disposal"))
        self.assertContains(page, old.sample_id)
        self.assertNotContains(page, self.sample.sample_id)
        self.client.post(reverse("samples:disposal"), {"ids": [old.pk]})
        old.refresh_from_db()
        self.assertEqual(old.status, Sample.STATUS_DISPOSED)

    def test_label_has_qr_code(self):
        self.as_user(self.analyst)
        resp = self.client.get(reverse("samples:label", args=[self.sample.pk]) + "?copies=3")
        html = resp.content.decode()
        self.assertEqual(html.count(self.sample.sample_id + "</div>"), 3)
        self.assertEqual(html.count("<svg"), 3)

    def test_scanning_an_id_opens_the_sample(self):
        self.as_user(self.analyst)
        resp = self.client.get(reverse("samples:list") + "?q=" + self.sample.sample_id.lower())
        self.assertRedirects(resp, reverse("samples:detail", args=[self.sample.pk]))

    def test_maintenance_log(self):
        inst = Instrument.objects.create(lab=self.lab, name="DMA 4500")
        self.as_user(self.analyst)
        self.client.post(reverse("catalog:instrument_detail", args=[inst.pk]), {
            "maintenance": "1", "mt-kind": "CLEANING", "mt-performed_at": timezone.localdate(), "mt-description": "Cell flushed",
            "mt-next_due_date": timezone.localdate() + timedelta(days=30)})
        self.assertTrue(MaintenanceRecord.objects.filter(instrument=inst, kind="CLEANING").exists())


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", GEOIP_LOOKUP=False)
class RemindersReportDashboardTests(Base):
    def test_daily_equipment_email_goes_once_a_day(self):
        from .reminders import run_if_due
        self.lab.contact_email = "lab@x.test"
        self.lab.save()
        today = timezone.localdate()
        Instrument.objects.create(lab=self.lab, name="Flash tester", calibration_due_date=today + timedelta(days=5))
        inst = Instrument.objects.create(lab=self.lab, name="DMA")
        MaintenanceRecord.objects.create(instrument=inst, kind="PREVENTIVE", performed_at=today - timedelta(days=170),
                                         description="Service", next_due_date=today - timedelta(days=1))
        self.assertEqual(run_if_due(today), 1)
        self.assertEqual(run_if_due(today), 0)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("Flash tester: due", body)
        self.assertIn("DMA (preventive maintenance): OVERDUE", body)
        self.assertEqual(DailyJob.objects.get().last_run, today)

    def test_monthly_report(self):
        st = SampleTest.objects.create(sample=self.sample, test_method=self.density)
        TestResult.objects.create(sample_test=st, value=900, entered_by=self.analyst)
        self.as_user(self.mgr)
        resp = self.client.get(reverse("quality:monthly_report"))
        self.assertEqual(resp.context["cur"]["received"], 1)
        self.assertEqual(resp.context["cur"]["out_of_spec"], 1)
        self.assertContains(resp, "Monthly report")

    def test_dashboard_lists_quality_items(self):
        m = QCMaterial.objects.create(lab=self.lab, name="Check", test_method=self.density, target=835, sd=0.2)
        QCRun.objects.create(material=m, value=840)
        self.as_user(self.mgr)
        resp = self.client.get(reverse("dashboard:home"))
        labels = {a["label"]: a["count"] for a in resp.context["attention"]}
        self.assertEqual(labels["QC out of control"], 1)

    def test_every_quality_page_loads_for_each_role(self):
        viewer = role(make_lab_user("view", password=PW), "Viewer")
        pages = ["quality:hub", "quality:qc_list", "quality:nc_list", "quality:training", "quality:stock_list",
                 "quality:packages", "quality:monthly_report"]
        for user in (self.mgr, self.analyst, viewer):
            self.as_user(user)
            for name in pages:
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, (user.username, name))
        self.assertEqual(self.client.get(reverse("quality:settings")).status_code, 403)

    def test_roles_get_permissions_for_new_features(self):
        grant_role_permissions()
        mgr_perms = Group.objects.get(name="Lab Manager").permissions.values_list("codename", flat=True)
        for p in ("add_qcmaterial", "change_nonconformity", "add_testpackage", "add_maintenancerecord", "change_competence"):
            self.assertIn(p, mgr_perms)
        analyst = set(Group.objects.get(name="Analyst").permissions.values_list("codename", flat=True))
        self.assertIn("add_qcrun", analyst)
        self.assertNotIn("change_competence", analyst)


@override_settings(GEOIP_LOOKUP=False, SITE_URL="https://labsystems.example")
class CertificateVerificationTests(Base):
    def setUp(self):
        super().setUp()
        st = SampleTest.objects.create(sample=self.sample, test_method=self.density)
        TestResult.objects.create(sample_test=st, value=835.2, entered_by=self.analyst)
        Sample.objects.filter(pk=self.sample.pk).update(status=Sample.STATUS_COMPLETE)
        self.cert = Certificate.objects.create(sample=self.sample, issued_by=self.mgr)

    def test_issued_certificate_has_a_working_verification_link(self):
        from reports.verify import verify_path, verify_url
        from reports.views import coa_context

        ctx = coa_context(self.sample)
        self.assertEqual(ctx["verify_url"], "https://labsystems.example" + verify_path(self.cert))
        self.assertTrue(ctx["verify_qr"].startswith("data:image/png;base64,"))
        page = self.client.get(verify_path(self.cert))  # public: nobody signed in
        self.assertContains(page, "Genuine certificate")
        self.assertContains(page, self.cert.certificate_number)
        self.assertContains(page, "835.2")
        self.as_user(self.mgr)
        preview = self.client.get(reverse("reports:coa_preview", args=[self.sample.pk])).content.decode()
        self.assertIn(verify_url(self.cert), preview)
        self.assertIn("Verify this certificate", preview)

    def test_tampered_or_guessed_links_are_refused(self):
        from reports.verify import token
        bad = reverse("verify_certificate", args=[self.cert.certificate_number, "x" * 16])
        self.assertContains(self.client.get(bad), "couldn't verify", status_code=404)
        other = reverse("verify_certificate", args=["COA-2026-9999", token("COA-2026-9999")])
        self.assertEqual(self.client.get(other).status_code, 404)

    def test_drafts_get_the_watermark_and_no_qr(self):
        from reports.views import coa_context
        self.cert.delete()
        self.sample.refresh_from_db()
        ctx = coa_context(self.sample)
        self.assertEqual(ctx["verify_qr"], "")
        captured = {}
        import reports.views as rv
        real = rv.render_to_string
        with mock.patch.object(rv, "render_to_string", side_effect=lambda t, c: captured.setdefault("html", real(t, c))):
            rv.build_coa_pdf_bytes(self.sample)
        self.assertIn("coa-draft-watermark.png", captured["html"])

    def test_portal_clients_can_open_the_verification_page(self):
        from accounts.models import Client as LabClient, ClientProfile
        from reports.verify import verify_path
        buyer = User.objects.create_user("b@x.test", email="b@x.test", password=PW)
        ClientProfile.objects.create(user=buyer, client=LabClient.objects.create(name="Acme", lab=self.lab), is_approved=True)
        self.client.force_login(buyer)
        self.assertEqual(self.client.get(verify_path(self.cert)).status_code, 200)


class RolesCreatedOnMigrateTests(TestCase):
    """A new installation gets the lab roles with their core permissions (no demo data needed)."""

    def test_roles_exist_with_core_permissions(self):
        grant_role_permissions()
        for name in ("Lab Manager", "QA", "Analyst", "Viewer"):
            self.assertTrue(Group.objects.filter(name=name).exists(), name)
        mgr = Group.objects.get(name="Lab Manager")
        codes = set(mgr.permissions.values_list("codename", flat=True))
        for code in ("add_certificate", "add_sample", "change_testresult", "add_calibrationrecord", "change_clientprofile"):
            self.assertIn(code, codes)
        analyst = set(Group.objects.get(name="Analyst").permissions.values_list("codename", flat=True))
        self.assertIn("add_testresult", analyst)
        self.assertNotIn("add_certificate", analyst)

    def test_never_removes_hand_set_permissions(self):
        from django.contrib.auth.models import Permission
        grant_role_permissions()
        viewer = Group.objects.get(name="Viewer")
        extra = Permission.objects.get(codename="add_sample")
        viewer.permissions.add(extra)
        grant_role_permissions()
        self.assertTrue(viewer.permissions.filter(pk=extra.pk).exists())


@override_settings(GEOIP_LOOKUP=False, DMS_EMAIL_ASYNC=False, DMS_NOTIFICATION_EMAIL="ops@example.com",
                   SITE_URL="https://lab.example")
class PeriodicReportTests(Base):
    def setUp(self):
        super().setUp()
        st = SampleTest.objects.create(sample=self.sample, test_method=self.density)
        TestResult.objects.create(sample_test=st, value=900, entered_by=self.analyst)
        self.mgr.email = "lena@example.com"
        self.mgr.save()

    def test_periods(self):
        from datetime import date

        from . import periodic as P
        b = P.bounds("week", "2026-W53")
        self.assertEqual((b["start"], b["last"]), (date(2026, 12, 28), date(2027, 1, 3)))
        self.assertEqual(b["label"], "28 Dec 2026 – 3 Jan 2027")
        self.assertEqual(P.previous_complete("week", date(2026, 12, 28))["value"], "2026-W52")
        self.assertEqual(P.previous_complete("month", date(2027, 1, 1))["value"], "2026-12")
        self.assertEqual(P.bounds("month", "2027-02")["last"], date(2027, 2, 28))
        self.assertEqual(P.bounds("week", "garbage")["kind"], "week")

    def test_lab_weekly_and_monthly_pages_and_pdf(self):
        self.as_user(self.mgr)
        from . import periodic as P
        wk = P.bounds("week")["value"]
        week = self.client.get(reverse("quality:monthly_report") + f"?period=week&week={wk}")
        self.assertContains(week, "Weekly report")
        self.assertEqual(week.context["cur"]["received"], 1)
        self.assertEqual(week.context["cur"]["out_of_spec"], 1)
        month = self.client.get(reverse("quality:monthly_report") + "?period=month")
        self.assertContains(month, "Monthly report")
        for kind in ("week", "month"):
            pdf = self.client.get(reverse("quality:report_pdf") + f"?period={kind}")
            self.assertEqual(pdf["Content-Type"], "application/pdf")
            self.assertIn(f"{'weekly' if kind == 'week' else 'monthly'}-report", pdf["Content-Disposition"])

    def test_admin_report_is_admin_only(self):
        from django.test import Client
        self.as_user(self.mgr)
        self.assertEqual(self.client.get(reverse("labs:reports")).status_code, 403)
        boss = User.objects.create_superuser("boss", password=PW)
        admin = Client()
        admin.force_login(boss)
        from . import periodic as P
        resp = admin.get(reverse("labs:reports") + f"?period=week&week={P.bounds('week')['value']}")
        self.assertContains(resp, "All customer labs")
        self.assertEqual(resp.context["total"]["received"], 1)
        self.lab.devices_per_login = 5
        self.lab.save()
        resp = admin.get(reverse("labs:reports") + "?period=month")
        self.assertTrue(any("licence limits relaxed" in a for a in resp.context["attention"]))
        pdf = admin.get(reverse("labs:reports_pdf") + "?period=month")
        self.assertEqual(pdf["Content-Type"], "application/pdf")

    def test_scheduled_emails_once_on_monday_and_first(self):
        from datetime import date

        from . import periodic as P
        monday = date(2026, 12, 28)
        self.assertEqual(P.run_scheduled(monday), 2)  # lab report + Dynamic APAC report
        self.assertEqual(P.run_scheduled(monday), 0)  # not twice
        lab_mail = [m for m in mail.outbox if "lena@example.com" in m.to][0]
        self.assertIn("Weekly report", lab_mail.subject)
        self.assertEqual(lab_mail.attachments[0][2], "application/pdf")
        ops = [m for m in mail.outbox if "ops@example.com" in m.to][0]
        self.assertIn("All labs", ops.subject)
        mail.outbox.clear()
        self.assertEqual(P.run_scheduled(date(2027, 1, 1)), 2)  # a Friday and the 1st: monthly only
        self.assertTrue(all("Monthly report" in m.subject for m in mail.outbox))
        mail.outbox.clear()
        self.assertEqual(P.run_scheduled(date(2027, 1, 6)), 0)  # ordinary Wednesday

    def test_weekly_defaults_to_last_full_week(self):
        from . import periodic as P
        self.as_user(self.mgr)
        resp = self.client.get(reverse("quality:monthly_report") + "?period=week")
        self.assertEqual(resp.context["period"]["value"], P.previous_complete("week")["value"])
