"""How typed readings become the reported, judged result (ASTM practice)."""

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from catalog import astm
from catalog.models import SpecLimit, TestMethod
from labtests.models import SampleTest, TestResult
from quality.tests import Base


class AstmMathTests(SimpleTestCase):
    def test_e29_rounding_to_reporting_step(self):
        r = astm.round_to_step
        self.assertEqual(r(70.24, 0.5), 70.0)
        self.assertEqual(r(70.25, 0.5), 70.5)  # exactly half: rounds up
        self.assertEqual(r(70.26, 0.5), 70.5)
        self.assertEqual(r(-47.25, 0.5), -47.5)  # halves go away from zero
        self.assertEqual(r(835.25, 0.1), 835.3)
        self.assertEqual(r(835.249, 0.1), 835.2)
        self.assertEqual(r(1.005, 0.01), 1.01)  # no binary-float surprise
        self.assertEqual(r(54.4, 1), 54.0)
        self.assertEqual(r(54.4, None), 54.4)

    def test_formatting_follows_the_step(self):
        self.assertEqual(astm.format_value(70.0, 0.5), "70.0")
        self.assertEqual(astm.format_value(54.0, 1), "54")
        self.assertEqual(astm.format_value(0.0, 0.01), "0.00")
        self.assertEqual(astm.format_value(835.25, None), "835.25")

    def test_d86_sydney_young_correction(self):
        # 0.0009 x (101.3 - 98.0) x (273 + 70)
        self.assertAlmostEqual(astm.d86_correction(70, 98.0), 1.01871, places=5)
        self.assertAlmostEqual(astm.d86_correction(150, 101.3), 0.0)
        self.assertLess(astm.d86_correction(150, 102.0), 0)  # high pressure lowers the temperature

    def test_d93_pressure_correction(self):
        self.assertAlmostEqual(astm.d93_correction(60, 95.0), 1.575)

    def test_karl_fischer_mg_per_kg(self):
        self.assertEqual(astm.kf_mg_per_kg(250, 2.5), 100)


@override_settings(GEOIP_LOOKUP=False)
class EntryTests(Base):
    def method(self, **kw):
        defaults = dict(code="M-" + str(TestMethod.objects.count()), name="Test", standard_reference="ASTM D86", unit="\u00b0C")
        defaults.update(kw)
        m = TestMethod.objects.create(**defaults)
        return m

    def enter(self, method, data, spec=None):
        if spec:
            SpecLimit.objects.create(test_method=method, fuel_type=self.fuel, **spec)
        st = SampleTest.objects.create(sample=self.sample, test_method=method)
        self.as_user(self.analyst)
        resp = self.client.post(reverse("labtests:enter_result", args=[st.pk]), data)
        return resp, TestResult.objects.filter(sample_test=st).first()

    def test_rounded_value_is_what_gets_judged(self):
        m = self.method(report_step=0.5)
        resp, r = self.enter(m, {"value": 70.2}, spec={"max_value": 70})
        self.assertEqual(r.value, 70.0)
        self.assertAlmostEqual(r.raw_value, 70.2)
        self.assertTrue(r.pass_fail)  # 70.2 reports as 70.0: conforms to max 70

    def test_rounding_up_past_the_limit_fails(self):
        m = self.method(report_step=0.5)
        _, r = self.enter(m, {"value": 70.3}, spec={"max_value": 70})
        self.assertEqual(r.value, 70.5)
        self.assertFalse(r.pass_fail)
        self.assertEqual(r.sample_test.status, SampleTest.STATUS_FAILED_RETEST)

    def test_result_is_the_average_of_replicates(self):
        m = self.method(code="DX", standard_reference="ASTM D4052", unit="kg/m\u00b3", report_step=0.1, repeatability_limit=0.5)
        _, r = self.enter(m, {"replicate_values": "835.12, 835.33"})
        self.assertAlmostEqual(r.raw_value, 835.225)
        self.assertEqual(r.value, 835.2)
        self.assertEqual(r.raw_inputs["readings"], [835.12, 835.33])

    def test_typed_value_must_match_the_replicates(self):
        m = self.method(report_step=0.1)
        resp, r = self.enter(m, {"value": 836.0, "replicate_values": "835.1, 835.3"})
        self.assertIsNone(r)
        self.assertContains(resp, "doesn&#x27;t match the average")

    def test_d86_reading_is_corrected_to_standard_pressure(self):
        m = self.method(report_step=0.5, calculation=astm.CALC_D86)
        _, r = self.enter(m, {"value": 69.5, "pressure_kpa": 98.0})
        self.assertAlmostEqual(r.raw_value, 69.5 + 0.0009 * 3.3 * 342.5)
        self.assertEqual(r.value, 70.5)
        self.assertEqual(r.raw_inputs["pressure_kpa"], 98.0)
        self.assertIn("ASTM D86 correction", r.working)

    def test_d86_without_pressure_is_taken_as_already_corrected(self):
        m = self.method(report_step=0.5, calculation=astm.CALC_D86)
        _, r = self.enter(m, {"value": 69.5})
        self.assertEqual(r.value, 69.5)

    def test_pressure_in_wrong_units_is_caught(self):
        m = self.method(report_step=0.5, calculation=astm.CALC_D86)
        resp, r = self.enter(m, {"value": 69.5, "pressure_kpa": 1013})
        self.assertIsNone(r)
        self.assertContains(resp, "Check the units")

    def test_d93_flash_point_pressure_correction(self):
        m = self.method(standard_reference="ASTM D93", report_step=0.5, calculation=astm.CALC_D93)
        _, r = self.enter(m, {"value": 60, "pressure_kpa": 95.0})
        self.assertAlmostEqual(r.raw_value, 61.575)
        self.assertEqual(r.value, 61.5)

    def test_karl_fischer_calculated_from_micrograms_and_grams(self):
        m = self.method(standard_reference="ASTM D6304", unit="mg/kg", report_step=1, calculation=astm.CALC_KF)
        _, r = self.enter(m, {"water_ug": 251, "sample_g": 2.5})
        self.assertAlmostEqual(r.raw_value, 100.4)
        self.assertEqual(r.value, 100)

    def test_karl_fischer_typed_result_must_agree_with_inputs(self):
        m = self.method(standard_reference="ASTM D6304", unit="mg/kg", report_step=1, calculation=astm.CALC_KF)
        resp, r = self.enter(m, {"value": 150, "water_ug": 250, "sample_g": 2.5})
        self.assertIsNone(r)
        self.assertContains(resp, "is what the water found and sample mass give")

    def test_level_dependent_repeatability(self):
        # ASTM D93 Procedure A: r = 0.029 X  -> at about 61 degC, r = 1.77
        m = self.method(standard_reference="ASTM D93", report_step=0.5, repeatability_slope=0.029)
        resp, r = self.enter(m, {"replicate_values": "60, 62"})
        self.assertIsNone(r)
        self.assertContains(resp, "more than this method allows")
        m2 = self.method(standard_reference="ASTM D93", report_step=0.5, repeatability_slope=0.029)
        _, r2 = self.enter(m2, {"replicate_values": "60, 61.5"})
        self.assertFalse(r2.repeatability_exceeded)

    def test_typo_check_needs_confirmation(self):
        m = self.method(standard_reference="ASTM D4052", unit="kg/m\u00b3", report_step=0.1, plausible_min=600, plausible_max=1100)
        resp, r = self.enter(m, {"value": 8351})
        self.assertIsNone(r)
        self.assertContains(resp, "outside the usual range")
        self.assertContains(resp, "The value is correct")
        st = SampleTest.objects.get(test_method=m)
        self.client.post(reverse("labtests:enter_result", args=[st.pk]), {"value": 8351, "confirm_value": "on"})
        r = TestResult.objects.get(sample_test=st)
        self.assertEqual(r.value, 8351)
        self.assertIn("confirmed as correct", r.notes)

    def test_test_temperature_is_required_where_the_standard_reports_it(self):
        m = self.method(standard_reference="ASTM D2624", unit="pS/m", report_step=1, calculation=astm.CALC_TEMP)
        resp, r = self.enter(m, {"value": 254})
        self.assertIsNone(r)
        st = SampleTest.objects.get(test_method=m)
        self.client.post(reverse("labtests:enter_result", args=[st.pk]), {"value": 254.4, "test_temperature_c": 21.5})
        r = TestResult.objects.get(sample_test=st)
        self.assertEqual(r.value, 254)
        self.assertIn("tested at 21.5", r.working)

    def test_editing_shows_the_typed_reading_not_the_corrected_one(self):
        m = self.method(report_step=0.5, calculation=astm.CALC_D86)
        _, r = self.enter(m, {"value": 69.5, "pressure_kpa": 98.0})
        page = self.client.get(reverse("labtests:enter_result", args=[r.sample_test_id])).content.decode()
        self.assertIn('value="69.5"', page)
        self.assertIn('value="98.0"', page)
        # re-saving unchanged keeps the same result
        self.client.post(reverse("labtests:enter_result", args=[r.sample_test_id]), {"value": 69.5, "pressure_kpa": 98.0})
        r.refresh_from_db()
        self.assertEqual(r.value, 70.5)

    def test_sample_page_and_certificate_show_the_reported_value(self):
        m = self.method(report_step=0.5)
        _, r = self.enter(m, {"value": 70.2}, spec={"max_value": 70})
        self.as_user(self.mgr)
        page = self.client.get(reverse("samples:detail", args=[self.sample.pk])).content.decode()
        self.assertIn("70.0 \u00b0C", page)
        self.assertIn("reported 70.0", page)
        coa = self.client.get(reverse("reports:coa_preview", args=[self.sample.pk])).content.decode()
        self.assertIn("<b>70.0</b>", coa)
        self.assertIn("ASTM E29", coa)
