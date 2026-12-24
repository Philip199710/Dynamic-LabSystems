"""The QR code on sample labels opens the certificate PDF."""

from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.models import FuelType
from labs.testing import default_lab, login_lab_user, make_lab_user
from reports.models import Certificate
from reports.verify import label_coa_url, label_token
from samples.models import Sample


@override_settings(GEOIP_LOOKUP=False)
class LabelQrTests(TestCase):
    def setUp(self):
        self.lab = default_lab()
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.sample = Sample.objects.create(fuel_type=fuel, source="Tank 4", lab=self.lab)
        self.url = label_coa_url(self.sample)

    def test_before_issue_shows_not_issued_and_no_results(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Certificate not issued yet")
        self.assertContains(resp, self.sample.sample_id)

    def test_after_issue_opens_the_pdf_without_signing_in(self):
        user = make_lab_user("mgr")
        Certificate.objects.create(sample=self.sample, issued_by=user)
        resp = self.client.get(self.url)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertIn("inline", resp["Content-Disposition"])

    def test_wrong_or_guessed_code_is_refused(self):
        bad = reverse("label_certificate", args=[self.sample.pk, "0" * 16])
        self.assertEqual(self.client.get(bad).status_code, 404)
        other = reverse("label_certificate", args=[self.sample.pk + 1, label_token(self.sample.pk)])
        self.assertEqual(self.client.get(other).status_code, 404)

    def test_label_qr_points_to_the_certificate_link(self):
        user = make_lab_user("tech", password="Pw-12345678!")
        login_lab_user(self.client, user)
        page = self.client.get(reverse("samples:label", args=[self.sample.pk]))
        self.assertEqual(page.context["labels"][0]["url"], "http://testserver" + reverse(
            "label_certificate", args=[self.sample.pk, label_token(self.sample.pk)]))
        self.assertContains(page, "Scan for certificate")


@override_settings(GEOIP_LOOKUP=False)
class CertificateWordingAndFooterTests(TestCase):
    def setUp(self):
        self.lab = default_lab()
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.sample = Sample.objects.create(fuel_type=fuel, source="Tank 4", lab=self.lab)
        self.user = make_lab_user("mgr", password="Pw-12345678!", first_name="Lena", last_name="Ramirez")

    def coa_html(self):
        from reports import views as rv
        from django.template.loader import render_to_string

        return render_to_string("reports/coa_pdf.html", rv.coa_context(self.sample))

    def test_draft_says_it_is_not_a_certificate(self):
        html = self.coa_html()
        self.assertIn("Notes and disclaimer", html)
        self.assertIn("not taken by the laboratory", html)
        self.assertIn("must not be issued to the customer", html)
        self.assertNotIn("valid without a signature", html)

    def test_issued_certificate_names_who_issued_it(self):
        Certificate.objects.create(sample=self.sample, issued_by=self.user)
        html = self.coa_html()
        self.assertIn("valid without a signature", html)
        self.assertIn("Lena Ramirez", html)
        self.assertIn("Dynamic APAC Company Limited", html)

    def test_site_footer_shows_company_details(self):
        login_lab_user(self.client, self.user)
        page = self.client.get(reverse("samples:list"))
        for text in ("Dynamic APAC Company Limited", "Bangkok 10110, Thailand", "VAT No. 0105568182425", "info@dynamicapac.com"):
            self.assertContains(page, text)
