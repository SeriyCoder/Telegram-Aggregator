import pytest

from telegram_knowledge_base.application.collections import (
    create_collection,
    refresh_collection,
)
from telegram_knowledge_base.domain.models import PostQuery


class Store:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def create_collection(
        self, name: str, criteria: PostQuery, parent_id: int | None
    ) -> int:
        self.calls.append(("create_collection", (name, criteria, parent_id)))
        return 1

    def refresh_collection(self, collection_id: int) -> None:
        self.calls.append(("refresh_collection", (collection_id,)))


def test_collection_name_is_required_before_storage() -> None:
    store = Store()

    with pytest.raises(ValueError):
        create_collection(store, "   ", PostQuery())

    assert store.calls == []


def test_refresh_collection_requires_a_positive_id_before_storage() -> None:
    store = Store()

    with pytest.raises(ValueError):
        refresh_collection(store, 0)

    assert store.calls == []


def test_refresh_collection_delegates_a_valid_id_to_storage() -> None:
    store = Store()

    refresh_collection(store, 7)

    assert store.calls == [("refresh_collection", (7,))]
