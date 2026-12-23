from django.test import TestCase
from django.urls import reverse

from catalog.models import FuelType, SpecLimit, TestMethod
from labtests.models import SampleTest, TestResult
from labs.testing import default_lab, login_lab_user, make_lab_user
from labs.models import Lab
from samples.models import Sample


class DashboardTests(TestCase):
    def setUp(self):
        self.user = make_lab_user("lena", first_name="Lena")
        login_lab_user(self.client, self.user)

    def test_empty_lab_renders(self):
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Good")
        self.assertContains(resp, "No samples received in the last 30 days")

    def test_counts_only_this_labs_samples(self):
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        other = Lab.objects.create(name="Other", code="OTH")
        Sample.objects.create(fuel_type=fuel, source="A", lab=default_lab())
        Sample.objects.create(fuel_type=fuel, source="B", lab=other)
        Sample.objects.create(fuel_type=fuel, source="C", lab=other)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.context["this_month"], 1)
        self.assertEqual(resp.context["intake_total"], 1)

    def test_live_snapshot(self):
        resp = self.client.get(reverse("dashboard:live"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("this_month", data["readouts"])
        self.assertIn("Overdue tests", data["alerts"])

    def test_live_requires_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("dashboard:live")).status_code, 302)

    def test_technical_charts_from_results(self):
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        method = TestMethod.objects.create(code="CET-T", name="Cetane T", standard_reference="ASTM D613", unit="")
        SpecLimit.objects.create(test_method=method, fuel_type=fuel, min_value=51, max_value=None)
        for value in (58.0, 40.0, 55.0):
            sample = Sample.objects.create(fuel_type=fuel, source="A", lab=default_lab())
            st = SampleTest.objects.create(sample=sample, test_method=method)
            TestResult(sample_test=st, value=value, entered_by=self.user).record(self.user)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.status_code, 200)
        qc = resp.context["qc"]
        self.assertEqual(qc["n"], 3)
        self.assertAlmostEqual(qc["center"], 66.7, places=1)
        row = resp.context["methods_qc"][0]
        self.assertEqual((row["pass"], row["fail"]), (2, 1))
        self.assertEqual(resp.context["heat_total"], 3)
        self.assertContains(resp, "Pass rate by week")
        self.assertContains(resp, "Results by test")

    def test_charts_empty_state(self):
        resp = self.client.get(reverse("dashboard:home"))
        self.assertIsNone(resp.context["qc"])
        self.assertContains(resp, "This chart appears once results")
        self.assertContains(resp, "No completed samples yet")

    def test_attention_summary_is_plain_language(self):
        from dashboard.views import _attention_summary
        items = _attention_summary([
            {"label": "Overdue tests", "count": 1, "tone": "red", "href": "#"},
            {"label": "Ready for certificate", "count": 3, "tone": "green", "href": "#"},
            {"label": "Calibration overdue", "count": 0, "tone": "amber", "href": "#"},
        ])
        self.assertEqual([i["text"] for i in items], ["1 overdue test", "3 samples ready for their COA"])

    def test_one_look_for_everyone(self):
        # Look D (dark left menu) is the only look; old ?theme= links and cookies change nothing.
        for extra in ("", "?theme=a", "?theme=c", "?theme=e", "?theme=zz"):
            resp = self.client.get(reverse("samples:list") + extra)
            self.assertContains(resp, 'class="theme-d"')
            self.assertContains(resp, "css/theme_d")
            self.assertNotContains(resp, "css/theme_c")
            self.assertNotContains(resp, "css/theme_e")
            self.assertContains(resp, 'class="statusline"')
        self.client.cookies["dl_theme"] = "a"
        self.assertContains(self.client.get(reverse("samples:list")), 'class="theme-d"')

    def test_dashboard_has_one_design(self):
        resp = self.client.get(reverse("dashboard:home") + "?look=b")
        self.assertTemplateUsed(resp, "dashboard/home.html")
        self.assertTemplateNotUsed(resp, "dashboard/home_b.html")

