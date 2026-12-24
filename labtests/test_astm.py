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


class EntryHelpers:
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


@override_settings(GEOIP_LOOKUP=False)
class EntryTests(EntryHelpers, Base):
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
        self.assertIn('<span class="rt-value mono">70.0</span>', page)
        self.assertIn("Entered by", page)
        self.assertIn('class="specbar', page)
        self.assertIn("reported 70.0", page)
        coa = self.client.get(reverse("reports:coa_preview", args=[self.sample.pk])).content.decode()
        self.assertIn("<b>70.0</b>", coa)
        self.assertIn("ASTM E29", coa)


class DensityConversionTests(SimpleTestCase):
    """ASTM D1250 (API 2540, 1980) volume correction, checked against Measurement Canada's published tables."""

    def test_jet_fuel_table_54b_at_800(self):
        published = {-20: 1.0322, 0: 1.0139, 10: 1.0046, 20: 0.9953, 25: 0.9907, 30: 0.9860, 35: 0.9813, 40: 0.9766}
        for t, vcf in published.items():
            self.assertEqual(round(astm.vcf_15(800, t, astm.TABLE_PRODUCTS), 4), vcf, t)

    def test_gasoline_table_54b_at_710(self):
        published = {-20: 1.0450, 0: 1.0195, 10: 1.0065, 20: 0.9935, 30: 0.9803, 40: 0.9671}
        for t, vcf in published.items():
            self.assertEqual(round(astm.vcf_15(710, t, astm.TABLE_PRODUCTS), 4), vcf, t)

    def test_observed_density_converts_back_exactly(self):
        for table, rho15 in ((astm.TABLE_PRODUCTS, 845.0), (astm.TABLE_CRUDE, 870.0), (astm.TABLE_LUBES, 880.0)):
            observed = rho15 * astm.vcf_15(rho15, 32.0, table)
            self.assertAlmostEqual(astm.density_15_from_observed(observed, 32.0, table), rho15, places=6)

    def test_hydrometer_glass_correction(self):
        self.assertEqual(astm.hydrometer_glass_correction(15, 15), 1.0)
        self.assertAlmostEqual(astm.hydrometer_glass_correction(35, 15), 1 - 0.000023 * 20 - 0.00000002 * 400)

    def test_reading_to_density_at_20(self):
        at_ref, at_15, glass = astm.d1298_density(794.0, 28.5, 15, 20, astm.TABLE_PRODUCTS)
        self.assertAlmostEqual(glass, 794.0 * astm.hydrometer_glass_correction(28.5, 15))
        self.assertAlmostEqual(at_ref, at_15 * astm.vcf_15(at_15, 20, astm.TABLE_PRODUCTS))
        self.assertGreater(at_15, at_ref)  # oil is less dense at 20 than at 15
        self.assertEqual(round(at_ref, 1), 800.1)


@override_settings(GEOIP_LOOKUP=False)
class HydrometerEntryTests(EntryHelpers, Base):
    def d1298(self):
        return self.method(code="D1298X", standard_reference="ASTM D1298", unit="kg/m\u00b3", report_step=0.1,
                           repeatability_limit=0.5, calculation=astm.CALC_D1298, reference_temperature=20)

    def test_hydrometer_reading_is_converted_to_20c(self):
        _, r = self.enter(self.d1298(), {"value": 794.0, "test_temperature_c": 28.5, "hydrometer_base_c": "15"})
        self.assertEqual(r.value, 800.1)
        self.assertAlmostEqual(r.raw_inputs["density_15"], 803.773, places=2)
        self.assertIn("Table 54B", r.working)
        self.assertIn("converted to 20", r.working)

    def test_replicate_hydrometer_readings_checked_after_conversion(self):
        resp, r = self.enter(self.d1298(), {"replicate_values": "794.0, 795.0", "test_temperature_c": 28.5})
        self.assertIsNone(r)
        self.assertContains(resp, "more than this method allows")

    def test_temperature_outside_the_tables_is_refused(self):
        resp, r = self.enter(self.d1298(), {"value": 794.0, "test_temperature_c": 120})
        self.assertIsNone(r)
        self.assertContains(resp, "conversion covers")

    def test_product_outside_d1250_takes_the_density_as_entered(self):
        self.fuel.density_table = astm.TABLE_NONE
        self.fuel.save()
        _, r = self.enter(self.d1298(), {"value": 880.04, "test_temperature_c": 20})
        self.assertEqual(r.value, 880.0)
        self.assertNotIn("density_15", r.raw_inputs)


class RepeatabilityFormulaTests(SimpleTestCase):
    def m(self, **kw):
        return TestMethod(code="x", name="x", standard_reference="x", unit="x", **kw)

    def test_sediment_d473(self):
        self.assertAlmostEqual(self.m(repeatability_limit=0.017, repeatability_slope=0.255).repeatability_at(0.10), 0.0425)

    def test_conductivity_d2624_matches_table_1(self):
        m = self.m(repeatability_slope=0.089, repeatability_power=0.879, report_step=1)
        for level, table in ((100, 5), (500, 21), (1500, 55)):
            self.assertAlmostEqual(m.repeatability_at(level), table, delta=0.15)
        self.assertEqual(m.repeatability_at(5), 1)  # never tighter than one reporting step

    def test_no_repeatability_set(self):
        self.assertIsNone(self.m().repeatability_at(10))


@override_settings(GEOIP_LOOKUP=False)
class EntryScreenTests(EntryHelpers, Base):
    def test_live_preview_shows_rounded_value_and_verdict(self):
        m = self.method(report_step=0.5)
        SpecLimit.objects.create(test_method=m, fuel_type=self.fuel, max_value=70)
        st = SampleTest.objects.create(sample=self.sample, test_method=m)
        self.as_user(self.analyst)
        d = self.client.post(reverse("labtests:preview_result", args=[st.pk]), {"value": "70.3"}).json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["reported"], "70.5")
        self.assertEqual(d["verdict"], "fail")
        self.assertFalse(TestResult.objects.filter(sample_test=st).exists())  # preview never saves

    def test_preview_explains_problems(self):
        m = self.method(report_step=0.1, plausible_min=600, plausible_max=1100, unit="kg/m\u00b3")
        st = SampleTest.objects.create(sample=self.sample, test_method=m)
        self.as_user(self.analyst)
        d = self.client.post(reverse("labtests:preview_result", args=[st.pk]), {"value": "8351"}).json()
        self.assertFalse(d["ok"])
        self.assertIn("outside the usual range", d["message"])
        empty = self.client.post(reverse("labtests:preview_result", args=[st.pk]), {}).json()
        self.assertEqual(empty["message"], "")

    def test_preview_warns_about_uncalibrated_instrument(self):
        from catalog.models import Instrument

        inst = Instrument.objects.create(name="Tester 1", lab=self.lab)
        m = self.method(report_step=0.5, plausible_min=0, plausible_max=400)
        st = SampleTest.objects.create(sample=self.sample, test_method=m)
        self.as_user(self.analyst)
        d = self.client.post(reverse("labtests:preview_result", args=[st.pk]), {"value": "70", "instrument": inst.pk}).json()
        self.assertIn("no calibration on record", d["instrument_warning"])
        bad = self.client.post(reverse("labtests:preview_result", args=[st.pk]), {"value": "-999", "instrument": inst.pk}).json()
        self.assertIn("no calibration on record", bad["instrument_warning"])
        self.assertIn("outside the usual range", bad["message"])

    def test_save_and_next_opens_the_next_test_on_the_sample(self):
        a, b = self.method(), self.method()
        st_a = SampleTest.objects.create(sample=self.sample, test_method=a)
        st_b = SampleTest.objects.create(sample=self.sample, test_method=b)
        self.as_user(self.analyst)
        page = self.client.get(reverse("labtests:enter_result", args=[st_a.pk]))
        self.assertContains(page, "Save &amp; next test")
        resp = self.client.post(reverse("labtests:enter_result", args=[st_a.pk]), {"value": 70, "then": "next"})
        self.assertRedirects(resp, reverse("labtests:enter_result", args=[st_b.pk]), fetch_redirect_response=False)
        last = self.client.post(reverse("labtests:enter_result", args=[st_b.pk]), {"value": 71, "then": "next"})
        self.assertRedirects(last, reverse("labtests:my_worklist"), fetch_redirect_response=False)


@override_settings(GEOIP_LOOKUP=False)
class ScreenLayoutTests(EntryHelpers, Base):
    def test_sample_page_shows_progress_and_hides_delete_in_menu(self):
        m = self.method(report_step=0.5)
        SpecLimit.objects.create(test_method=m, fuel_type=self.fuel, max_value=70)
        self.enter(m, {"value": 75})
        self.method()  # second test, not entered
        SampleTest.objects.create(sample=self.sample, test_method=TestMethod.objects.last())
        self.as_user(self.mgr)
        html = self.client.get(reverse("samples:detail", args=[self.sample.pk])).content.decode()
        self.assertIn("1 of 2 tests done", html)
        self.assertIn("1 out of spec", html)
        self.assertIn('class="more-menu"', html)
        self.assertIn("Enter next result", html)

    def test_empty_sample_shows_a_helpful_empty_state(self):
        self.as_user(self.mgr)
        html = self.client.get(reverse("samples:detail", args=[self.sample.pk])).content.decode()
        self.assertIn("No tests on this sample yet", html)
        self.assertNotIn("Drawn from", html)  # empty detail rows are hidden

    def test_sample_list_shows_test_progress(self):
        m = self.method(report_step=0.5)
        self.enter(m, {"value": 70})
        self.as_user(self.mgr)
        html = self.client.get(reverse("samples:list")).content.decode()
        self.assertIn("1/1", html)
        self.assertIn("all in spec", html)

    def test_instrument_list_sorts_problems_first(self):
        from datetime import timedelta

        from django.utils import timezone

        from catalog.models import CalibrationRecord, Instrument

        ok = Instrument.objects.create(name="A good one", lab=self.lab)
        CalibrationRecord.objects.create(instrument=ok, performed_at=timezone.localdate() - timedelta(days=10),
                                         next_due_date=timezone.localdate() + timedelta(days=300))
        late = Instrument.objects.create(name="Z late one", lab=self.lab)
        CalibrationRecord.objects.create(instrument=late, performed_at=timezone.localdate() - timedelta(days=400),
                                         next_due_date=timezone.localdate() - timedelta(days=5))
        Instrument.objects.create(name="M never", lab=self.lab)
        ok.refresh_from_db(); late.refresh_from_db()
        self.assertEqual(ok.calibration_state, "ok")
        self.assertEqual(late.calibration_state, "overdue")
        self.as_user(self.mgr)
        html = self.client.get(reverse("catalog:instrument_list")).content.decode()
        self.assertLess(html.index("Z late one"), html.index("M never"))
        self.assertLess(html.index("M never"), html.index("A good one"))
        self.assertIn("No calibration on record", html)


class SpecPositionTests(SimpleTestCase):
    def lim(self, lo=None, hi=None):
        return SpecLimit(min_value=lo, max_value=hi)

    def test_two_sided_band_and_mark(self):
        p = self.lim(715.4, 770.7).position(752.2)
        self.assertAlmostEqual(p["band_left"], 16.7, delta=0.1)
        self.assertAlmostEqual(p["band_width"], 66.7, delta=0.1)
        self.assertTrue(p["band_left"] < p["mark"] < p["band_left"] + p["band_width"])
        self.assertFalse(p["clipped"])

    def test_max_only_result_inside_and_outside(self):
        inside = self.lim(hi=70).position(63)
        self.assertLess(inside["mark"], inside["band_left"] + inside["band_width"])
        outside = self.lim(hi=70).position(75)
        self.assertGreater(outside["mark"], outside["band_left"] + outside["band_width"])

    def test_min_only(self):
        p = self.lim(lo=93).position(61.5)
        self.assertLess(p["mark"], p["band_left"])

    def test_no_limit_or_value(self):
        self.assertIsNone(self.lim().position(5))
        self.assertIsNone(self.lim(hi=1).position(None))

    def test_far_outside_is_clipped_to_the_edge(self):
        p = self.lim(715.4, 770.7).position(9000)
        self.assertTrue(p["clipped"])
        self.assertEqual(p["mark"], 98.5)


@override_settings(GEOIP_LOOKUP=False)
class MeniscusGuardTests(EntryHelpers, Base):
    def test_large_meniscus_correction_is_refused_with_a_clear_message(self):
        m = self.method(code="D1298M", standard_reference="ASTM D1298", unit="kg/m\u00b3", report_step=0.1,
                        calculation=astm.CALC_D1298, reference_temperature=20)
        resp, r = self.enter(m, {"value": 795.0, "test_temperature_c": 20, "meniscus_correction": 1075})
        self.assertIsNone(r)
        self.assertContains(resp, "Leave this")
        self.assertContains(resp, "The value is correct")

    def test_small_meniscus_correction_is_accepted(self):
        m = self.method(code="D1298N", standard_reference="ASTM D1298", unit="kg/m\u00b3", report_step=0.1,
                        calculation=astm.CALC_D1298, reference_temperature=20)
        _, r = self.enter(m, {"value": 795.0, "test_temperature_c": 20, "meniscus_correction": 0.7})
        self.assertEqual(r.raw_inputs["meniscus_correction"], 0.7)


    def test_technician_can_override_and_save_unconverted(self):
        m = self.method(code="D1298O", standard_reference="ASTM D1298", unit="kg/m\u00b3", report_step=0.1,
                        calculation=astm.CALC_D1298, reference_temperature=20)
        resp, r = self.enter(m, {"value": 653, "test_temperature_c": 20, "meniscus_correction": 1075})
        self.assertIsNone(r)
        st = SampleTest.objects.get(test_method=m)
        self.client.post(reverse("labtests:enter_result", args=[st.pk]),
                         {"value": 653, "test_temperature_c": 20, "meniscus_correction": 1075, "confirm_value": "on"})
        r = TestResult.objects.get(sample_test=st)
        self.assertEqual(r.value, 1728.0)
        self.assertTrue(r.raw_inputs["not_converted"])
        self.assertIn("without ASTM D1250 conversion", r.notes)
        self.assertIn("NOT converted", r.working)


@override_settings(GEOIP_LOOKUP=False)
class SimpleEntryTests(EntryHelpers, Base):
    def d1298(self, **kw):
        return self.method(code="D1298S" + str(TestMethod.objects.count()), standard_reference="ASTM D1298",
                           unit="kg/m\u00b3", report_step=0.1, calculation=astm.CALC_D1298, reference_temperature=20, **kw)

    def test_technician_sees_only_reading_and_temperature(self):
        from catalog.models import Instrument

        m = self.d1298()
        inst = Instrument.objects.create(name="Hydrometer set", lab=self.lab)
        inst.test_methods.add(m)
        st = SampleTest.objects.create(sample=self.sample, test_method=m)
        self.as_user(self.analyst)
        form = self.client.get(reverse("labtests:enter_result", args=[st.pk])).context["form"]
        self.assertEqual([f.name for f in form.primary_fields()], ["value", "test_temperature_c"])
        advanced = [f.name for f in form.advanced_fields()]
        for name in ("hydrometer_base_c", "meniscus_correction", "replicate_values", "instrument", "notes"):
            self.assertIn(name, advanced)
        self.assertFalse(form.advanced_open())

    def test_hydrometer_setting_comes_from_the_method(self):
        m = self.d1298(hydrometer_base_c=20.0)
        st = SampleTest.objects.create(sample=self.sample, test_method=m)
        self.as_user(self.analyst)
        page = self.client.get(reverse("labtests:enter_result", args=[st.pk])).content.decode()
        self.assertIn('<option value="20" selected>', page)

    def test_more_options_opens_when_something_inside_is_wrong(self):
        m = self.d1298()
        resp, r = self.enter(m, {"value": 795, "test_temperature_c": 20, "meniscus_correction": 1075})
        self.assertIsNone(r)
        self.assertContains(resp, '<details class="more-options" open>')
