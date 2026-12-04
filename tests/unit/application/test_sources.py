import logging
import traceback

import pytest
from conftest import run_offline

import telegram_knowledge_base.application.sources as source_use_cases
from telegram_knowledge_base.application.ports import SourceAccessError
from telegram_knowledge_base.application.sources import add_source
from telegram_knowledge_base.domain.models import Source


class Resolver:
    def __init__(self, source: Source) -> None:
        self.source = source

    async def resolve(self, address: str) -> Source:
        return self.source


class Store:
    def __init__(self) -> None:
        self.sources: list[Source] = []

    def save_source(self, source: Source) -> None:
        self.sources.append(source)


class DeletionStore:
    def __init__(self) -> None:
        self.source_ids = {"123", "456"}
        self.previewed: list[tuple[str, ...]] = []
        self.deleted: list[tuple[str, ...]] = []

    def preview_source_deletion(self, source_ids: tuple[str, ...]) -> tuple[str, ...]:
        missing = set(source_ids) - self.source_ids
        if missing:
            raise ValueError("A selected source does not exist.")
        self.previewed.append(source_ids)
        return source_ids

    def delete_sources(
        self, source_ids: tuple[str, ...], *, exclude_from_import: bool = True
    ) -> None:
        missing = set(source_ids) - self.source_ids
        if missing:
            raise ValueError("A selected source does not exist.")
        self.deleted.append(source_ids)


def test_manually_selected_public_channel_is_added() -> None:
    source = Source("123", "public_channel", "Example", True, True)
    store = Store()

    run_offline(add_source(store, Resolver(source), "@public_channel"))

    assert store.sources == [source]


@pytest.mark.parametrize(
    "source",
    [
        Source("1", None, "Private", True, False),
        Source("2", "public_group", "Group", False, True),
    ],
)
def test_private_channels_and_groups_are_rejected(source: Source) -> None:
    store = Store()

    with pytest.raises(ValueError):
        run_offline(add_source(store, Resolver(source), "@looks_public"))

    assert store.sources == []


def test_invitation_links_are_rejected_without_resolving() -> None:
    class NoResolve:
        async def resolve(self, address: str) -> Source:
            raise AssertionError("Invitation link must not be resolved")

    store = Store()
    with pytest.raises(ValueError):
        run_offline(add_source(store, NoResolve(), "https://t.me/+example"))
    assert store.sources == []


def test_resolver_cannot_substitute_a_different_public_channel() -> None:
    source = Source("456", "different_channel", "Other", True, True)
    store = Store()

    with pytest.raises(ValueError):
        run_offline(add_source(store, Resolver(source), "@public_channel"))

    assert store.sources == []


@pytest.mark.deferred
def test_refresh_uses_only_explicitly_selected_known_public_sources() -> None:
    available = [
        Source("123", "public_channel", "Allowed", True, True),
        Source("456", "private_channel", "Private", True, False),
        Source("789", "disabled_channel", "Disabled", True, True, False),
    ]

    selected = source_use_cases.select_refresh_sources(available, ["123"])

    assert selected == [available[0]]
    with pytest.raises(ValueError):
        source_use_cases.select_refresh_sources(available, ["999"])


def test_source_access_failure_does_not_expose_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "synthetic-source-access-key"

    class FailedResolver:
        async def resolve(self, address: str) -> Source:
            raise RuntimeError(f"upstream failure: {secret}")

    store = Store()
    with caplog.at_level(logging.ERROR), pytest.raises(SourceAccessError) as error:
        run_offline(add_source(store, FailedResolver(), "@public_channel"))
    assert secret not in "".join(traceback.format_exception(error.value))
    assert secret not in caplog.text
    assert store.sources == []


def test_source_deletion_rejects_empty_selection_without_storage_mutation() -> None:
    store = DeletionStore()

    with pytest.raises(ValueError):
        source_use_cases.preview_source_deletion(store, [])

    assert store.previewed == []
    assert store.deleted == []


def test_duplicate_source_ids_are_previewed_once() -> None:
    store = DeletionStore()

    source_use_cases.preview_source_deletion(store, ["123", "123"])

    assert store.previewed == [("123",)]


def test_unknown_source_id_aborts_bulk_deletion() -> None:
    store = DeletionStore()

    with pytest.raises(ValueError):
        source_use_cases.delete_sources(store, ["123", "missing"])

    assert store.deleted == []
