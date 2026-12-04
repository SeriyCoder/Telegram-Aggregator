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

    def is_import_excluded(self, telegram_id: str) -> bool:
        return False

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


@pytest.mark.deferred
def test_api_channel_export_round_trips_through_the_existing_parser(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.adapters.telegram_export.parser import parse_export
    from telegram_knowledge_base.adapters.telegram_export.serializer import (
        write_channel_export,
    )
    from telegram_knowledge_base.application.importing import import_export_inbox

    expected = ChannelExport(CHANNEL, POSTS, 0)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path = inbox / "api-channel.json"
    write_channel_export(path, expected)

    assert parse_export(path) == expected

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    first = import_export_inbox(repository, inbox)
    repeated = import_export_inbox(repository, inbox)

    assert first.files[0].new_posts == len(POSTS)
    assert repeated.files == []
    assert repository.count_posts() == len(POSTS)


@pytest.mark.deferred
def test_failed_api_export_serialization_leaves_no_staging_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from telegram_knowledge_base.adapters.telegram_export import serializer

    destination = tmp_path / "inbox" / "api-channel.json"

    def fail_serialization(export: ChannelExport) -> str:
        raise ValueError("synthetic serialization failure")

    monkeypatch.setattr(serializer, "serialize_channel_export", fail_serialization)

    with pytest.raises(ValueError, match="synthetic serialization failure"):
        serializer.write_channel_export(destination, ChannelExport(CHANNEL, POSTS, 0))

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.deferred
def test_failed_atomic_export_replacement_keeps_the_previous_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from telegram_knowledge_base.adapters.telegram_export import serializer

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    destination = inbox / "api-channel.json"
    destination.write_text("previous complete export", encoding="utf-8")

    def fail_replace(source: Path, target: Path) -> None:
        raise OSError("synthetic replacement failure")

    monkeypatch.setattr(os, "replace", fail_replace)

    with pytest.raises(OSError, match="synthetic replacement failure"):
        serializer.write_channel_export(destination, ChannelExport(CHANNEL, POSTS, 0))

    assert destination.read_text(encoding="utf-8") == "previous complete export"
    assert list(inbox.iterdir()) == [destination]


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


def _channel_document(channel_id: int, title: str, count: int = 1) -> str:
    messages = [
        {
            "id": index + 1,
            "type": "message",
            "date_unixtime": str(1_767_225_600 + index),
            "text": f"synthetic {title} post {index}",
            "text_entities": [],
        }
        for index in range(count)
    ]
    return json.dumps(
        {
            "id": channel_id,
            "name": title,
            "type": "public_channel",
            "messages": messages,
        }
    )


def test_extra_folders_import_each_nested_export_independently(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    desktop = tmp_path / "Telegram Desktop"
    first = desktop / "Channel One" / "ChatExport_2026-12-01" / "result.json"
    second = desktop / "Folder" / "Channel Two" / "export" / "result.json"
    for path, channel_id, title in ((first, 111, "Alpha"), (second, 222, "Beta")):
        path.parent.mkdir(parents=True)
        path.write_text(_channel_document(channel_id, title), encoding="utf-8")
    original = {path: path.read_bytes() for path in (first, second)}
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(repository, inbox, extra_dirs=[desktop])

    assert sorted(item.source_title or "" for item in report.files) == [
        "Alpha",
        "Beta",
    ]
    assert {source.telegram_id for source in repository.list_sources()} == {
        "111",
        "222",
    }
    assert {path: path.read_bytes() for path in original} == original
    assert import_export_inbox(repository, inbox, extra_dirs=[desktop]).files == []


def test_import_progress_weights_each_file_by_bytes(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    small = inbox / "small.json"
    large = inbox / "large.json"
    small.write_text(_channel_document(311, "Small"), encoding="utf-8")
    large.write_text(_channel_document(322, "Large", count=30), encoding="utf-8")
    sizes = {small.stat().st_size, large.stat().st_size}
    assert len(sizes) == 2
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    progress = []

    report = import_export_inbox(repository, inbox, progress_callback=progress.append)

    assert len(report.files) == 2
    assert len(progress) == 2
    assert progress[0].completed_files == 1
    assert progress[0].total_files == 2
    assert progress[0].completed_bytes in sizes
    assert progress[0].completed_bytes * 2 != progress[0].total_bytes
    assert progress[-1].completed_bytes == progress[-1].total_bytes


def test_equal_size_exports_advance_byte_progress_evenly(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    first = inbox / "first.json"
    second = inbox / "second.json"
    first.write_text(_channel_document(411, "Equal"), encoding="utf-8")
    second.write_text(_channel_document(422, "Equal"), encoding="utf-8")
    assert first.stat().st_size == second.stat().st_size
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    progress = []

    import_export_inbox(repository, inbox, progress_callback=progress.append)

    assert len(progress) == 2
    assert progress[0].completed_bytes * 2 == progress[0].total_bytes
    assert progress[-1].completed_bytes == progress[-1].total_bytes


def test_import_cancellation_stops_before_next_file(tmp_path: Path) -> None:
    from threading import Event

    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox
    from telegram_knowledge_base.domain.models import ImportProgress

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "first.json").write_text(_channel_document(511, "First"), encoding="utf-8")
    (inbox / "second.json").write_text(
        _channel_document(522, "Second"), encoding="utf-8"
    )
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    cancel_event = Event()

    def cancel_after_first_file(state: ImportProgress) -> None:
        if state.completed_files == 1:
            cancel_event.set()

    report = import_export_inbox(
        repository,
        inbox,
        progress_callback=cancel_after_first_file,
        cancel_event=cancel_event,
    )

    assert [item.status for item in report.files] == ["imported"]


def test_overlapping_extra_folders_process_each_file_once(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    parent = tmp_path / "exports"
    child = parent / "Channel"
    export = child / "result.json"
    child.mkdir(parents=True)
    export.write_text(_channel_document(333, "Gamma"), encoding="utf-8")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(
        repository, tmp_path / "inbox", extra_dirs=[parent, child, parent]
    )

    assert [item.status for item in report.files] == ["imported"]
    assert repository.count_posts() == 1


def test_limit_of_fifty_is_shared_by_inbox_and_extra_folders(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    first = tmp_path / "first"
    second = tmp_path / "second"
    for folder in (inbox, first, second):
        folder.mkdir()
    for index in range(60):
        folder = (inbox, first, second)[index % 3]
        (folder / f"{index:02}.json").write_text(
            _channel_document(1000 + index, f"Channel {index}"), encoding="utf-8"
        )
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(repository, inbox, extra_dirs=[first, second])

    assert len(report.files) == 50
    assert report.remaining_count == 10
    assert repository.count_posts() == 50


def test_unavailable_extra_folder_is_reported_without_stopping_others(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    missing = tmp_path / "private-missing-folder"
    available = tmp_path / "available"
    available.mkdir()
    (available / "export.json").write_text(
        _channel_document(444, "Delta"), encoding="utf-8"
    )
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(
        repository, tmp_path / "inbox", extra_dirs=[missing, available]
    )

    assert [item.status for item in report.files] == ["error", "imported"]
    assert report.files[0].error_category == "directory_unavailable"
    assert str(missing) not in repr(report)
    assert missing.name not in repr(report)


def test_excluded_channel_export_is_counted_but_not_saved_or_journaled(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    allowed = inbox / "allowed.json"
    excluded = inbox / "excluded.json"
    allowed.write_text(_channel_document(111, "Alpha"), encoding="utf-8")
    excluded.write_text(_channel_document(222, "Beta"), encoding="utf-8")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(
        repository, inbox, excluded_source_ids=frozenset({"222"})
    )

    assert [item.status for item in report.files] == ["imported"]
    assert report.excluded_files == 1
    assert {source.telegram_id for source in repository.list_sources()} == {"111"}
    assert not repository.has_imported_export(sha256_file(excluded))
    assert repository.has_imported_export(sha256_file(allowed))


def test_excluded_exports_do_not_consume_the_fifty_file_limit(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for index in range(5):
        (inbox / f"a{index}.json").write_text(
            _channel_document(222, "Excluded"), encoding="utf-8"
        )
    for index in range(50):
        (inbox / f"b{index:02}.json").write_text(
            _channel_document(3000 + index, f"Channel {index}"), encoding="utf-8"
        )
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(
        repository, inbox, excluded_source_ids=frozenset({"222"})
    )

    assert len(report.files) == 50
    assert report.remaining_count == 0
    assert report.excluded_files == 5


def test_selected_sources_limit_import_to_exact_channels(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "alpha.json").write_text(_channel_document(111, "Alpha"), "utf-8")
    other = inbox / "beta.json"
    other.write_text(_channel_document(222, "Beta"), "utf-8")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)

    report = import_export_inbox(
        repository, inbox, selected_source_ids=frozenset({"111"})
    )

    assert [item.status for item in report.files] == ["imported"]
    assert {source.telegram_id for source in repository.list_sources()} == {"111"}
    assert not repository.has_imported_export(sha256_file(other))
