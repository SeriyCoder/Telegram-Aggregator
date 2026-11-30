import json
import shutil
from pathlib import Path

import pytest

from telegram_knowledge_base.application.importing import (
    SourceDisabledError,
    import_channel_export,
)
from telegram_knowledge_base.domain.models import (
    ChannelExport,
    ExportKind,
    Post,
    Source,
)

CHANNEL = Source("1234567890", None, "Synthetic Channel", True, True)
POSTS = [
    Post(10, "first synthetic post", "2026-01-01T00:00:00Z"),
    Post(13, "second synthetic post", "2026-01-02T00:00:00Z"),
]


class Store:
    def __init__(
        self, enabled: bool | None = None, new_posts: int | None = None
    ) -> None:
        self.enabled = enabled
        self.new_posts = new_posts
        self.saved: list[tuple[Source, list[Post]]] = []

    def source_enabled(self, source_id: str) -> bool | None:
        return self.enabled

    def save_import(self, source: Source, posts: list[Post]) -> int:
        self.saved.append((source, posts))
        return len(posts) if self.new_posts is None else self.new_posts


def test_unknown_channel_is_created_and_all_posts_count_as_new() -> None:
    store = Store(enabled=None)

    report = import_channel_export(store, ChannelExport(CHANNEL, POSTS, 2))

    assert store.saved == [(CHANNEL, POSTS)]
    assert report.channel_title == "Synthetic Channel"
    assert report.new_posts == 2
    assert report.existing_posts == 0
    assert report.skipped_messages == 2


def test_overlapping_import_reports_existing_posts() -> None:
    store = Store(enabled=True, new_posts=1)

    report = import_channel_export(store, ChannelExport(CHANNEL, POSTS, 0))

    assert report.new_posts == 1
    assert report.existing_posts == 1


def test_disabled_source_is_refused_without_writing() -> None:
    store = Store(enabled=False)

    with pytest.raises(SourceDisabledError):
        import_channel_export(store, ChannelExport(CHANNEL, POSTS, 0))

    assert store.saved == []


def test_non_channel_export_is_refused_without_writing() -> None:
    group = Source("555000111", None, "Synthetic Group", False, False)
    store = Store(enabled=None)

    with pytest.raises(ValueError):
        import_channel_export(store, ChannelExport(group, POSTS, 0))

    assert store.saved == []


def test_empty_channel_export_reports_zero_counts() -> None:
    store = Store(enabled=True)

    report = import_channel_export(store, ChannelExport(CHANNEL, [], 0))

    assert store.saved == [(CHANNEL, [])]
    assert report.new_posts == 0
    assert report.existing_posts == 0
    assert report.skipped_messages == 0


def test_discussion_channel_posts_are_imported_without_comment_data() -> None:
    group = Source("700000001", None, "Synthetic Discussion Group", False, True)
    store = Store(enabled=None)
    export = ChannelExport(
        group,
        POSTS,
        skipped_messages=4,
        kind=ExportKind.DISCUSSION_GROUP,
    )

    report = import_channel_export(store, export)

    assert store.saved == [(group, POSTS)]
    assert report.channel_title == "Synthetic Discussion Group"
    assert report.new_posts == 2
    assert report.existing_posts == 0
    assert report.skipped_messages == 4


def test_unverified_non_channel_export_is_still_rejected() -> None:
    group = Source("700000001", None, "Unverified Group", False, True)
    store = Store(enabled=None)

    with pytest.raises(ValueError):
        import_channel_export(
            store,
            ChannelExport(group, POSTS, 0, kind=ExportKind.CHANNEL),
        )

    assert store.saved == []


def test_overlapping_periods_add_only_posts_not_already_in_the_store(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    source_export = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    document = json.loads(
        (source_export / "public_channel.json").read_text(encoding="utf-8")
    )
    messages = [item for item in document["messages"] if item.get("type") == "message"]
    first = {**document, "messages": [messages[0]]}
    overlap = {**document, "messages": messages}
    (inbox / "a-first-period.json").write_text(json.dumps(first), encoding="utf-8")
    (inbox / "b-overlap.json").write_text(json.dumps(overlap), encoding="utf-8")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(repository, inbox)

    assert repository.count_posts() == 2
    assert report.files[0].new_posts == 1
    assert report.files[1].new_posts == 1
    assert report.files[1].existing_posts == 1
    assert report.remaining_count == 0


def test_one_export_is_imported_and_journaled(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    source_export = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    export_path = inbox / "single.json"
    original_bytes = (source_export / "public_channel.json").read_bytes()
    export_path.write_bytes(original_bytes)
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(repository, inbox)

    assert len(report.files) == 1
    assert report.files[0].new_posts == 2
    assert repository.has_imported_export(sha256_file(export_path))
    assert export_path.read_bytes() == original_bytes


def test_empty_inbox_reports_no_work(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)

    report = import_export_inbox(Repository(database), tmp_path / "empty")

    assert report.files == []
    assert report.remaining_count == 0


def test_identical_export_files_are_processed_once(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    source_export = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    content = (source_export / "public_channel.json").read_bytes()
    (inbox / "a.json").write_bytes(content)
    (inbox / "b.json").write_bytes(content)
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)

    report = import_export_inbox(Repository(database), inbox)

    assert len(report.files) == 2
    assert sum(item.new_posts for item in report.files) == 2
    assert report.remaining_count == 0


def test_failed_export_does_not_stop_later_files_or_leak_content(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    secret = "synthetic-private-post-content"
    (inbox / "a-broken.json").write_text(secret, encoding="utf-8")
    source_export = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    shutil.copyfile(source_export / "public_channel.json", inbox / "b-valid.json")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(repository, inbox)

    assert repository.count_posts() == 2
    assert [item.status for item in report.files] == ["error", "imported"]
    assert secret not in repr(report)
    assert report.remaining_count == 0
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file

    assert not repository.has_imported_export(sha256_file(inbox / "a-broken.json"))


def test_import_inbox_processes_at_most_fifty_new_exports(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.application.importing import import_export_inbox
    from telegram_knowledge_base.domain.models import Source

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    processed_path = inbox / "00-already-imported.json"
    processed_path.write_text("not parsed again", encoding="utf-8")

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    repository.save_inbox_import(
        Source("1234567890", None, "Synthetic Channel", True, True),
        [],
        sha256_file(processed_path),
        skipped_messages=0,
    )
    for index in range(51):
        message = {
            "id": index + 1,
            "type": "message",
            "date_unixtime": str(1_767_225_600 + index),
            "text": f"synthetic post {index}",
            "text_entities": [],
        }
        document = {
            "id": 1234567890,
            "name": f"Synthetic Channel {index}",
            "type": "public_channel",
            "messages": [message],
        }
        (inbox / f"{index:02}.json").write_text(json.dumps(document), encoding="utf-8")
    report = import_export_inbox(repository, inbox)

    assert len(report.files) == 50
    assert report.remaining_count == 1
    assert repository.count_posts() == 50


def test_disabled_source_is_not_imported_or_journaled(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    source_export = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    export_path = inbox / "disabled.json"
    shutil.copyfile(source_export / "public_channel.json", export_path)
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    repository.save_import(CHANNEL, [])
    repository.set_enabled(CHANNEL.telegram_id, False)

    report = import_export_inbox(repository, inbox)

    assert report.files[0].status == "disabled"
    assert repository.count_posts() == 0
    assert not repository.has_imported_export(sha256_file(export_path))


def test_channel_import_assigns_hashtags_without_changing_post_text(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import PostQuery

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    post = Post(1, "Original #Новости", "2026-01-01T00:00:00Z")

    report = import_channel_export(repository, ChannelExport(CHANNEL, [post], 0))

    record = repository.query_posts(PostQuery(source_id=CHANNEL.telegram_id)).items[0]
    assert report.new_posts == 1
    assert [tag.name for tag in record.tags] == ["Новости"]
    assert {
        origin.value for effective in record.tag_origins for origin in effective.origins
    } == {"hashtag"}
    assert record.post == post


def test_inbox_import_assigns_hashtags_to_first_import_only(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox
    from telegram_knowledge_base.domain.models import PostQuery

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    fixture = (
        Path(__file__).resolve().parents[2]
        / "fixtures"
        / "exports"
        / "public_channel.json"
    )
    document = json.loads(fixture.read_text(encoding="utf-8"))
    message = next(
        item for item in document["messages"] if item.get("type") == "message"
    )
    message["text"] = "Original #InboxTopic"
    message["text_entities"] = [{"type": "plain", "text": "Original #InboxTopic"}]
    (inbox / "result.json").write_text(json.dumps(document), encoding="utf-8")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    first = import_export_inbox(repository, inbox)
    repeated = import_export_inbox(repository, inbox)
    page = repository.query_posts(PostQuery(source_id=str(document["id"])))

    assert first.files[0].new_posts == 2
    assert repeated.files == []
    assert any(tag.name == "InboxTopic" for record in page.items for tag in record.tags)
    assert next(
        record for record in page.items if record.post.text == "Original #InboxTopic"
    )
