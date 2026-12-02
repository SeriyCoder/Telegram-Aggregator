from telegram_knowledge_base.application.ports import FeedWorkspaceStore
from telegram_knowledge_base.domain.filtering import validate_query
from telegram_knowledge_base.domain.models import FeedHistoryState, PostQuery


def apply_feed_filter(store: FeedWorkspaceStore, query: PostQuery) -> bool:
    selected = validate_query(query)
    return store.apply_feed_filter(selected)


def save_feed_filter(
    store: FeedWorkspaceStore,
    name: str,
    query: PostQuery,
    *,
    replace_existing: bool = False,
) -> None:
    store.save_feed_filter(
        name, validate_query(query), replace_existing=replace_existing
    )


def apply_saved_feed_filter(store: FeedWorkspaceStore, filter_id: int) -> bool:
    return store.apply_saved_feed_filter(filter_id)


def feed_history_state(store: FeedWorkspaceStore) -> FeedHistoryState:
    return store.feed_history_state()


def apply_feed_bookmark(
    store: FeedWorkspaceStore, source_id: str, message_id: int, present: bool
) -> bool:
    return store.apply_feed_bookmark(source_id, message_id, present)


def apply_feed_pin(
    store: FeedWorkspaceStore,
    source_id: str,
    message_id: int,
    *,
    present: bool,
    expires_at: str | None,
    limit_per_source: int,
) -> bool:
    return store.apply_feed_pin(
        source_id,
        message_id,
        present=present,
        expires_at=expires_at,
        limit_per_source=limit_per_source,
    )


def apply_feed_tag(
    store: FeedWorkspaceStore,
    source_id: str,
    message_id: int,
    tag_id: int,
    *,
    present: bool,
) -> bool:
    return store.apply_feed_tag(source_id, message_id, tag_id, present=present)


def remove_feed_tag(
    store: FeedWorkspaceStore, source_id: str, message_id: int, tag_id: int
) -> bool:
    return store.remove_feed_tag(source_id, message_id, tag_id)


def undo_feed_action(store: FeedWorkspaceStore, *, limit_per_source: int) -> str:
    return store.undo_feed_action(limit_per_source=limit_per_source)


def redo_feed_action(store: FeedWorkspaceStore, *, limit_per_source: int) -> str:
    return store.redo_feed_action(limit_per_source=limit_per_source)
