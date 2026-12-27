"""Make sure the lab roles exist and have their permissions.

Runs after every migrate. Creates the Lab Manager / QA / Analyst / Viewer
roles if they are missing (a new installation has none), gives them their
core permissions (samples, tests, certificates, instruments, clients) and the
permissions for the Quality features. Only adds; never removes any permission
a lab has set by hand.
"""

ROLE_NAMES = ["Lab Manager", "QA", "Analyst", "Viewer"]
CORE_APPS = ["catalog", "samples", "labtests", "reports", "accounts"]


def grant_role_permissions(sender=None, **kwargs):
    from django.contrib.auth.models import Group, Permission
    from django.contrib.contenttypes.models import ContentType

    apps = ["quality", "catalog"]
    models = {
        "quality": ["qcmaterial", "qcrun", "nonconformity", "competence", "stockitem", "stockmovement"],
        "catalog": ["testpackage", "maintenancerecord", "calibrationrecord", "calibrationpoint"],
    }

    def perms(actions, only=None):
        out = []
        for app in apps:
            for model in models[app]:
                if only and model not in only:
                    continue
                try:
                    ct = ContentType.objects.get(app_label=app, model=model)
                except ContentType.DoesNotExist:
                    continue
                out += list(Permission.objects.filter(content_type=ct, codename__in=[f"{a}_{model}" for a in actions]))
        return out

    full = ["add", "change", "delete", "view"]
    plan = {
        "Lab Manager": perms(full),
        "QA": perms(full),
        # Analysts record QC runs, maintenance, stock use and raise problems; they view the rest.
        "Analyst": perms(["view"]) + perms(["add"], only=["qcrun", "nonconformity", "stockmovement", "maintenancerecord"]),
        "Viewer": perms(["view"]),
    }
    for name in ROLE_NAMES:
        Group.objects.get_or_create(name=name)

    def core(app_labels, actions):
        cts = ContentType.objects.filter(app_label__in=app_labels)
        return list(Permission.objects.filter(content_type__in=cts, codename__regex=r"^(" + "|".join(actions) + r")_"))

    # Same core rights the demo set-up gives (seed_demo.GROUP_PERMS).
    plan["Lab Manager"] += core(CORE_APPS, full)
    plan["QA"] += core(CORE_APPS, full)
    plan["Analyst"] += core(["samples", "labtests"], ["add", "change", "view"])
    plan["Viewer"] += core(CORE_APPS, ["view"])
    for name, plist in plan.items():
        group = Group.objects.filter(name=name).first()
        if group and plist:
            group.permissions.add(*plist)
