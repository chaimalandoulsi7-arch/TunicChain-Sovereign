"""WebSocket consumer: ws://host/ws/live/?token=<JWT>&groups=telemetry,anomalies,agent,receipts"""
from urllib.parse import parse_qs

from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .broadcast import GROUPS


class LiveConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        qs = parse_qs(self.scope.get("query_string", b"").decode())
        wanted = qs.get("groups", [",".join(GROUPS)])[0].split(",")
        self.groups_joined = [g for g in wanted if g in GROUPS]
        for g in self.groups_joined:
            await self.channel_layer.group_add(g, self.channel_name)
        await self.accept()
        await self.send_json({"event": "hello", "data": {"user": user.username, "role": user.role, "groups": self.groups_joined}})

    async def disconnect(self, code):
        for g in getattr(self, "groups_joined", []):
            await self.channel_layer.group_discard(g, self.channel_name)

    async def broadcast(self, message):
        await self.send_json({"event": message["event"], "data": message["data"]})
