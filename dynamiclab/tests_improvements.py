"""Tests for the December 2026 improvements: faster pages, paging, export,
password reset, the wrong-password limit, error pages and the certificate email."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Client as LabClient, ClientProfile
from catalog.models import FuelType, SpecLimit, TestMethod
from labs.models import LoginEvent
from labs.testing import default_lab, login_lab_user, make_lab_user
from labtests.models import SampleTest, TestResult
from reports.models import Certificate
from samples.models import Sample

User = get_user_model()
PW = "Lab-pass-2026!"


def make_results(lab, user, n_samples, methods=3):
    """n_samples samples, each with a result for the same `methods` test methods."""
    fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
    ms = []
    for i in range(methods):
        m, made = TestMethod.objects.get_or_create(code=f"M{i}", defaults={"name": f"Method {i}", "standard_reference": "ASTM", "unit": "u"})
        if made:
            SpecLimit.objects.create(test_method=m, fuel_type=fuel, min_value=10, max_value=20)
        ms.append(m)
    samples = []
    for i in range(n_samples):
        s = Sample.objects.create(fuel_type=fuel, source=f"Tank {i}", lab=lab)
        for m in ms:
            st = SampleTest.objects.create(sample=s, test_method=m)
            TestResult.objects.create(sample_test=st, value=15 if i % 4 else 25, entered_by=user)
        samples.append(s)
    return samples


@override_settings(GEOIP_LOOKUP=False)
class FastPagesTests(TestCase):
    """Pages must not make one database call per result (that's what made them slow)."""

    def setUp(self):
        self.lab = default_lab()
        self.user = make_lab_user("mgr", password=PW, is_staff=True, is_superuser=True)
        login_lab_user(self.client, self.user)

    def queries(self, url):
        with CaptureQueriesContext(connection) as q:
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, url)
        return len(q)

    def test_analytics_calls_do_not_grow_with_results(self):
        make_results(self.lab, self.user, 5)
        small = self.queries(reverse("dashboard:analytics_index"))
        make_results(self.lab, self.user, 25)
        self.assertEqual(self.queries(reverse("dashboard:analytics_index")), small)

    def test_certificate_calls_do_not_grow_with_history(self):
        samples = make_results(self.lab, self.user, 4)
        small = self.queries(reverse("reports:coa_preview", args=[samples[-1].pk]))
        make_results(self.lab, self.user, 25)  # much more history behind each trend chart
        self.assertEqual(self.queries(reverse("reports:coa_preview", args=[samples[-1].pk])), small)


@override_settings(GEOIP_LOOKUP=False)
class ListPagingAndExportTests(TestCase):
    def setUp(self):
        self.lab = default_lab()
        self.user = make_lab_user("mgr", password=PW, is_staff=True)
        login_lab_user(self.client, self.user)
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        for i in range(60):
            Sample.objects.create(fuel_type=fuel, source=f"=HYPERLINK(evil) {i}" if i == 0 else f"Tank {i}", lab=self.lab)

    def test_samples_list_shows_50_per_page(self):
        resp = self.client.get(reverse("samples:list"))
        self.assertEqual(len(resp.context["samples"]), 50)
        self.assertContains(resp, "Page 1 of 2")
        resp = self.client.get(reverse("samples:list") + "?page=2")
        self.assertEqual(len(resp.context["samples"]), 10)

    def test_search_covers_every_page(self):
        resp = self.client.get(reverse("samples:list") + "?q=Tank 5")
        ids = {s.source for s in resp.context["samples"]}
        self.assertIn("Tank 5", ids)
        self.assertIn("Tank 55", ids)
        self.assertNotIn("Tank 7", ids)

    def test_page_links_keep_the_filter(self):
        resp = self.client.get(reverse("samples:list") + "?q=Tank")
        self.assertContains(resp, "?q=Tank&amp;page=2")

    def test_samples_export_is_excel_friendly_and_safe(self):
        resp = self.client.get(reverse("samples:export_samples"))
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        body = resp.content.decode("utf-8")
        self.assertTrue(body.startswith("\ufeff"))
        lines = body.lstrip("\ufeff").splitlines()
        self.assertEqual(len(lines), 61)
        self.assertIn("'=HYPERLINK(evil) 0", body)  # can't run as a formula in Excel

    def test_results_export_has_verdicts_and_date_filter(self):
        make_results(self.lab, self.user, 2, methods=1)
        body = self.client.get(reverse("samples:export_results")).content.decode("utf-8-sig")
        self.assertIn("Out of spec", body)
        self.assertIn("Pass", body)
        empty = self.client.get(reverse("samples:export_results") + "?from=2099-01-01").content.decode("utf-8-sig")
        self.assertEqual(len(empty.splitlines()), 1)

    def test_export_only_includes_this_labs_samples(self):
        from labs.models import Lab
        other = Lab.objects.create(name="Other lab", code="OTH")
        fuel = FuelType.objects.first()
        Sample.objects.create(fuel_type=fuel, source="Other lab sample", lab=other)
        body = self.client.get(reverse("samples:export_samples")).content.decode("utf-8-sig")
        self.assertNotIn("Other lab sample", body)

    def test_worklist_pages(self):
        fuel = FuelType.objects.first()
        m = TestMethod.objects.create(code="X", name="Flash point", standard_reference="ASTM", unit="C")
        for s in Sample.objects.filter(lab=self.lab):
            SampleTest.objects.create(sample=s, test_method=m)
        resp = self.client.get(reverse("labtests:my_worklist") + "?view=all")
        self.assertEqual(len(resp.context["tests"]), 50)
        self.assertContains(resp, "?view=all&amp;page=2")
        self.assertIsNotNone(fuel)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", GEOIP_LOOKUP=False,
)
class PasswordResetTests(TestCase):
    def test_staff_can_reset_by_email(self):
        user = make_lab_user("chem", password=PW, email="chem@lab.test")
        resp = self.client.post(reverse("password_reset"), {"email": "chem@lab.test"})
        self.assertRedirects(resp, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        link = next(line for line in mail.outbox[0].body.splitlines() if "/reset/" in line).strip()
        path = link.split("://", 1)[1].split("/", 1)[1]
        page = self.client.get("/" + path, follow=True)
        self.assertContains(page, "Choose a new password")
        self.client.post(page.redirect_chain[-1][0], {"new_password1": "Fresh-pass-2027!", "new_password2": "Fresh-pass-2027!"})
        user.refresh_from_db()
        self.assertTrue(user.check_password("Fresh-pass-2027!"))

    def test_unknown_email_gives_the_same_answer(self):
        resp = self.client.post(reverse("password_reset"), {"email": "nobody@nowhere.test"})
        self.assertRedirects(resp, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_sign_in_pages_link_to_it(self):
        for name in ("login", "dynamic_login", "accounts:client_login"):
            self.assertContains(self.client.get(reverse(name)), reverse("password_reset"))


@override_settings(GEOIP_LOOKUP=False)
class WrongPasswordLimitTests(TestCase):
    def setUp(self):
        make_lab_user("chem", password=PW)

    def attempt(self, password, client=None):
        return (client or self.client).post(reverse("login"), {"username": "chem", "password": password})

    def test_five_wrong_passwords_pause_the_login(self):
        for _ in range(5):
            self.attempt("wrong")
        resp = self.attempt(PW)  # even the right password waits
        self.assertContains(resp, "Too many wrong passwords")
        self.assertFalse(resp.wsgi_request.user.is_authenticated)

    def test_four_wrong_passwords_are_fine(self):
        for _ in range(4):
            self.attempt("wrong")
        self.assertEqual(self.attempt(PW).status_code, 302)

    def test_pause_ends_after_15_minutes(self):
        for _ in range(5):
            self.attempt("wrong")
        from django.utils import timezone
        LoginEvent.objects.update(created_at=timezone.now() - timezone.timedelta(minutes=16))
        self.assertEqual(self.attempt(PW).status_code, 302)

    def test_retrying_while_paused_does_not_extend_the_pause(self):
        from django.utils import timezone
        for _ in range(5):
            self.attempt("wrong")
        LoginEvent.objects.update(created_at=timezone.now() - timezone.timedelta(minutes=10))
        for _ in range(3):  # user keeps trying while paused
            self.assertContains(self.attempt(PW), "Too many wrong passwords")
        self.assertEqual(LoginEvent.objects.filter(outcome=LoginEvent.OUTCOME_FAILED).count(), 5)
        self.assertEqual(LoginEvent.objects.filter(outcome=LoginEvent.OUTCOME_BLOCKED).count(), 3)
        # the original 5 wrong passwords age out: the right password works again
        LoginEvent.objects.filter(outcome=LoginEvent.OUTCOME_FAILED).update(
            created_at=timezone.now() - timezone.timedelta(minutes=16))
        self.assertEqual(self.attempt(PW).status_code, 302)

    def test_admin_team_login_is_not_paused(self):
        User.objects.create_superuser("boss", "boss@x.test", PW)
        for _ in range(8):
            self.client.post(reverse("dynamic_login"), {"username": "boss", "password": "wrong"})
        resp = self.client.post(reverse("dynamic_login"), {"username": "boss", "password": PW})
        self.assertNotContains(resp, "Too many wrong passwords", status_code=resp.status_code)
        self.assertTrue(resp.wsgi_request.user.is_authenticated)

    def test_admin_team_still_limited_per_computer(self):
        User.objects.create_superuser("boss", "boss@x.test", PW)
        for _ in range(20):
            self.client.post(reverse("dynamic_login"), {"username": "boss", "password": "wrong"})
        resp = self.client.post(reverse("dynamic_login"), {"username": "boss", "password": PW})
        self.assertContains(resp, "Too many wrong passwords")

    def test_portal_sign_in_is_limited_too(self):
        u = User.objects.create_user("buyer@client.test", email="buyer@client.test", password=PW)
        lab_client = LabClient.objects.create(name="Acme Fuels", lab=default_lab())
        ClientProfile.objects.create(user=u, client=lab_client, is_approved=True)
        for _ in range(5):
            self.client.post(reverse("accounts:client_login"), {"username": "buyer@client.test", "password": "no"})
        resp = self.client.post(reverse("accounts:client_login"), {"username": "buyer@client.test", "password": PW})
        self.assertContains(resp, "Too many wrong passwords")


class ErrorPageTests(TestCase):
    def test_404_is_branded(self):
        resp = self.client.get("/no-such-page-at-all/")
        self.assertEqual(resp.status_code, 404)
        self.assertContains(resp, "Page not found", status_code=404)
        self.assertContains(resp, "Go to the start page", status_code=404)

    def test_403_is_branded(self):
        user = make_lab_user("viewer", password=PW)
        login_lab_user(self.client, user)
        resp = self.client.get(reverse("accounts:pending_clients"))
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, "You don't have access", status_code=403)

    def test_500_page_renders_without_a_request(self):
        from django.template.loader import render_to_string
        self.assertIn("Something went wrong", render_to_string("500.html"))


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", GEOIP_LOOKUP=False)
class CertificateEmailTests(TestCase):
    def setUp(self):
        self.lab = default_lab()
        self.mgr = make_lab_user("mgr", password=PW)
        self.mgr.user_permissions.add(Permission.objects.get(codename="add_certificate"))
        login_lab_user(self.client, self.mgr)
        self.acme = LabClient.objects.create(name="Acme Fuels", lab=self.lab, contact_email="QA@acme.test")
        buyer = User.objects.create_user("buyer@acme.test", email="buyer@acme.test", password=PW)
        ClientProfile.objects.create(user=buyer, client=self.acme, is_approved=True)
        waiting = User.objects.create_user("new@acme.test", email="new@acme.test", password=PW)
        ClientProfile.objects.create(user=waiting, client=self.acme, is_approved=False)
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.sample = Sample.objects.create(fuel_type=fuel, source="Tank", lab=self.lab, client=self.acme)
        Sample.objects.filter(pk=self.sample.pk).update(status=Sample.STATUS_COMPLETE)

    def test_client_is_emailed_when_certificate_is_issued(self):
        resp = self.client.post(reverse("reports:issue_certificate", args=[self.sample.pk]), follow=True)
        cert = Certificate.objects.get(sample=self.sample)
        to_client = [m for m in mail.outbox if m.subject.endswith(f"({cert.certificate_number})") and "Certificate ready" in m.subject]
        self.assertEqual(len(to_client), 1)
        msg = to_client[0]
        self.assertIn(cert.certificate_number, msg.subject)
        self.assertEqual(sorted(msg.to), ["buyer@acme.test", "qa@acme.test"])  # approved users + contact; not pending
        self.assertIn(f"/portal/sample/{self.sample.pk}/", msg.body)
        self.assertContains(resp, "The client has been emailed (2 addresses)")

    def test_no_email_for_samples_without_a_client(self):
        Sample.objects.filter(pk=self.sample.pk).update(client=None)
        self.client.post(reverse("reports:issue_certificate", args=[self.sample.pk]))
        self.assertTrue(Certificate.objects.filter(sample=self.sample).exists())
        self.assertFalse([m for m in mail.outbox if "Certificate ready" in m.subject])


@override_settings(DEBUG=False)
class HttpsSettingsTests(TestCase):
    def test_production_settings_are_https_only(self):
        import importlib
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": "x" * 60}):
            import dynamiclab.settings as s
            s = importlib.reload(s)
            try:
                self.assertTrue(s.SESSION_COOKIE_SECURE)
                self.assertTrue(s.CSRF_COOKIE_SECURE)
                self.assertTrue(s.SECURE_SSL_REDIRECT)
                self.assertEqual(s.SECURE_REDIRECT_EXEMPT, [r"^healthz$"])
                self.assertGreater(s.SECURE_HSTS_SECONDS, 0)
            finally:
                importlib.reload(s)
