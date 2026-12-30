"""In-house calibration with an issued calibration certificate."""

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import CalibrationPoint, CalibrationRecord, Instrument
from quality.tests import Base


class AdminIssueMixin:
    """Lab staff prepare calibrations; only a Dynamic APAC administrator issues certificates."""

    def setup_addon(self):
        from django.contrib.auth import get_user_model
        self.lab.calibration_addon = True
        self.lab.save()
        self.admin = get_user_model().objects.create_superuser("dynadmin", "a@example.com", "x-Admin-2026-pw!")

    def issue(self, rec, as_user=None):
        self.client.logout()
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("catalog:calibration_issue", args=[rec.pk]))
        self.client.logout()
        self.as_user(as_user or self.mgr)
        return resp


def post_data(**kw):
    today = timezone.localdate()
    data = {
        "performed_at": today.isoformat(), "next_due_date": (today + timezone.timedelta(days=365)).isoformat(),
        "procedure": "Checked against certified hydrometers", "reference_standard": "Hydrometer set H-01, cert. 12345",
        "ambient_temperature": "24", "ambient_humidity": "55", "uncertainty_note": "", "notes": "",
        "pt-TOTAL_FORMS": "3", "pt-INITIAL_FORMS": "0", "pt-MIN_NUM_FORMS": "0", "pt-MAX_NUM_FORMS": "1000",
        "pt-0-quantity": "Density", "pt-0-unit": "kg/m3", "pt-0-reference_value": "800.0",
        "pt-0-measured_value": "800.3", "pt-0-tolerance": "0.5",
        "pt-1-quantity": "Density", "pt-1-unit": "kg/m3", "pt-1-reference_value": "850.0",
        "pt-1-measured_value": "849.8", "pt-1-tolerance": "0.5",
        "pt-2-quantity": "", "pt-2-unit": "", "pt-2-reference_value": "", "pt-2-measured_value": "", "pt-2-tolerance": "",
    }
    data.update(kw)
    return data


@override_settings(GEOIP_LOOKUP=False)
class CalibrationCertificateTests(AdminIssueMixin, Base):
    def setUp(self):
        super().setUp()
        self.setup_addon()
        self.inst = Instrument.objects.create(name="AWD-18A Density Tester", lab=self.lab, serial_number="SN-778",
                                              instrument_type="Density")
        self.as_user(self.mgr)

    def create(self, **kw):
        resp = self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data(**kw))
        return resp, CalibrationRecord.objects.filter(instrument=self.inst).first()

    def test_record_saves_a_draft_with_points_and_updates_due_date(self):
        resp, rec = self.create()
        self.assertRedirects(resp, reverse("catalog:calibration_detail", args=[rec.pk]))
        self.assertEqual(rec.kind, CalibrationRecord.KIND_IN_HOUSE)
        self.assertEqual(rec.points.count(), 2)
        self.assertFalse(rec.is_issued)
        self.assertTrue(rec.outcome)
        self.inst.refresh_from_db()
        self.assertEqual(self.inst.calibration_state, "none", "a draft does not count until it is issued")
        self.issue(rec)
        self.inst.refresh_from_db()
        self.assertEqual(self.inst.calibration_state, "ok")

    def test_needs_at_least_one_point_and_reference(self):
        blank = {f"pt-{i}-{k}": "" for i in (0, 1) for k in ("quantity", "unit", "reference_value", "measured_value", "tolerance")}
        resp, rec = self.create(**blank)
        self.assertIsNone(rec)
        self.assertContains(resp, "at least one check point")
        # The reference standard may be added later, but the certificate can't be issued without it.
        resp, rec = self.create(reference_standard="")
        self.assertIsNotNone(rec)
        self.issue(rec)
        rec.refresh_from_db()
        self.assertFalse(rec.is_issued)

    def test_issue_numbers_and_locks_the_certificate(self):
        _, rec = self.create()
        self.issue(rec)
        rec.refresh_from_db()
        year = timezone.localdate().year
        self.assertEqual(rec.certificate_number, f"CAL-{year}-0001")
        self.assertEqual(rec.issued_by, self.admin)
        edit = self.client.get(reverse("catalog:calibration_edit", args=[rec.pk]))
        self.assertRedirects(edit, reverse("catalog:calibration_detail", args=[rec.pk]), fetch_redirect_response=False)
        _, rec2 = self.create()
        rec2 = CalibrationRecord.objects.exclude(pk=rec.pk).get(instrument=self.inst)
        self.issue(rec2)
        rec2.refresh_from_db()
        self.assertEqual(rec2.certificate_number, f"CAL-{year}-0002")

    def test_failed_point_fails_the_calibration(self):
        _, rec = self.create(**{"pt-1-measured_value": "851.2"})
        self.assertFalse(rec.outcome)
        page = self.client.get(reverse("catalog:calibration_detail", args=[rec.pk]))
        self.assertContains(page, "outside tolerance")

    def test_pdf_draft_and_issued(self):
        _, rec = self.create()
        draft = self.client.get(reverse("catalog:calibration_pdf", args=[rec.pk]))
        self.assertEqual(draft["Content-Type"], "application/pdf")
        self.assertTrue(draft.content.startswith(b"%PDF"))
        self.issue(rec)
        rec.refresh_from_db()
        issued = self.client.get(reverse("catalog:calibration_pdf", args=[rec.pk]))
        self.assertIn(rec.certificate_number, issued["Content-Disposition"])

    def test_certificate_wording(self):
        from django.template.loader import render_to_string

        from catalog.views import _point_rows
        from reports.views import letterhead_context

        _, rec = self.create(**{"pt-1-measured_value": "851.2"})
        ctx = letterhead_context(self.lab)
        self.inst.test_methods.add(self.density)
        ctx.update(record=rec, instrument=self.inst, points=_point_rows(rec), failed=1, performer="Lena", issuer="",
                   methods=list(self.inst.test_methods.all()))
        html = render_to_string("catalog/calibration_pdf.html", ctx)
        # Same layout, simpler: the instrument's ASTM standards and Pass/Fail per check, no measured numbers.
        for text in ("CALIBRATION<br>CERTIFICATE", "SN-778", "Hydrometer set H-01", "ASTM D4052", "Calibrated for",
                     "Pass", "Fail", "must not be used", "Draft for internal review only", "available on request"):
            self.assertIn(text, html)
        for number in ("800.3", "851.2", "+1.2"):
            self.assertNotIn(number, html)

    def test_analyst_without_access_cannot_record(self):
        self.as_user(self.analyst)
        resp = self.client.get(reverse("catalog:calibration_new", args=[self.inst.pk]))
        self.assertRedirects(resp, reverse("catalog:instrument_detail", args=[self.inst.pk]), fetch_redirect_response=False)

    def test_error_and_pass_logic(self):
        rec = CalibrationRecord.objects.create(instrument=self.inst, performed_at=timezone.localdate())
        p = CalibrationPoint.objects.create(record=rec, quantity="T", reference_value=50, measured_value=50.5, tolerance=0.5)
        self.assertAlmostEqual(p.error, 0.5)
        self.assertTrue(p.passed)  # exactly on the tolerance passes
        p.measured_value = 49.4
        self.assertFalse(p.passed)
        p.tolerance = None
        self.assertIsNone(p.passed)


    def test_untouched_prefilled_rows_are_ignored(self):
        from catalog.models import TestMethod

        m = TestMethod.objects.create(code="DX-CAL", name="Density", standard_reference="ASTM D1298", unit="kg/m\u00b3")
        self.inst.test_methods.add(m)
        page = self.client.get(reverse("catalog:calibration_new", args=[self.inst.pk]))
        self.assertContains(page, 'value="Density"')
        data = post_data(**{"pt-TOTAL_FORMS": "5"})
        for i in (2, 3, 4):  # spare rows exactly as the page sent them
            data.update({f"pt-{i}-quantity": "Density", f"pt-{i}-unit": "kg/m\u00b3", f"pt-{i}-reference_value": "",
                         f"pt-{i}-measured_value": "", f"pt-{i}-tolerance": ""})
        resp = self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), data)
        rec = CalibrationRecord.objects.get(instrument=self.inst)
        self.assertRedirects(resp, reverse("catalog:calibration_detail", args=[rec.pk]))
        self.assertEqual(rec.points.count(), 2)


@override_settings(GEOIP_LOOKUP=False)
class CalibrationDraftWithoutReadingsTests(AdminIssueMixin, Base):
    """Drafts prepared from the suggested plan, before the technician has measured anything."""

    def setUp(self):
        super().setUp()
        self.setup_addon()
        self.inst = Instrument.objects.create(name="AWD-02 Flash Point Tester", instrument_type="Flash point", lab=self.lab)
        self.as_user(self.mgr)

    def test_new_form_prefills_plan(self):
        r = self.client.get(reverse("catalog:calibration_new", args=[self.inst.pk]))
        self.assertContains(r, "Temperature at 70")
        self.assertContains(r, "ASTM D93")

    def _post_plan(self):
        from catalog.calibration_plans import PLANS
        data = {"performed_at": "2026-12-17", "next_due_date": "2027-12-17",
                "procedure": PLANS["flash point"]["procedure"], "reference_standard": "",
                "pt-TOTAL_FORMS": "5", "pt-INITIAL_FORMS": "0", "pt-MIN_NUM_FORMS": "0", "pt-MAX_NUM_FORMS": "1000"}
        for i, (q, u, t) in enumerate(PLANS["flash point"]["points"]):
            data.update({f"pt-{i}-quantity": q, f"pt-{i}-unit": u, f"pt-{i}-tolerance": str(t),
                         f"pt-{i}-reference_value": "", f"pt-{i}-measured_value": ""})
        for i in (3, 4):
            data.update({f"pt-{i}-quantity": "Flash point", f"pt-{i}-unit": "", f"pt-{i}-tolerance": "",
                         f"pt-{i}-reference_value": "", f"pt-{i}-measured_value": ""})
        return self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), data)

    def test_draft_saves_without_readings_and_cannot_be_issued(self):
        from catalog.models import CalibrationRecord
        r = self._post_plan()
        rec = CalibrationRecord.objects.get(instrument=self.inst)
        self.assertRedirects(r, reverse("catalog:calibration_detail", args=[rec.pk]))
        self.assertEqual(rec.points.count(), 3)
        self.assertEqual(rec.awaiting_readings, 3)
        self.assertIsNone(rec.outcome)
        self.assertIsNone(rec.performed_by, "nobody has calibrated it yet")
        self.inst.refresh_from_db()
        self.assertIsNone(self.inst.last_calibrated_at, "a draft must not count as a calibration")
        page = self.client.get(reverse("catalog:calibration_detail", args=[rec.pk]))
        self.assertContains(page, "waiting for readings")
        pdf = self.client.get(reverse("catalog:calibration_pdf", args=[rec.pk]))
        self.assertEqual(pdf.status_code, 200)
        self.issue(rec)
        rec.refresh_from_db()
        self.assertFalse(rec.is_issued)

    def test_readings_entered_then_issued_counts_as_calibrated(self):
        from catalog.models import CalibrationRecord
        self._post_plan()
        rec = CalibrationRecord.objects.get(instrument=self.inst)
        pts = list(rec.points.all())
        data = {"performed_at": "2026-12-17", "next_due_date": "2027-12-17", "procedure": rec.procedure,
                "reference_standard": "Reference thermometer RT-01, cert. 123",
                "pt-TOTAL_FORMS": "5", "pt-INITIAL_FORMS": "3", "pt-MIN_NUM_FORMS": "0", "pt-MAX_NUM_FORMS": "1000"}
        for i, (p, ref, got) in enumerate(zip(pts, ("40.0", "70.0", "100.0"), ("40.2", "69.9", "100.3"))):
            data.update({f"pt-{i}-id": str(p.pk), f"pt-{i}-record": str(rec.pk), f"pt-{i}-quantity": p.quantity,
                         f"pt-{i}-unit": p.unit, f"pt-{i}-tolerance": str(p.tolerance),
                         f"pt-{i}-reference_value": ref, f"pt-{i}-measured_value": got})
        for i in (3, 4):
            data.update({f"pt-{i}-quantity": "", f"pt-{i}-unit": "", f"pt-{i}-tolerance": "",
                         f"pt-{i}-reference_value": "", f"pt-{i}-measured_value": ""})
        self.client.post(reverse("catalog:calibration_edit", args=[rec.pk]), data)
        rec.refresh_from_db()
        self.assertEqual(rec.awaiting_readings, 0)
        self.assertTrue(rec.outcome)
        self.assertEqual(rec.performed_by, self.mgr)
        self.issue(rec)
        rec.refresh_from_db()
        self.assertTrue(rec.is_issued)
        self.inst.refresh_from_db()
        self.assertEqual(str(self.inst.last_calibrated_at), "2026-12-17")
        self.assertEqual(str(self.inst.calibration_due_date), "2027-12-17")


@override_settings(GEOIP_LOOKUP=False)
class CalibrationAddonAndIssuerTests(AdminIssueMixin, Base):
    def setUp(self):
        super().setUp()
        self.setup_addon()
        self.inst = Instrument.objects.create(name="AWD-18A Density Tester", lab=self.lab, serial_number="SN-9",
                                              instrument_type="Density")
        self.as_user(self.mgr)

    def test_lab_manager_cannot_issue(self):
        self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data())
        rec = CalibrationRecord.objects.get(instrument=self.inst)
        page = self.client.get(reverse("catalog:calibration_detail", args=[rec.pk]))
        self.assertNotContains(page, ">Issue certificate<")
        self.assertContains(page, "An administrator issues the certificate")
        self.client.post(reverse("catalog:calibration_issue", args=[rec.pk]))
        rec.refresh_from_db()
        self.assertFalse(rec.is_issued)
        self.issue(rec)
        rec.refresh_from_db()
        self.assertTrue(rec.is_issued)

    def test_lab_without_addon_has_no_inhouse_calibration(self):
        self.lab.calibration_addon = False
        self.lab.save()
        page = self.client.get(reverse("catalog:instrument_detail", args=[self.inst.pk]))
        self.assertNotContains(page, "Calibrate in-house")
        self.assertContains(page, "are an add-on")
        self.assertContains(page, "Calibrated by an outside company?")
        r = self.client.get(reverse("catalog:calibration_new", args=[self.inst.pk]))
        self.assertRedirects(r, reverse("catalog:instrument_detail", args=[self.inst.pk]))
        self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data())
        self.assertFalse(CalibrationRecord.objects.filter(instrument=self.inst).exists())

    def test_admin_can_calibrate_for_a_lab_without_addon(self):
        self.lab.calibration_addon = False
        self.lab.save()
        self.client.logout()
        self.client.force_login(self.admin)
        page = self.client.get(reverse("catalog:instrument_detail", args=[self.inst.pk]))
        self.assertContains(page, "Calibrate in-house")


@override_settings(GEOIP_LOOKUP=False)
class CalibrationCertificateProfessionalTests(AdminIssueMixin, Base):
    def setUp(self):
        super().setUp()
        self.setup_addon()
        self.inst = Instrument.objects.create(name="AWD-18A Density Tester", lab=self.lab, serial_number="SN-31",
                                              instrument_type="Density")
        self.as_user(self.mgr)

    def test_adjusted_qr_and_public_verification(self):
        from reports.verify import token
        self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data(adjusted="YES"))
        rec = CalibrationRecord.objects.get(instrument=self.inst)
        self.assertEqual(rec.adjusted, "YES")
        self.issue(rec)
        rec.refresh_from_db()
        from django.test import Client
        anon = Client()
        ok = anon.get(reverse("verify_certificate", args=[rec.certificate_number, token(rec.certificate_number)]))
        self.assertContains(ok, "Genuine calibration certificate")
        self.assertContains(ok, "SN-31")
        bad = anon.get(reverse("verify_certificate", args=[rec.certificate_number, "nope"]))
        self.assertEqual(bad.status_code, 404)

    def test_certificate_statements(self):
        from django.template.loader import render_to_string

        from catalog.views import _point_rows
        from reports.views import letterhead_context

        _, rec = (self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data()),
                  None)
        rec = CalibrationRecord.objects.get(instrument=self.inst)
        ctx = letterhead_context(self.lab)
        ctx.update(record=rec, instrument=self.inst, points=_point_rows(rec), failed=0, performer="Lena", issuer="",
                   methods=[], form_ref="DLS-CAL-F01 Rev 1", interval_months=12, verify_qr="data:image/png;base64,x")
        html = render_to_string("catalog/calibration_pdf.html", ctx)
        for text in ("Traceability:", "Decision rule:", "DLS-CAL-F01 Rev 1", "No: results as found", "12 months",
                     "Scan to verify"):
            self.assertIn(text, html)


@override_settings(GEOIP_LOOKUP=False)
class CalibrationAmendDeleteTests(AdminIssueMixin, Base):
    def setUp(self):
        super().setUp()
        self.setup_addon()
        self.inst = Instrument.objects.create(name="AWD-02 Flash Point Tester", lab=self.lab, serial_number="FP-1",
                                              instrument_type="Flash point")
        self.as_user(self.mgr)
        self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data())
        self.rec = CalibrationRecord.objects.get(instrument=self.inst)
        self.issue(self.rec)
        self.rec.refresh_from_db()

    def as_admin(self):
        self.client.logout()
        self.client.force_login(self.admin)

    def amend_data(self, **kw):
        pts = list(self.rec.points.order_by("order", "pk"))
        data = post_data(**{"pt-TOTAL_FORMS": str(len(pts)), "pt-INITIAL_FORMS": str(len(pts))})
        for k in [k for k in data if k.startswith("pt-2-")]:
            del data[k]
        for i, p in enumerate(pts):
            data[f"pt-{i}-id"] = str(p.pk)
        data.update(kw)
        return data

    def test_lab_staff_cannot_amend_or_delete_issued(self):
        self.assertEqual(self.client.get(reverse("catalog:calibration_edit", args=[self.rec.pk])).status_code, 302)
        self.client.post(reverse("catalog:calibration_delete", args=[self.rec.pk]),
                         {"reason": "x", "confirm_number": self.rec.certificate_number})
        self.assertTrue(CalibrationRecord.objects.filter(pk=self.rec.pk).exists())

    def test_admin_amends_with_reason_and_revision(self):
        self.as_admin()
        no_reason = self.client.post(reverse("catalog:calibration_edit", args=[self.rec.pk]),
                                     self.amend_data(**{"pt-0-measured_value": "800.1"}))
        self.assertContains(no_reason, "Give the reason")
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.revision, 0)
        resp = self.client.post(reverse("catalog:calibration_edit", args=[self.rec.pk]),
                                self.amend_data(**{"pt-0-measured_value": "800.1", "amend_reason": "Reading mistyped"}))
        self.assertRedirects(resp, reverse("catalog:calibration_detail", args=[self.rec.pk]), fetch_redirect_response=False)
        self.rec.refresh_from_db()
        number = self.rec.certificate_number
        self.assertEqual((self.rec.revision, self.rec.amendment_reason, self.rec.amended_by), (1, "Reading mistyped", self.admin))
        self.assertEqual(self.rec.points.order_by("order", "pk").first().measured_value, 800.1)
        self.assertEqual(self.rec.certificate_number, number)
        from .models import CalibrationCertificateLog
        self.assertEqual(CalibrationCertificateLog.objects.get().action, "AMENDED")
        page = self.client.get(reverse("catalog:calibration_detail", args=[self.rec.pk]))
        self.assertContains(page, "Revision 1")
        self.assertContains(page, "Certificate history")
        from reports.verify import token
        from django.test import Client
        v = Client().get(reverse("verify_certificate", args=[number, token(number)]))
        self.assertContains(v, "Rev 1")

    def test_admin_deletes_issued_with_reason_and_number_is_withdrawn(self):
        from reports.verify import token
        from django.test import Client
        number = self.rec.certificate_number
        self.as_admin()
        r = self.client.post(reverse("catalog:calibration_delete", args=[self.rec.pk]), {"reason": "Set points used"})
        self.assertContains(r, "to confirm")
        r = self.client.post(reverse("catalog:calibration_delete", args=[self.rec.pk]),
                             {"reason": "Set points used", "confirm_number": number.lower()})
        self.assertRedirects(r, reverse("catalog:instrument_detail", args=[self.inst.pk]), fetch_redirect_response=False)
        self.assertFalse(CalibrationRecord.objects.filter(pk=self.rec.pk).exists())
        v = Client().get(reverse("verify_certificate", args=[number, token(number)]))
        self.assertContains(v, "Certificate withdrawn")
        self.assertContains(v, "AWD-02 Flash Point Tester")
        # the number is never given out again
        self.as_user(self.mgr)
        self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data())
        new = CalibrationRecord.objects.get(instrument=self.inst)
        self.issue(new)
        new.refresh_from_db()
        self.assertNotEqual(new.certificate_number, number)
        self.assertEqual(int(new.certificate_number[-4:]), int(number[-4:]) + 1)

    def test_lab_staff_can_delete_a_draft(self):
        self.client.post(reverse("catalog:calibration_new", args=[self.inst.pk]), post_data())
        draft = CalibrationRecord.objects.filter(instrument=self.inst, certificate_number=None).get()
        r = self.client.post(reverse("catalog:calibration_delete", args=[draft.pk]))
        self.assertRedirects(r, reverse("catalog:instrument_detail", args=[self.inst.pk]), fetch_redirect_response=False)
        self.assertFalse(CalibrationRecord.objects.filter(pk=draft.pk).exists())
