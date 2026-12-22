from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import CalibrationRecord, FuelType, Instrument, SpecLimit, TestMethod
from samples.models import Sample
from .models import SampleTest, TestResult

User = get_user_model()


class SpecLimitEvaluateTests(TestCase):
    def test_within_both_bounds(self):
        limit = SpecLimit(min_value=10, max_value=20)
        self.assertTrue(limit.evaluate(15))

    def test_below_min(self):
        limit = SpecLimit(min_value=10, max_value=20)
        self.assertFalse(limit.evaluate(5))

    def test_above_max(self):
        limit = SpecLimit(min_value=10, max_value=20)
        self.assertFalse(limit.evaluate(25))

    def test_min_only(self):
        limit = SpecLimit(min_value=10, max_value=None)
        self.assertTrue(limit.evaluate(1000))
        self.assertFalse(limit.evaluate(5))

    def test_no_bounds_unknown_value_none(self):
        limit = SpecLimit(min_value=None, max_value=None)
        self.assertIsNone(limit.evaluate(None))


class TestResultRecordTests(TestCase):
    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.method = TestMethod.objects.create(
            code="CETANE-D613", name="Cetane Number", standard_reference="ASTM D613", unit="—"
        )
        SpecLimit.objects.create(test_method=self.method, fuel_type=self.fuel, min_value=51, max_value=None)
        self.sample = Sample.objects.create(fuel_type=self.fuel, source="A")
        self.analyst = User.objects.create_user("analyst1", password="x")
        self.sample_test = SampleTest.objects.create(sample=self.sample, test_method=self.method)

    def test_passing_result_completes_test_and_sample(self):
        result = TestResult(sample_test=self.sample_test, value=58.0, entered_by=self.analyst)
        result.record(self.analyst)

        self.sample_test.refresh_from_db()
        self.sample.refresh_from_db()
        self.assertEqual(self.sample_test.status, SampleTest.STATUS_COMPLETE)
        self.assertEqual(self.sample.status, Sample.STATUS_COMPLETE)
        self.assertTrue(result.pass_fail)

    def test_failing_result_marks_failed_retest_but_sample_still_resolves(self):
        result = TestResult(sample_test=self.sample_test, value=40.0, entered_by=self.analyst)
        result.record(self.analyst)

        self.sample_test.refresh_from_db()
        self.sample.refresh_from_db()
        self.assertEqual(self.sample_test.status, SampleTest.STATUS_FAILED_RETEST)
        self.assertEqual(self.sample.status, Sample.STATUS_COMPLETE)
        self.assertFalse(result.pass_fail)

    def test_record_logs_chain_of_custody(self):
        result = TestResult(sample_test=self.sample_test, value=58.0, entered_by=self.analyst)
        result.record(self.analyst)
        actions = list(self.sample.custody_log.values_list("action", flat=True))
        self.assertTrue(any("Result entered" in a for a in actions))

    def test_assign_logs_chain_of_custody_and_moves_sample_to_in_testing(self):
        self.sample_test.assign(self.analyst)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.status, Sample.STATUS_IN_TESTING)
        actions = list(self.sample.custody_log.values_list("action", flat=True))
        self.assertTrue(any("Test assigned" in a for a in actions))


class InstrumentInCalibrationTests(TestCase):
    """TestResult.instrument_in_calibration must reflect calibration status
    *at the time the result was entered*, not the instrument's status today —
    so a result stays correctly flagged even after the instrument is later
    recalibrated (or its calibration lapses after the fact).
    """

    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.method = TestMethod.objects.create(
            code="CETANE-D613", name="Cetane Number", standard_reference="ASTM D613", unit="—"
        )
        SpecLimit.objects.create(test_method=self.method, fuel_type=self.fuel, min_value=51, max_value=None)
        self.sample = Sample.objects.create(fuel_type=self.fuel, source="A")
        self.analyst = User.objects.create_user("analyst2", password="x")
        self.sample_test = SampleTest.objects.create(sample=self.sample, test_method=self.method)
        self.instrument = Instrument.objects.create(
            name="Cetane Engine #1", instrument_type="Cetane engine", serial_number="CE-001"
        )
        self.today = timezone.localdate()

    def _make_result(self, entered_at):
        result = TestResult(
            sample_test=self.sample_test, value=58.0, entered_by=self.analyst, instrument=self.instrument
        )
        result.record(self.analyst)
        # record() stamps entered_at itself; override it after the fact to
        # simulate a result entered at a specific point in time.
        TestResult.objects.filter(pk=result.pk).update(entered_at=entered_at)
        result.refresh_from_db()
        return result

    def test_no_instrument_returns_none(self):
        result = TestResult(sample_test=self.sample_test, value=58.0, entered_by=self.analyst)
        result.record(self.analyst)
        self.assertIsNone(result.instrument_in_calibration)

    def test_no_calibration_history_returns_none(self):
        result = self._make_result(timezone.now())
        self.assertIsNone(result.instrument_in_calibration)

    def test_in_calibration_at_time_of_entry(self):
        CalibrationRecord.objects.create(
            instrument=self.instrument,
            performed_at=self.today - timedelta(days=30),
            next_due_date=self.today + timedelta(days=335),
        )
        result = self._make_result(timezone.now())
        self.assertTrue(result.instrument_in_calibration)

    def test_overdue_at_time_of_entry(self):
        CalibrationRecord.objects.create(
            instrument=self.instrument,
            performed_at=self.today - timedelta(days=400),
            next_due_date=self.today - timedelta(days=35),
        )
        result = self._make_result(timezone.now())
        self.assertFalse(result.instrument_in_calibration)

    def test_stays_correctly_flagged_after_later_recalibration(self):
        # Result entered while overdue...
        CalibrationRecord.objects.create(
            instrument=self.instrument,
            performed_at=self.today - timedelta(days=400),
            next_due_date=self.today - timedelta(days=35),
        )
        stale_entry_date = timezone.now() - timedelta(days=1)
        result = self._make_result(stale_entry_date)
        self.assertFalse(result.instrument_in_calibration)

        # ...then the instrument gets recalibrated today. The historical
        # result should still show it was out of calibration when entered.
        CalibrationRecord.objects.create(
            instrument=self.instrument,
            performed_at=self.today,
            next_due_date=self.today + timedelta(days=365),
        )
        result.refresh_from_db()
        self.assertFalse(result.instrument_in_calibration)

        # A brand-new result entered today, though, should read as in-calibration.
        # Use a second sample/test pair since (sample, test_method) is unique.
        other_sample = Sample.objects.create(fuel_type=self.fuel, source="B")
        new_result = TestResult(
            sample_test=SampleTest.objects.create(sample=other_sample, test_method=self.method),
            value=58.0,
            entered_by=self.analyst,
            instrument=self.instrument,
        )
        new_result.record(self.analyst)
        self.assertTrue(new_result.instrument_in_calibration)


class DataRetentionTests(TestCase):
    """Lab records must survive: results can't be deleted via the admin,
    amendments keep the earlier value on the custody log, and the demo
    seeder refuses to touch a database that already holds samples."""

    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.method = TestMethod.objects.create(
            code="CETANE-D613", name="Cetane Number", standard_reference="ASTM D613", unit="—"
        )
        self.sample = Sample.objects.create(fuel_type=self.fuel, source="A")
        self.sample_test = SampleTest.objects.create(sample=self.sample, test_method=self.method)
        self.admin_user = User.objects.create_superuser("boss", password="x")

    def test_amendment_keeps_previous_value_in_custody_log(self):
        result = TestResult(sample_test=self.sample_test, value=50.0, entered_by=self.admin_user)
        result.record(self.admin_user)
        result.value = 52.5
        result.record(self.admin_user)
        amended = self.sample.custody_log.filter(action__startswith="Result amended").get()
        self.assertIn("50.0", amended.notes)
        self.assertIn("52.5", amended.notes)
        self.assertEqual(TestResult.objects.count(), 1)

    def test_admin_cannot_delete_results_or_samples(self):
        from django.contrib import admin as django_admin
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/")
        request.user = self.admin_user
        for model in (TestResult, SampleTest, Sample):
            model_admin = django_admin.site._registry[model]
            self.assertFalse(model_admin.has_delete_permission(request), model.__name__)

    def test_seed_demo_refuses_when_samples_exist(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command("seed_demo", "--reset")
        self.assertTrue(Sample.objects.filter(pk=self.sample.pk).exists())

    def test_healthz_ok(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)


class WorklistViewTests(TestCase):
    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone
        from labs.testing import default_lab, login_lab_user, make_lab_user

        self.me = make_lab_user("manager1")
        self.other = make_lab_user("analyst9")
        login_lab_user(self.client, self.me)
        fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        method = TestMethod.objects.create(code="WL-T", name="Worklist Test", standard_reference="X", unit="")
        today = timezone.localdate()
        for i, (who, due) in enumerate([(self.other, today - timedelta(days=3)), (self.other, today + timedelta(days=2)), (None, today + timedelta(days=5))]):
            s = Sample.objects.create(fuel_type=fuel, source=f"S{i}", lab=default_lab())
            SampleTest.objects.create(sample=s, test_method=method, assigned_to=who, due_date=due)

    def test_opens_on_all_when_nothing_is_mine(self):
        resp = self.client.get(reverse("labtests:my_worklist"))
        self.assertEqual(resp.context["view"], "all")
        self.assertEqual(len(resp.context["tests"]), 3)
        self.assertContains(resp, "Nothing is assigned to you right now")

    def test_views_filter(self):
        counts = self.client.get(reverse("labtests:my_worklist")).context["counts"]
        self.assertEqual(counts, {"mine": 0, "all": 3, "overdue": 1, "unassigned": 1})
        self.assertEqual(len(self.client.get(reverse("labtests:my_worklist") + "?view=overdue").context["tests"]), 1)
        self.assertEqual(len(self.client.get(reverse("labtests:my_worklist") + "?view=unassigned").context["tests"]), 1)
        mine = self.client.get(reverse("labtests:my_worklist") + "?view=mine")
        self.assertEqual(len(mine.context["tests"]), 0)
        self.assertContains(mine, "See all open tests")
