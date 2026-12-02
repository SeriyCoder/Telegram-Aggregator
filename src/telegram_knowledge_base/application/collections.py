from telegram_knowledge_base.application.ports import CollectionStore
from telegram_knowledge_base.domain.filtering import validate_query
from telegram_knowledge_base.domain.models import PostQuery, SavedCollection


def create_collection(
    store: CollectionStore,
    name: str,
    criteria: PostQuery,
    parent_id: int | None = None,
) -> SavedCollection:
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("A collection name is required.")
    if len(normalized_name) > 100:
        raise ValueError("The collection name is too long.")
    if parent_id is not None and parent_id < 1:
        raise ValueError("The parent collection identifier is invalid.")
    return store.create_collection(normalized_name, validate_query(criteria), parent_id)


def refresh_collection(store: CollectionStore, collection_id: int) -> None:
    if collection_id < 1:
        raise ValueError("The collection identifier is invalid.")
    store.refresh_collection(collection_id)
