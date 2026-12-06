import json
from typing import override

from channels.generic.websocket import AsyncWebsocketConsumer
from django.urls import path

from allkirjakoguja.core import group_name


class EnvelopeConsumer(AsyncWebsocketConsumer):
    group = ""

    @override
    async def connect(self) -> None:
        self.group = group_name(self.scope["url_route"]["kwargs"]["envelope_id"])
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    @override
    async def disconnect(self, code: int) -> None:
        await self.channel_layer.group_discard(self.group, self.channel_name)

    async def signature_added(self, _event: dict[str, str]) -> None:
        await self.send(text_data=json.dumps({"event": "signature_added"}))


websocket_urlpatterns = [path("ws/d/<uuid:envelope_id>/", EnvelopeConsumer.as_asgi())]
