from django.apps import AppConfig


class MlConfig(AppConfig):
    name = "ml"
    verbose_name = "ML anomaly detection & forecasting"

    def ready(self):
        from . import receivers  # noqa: F401
