from django.apps import AppConfig


class AgentConfig(AppConfig):
    name = "agent"
    verbose_name = "Stateful LangGraph agent loop"

    def ready(self):
        from . import receivers  # noqa: F401
