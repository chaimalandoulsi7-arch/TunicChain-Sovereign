from django.apps import AppConfig


class StreamingConfig(AppConfig):
    name = "streaming"
    verbose_name = "Real-time streaming (Channels WebSockets + SSE)"

    def ready(self):
        from . import receivers  # noqa: F401
