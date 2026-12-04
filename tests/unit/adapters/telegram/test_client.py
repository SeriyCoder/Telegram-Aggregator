import pytest
from conftest import run_offline

from telegram_knowledge_base.adapters.telegram.client import (
    TelegramAccessBlocked,
    TelegramClient,
)
from telegram_knowledge_base.domain.models import Post, Source


class FakeTelegramTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []
        self.source = Source("123", "public_channel", "Synthetic", True, True)
        self.posts = [Post(1, "synthetic post", "2026-01-01T00:00:00Z")]

    async def login(self) -> None:
        self.calls.append(("login",))

    async def resolve(self, address: str) -> Source:
        self.calls.append(("resolve", address))
        return self.source

    async def fetch(
        self, source_id: str, *, after: int | None, before: int | None, limit: int
    ) -> list[Post]:
        self.calls.append(("fetch", source_id, after, before, limit))
        return self.posts[:limit]

    async def get_sponsored_messages(self, source_id: str) -> list[str]:
        self.calls.append(("sponsored", source_id))
        return ["synthetic sponsored message"]


@pytest.mark.parametrize("operation", ["login", "resolve", "fetch"])
def test_real_telegram_operations_are_blocked(operation: str) -> None:
    client = TelegramClient()
    if operation == "login":
        call = client.login()
    elif operation == "resolve":
        call = client.resolve("@example")
    else:
        call = client.fetch("123", after=None, before=None, limit=1)

    with pytest.raises(TelegramAccessBlocked):
        run_offline(call)


@pytest.mark.deferred
def test_configured_client_uses_only_read_operations_on_fake_transport() -> None:
    transport = FakeTelegramTransport()
    client = TelegramClient(transport=transport)

    run_offline(client.login())
    source = run_offline(client.resolve("@public_channel"))
    posts = run_offline(
        client.fetch(source.telegram_id, after=10, before=None, limit=500)
    )
    sponsored = run_offline(client.get_sponsored_messages(source.telegram_id))

    assert source == transport.source
    assert posts == transport.posts
    assert sponsored == ["synthetic sponsored message"]
    assert transport.calls == [
        ("login",),
        ("resolve", "@public_channel"),
        ("fetch", "123", 10, None, 500),
        ("sponsored", "123"),
    ]
