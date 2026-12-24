from django.conf import settings


def branding(request):
    from accounts.roles import is_dynamic_admin

    user = getattr(request, "user", None)
    admin = bool(user and is_dynamic_admin(user))
    ctx = {
        "SITE_NAME": getattr(settings, "SITE_NAME", "Dynamic LabSystems"),
        "COMPANY": getattr(settings, "COMPANY", {}),
        "RELEASE": getattr(settings, "RELEASE", ""),
        "IS_DYNAMIC_ADMIN": admin,
        "CURRENT_LAB": getattr(request, "lab", None) if user and user.is_authenticated else None,
        "THEME": _theme(request),
    }
    if admin:
        from labs.models import Lab

        ctx["ALL_LABS"] = list(Lab.objects.only("id", "name", "code"))
    return ctx


def _theme(request):
    """The site has one look: "d" (dark left menu, precision lab).

    The earlier optional looks (a, c, e) and the ?theme= switch were retired
    in Dec 2026 so every user sees the same system. Old dl_theme cookies are
    ignored.
    """
    return "d"
