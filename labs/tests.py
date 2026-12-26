from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from catalog.models import FuelType
from chat.models import Channel
from samples.models import Sample

from .devices import DEVICE_COOKIE
from unittest import mock

from .models import Device, Lab, LabLocation, LabMember, LoginEvent
from .testing import default_lab, login_lab_user, make_lab_user

User = get_user_model()
PW = "Lab-pass-2026!"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DMS_NOTIFICATION_EMAIL="dms@dynamicapac.com", DMS_EMAIL_ASYNC=False, GEOIP_LOOKUP=False,
)
class DeviceApprovalTests(TestCase):
    def setUp(self):
        self.lab = default_lab()
        self.user = make_lab_user("analyst9", password=PW)

    def sign_in(self, client, ip="196.1.1.10"):
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(reverse("login"), {"username": "analyst9", "password": PW}, REMOTE_ADDR=ip)

    def test_first_pc_is_approved_and_second_pc_waits(self):
        pc1, pc2 = Client(), Client()
        self.assertEqual(self.sign_in(pc1).status_code, 302)
        self.assertIn(DEVICE_COOKIE, pc1.cookies)
        self.assertEqual(self.user.devices.get().status, Device.STATUS_APPROVED)

        resp = self.sign_in(pc2)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "waiting for approval")
        self.assertEqual(pc2.get(reverse("dashboard:home")).status_code, 302)  # not signed in
        self.assertEqual(self.user.devices.filter(status=Device.STATUS_PENDING).count(), 1)
        self.assertTrue(any("New PC waiting for approval" in m.subject for m in mail.outbox))
        self.assertTrue(LoginEvent.objects.filter(user=self.user, outcome=LoginEvent.OUTCOME_PENDING).exists())

    def test_approving_second_pc_needs_old_one_revoked(self):
        pc1, pc2 = Client(), Client()
        self.sign_in(pc1)
        self.sign_in(pc2)
        boss = User.objects.create_superuser("boss", password=PW)
        admin = Client()
        admin.force_login(boss)
        pending = self.user.devices.get(status=Device.STATUS_PENDING)
        admin.post(reverse("labs:device_decide", args=[pending.pk, "approve"]))
        pending.refresh_from_db()
        self.assertEqual(pending.status, Device.STATUS_PENDING)  # licence is 1 PC per login
        old = self.user.devices.get(status=Device.STATUS_APPROVED)
        admin.post(reverse("labs:device_decide", args=[old.pk, "revoke"]))
        admin.post(reverse("labs:device_decide", args=[pending.pk, "approve"]))
        pending.refresh_from_db()
        self.assertEqual(pending.status, Device.STATUS_APPROVED)
        # PC 1 is signed out on its next page; PC 2 can now sign in.
        self.assertEqual(pc1.get(reverse("dashboard:home")).status_code, 302)
        self.assertEqual(self.sign_in(pc2).status_code, 302)
        self.assertEqual(pc2.get(reverse("dashboard:home"), REMOTE_ADDR="196.1.1.10").status_code, 200)

    def test_new_network_is_flagged_and_emailed(self):
        # Location lock off here: this test is about the new-network warning only.
        Lab.objects.filter(pk=self.lab.pk).update(location_lock=Lab.LOCK_OFF)
        pc = Client()
        self.sign_in(pc, ip="196.1.1.10")
        pc.post(reverse("logout"))
        mail.outbox.clear()
        self.sign_in(pc, ip="41.77.5.20")
        event = LoginEvent.objects.filter(user=self.user, outcome=LoginEvent.OUTCOME_OK).first()
        self.assertTrue(event.new_network)
        self.assertTrue(any("new network" in m.subject for m in mail.outbox))

    def test_suspended_lab_cannot_sign_in(self):
        Lab.objects.filter(pk=self.lab.pk).update(is_active=False)
        resp = self.sign_in(Client())
        self.assertContains(resp, "licence is not active")

    def test_licensed_login_limit(self):
        Lab.objects.filter(pk=self.lab.pk).update(max_logins=LabMember.objects.filter(lab=self.lab).count())
        boss = User.objects.create_superuser("boss", password=PW)
        admin = Client()
        admin.force_login(boss)
        resp = admin.post(reverse("labs:detail", args=[self.lab.pk]), {
            "add_user": "1", "user-username": "extra", "user-full_name": "Extra Person", "user-password": PW,
        })
        self.assertContains(resp, "used all")
        self.assertFalse(User.objects.filter(username="extra").exists())


class LabIsolationTests(TestCase):
    def setUp(self):
        self.fuel = FuelType.objects.get_or_create(code="DIESEL", defaults={"name": "Diesel"})[0]
        self.lab_a = default_lab()
        self.lab_b = Lab.objects.create(name="Other Lab", code="OTH-01")
        Channel.objects.create(lab=self.lab_b, name="general")
        self.a_user = make_lab_user("alice", lab=self.lab_a)
        self.b_user = make_lab_user("bob", lab=self.lab_b)
        self.a_sample = Sample.objects.create(fuel_type=self.fuel, source="A", lab=self.lab_a)
        self.b_sample = Sample.objects.create(fuel_type=self.fuel, source="B", lab=self.lab_b)

    def test_each_lab_sees_only_its_own_samples(self):
        login_lab_user(self.client, self.b_user)
        self.assertEqual(self.client.get(reverse("samples:detail", args=[self.a_sample.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("samples:detail", args=[self.b_sample.pk])).status_code, 200)
        listing = self.client.get(reverse("samples:list")).content.decode()
        self.assertIn(self.b_sample.sample_id, listing)
        self.assertNotIn(self.a_sample.sample_id, listing)
        self.assertEqual(self.client.get(reverse("reports:coa_pdf", args=[self.a_sample.pk])).status_code, 404)

    def test_new_sample_belongs_to_the_registering_lab(self):
        login_lab_user(self.client, self.b_user)
        self.client.post(reverse("samples:create"), {"fuel_type": self.fuel.pk, "source": "Port", "source_type": "TANK",
                                                     "date_received": "2026-10-24"})
        self.assertEqual(Sample.objects.filter(source="Port").get().lab, self.lab_b)

    def test_chat_is_separate(self):
        a_general = Channel.objects.get(lab=self.lab_a, name="general")
        login_lab_user(self.client, self.b_user)
        self.assertEqual(self.client.get(reverse("chat:channel", args=[a_general.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("chat:send", args=[a_general.pk]), {"body": "hi"}).status_code, 404)



JUBA_ZAIN = {"city": "Juba", "country": "SS", "asn": "AS37594", "provider": "Zain South Sudan"}
JUBA_OTHER_ISP = {"city": "Juba", "country": "SS", "asn": "AS328316", "provider": "MTN South Sudan"}
NAIROBI = {"city": "Nairobi", "country": "KE", "asn": "AS33771", "provider": "Safaricom"}


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DMS_NOTIFICATION_EMAIL="dms@dynamicapac.com", DMS_EMAIL_ASYNC=False, GEOIP_LOOKUP=False,
)
class LicensedLocationTests(TestCase):
    """A lab's logins work only at that lab's location."""

    GEO = {"41.79.12.5": JUBA_ZAIN, "41.79.200.9": JUBA_ZAIN, "102.89.4.4": JUBA_OTHER_ISP, "105.160.1.1": NAIROBI}

    def setUp(self):
        self.lab = default_lab()
        self.user = make_lab_user("chem1", password=PW)
        patcher = mock.patch("labs.location.lookup", side_effect=lambda ip: self.GEO.get(ip))
        patcher.start()
        self.addCleanup(patcher.stop)

    def sign_in(self, client, ip):
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(reverse("login"), {"username": "chem1", "password": PW}, REMOTE_ADDR=ip)

    def test_first_sign_in_registers_the_lab_location_and_tells_dynamic(self):
        resp = self.sign_in(Client(), "41.79.12.5")
        self.assertEqual(resp.status_code, 302)
        loc = LabLocation.objects.get(lab=self.lab)
        self.assertEqual((loc.network, loc.city, loc.asn, loc.source), ("41.79.12.0/24", "Juba", "AS37594", LabLocation.SOURCE_LEARNED))
        self.assertTrue(any("Licensed location registered" in m.subject for m in mail.outbox))

    def test_sign_in_from_another_city_is_refused_logged_and_emailed(self):
        self.sign_in(Client(), "41.79.12.5")
        mail.outbox.clear()
        away = Client()
        resp = self.sign_in(away, "105.160.1.1")
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, "Outside the licensed location", status_code=403)
        self.assertContains(resp, "Nairobi", status_code=403)
        self.assertEqual(away.get(reverse("dashboard:home")).status_code, 302)  # not signed in
        event = LoginEvent.objects.filter(user=self.user).first()
        self.assertEqual(event.outcome, LoginEvent.OUTCOME_BLOCKED)
        self.assertIn("licensed location", event.detail)
        self.assertEqual(event.provider, "Safaricom")
        self.assertTrue(any("Refused outside licensed location" in m.subject for m in mail.outbox))
        # No PC is registered for a refused sign-in.
        self.assertEqual(self.user.devices.count(), 1)

    def test_city_and_provider_check_allows_a_changed_ip_at_the_lab(self):
        self.sign_in(Client(), "41.79.12.5")
        resp = self.sign_in(Client(), "41.79.200.9")  # same Zain connection in Juba, new IP range
        self.assertEqual(resp.status_code, 200)  # password + location OK, now just a new PC waiting
        self.assertContains(resp, "waiting for approval")

    def test_same_city_different_provider_is_refused(self):
        self.sign_in(Client(), "41.79.12.5")
        self.assertEqual(self.sign_in(Client(), "102.89.4.4").status_code, 403)

    def test_strict_mode_needs_the_registered_connection(self):
        Lab.objects.filter(pk=self.lab.pk).update(location_lock=Lab.LOCK_NETWORK)
        pc = Client()
        self.sign_in(pc, "41.79.12.5")
        pc.post(reverse("logout"))
        self.assertEqual(self.sign_in(pc, "41.79.12.77").status_code, 302)   # same /24
        pc.post(reverse("logout"))
        self.assertEqual(self.sign_in(pc, "41.79.200.9").status_code, 403)   # same ISP, other range

    def test_off_allows_anywhere(self):
        Lab.objects.filter(pk=self.lab.pk).update(location_lock=Lab.LOCK_OFF)
        pc = Client()
        self.sign_in(pc, "41.79.12.5")
        pc.post(reverse("logout"))
        self.assertEqual(self.sign_in(pc, "105.160.1.1").status_code, 302)
        self.assertFalse(LabLocation.objects.exists())

    def test_session_moved_to_another_location_is_signed_out(self):
        pc = Client()
        self.sign_in(pc, "41.79.12.5")
        self.assertEqual(pc.get(reverse("dashboard:home"), REMOTE_ADDR="41.79.12.5").status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            resp = pc.get(reverse("dashboard:home"), REMOTE_ADDR="105.160.1.1")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(pc.get(reverse("dashboard:home"), REMOTE_ADDR="41.79.12.5").status_code, 302)  # really signed out
        self.assertTrue(LoginEvent.objects.filter(user=self.user, detail__startswith="Signed out: moved").exists())

    def test_session_on_a_new_ip_at_the_lab_carries_on(self):
        pc = Client()
        self.sign_in(pc, "41.79.12.5")
        self.assertEqual(pc.get(reverse("dashboard:home"), REMOTE_ADDR="41.79.200.9").status_code, 200)

    def test_dynamic_can_allow_a_refused_location(self):
        self.sign_in(Client(), "41.79.12.5")
        self.sign_in(Client(), "105.160.1.1")
        refused = LoginEvent.objects.get(user=self.user, outcome=LoginEvent.OUTCOME_BLOCKED)
        boss = User.objects.create_superuser("boss", password=PW)
        admin = Client()
        admin.force_login(boss)
        page = admin.get(reverse("labs:detail", args=[self.lab.pk]))
        self.assertContains(page, "Allow this location")
        admin.post(reverse("labs:allow_event_location", args=[refused.pk]))
        self.assertTrue(LabLocation.objects.filter(lab=self.lab, city="Nairobi", source=LabLocation.SOURCE_ALLOWED).exists())
        resp = self.sign_in(Client(), "105.160.1.1")
        self.assertNotEqual(resp.status_code, 403)

    def test_admin_can_add_and_remove_a_location(self):
        boss = User.objects.create_superuser("boss", password=PW)
        admin = Client()
        admin.force_login(boss)
        admin.post(reverse("labs:detail", args=[self.lab.pk]), {
            "add_location": "1", "loc-label": "Main lab", "loc-network": "41.79.12.9", "loc-city": "",
            "loc-country": "", "loc-asn": "",
        })
        loc = LabLocation.objects.get(lab=self.lab)
        self.assertEqual(loc.network, "41.79.12.9/32")
        self.assertEqual(self.sign_in(Client(), "41.79.12.9").status_code, 302)
        admin.post(reverse("labs:location_remove", args=[loc.pk]))
        self.assertFalse(LabLocation.objects.exists())

    def test_portal_clients_and_dynamic_admins_are_not_location_locked(self):
        self.sign_in(Client(), "41.79.12.5")
        boss = User.objects.create_superuser("boss", password=PW)
        admin = Client()
        admin.force_login(boss)
        self.assertEqual(admin.get(reverse("dynamic_console"), REMOTE_ADDR="105.160.1.1").status_code, 200)


class ClientIpTests(TestCase):
    def ip(self, **meta):
        from django.test import RequestFactory

        from .devices import client_ip
        return client_ip(RequestFactory().get("/", **meta))

    def test_reads_direct_address_without_proxy(self):
        self.assertEqual(self.ip(REMOTE_ADDR="41.79.12.5"), "41.79.12.5")

    @override_settings(XFF_INDEX=-1)
    def test_last_forwarded_entry_cannot_be_faked_by_the_visitor(self):
        self.assertEqual(self.ip(HTTP_X_FORWARDED_FOR="8.8.8.8, 41.79.12.5"), "41.79.12.5")

    @override_settings(CLIENT_IP_HEADER="HTTP_TRUE_CLIENT_IP")
    def test_trusted_proxy_header_wins(self):
        self.assertEqual(self.ip(HTTP_TRUE_CLIENT_IP="41.79.12.5", HTTP_X_FORWARDED_FOR="8.8.8.8"), "41.79.12.5")


@override_settings(GEOIP_LOOKUP=False)
class MoveExistingLoginTests(TestCase):
    """A customer login (or a role-less staff login) is put into a lab with a role."""

    def setUp(self):
        from django.contrib.auth.models import Group
        from accounts.models import Client as Customer, ClientProfile
        self.lab = Lab.objects.create(name="Arop Lab", code="ARP-01", max_logins=3)
        self.other = Lab.objects.create(name="Other Lab", code="OTH-01")
        U = get_user_model()
        self.admin = U.objects.create_superuser("dyn", "d@example.com", "x-Admin-2026-pw!")
        self.cust = U.objects.create_user("dieng@example.com", email="dieng@example.com", password="x-Cust-2026-pw!")
        firm = Customer.objects.create(name="Arop Jackjok", lab=self.lab)
        ClientProfile.objects.create(user=self.cust, client=firm, is_approved=True)
        self.mgr_group = Group.objects.get_or_create(name="Lab Manager")[0]
        self.client.force_login(self.admin)

    def move(self, login, role=None):
        return self.client.post(reverse("labs:detail", args=[self.lab.pk]), {
            "add_existing": "1", "ex-login": login, "ex-role": str((role or self.mgr_group).pk)})

    def test_customer_becomes_lab_manager_keeping_password(self):
        r = self.move("DIENG@example.com")
        self.assertRedirects(r, reverse("labs:detail", args=[self.lab.pk]))
        self.cust.refresh_from_db()
        self.assertFalse(hasattr(self.cust, "client_profile"))
        self.assertEqual(self.cust.lab_membership.lab, self.lab)
        self.assertEqual([g.name for g in self.cust.groups.all()], ["Lab Manager"])
        self.assertTrue(self.cust.check_password("x-Cust-2026-pw!"))

    def test_role_of_existing_member_is_changed_not_duplicated(self):
        from django.contrib.auth.models import Group
        staff = get_user_model().objects.create_user("AJTI")
        LabMember.objects.create(user=staff, lab=self.lab)
        self.move("ajti", Group.objects.get_or_create(name="Analyst")[0])
        self.move("ajti")
        self.assertEqual(LabMember.objects.filter(user=staff).count(), 1)
        self.assertEqual([g.name for g in staff.groups.all()], ["Lab Manager"])

    def test_refuses_admin_other_lab_and_unknown(self):
        member = get_user_model().objects.create_user("elsewhere")
        LabMember.objects.create(user=member, lab=self.other)
        for login, text in (("dyn", "administrator"), ("elsewhere", "belongs to Other Lab"), ("nobody", "No login")):
            r = self.move(login)
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, text)
        self.assertFalse(LabMember.objects.filter(user__username="dyn").exists())
