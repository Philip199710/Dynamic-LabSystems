"""Jet A-1 alignment with ASTM D1655 / DEF STAN 91-091 and the SSCAA fuel-quality SOP."""

from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.models import FuelType, Instrument, SpecLimit, TestMethod
from labs.testing import default_lab, login_lab_user, make_lab_user
from quality.roles import grant_role_permissions
from samples.models import Sample

from .forms import ResultEntryForm, assignable_methods
from .models import SampleTest, TestResult


@override_settings(GEOIP_LOOKUP=False)
class JetA1SettingsTests(TestCase):
    def setUp(self):
        self.jet = FuelType.objects.get(code="JETA1")
        self.lab = default_lab()

    def limit(self, code):
        return SpecLimit.objects.get(fuel_type=self.jet, test_method__code=code)

    def test_flash_point_by_d56_or_d3828_and_d93_retired(self):
        self.assertEqual(self.limit("FLASH-D56").min_value, 38.0)
        self.assertEqual(self.limit("FLASH-D3828").min_value, 38.0)
        self.assertTrue(self.limit("FLASH-D93").retired)

    def test_density_reported_at_15c(self):
        lim = self.limit("DENS15-D1298")
        self.assertEqual((lim.min_value, lim.max_value), (775.0, 840.0))
        self.assertEqual(lim.test_method.reference_temperature, 15.0)
        self.assertTrue(self.limit("DENS-D1298").retired)

    def test_new_limits(self):
        self.assertEqual(self.limit("SED-D5452").max_value, 1.0)
        self.assertTrue(self.limit("SED-D473").retired)
        self.assertEqual(self.limit("DIST-RES-D86").max_value, 1.5)
        self.assertEqual(self.limit("DIST-LOSS-D86").max_value, 1.5)
        self.assertEqual(self.limit("VISC-D445-LOW").max_value, 8.0)
        self.assertEqual(self.limit("APPEAR-D4176").range_display(), "Clear and bright")
        self.assertEqual(self.limit("MICRO-D7978").range_display(), "Negligible or Moderate")

    def test_retired_tests_not_offered_and_kits_offered_without_instrument(self):
        d93 = TestMethod.objects.get(code="FLASH-D93")
        inst = Instrument.objects.create(name="PM tester", lab=self.lab)
        inst.test_methods.add(d93)
        codes = set(assignable_methods(self.jet, self.lab).values_list("code", flat=True))
        self.assertNotIn("FLASH-D93", codes)
        self.assertIn("APPEAR-D4176", codes)
        self.assertIn("MICRO-D7978", codes)
        diesel = FuelType.objects.get(code="DIESEL")
        self.assertIn("FLASH-D93", set(assignable_methods(diesel, self.lab).values_list("code", flat=True)))

    def test_old_jet_d93_result_keeps_its_verdict(self):
        s = Sample.objects.create(fuel_type=self.jet, source="Tank 1", lab=self.lab)
        st = SampleTest.objects.create(sample=s, test_method=TestMethod.objects.get(code="FLASH-D93"))
        r = TestResult.objects.create(sample_test=st, value=36.0)
        self.assertFalse(r.pass_fail)


@override_settings(GEOIP_LOOKUP=False)
class ChoiceAndRecertTests(TestCase):
    def setUp(self):
        grant_role_permissions()
        self.lab = default_lab()
        self.jet = FuelType.objects.get(code="JETA1")
        self.sample = Sample.objects.create(fuel_type=self.jet, source="Tank 3", lab=self.lab)
        self.user = make_lab_user("jet_analyst", password="x-Jet-2026-pw!")
        self.user.groups.add(Group.objects.get(name="Lab Manager"))
        login_lab_user(self.client, self.user)

    def test_appearance_is_chosen_not_typed(self):
        st = SampleTest.objects.create(sample=self.sample, test_method=TestMethod.objects.get(code="APPEAR-D4176"))
        form = ResultEntryForm(sample_test=st)
        self.assertEqual([c[1] for c in form.fields["value"].choices][1:], ["Not clear and bright", "Clear and bright"])
        self.assertNotIn("replicate_values", form.fields)
        self.client.post(reverse("labtests:enter_result", args=[st.pk]), {"value": "0"})
        r = TestResult.objects.get(sample_test=st)
        self.assertEqual(r.value_display, "Not clear and bright")
        self.assertFalse(r.pass_fail)
        page = self.client.get(reverse("samples:detail", args=[self.sample.pk]))
        self.assertContains(page, "Not clear and bright")

    def test_recertification_flag(self):
        st = SampleTest.objects.create(sample=self.sample, test_method=TestMethod.objects.get(code="FREEZE-D2386"))
        form = ResultEntryForm(sample_test=st)
        self.assertIn("supplier_value", form.fields)
        self.client.post(reverse("labtests:enter_result", args=[st.pk]), {"value": "-49.0", "supplier_value": "-53.5"})
        r = TestResult.objects.get(sample_test=st)
        self.assertEqual(r.supplier_value, -53.5)
        self.assertTrue(r.recert_exceeded)
        page = self.client.get(reverse("samples:detail", args=[self.sample.pk]))
        self.assertContains(page, "Differs from supplier certificate")

    def test_no_supplier_box_without_tolerance(self):
        st = SampleTest.objects.create(sample=self.sample, test_method=TestMethod.objects.get(code="COND-D2624"))
        self.assertNotIn("supplier_value", ResultEntryForm(sample_test=st).fields)
