"""Publish events to Channels groups (consumed by WebSocket clients and the SSE endpoint)."""
import json
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.serializers.json import DjangoJSONEncoder

log = logging.getLogger(__name__)
GROUPS = ("telemetry", "anomalies", "agent", "receipts")


def publish(group: str, event_type: str, payload: dict) -> None:
    layer = get_channel_layer()
    if layer is None:
        return
    data = json.loads(json.dumps(payload, cls=DjangoJSONEncoder))
    try:
        async_to_sync(layer.group_send)(group, {"type": "broadcast", "event": event_type, "data": data})
    except RuntimeError:
        # called from inside a running event loop: schedule instead
        import asyncio

        asyncio.get_event_loop().create_task(layer.group_send(group, {"type": "broadcast", "event": event_type, "data": data}))
    except Exception as exc:  # never break ingestion because of the UI
        log.debug("broadcast failed: %s", exc)
