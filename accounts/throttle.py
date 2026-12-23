"""Slow down password guessing.

After 5 wrong passwords for one login within 15 minutes (or 20 from one
address), sign-in for that login/address is paused (admin-team logins are
only limited per address) until the oldest of
those attempts is 15 minutes old. Uses the sign-in log, so it works the
same across all server workers.
"""

import math

from django.utils import timezone

MAX_PER_LOGIN = 5
MAX_PER_ADDRESS = 20
WINDOW = timezone.timedelta(minutes=15)


def minutes_locked(username, ip):
    from labs.models import LoginEvent

    now = timezone.now()
    recent = LoginEvent.objects.filter(outcome=LoginEvent.OUTCOME_FAILED, created_at__gte=now - WINDOW)
    waits = []
    checks = [(recent.filter(ip=ip) if ip else recent.none(), MAX_PER_ADDRESS)]
    if not _is_admin_team(username):
        checks.insert(0, (recent.filter(username__iexact=username or ""), MAX_PER_LOGIN))
    for qs, limit in checks:
        times = list(qs.order_by("-created_at").values_list("created_at", flat=True)[:limit])
        if len(times) >= limit:
            waits.append((times[-1] + WINDOW - now).total_seconds())
    return max(1, math.ceil(max(waits) / 60)) if waits else 0


def _is_admin_team(username):
    """Admin-team logins (staff/superusers) are never paused per login, so
    people sharing an admin account cannot lock each other out. The
    per-computer limit (MAX_PER_ADDRESS) still applies to them."""
    from django.contrib.auth import get_user_model

    if not username:
        return False
    return get_user_model().objects.filter(username__iexact=username).filter(
        is_active=True).exclude(is_staff=False, is_superuser=False).exists()


class ThrottledLoginMixin:
    """Add to an AuthenticationForm (before it) to refuse sign-in while locked."""

    def clean(self):
        from django import forms

        from labs.devices import client_ip

        username = self.cleaned_data.get("username")
        if username and self.request is not None:
            wait = minutes_locked(username, client_ip(self.request))
            if wait:
                raise forms.ValidationError(
                    f"Too many wrong passwords. Sign-in for this login is paused for {wait} minute{'s' if wait != 1 else ''}. "
                    "Try again then, or use \u201cForgot password\u201d.",
                    code="locked",
                )
        return super().clean()
