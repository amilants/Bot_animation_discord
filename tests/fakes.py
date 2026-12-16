"""Faux objets Discord pour tester le moteur sans connexion."""
from __future__ import annotations

import itertools
from types import SimpleNamespace

_ids = itertools.count(1000)


class FakeMessage:
    def __init__(self, channel: "FakeChannel", kwargs: dict) -> None:
        self.id = next(_ids)
        self.channel = channel
        self.kwargs = kwargs
        self.edits: list[dict] = []

    async def edit(self, **kwargs) -> None:
        self.edits.append(kwargs)

    async def delete(self) -> None:
        self.channel.sent.remove(self)
        self.channel.deleted.append(self)


class FakeChannel:
    def __init__(self, channel_id: int = 1) -> None:
        self.id = channel_id
        self.sent: list[FakeMessage] = []
        self.deleted: list[FakeMessage] = []
        self.guild = SimpleNamespace(me=SimpleNamespace(id=0))

    def permissions_for(self, member) -> SimpleNamespace:
        return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)

    async def send(self, **kwargs) -> FakeMessage:
        message = FakeMessage(self, kwargs)
        self.sent.append(message)
        return message

    def get_partial_message(self, message_id: int) -> FakeMessage:
        for message in self.sent:
            if message.id == message_id:
                return message
        raise LookupError(message_id)


class FakeBot:
    def __init__(self, channel: FakeChannel) -> None:
        self.channel = channel

    def get_channel(self, channel_id: int):
        return self.channel if channel_id == self.channel.id else None

    async def fetch_channel(self, channel_id: int):
        raise LookupError(channel_id)


class FakeResponse:
    def __init__(self) -> None:
        self.messages: list[str | None] = []
        self.modal = None
        self._done = False

    def is_done(self) -> bool:
        return self._done

    async def send_message(self, content=None, **kwargs) -> None:
        self.messages.append(content)
        self._done = True

    async def defer(self, **kwargs) -> None:
        self._done = True

    async def send_modal(self, modal) -> None:
        self.modal = modal
        self._done = True


class FakeInteraction:
    def __init__(self, user_id: int, guild_id: int = 1, client=None) -> None:
        self.user = SimpleNamespace(id=user_id)
        self.guild_id = guild_id
        self.client = client
        self.response = FakeResponse()
        self.followup = SimpleNamespace(send=self.response.send_message)

    @property
    def last(self) -> str | None:
        return self.response.messages[-1] if self.response.messages else None


class Clock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds
