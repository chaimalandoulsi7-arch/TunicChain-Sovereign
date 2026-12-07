from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    name = "integrations"
    verbose_name = "Boundary automation (n8n webhooks)"

    def ready(self):
        from . import receivers  # noqa: F401
