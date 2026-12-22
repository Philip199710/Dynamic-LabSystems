from django.contrib.auth import get_user_model
from django.test import TestCase

from catalog.models import FuelType
from .models import Sample

User = get_user_model()


class SampleIdGenerationTests(TestCase):
    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]

    def test_sample_id_increments(self):
        s1 = Sample.objects.create(fuel_type=self.fuel, source="A")
        s2 = Sample.objects.create(fuel_type=self.fuel, source="B")
        year = s1.date_received.year
        self.assertEqual(s1.sample_id, f"FS-{year}-0001")
        self.assertEqual(s2.sample_id, f"FS-{year}-0002")

    def test_sample_id_immutable_on_resave(self):
        s1 = Sample.objects.create(fuel_type=self.fuel, source="A")
        original_id = s1.sample_id
        s1.notes = "updated"
        s1.save()
        self.assertEqual(s1.sample_id, original_id)


class ChainOfCustodyTests(TestCase):
    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.user = User.objects.create_user("analyst1", password="x")

    def test_log_creates_entry(self):
        sample = Sample.objects.create(fuel_type=self.fuel, source="A")
        sample.log(self.user, "Sample received")
        self.assertEqual(sample.custody_log.count(), 1)
        entry = sample.custody_log.first()
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.action, "Sample received")


class RecomputeStatusTests(TestCase):
    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.sample = Sample.objects.create(fuel_type=self.fuel, source="A")

    def test_no_tests_stays_received(self):
        self.sample.recompute_status()
        self.assertEqual(self.sample.status, Sample.STATUS_RECEIVED)

    def test_disposed_sample_never_recomputed(self):
        self.sample.status = Sample.STATUS_DISPOSED
        self.sample.save()
        self.sample.recompute_status()
        self.assertEqual(self.sample.status, Sample.STATUS_DISPOSED)


class SampleListPageTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import Permission
        from labs.testing import default_lab, login_lab_user, make_lab_user
        from catalog.models import FuelType

        self.user = make_lab_user("lister")
        self.user.user_permissions.add(Permission.objects.get(codename="delete_sample"))
        login_lab_user(self.client, self.user)
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        for i in range(5):
            Sample.objects.create(fuel_type=fuel, source=f"Tank {i}", lab=default_lab())

    def test_list_renders_once_with_search_and_day_first_dates(self):
        from django.urls import reverse
        from django.utils import timezone

        resp = self.client.get(reverse("samples:list"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertEqual(html.count('id="sample-table"'), 1)
        self.assertLess(len(html), 200_000)
        self.assertIn('id="sample-search"', html)
        # Delete lives on the sample page only, not on every row of the list.
        self.assertNotIn(">Delete<", html)
        self.assertIn(timezone.localdate().strftime("%-d %b %Y"), html)
