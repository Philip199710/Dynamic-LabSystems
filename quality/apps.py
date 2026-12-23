from django.apps import AppConfig


class QualityConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "quality"
    verbose_name = "Quality"

    def ready(self):
        from django.db.models.signals import post_migrate

        from .roles import grant_role_permissions

        post_migrate.connect(grant_role_permissions, sender=self)
