"""Outbound boundary choreography: Django -> n8n webhook (fan-out to Telegram/SMS/e-mail).

Fire-and-forget in a daemon thread so the core ingestion path is never slowed by n8n.
"""
import json
import logging
import threading

import requests
from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder

log = logging.getLogger(__name__)


def emit(event_type: str, payload: dict) -> None:
    url = settings.TUNIC.get("N8N_WEBHOOK_URL")
    if not url:
        return
    body = json.loads(json.dumps({"event": event_type, "data": payload}, cls=DjangoJSONEncoder))

    def post():
        try:
            requests.post(url, json=body, timeout=5, headers={"X-Tunic-Token": settings.TUNIC.get("N8N_INBOUND_TOKEN", "")})
        except requests.RequestException as exc:
            log.info("n8n webhook unreachable (%s) - event %s dropped", exc.__class__.__name__, event_type)

    threading.Thread(target=post, daemon=True).start()
