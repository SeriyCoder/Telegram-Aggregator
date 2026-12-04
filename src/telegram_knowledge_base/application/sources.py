import asyncio
from collections.abc import Sequence
from urllib.parse import urlsplit

from telegram_knowledge_base.application.ports import (
    SourceAccessError,
    SourceDeletionStore,
    SourceResolver,
    SourceStore,
)
from telegram_knowledge_base.domain.models import SourceDeletionSummary


def _selected_source_ids(source_ids: Sequence[str]) -> tuple[str, ...]:
    if not source_ids or any(not source_id.strip() for source_id in source_ids):
        raise ValueError("Выберите хотя бы один корректный источник.")
    return tuple(dict.fromkeys(source_id.strip() for source_id in source_ids))


def preview_source_deletion(
    store: SourceDeletionStore, source_ids: Sequence[str]
) -> tuple[SourceDeletionSummary, ...]:
    return store.preview_source_deletion(_selected_source_ids(source_ids))


def delete_sources(
    store: SourceDeletionStore,
    source_ids: Sequence[str],
    *,
    exclude_from_import: bool = True,
) -> None:
    store.delete_sources(
        _selected_source_ids(source_ids),
        exclude_from_import=exclude_from_import,
    )


def _username(address: str) -> str:
    value = address.strip()
    if value.startswith("@"):
        username = value[1:]
    else:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"https", "http"}
            or parsed.netloc.lower() not in {"t.me", "telegram.me", "www.t.me"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Select a public Telegram channel by username.")
        parts = parsed.path.strip("/").split("/")
        if len(parts) != 1:
            raise ValueError("Invitation links and non-channel paths are unsupported.")
        username = parts[0]

    if (
        not 5 <= len(username) <= 32
        or not username.isascii()
        or not all(char.isalnum() or char == "_" for char in username)
    ):
        raise ValueError("Select a public Telegram channel by username.")
    return username


async def add_source(
    store: SourceStore, resolver: SourceResolver, address: str
) -> None:
    username = _username(address)
    try:
        source = await resolver.resolve(username)
    except Exception:
        raise SourceAccessError(
            "The selected Telegram source could not be resolved."
        ) from None

    if (
        not source.is_channel
        or not source.is_public
        or source.username is None
        or source.username.casefold() != username.casefold()
    ):
        raise ValueError("Only public Telegram channels can be added.")
    await asyncio.to_thread(store.save_source, source)
