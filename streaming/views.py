"""Server-Sent Events: GET /api/v1/stream/events/?token=<JWT>&groups=anomalies,receipts

Subscribes a fresh channel to the Channels groups and relays messages as `text/event-stream`.
"""
import asyncio
import json

from channels.layers import get_channel_layer
from django.http import HttpResponseForbidden, StreamingHttpResponse
from rest_framework_simplejwt.authentication import JWTAuthentication
from asgiref.sync import sync_to_async

from .broadcast import GROUPS


async def sse_events(request):
    token = request.GET.get("token") or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    try:
        auth = JWTAuthentication()
        await sync_to_async(auth.get_user)(auth.get_validated_token(token))
    except Exception:
        return HttpResponseForbidden("valid JWT required")

    groups = [g for g in request.GET.get("groups", ",".join(GROUPS)).split(",") if g in GROUPS]
    layer = get_channel_layer()

    async def stream():
        channel = await layer.new_channel()
        for g in groups:
            await layer.group_add(g, channel)
        yield f"event: hello\ndata: {json.dumps({'groups': groups})}\n\n"
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(layer.receive(channel), timeout=15)
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            for g in groups:
                await layer.group_discard(g, channel)

    resp = StreamingHttpResponse(stream(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp
