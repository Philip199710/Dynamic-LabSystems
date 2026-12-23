from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.functional import SimpleLazyObject

from accounts.roles import is_dynamic_admin

from .context import lab_for_user
from . import location
from .devices import DEVICE_COOKIE, client_ip, device_for_request, record_event
from .models import LoginEvent

EXEMPT_PREFIXES = ("/static/", "/media/", "/healthz", "/login/", "/logout/", "/dynamic/login/", "/portal/", "/register/", "/device/")


class LabMiddleware:
    """Sets request.lab, and signs lab staff out if their PC is no longer approved
    or their lab's licence has lapsed."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.lab = SimpleLazyObject(lambda: lab_for_user(request.user, request.session)) if hasattr(request, "user") else None
        user = getattr(request, "user", None)
        if (
            user is not None
            and user.is_authenticated
            and not request.path.startswith(EXEMPT_PREFIXES)
            and not hasattr(user, "client_profile")
            and not is_dynamic_admin(user)
        ):
            reason = self._block_reason(request, user)
            if reason:
                logout(request)
                messages.error(request, reason)
                return redirect("login")
        return self.get_response(request)

    def _block_reason(self, request, user):
        membership = getattr(user, "lab_membership", None)
        if membership is None:
            return "This login isn't assigned to a lab yet. Ask Dynamic APAC to set it up."
        if not membership.lab.licence_valid:
            return f"{membership.lab.name}'s licence is not active. Contact Dynamic APAC."
        device = device_for_request(request, user)
        if device is None:
            return "Please sign in again — logins are now checked against approved PCs."
        if device.status != device.STATUS_APPROVED:
            return "This PC is no longer approved for your login. Sign in again to request approval."
        lab = membership.lab
        if lab.location_lock != lab.LOCK_OFF:
            ip = client_ip(request)
            net = location.network_of(ip)
            if net != request.session.get("dl_loc_net"):
                # Network changed since sign-in (or first visit since this check
                # was introduced): re-check the licensed location.
                verdict = location.check(lab, ip)
                if not verdict:
                    where = location.describe(verdict.geo, ip)
                    record_event(
                        request, user=user, lab=lab, device=device, outcome=LoginEvent.OUTCOME_BLOCKED,
                        detail=f"Signed out: moved outside licensed location. {verdict.reason}", geo=verdict.geo,
                        notify=location.refused_email(lab, user, where, during_session=True),
                    )
                    return (f"You were signed out: this login can only be used at {lab.name}'s licensed "
                            f"location, and this connection ({where}) isn't it.")
                if verdict.learn:
                    location.learn(lab, ip, verdict.geo, user)
                request.session["dl_loc_net"] = net
        # Touch last-seen at most every 10 minutes.
        now = timezone.now()
        if not device.last_seen or (now - device.last_seen).total_seconds() > 600:
            device.last_seen = now
            device.save(update_fields=["last_seen"])
        return None
