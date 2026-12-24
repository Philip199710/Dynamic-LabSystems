"""Give the lab roles their permissions for the Quality features.

Runs after every migrate, so the live site's existing Lab Manager / QA /
Analyst / Viewer roles pick up permissions for new models automatically.
Only adds permissions; never removes any a lab has set by hand.
"""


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
    for name, plist in plan.items():
        group = Group.objects.filter(name=name).first()
        if group and plist:
            group.permissions.add(*plist)
