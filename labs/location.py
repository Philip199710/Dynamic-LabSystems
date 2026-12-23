"""Licensed-location check: a lab's logins work only at that lab.

Every staff sign-in (and any signed-in session whose network changes) is
checked against the lab's registered locations (LabLocation):

* "Lab's own internet connection only": the IP address must be inside one
  of the lab's registered IP ranges.
* "Lab's city and internet provider": the IP may also be anywhere on the
  same internet provider in the same city and country. Lab internet
  connections often change IP address; this keeps the lab working while
  still refusing other sites.

A lab with no registered location yet learns it from its first staff
sign-in (Dynamic APAC is emailed so a wrong first location can be fixed).
"""

import ipaddress
import json
import logging
import threading
import time
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

_CACHE = {}
_CACHE_LOCK = threading.Lock()
_CACHE_SECONDS = 6 * 3600


def network_of(ip):
    """The lab-sized network an address belongs to (/24 for IPv4, /48 for IPv6)."""
    try:
        addr = ipaddress.ip_address(ip)
    except (TypeError, ValueError):
        return None
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))


def ip_in(ip, network):
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(network, strict=False)
    except (TypeError, ValueError):
        return False


def lookup(ip):
    """City, country and internet provider for a public IP address.

    Returns a dict (keys city, country, asn, provider) or None when it can't
    be found (private address, lookup switched off, or the service is
    unreachable). Results are remembered for a few hours.
    """
    if not ip or not getattr(settings, "GEOIP_LOOKUP", True):
        return None
    try:
        if not ipaddress.ip_address(ip).is_global:
            return None
    except ValueError:
        return None
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(ip)
        if hit and now - hit[0] < _CACHE_SECONDS:
            return hit[1]
    try:
        with urllib.request.urlopen(f"https://ipinfo.io/{ip}/json", timeout=3) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        logger.warning("IP location lookup failed for %s", ip)
        return None
    org = (data.get("org") or "").strip()
    asn, _, provider = org.partition(" ") if org.upper().startswith("AS") else ("", "", org)
    geo = {
        "city": (data.get("city") or "")[:100],
        "country": (data.get("country") or "")[:100],
        "asn": asn.upper()[:20],
        "provider": provider[:150],
    }
    with _CACHE_LOCK:
        if len(_CACHE) > 5000:
            _CACHE.clear()
        _CACHE[ip] = (now, geo)
    return geo


def describe(geo, ip):
    if not geo:
        return ip or "an unknown address"
    place = ", ".join(p for p in (geo["city"], geo["country"]) if p)
    bits = [b for b in (place, geo["provider"]) if b]
    return " · ".join(bits) + (f" ({ip})" if ip else "")


class Verdict:
    """Outcome of a location check."""

    def __init__(self, allowed, reason="", learn=False, geo=None, matched=None):
        self.allowed = allowed
        self.reason = reason
        self.learn = learn  # first sign-in: register this place as the lab's location
        self.geo = geo
        self.matched = matched

    def __bool__(self):
        return self.allowed


def check(lab, ip):
    """Is a staff sign-in from this IP address allowed for this lab?"""
    from .models import Lab

    if lab.location_lock == Lab.LOCK_OFF:
        return Verdict(True)
    locations = list(lab.locations.all())
    if not locations:
        return Verdict(True, learn=True, geo=lookup(ip))
    for loc in locations:
        if loc.network and ip and ip_in(ip, loc.network):
            return Verdict(True, matched=loc)
    if not ip:
        return Verdict(False, "We couldn't read this connection's address.")
    if lab.location_lock == Lab.LOCK_NETWORK:
        geo = lookup(ip)
        return Verdict(False, f"Not on {lab.name}'s registered internet connection.", geo=geo)
    geo = lookup(ip)
    if geo is None:
        return Verdict(False, "We couldn't confirm where this sign-in is coming from.", geo=None)
    for loc in locations:
        if not loc.asn or not loc.country:
            continue
        same_provider = loc.asn == geo["asn"]
        same_country = loc.country.lower() == geo["country"].lower()
        same_city = not loc.city or loc.city.lower() == geo["city"].lower()
        if same_provider and same_country and same_city:
            return Verdict(True, geo=geo, matched=loc)
    return Verdict(False, f"{describe(geo, None) or 'This place'} is not {lab.name}'s licensed location.", geo=geo)


def register(lab, ip, geo, source, by=None, label=""):
    """Save this connection (and its area/provider) as one of the lab's locations."""
    from .models import LabLocation

    geo = geo or {}
    return LabLocation.objects.create(
        lab=lab, label=label[:120], network=network_of(ip) or "", city=geo.get("city", ""),
        country=geo.get("country", ""), asn=geo.get("asn", ""), provider=geo.get("provider", ""),
        source=source, added_by=by,
    )


def learn(lab, ip, geo, user):
    """Register the lab's first location and tell Dynamic APAC about it."""
    from .devices import _notify
    from .models import LabLocation

    loc = register(lab, ip, geo, LabLocation.SOURCE_LEARNED, by=user, label="Registered on first sign-in")
    _notify(
        f"[Dynamic LabSystems] Licensed location registered for {lab.name}",
        f"{lab.name}'s first staff sign-in ({user.get_username()}) registered its licensed location:\n\n"
        f"{describe(geo, ip)}\nIP range: {loc.network}\n\n"
        f"Staff sign-ins from anywhere else will be refused. If this isn't the lab's real location, "
        f"remove it in the Dynamic admin console -> Labs -> {lab.name}.",
    )
    return loc


def refused_email(lab, user, where, during_session=False):
    what = "was signed out after moving" if during_session else "tried to sign in"
    return (
        f"[Dynamic LabSystems] Refused outside licensed location: {user.get_username()} ({lab.code})",
        f"{user.get_full_name() or user.get_username()} ({lab.name}) {what} from {where}.\n\n"
        f"Access was refused. If this is a genuine new location for the lab (for example a new internet "
        f"provider), open the Dynamic admin console -> Labs -> {lab.name} and choose 'Allow this location' "
        f"on that entry in the sign-in log.",
    )
