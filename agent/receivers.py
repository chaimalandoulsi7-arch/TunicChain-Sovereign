"""Autonomous trigger: a CRITICAL anomaly launches the LangGraph loop (deduplicated per plot)."""
import logging
from datetime import timedelta

from django.conf import settings
from django.dispatch import receiver
from django.utils import timezone

from core.models import AgentLoopExecution
from core.signals import anomaly_detected

log = logging.getLogger(__name__)


@receiver(anomaly_detected)
def launch_agent_on_critical(sender, event, **kwargs):
    if event.severity != "CRITICAL" or getattr(settings, "AGENT_AUTOSTART_DISABLED", False):
        return None
    recent = AgentLoopExecution.objects.filter(
        node=event.node, trigger_source="gRPC_Anomaly", created_at__gte=timezone.now() - timedelta(minutes=10)
    ).exists()
    if recent:
        return None
    from .runner import start_run_async

    thread_id = start_run_async(trigger_source="gRPC_Anomaly", anomaly_event=event)
    log.info("CRITICAL %s on %s -> agent thread %s", event.anomaly_type, event.node.node_code, thread_id)
    return thread_id
