"""In-house calibration with an issued calibration certificate."""

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import CalibrationPoint, CalibrationRecord, Instrument
from quality.tests import Base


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
class CalibrationCertificateTests(Base):
    def setUp(self):
        super().setUp()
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
        self.assertEqual(self.inst.calibration_state, "ok")

    def test_needs_at_least_one_point_and_reference(self):
        blank = {f"pt-{i}-{k}": "" for i in (0, 1) for k in ("quantity", "unit", "reference_value", "measured_value", "tolerance")}
        resp, rec = self.create(**blank)
        self.assertIsNone(rec)
        self.assertContains(resp, "at least one check point")
        resp, rec = self.create(reference_standard="")
        self.assertIsNone(rec)
        half = self.create(**{"pt-0-measured_value": ""})[0]
        self.assertContains(half, "This field is required")

    def test_issue_numbers_and_locks_the_certificate(self):
        _, rec = self.create()
        self.client.post(reverse("catalog:calibration_issue", args=[rec.pk]))
        rec.refresh_from_db()
        year = timezone.localdate().year
        self.assertEqual(rec.certificate_number, f"CAL-{year}-0001")
        self.assertEqual(rec.issued_by, self.mgr)
        edit = self.client.get(reverse("catalog:calibration_edit", args=[rec.pk]))
        self.assertRedirects(edit, reverse("catalog:calibration_detail", args=[rec.pk]), fetch_redirect_response=False)
        _, rec2 = self.create()
        rec2 = CalibrationRecord.objects.exclude(pk=rec.pk).get(instrument=self.inst)
        self.client.post(reverse("catalog:calibration_issue", args=[rec2.pk]))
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
        self.client.post(reverse("catalog:calibration_issue", args=[rec.pk]))
        rec.refresh_from_db()
        issued = self.client.get(reverse("catalog:calibration_pdf", args=[rec.pk]))
        self.assertIn(rec.certificate_number, issued["Content-Disposition"])

    def test_certificate_wording(self):
        from django.template.loader import render_to_string

        from catalog.views import _point_rows
        from reports.views import letterhead_context

        _, rec = self.create(**{"pt-1-measured_value": "851.2"})
        ctx = letterhead_context(self.lab)
        ctx.update(record=rec, instrument=self.inst, points=_point_rows(rec), failed=1, performer="Lena", issuer="")
        html = render_to_string("catalog/calibration_pdf.html", ctx)
        for text in ("CALIBRATION<br>CERTIFICATE", "SN-778", "Hydrometer set H-01", "800.0", "+0.3", "+1.2",
                     "must not be used", "Draft for internal review only"):
            self.assertIn(text, html)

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
