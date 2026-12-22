from django.conf import settings


def branding(request):
    from accounts.roles import is_dynamic_admin

    user = getattr(request, "user", None)
    admin = bool(user and is_dynamic_admin(user))
    ctx = {
        "SITE_NAME": getattr(settings, "SITE_NAME", "Dynamic LabSystems"),
        "IS_DYNAMIC_ADMIN": admin,
        "CURRENT_LAB": getattr(request, "lab", None) if user and user.is_authenticated else None,
        "THEME": _theme(request),
    }
    if admin:
        from labs.models import Lab

        ctx["ALL_LABS"] = list(Lab.objects.only("id", "name", "code"))
    return ctx


THEMES = {"a", "c", "d", "e"}


def _theme(request):
    """Site look: "a" (default lab monitor), "c" (instrument workstation), "d" (precision lab) or "e" (engineering sheet).

    Picked with ?theme=c on any page and remembered in the dl_theme cookie
    (set by a small script in base.html), so a person can preview the
    alternative look on the live site without changing it for anyone else.
    """
    t = request.GET.get("theme") or request.COOKIES.get("dl_theme") or "a"
    return t if t in THEMES else "a"
