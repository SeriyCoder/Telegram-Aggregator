import json
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from telegram_knowledge_base.adapters.storage.lock import AccountLock
from telegram_knowledge_base.adapters.storage.repository import Repository
from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
from telegram_knowledge_base.application.tagging import preview_dictionary_tagging
from telegram_knowledge_base.domain.models import (
    Post,
    PostPage,
    PostQuery,
    Progress,
    Source,
)
from telegram_knowledge_base.domain.tagging import (
    TagAssignment,
    TagOrigin,
    TagSuggestionCandidate,
)


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    return Repository(database)


@pytest.fixture
def knowledge_repository(tmp_path: Path) -> Repository:
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    fixture = (
        Path(__file__).resolve().parents[3]
        / "fixtures"
        / "knowledge"
        / "russian_posts.json"
    )
    document = json.loads(fixture.read_text(encoding="utf-8"))
    for item in document["sources"]:
        source = Source(
            item["telegram_id"],
            None,
            item["title"],
            item["is_channel"],
            item["is_public"],
        )
        posts = [
            Post(post["message_id"], post["text"], post["published_at"])
            for post in item["posts"]
        ]
        repository.save_import(source, posts)
    return repository


def test_sources_can_be_enabled_and_disabled(repository: Repository) -> None:
    source = Source("123", "public_channel", "Example", True, True)
    repository.save_source(source)
    repository.set_enabled("123", False)
    assert repository.list_sources() == [
        Source("123", "public_channel", "Example", True, True, False)
    ]
    repository.set_enabled("123", True)
    assert repository.list_sources() == [source]


def test_export_targets_persist_separately_from_imported_sources(
    repository: Repository,
) -> None:
    target = repository.add_export_target("Market channel", "market_channel")

    reopened = Repository(repository.database)

    assert reopened.list_export_targets() == [target]
    assert reopened.list_sources() == []
    assert reopened.count_posts() == 0


def test_removing_export_target_preserves_imported_source_and_posts(
    repository: Repository,
) -> None:
    source = Source("7001", "market_channel", "Market channel", True, True)
    repository.save_import(
        source,
        [Post(1, "synthetic post", "2026-01-01T00:00:00Z")],
    )
    target = repository.add_export_target("Market channel", "market_channel")

    repository.remove_export_target(target.id)

    assert repository.list_export_targets() == []
    assert repository.list_sources() == [source]
    assert repository.count_posts() == 1


def test_import_job_state_survives_repository_recreation_without_paths(
    repository: Repository,
) -> None:
    from telegram_knowledge_base.domain.models import ImportJobState

    state = ImportJobState(
        job_id="synthetic-job-id",
        status="running",
        started_at="2026-12-02T00:00:00Z",
        updated_at="2026-12-02T00:00:01Z",
        total_bytes=1000,
        completed_bytes=250,
        total_files=2,
        completed_files=1,
        imported_files=1,
        remaining_files=1,
    )

    repository.save_import_job_state(state)
    reopened = Repository(repository.database).get_import_job_state()

    assert reopened == state
    assert "private-export-path" not in repr(reopened)


def test_source_deletion_preview_reports_exact_impact_without_mutation(
    repository: Repository,
) -> None:
    first = Source("2001", None, "First", True, True)
    second = Source("2002", None, "Second", True, True)
    keep = Source("2003", None, "Keep", True, True)
    first_hash = "1" * 64
    second_hash = "2" * 64
    keep_hash = "3" * 64
    repository.save_inbox_import(
        first,
        [Post(1, "first synthetic post", "2026-01-01T00:00:00Z")],
        first_hash,
        skipped_messages=0,
    )
    repository.save_inbox_import(
        second,
        [Post(2, "second synthetic post", "2026-01-02T00:00:00Z")],
        second_hash,
        skipped_messages=0,
    )
    repository.save_inbox_import(
        keep,
        [Post(3, "kept synthetic post", "2026-01-03T00:00:00Z")],
        keep_hash,
        skipped_messages=0,
    )
    tag = repository.create_tag("Synthetic", "synthetic", None)
    repository.set_manual_tag("2001", 1, tag.id, True)
    repository.set_bookmark("2001", 1, True)
    collection = repository.create_collection(
        "Two sources", PostQuery(source_ids=("2001", "2002"))
    )
    repository.refresh_collection(collection.id)
    repository.set_collection_tag(collection.id, "2001", 1, "Review", True)

    summaries = {
        summary.source_id: summary
        for summary in repository.preview_source_deletion(["2001", "2002"])
    }

    assert summaries["2001"].post_count == 1
    assert summaries["2001"].tag_assignment_count == 1
    assert summaries["2001"].bookmark_count == 1
    assert not hasattr(summaries["2001"], "pin_count")
    assert summaries["2001"].collection_item_count == 1
    assert summaries["2001"].import_count == 1
    assert summaries["2002"].post_count == 1
    assert summaries["2002"].collection_item_count == 1
    assert {source.telegram_id for source in repository.list_sources()} == {
        "2001",
        "2002",
        "2003",
    }
    assert repository.has_imported_export(first_hash)
    assert repository.has_imported_export(second_hash)
    assert repository.has_imported_export(keep_hash)
    assert repository.query_collection(collection.id).items


def test_source_deletion_cascades_and_preserves_unselected_data(
    repository: Repository,
) -> None:
    removed = Source("2101", None, "Remove", True, True)
    kept = Source("2102", None, "Keep", True, True)
    removed_hash = "4" * 64
    kept_hash = "5" * 64
    removed_post = Post(11, "distinctive removedmarker text", "2026-01-01T00:00:00Z")
    kept_post = Post(12, "distinctive keptmarker text", "2026-01-02T00:00:00Z")
    repository.save_inbox_import(
        removed, [removed_post], removed_hash, skipped_messages=0
    )
    repository.save_inbox_import(kept, [kept_post], kept_hash, skipped_messages=0)
    tag = repository.create_tag("Retained tag", "retained tag", None)
    repository.create_tag_rule(tag.id, "keptmarker")
    repository.set_manual_tag("2101", 11, tag.id, True)
    repository.set_manual_tag("2102", 12, tag.id, True)
    repository.set_bookmark("2101", 11, True, expires_at="2099-01-01T00:00:00Z")
    repository.set_bookmark("2102", 12, True, expires_at="2099-01-01T00:00:00Z")
    collection = repository.create_collection(
        "Both sources", PostQuery(source_ids=("2101", "2102"))
    )
    repository.refresh_collection(collection.id)
    repository.set_collection_tag(collection.id, "2101", 11, "Local", True)
    repository.set_collection_tag(collection.id, "2102", 12, "Local", True)

    repository.delete_sources(["2101"], exclude_from_import=False)

    assert [source.telegram_id for source in repository.list_sources()] == ["2102"]
    assert repository.list_posts("2101") == []
    assert repository.list_posts("2102") == [kept_post]
    assert repository.has_imported_export(removed_hash) is False
    assert repository.has_imported_export(kept_hash) is True
    assert repository.list_tags() == [tag]
    assert [
        record.source_id
        for record in repository.query_posts(
            PostQuery(bookmark_state="bookmarked")
        ).items
    ] == ["2102"]
    assert repository.list_collection_tags(collection.id, "2101", 11) == ()
    assert repository.list_collection_tags(collection.id, "2102", 12) == ("Local",)
    collection_records = repository.query_collection(collection.id).items
    assert [record.source_id for record in collection_records] == ["2102"]
    assert repository.get_collection(collection.id).criteria.source_ids == (
        "2101",
        "2102",
    )
    assert repository.query_posts(PostQuery(text="removedmarker")).items == []
    assert repository.query_posts(PostQuery(text="keptmarker")).items

    assert (
        repository.save_inbox_import(
            removed, [removed_post], removed_hash, skipped_messages=0
        )
        == 1
    )
    assert repository.list_posts("2101") == [removed_post]


def test_deleted_source_stays_excluded_until_explicitly_allowed(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.adapters.telegram_export.parser import parse_export
    from telegram_knowledge_base.application.importing import (
        import_channel_export,
        import_export_inbox,
    )

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    old_export = inbox / "a-old.json"
    changed_export = inbox / "b-changed.json"
    neighbour_export = inbox / "c-neighbour.json"

    def write_export(path: Path, channel_id: int, title: str, count: int = 1) -> None:
        path.write_text(
            json.dumps(
                {
                    "id": channel_id,
                    "name": title,
                    "type": "public_channel",
                    "messages": [
                        {
                            "id": index + 1,
                            "type": "message",
                            "date_unixtime": str(1_767_225_600 + index),
                            "text": f"synthetic {title} post {index}",
                            "text_entities": [],
                        }
                        for index in range(count)
                    ],
                }
            ),
            encoding="utf-8",
        )

    write_export(old_export, 2301, "Removed")
    write_export(changed_export, 2301, "Removed", count=2)
    write_export(neighbour_export, 2302, "Neighbour")
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    removed_post = Post(1, "synthetic removed post", "2026-01-01T00:00:00Z")
    repository.save_inbox_import(
        Source("2301", None, "Removed", True, True),
        [removed_post],
        sha256_file(old_export),
        skipped_messages=0,
    )
    repository.delete_sources(["2301"])

    reopened = Repository(database)
    excluded_only = import_export_inbox(
        reopened,
        inbox,
        candidate_paths=[old_export, changed_export],
    )

    assert excluded_only.files == []
    assert excluded_only.excluded_files == 2
    assert excluded_only.imported_files == 0
    assert excluded_only.remaining_count == 0

    report = import_export_inbox(reopened, inbox, limit=1)

    assert report.excluded_files == 2
    assert [item.source_title for item in report.files] == ["Neighbour"]
    assert {source.telegram_id for source in reopened.list_sources()} == {"2302"}
    assert reopened.list_posts("2301") == []
    assert not reopened.has_imported_export(sha256_file(old_export))
    assert not reopened.has_imported_export(sha256_file(changed_export))
    assert reopened.has_imported_export(sha256_file(neighbour_export))
    assert [
        (item.telegram_id, item.title) for item in reopened.list_import_exclusions()
    ] == [("2301", "Removed")]

    with pytest.raises(ValueError, match="excluded"):
        import_channel_export(reopened, parse_export(old_export))

    reopened.remove_import_exclusion("2301")
    assert reopened.list_posts("2301") == []
    assert reopened.list_import_exclusions() == []
    assert import_export_inbox(reopened, inbox).imported_files == 2
    assert [post.message_id for post in reopened.list_posts("2301")] == [1, 2]


def test_persistently_excluded_exports_do_not_consume_the_fifty_file_limit(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.application.importing import import_export_inbox

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    excluded_export = json.dumps(
        {
            "id": 2401,
            "name": "Removed",
            "type": "public_channel",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date_unixtime": "1767225600",
                    "text": "synthetic removed",
                    "text_entities": [],
                }
            ],
        }
    )
    for index in range(50):
        (inbox / f"excluded-{index:02}.json").write_text(
            excluded_export, encoding="utf-8"
        )
        (inbox / f"allowed-{index:02}.json").write_text(
            json.dumps(
                {
                    "id": 3000 + index,
                    "name": f"Allowed {index}",
                    "type": "public_channel",
                    "messages": [
                        {
                            "id": 1,
                            "type": "message",
                            "date_unixtime": "1767225600",
                            "text": f"synthetic allowed {index}",
                            "text_entities": [],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    repository.save_import(Source("2401", None, "Removed", True, True), [])
    repository.delete_sources(["2401"])

    report = import_export_inbox(repository, inbox, limit=50)

    assert report.excluded_files == 50
    assert report.imported_files == 50
    assert report.remaining_count == 0
    assert len(report.files) == 50
    assert len(repository.list_sources()) == 50


def test_unknown_source_id_aborts_bulk_deletion_without_partial_changes(
    repository: Repository,
) -> None:
    first = Source("2201", None, "First", True, True)
    second = Source("2202", None, "Second", True, True)
    repository.save_import(first, [Post(1, "first", "2026-01-01T00:00:00Z")])
    repository.save_import(second, [Post(2, "second", "2026-01-02T00:00:00Z")])

    with pytest.raises(ValueError):
        repository.delete_sources(["2201", "missing"])

    assert repository.list_import_exclusions() == []

    assert {source.telegram_id for source in repository.list_sources()} == {
        "2201",
        "2202",
    }
    assert repository.list_posts("2201")
    assert repository.list_posts("2202")


def test_session_expiry_uses_the_requested_lifetime(repository: Repository) -> None:
    token_hash = "synthetic-token-hash"

    repository.create_session(token_hash, expires_in=timedelta(days=30))

    with sqlite3.connect(repository.database) as connection:
        row = connection.execute(
            "SELECT expires_at, created_at FROM web_sessions WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
    assert row is not None
    expires_at = datetime.fromisoformat(row[0])
    created_at = datetime.fromisoformat(row[1])
    assert expires_at - created_at == timedelta(days=30)


def test_password_reset_preserves_knowledge_data(repository: Repository) -> None:
    source = Source("123", "example", "Example", True, True)
    post = Post(1, "private post text", "2026-01-01T00:00:00Z")
    repository.save_inbox_import(source, [post], "a" * 64, skipped_messages=0)
    tag = repository.create_tag("Python", "python", None)
    repository.create_tag_rule(tag.id, "python")
    repository.create_filter_rule("include", "python")
    repository.set_manual_tag("123", 1, tag.id, True)
    repository.set_bookmark("123", 1, True)
    repository.save_password_verifier("old-verifier")
    repository.create_session("synthetic-session-hash")
    before = (
        repository.list_sources(),
        repository.list_posts("123"),
        repository.list_tags(),
        repository.list_tag_rules(tag.id),
        repository.list_filter_rules(),
        repository.query_posts(PostQuery(bookmarked_only=True)).items,
        repository.list_export_imports(),
    )
    reset = getattr(repository, "replace_password_verifier_and_revoke_sessions", None)
    assert callable(reset), "Storage must provide an atomic local password reset."

    reset("new-verifier")

    assert repository.get_password_verifier() == "new-verifier"
    assert repository.session_exists("synthetic-session-hash") is False
    assert (
        repository.list_sources(),
        repository.list_posts("123"),
        repository.list_tags(),
        repository.list_tag_rules(tag.id),
        repository.list_filter_rules(),
        repository.query_posts(PostQuery(bookmarked_only=True)).items,
        repository.list_export_imports(),
    ) == before


def test_password_reset_rolls_back_verifier_when_session_revocation_fails(
    repository: Repository,
) -> None:
    repository.save_password_verifier("old-verifier")
    repository.create_session("synthetic-session-hash")
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "CREATE TRIGGER reject_session_delete BEFORE DELETE ON web_sessions "
            "BEGIN SELECT RAISE(ABORT, 'synthetic reset failure'); END"
        )
    reset = getattr(repository, "replace_password_verifier_and_revoke_sessions", None)
    assert callable(reset), "Storage must provide an atomic local password reset."

    with pytest.raises(sqlite3.IntegrityError):
        reset("new-verifier")

    assert repository.get_password_verifier() == "old-verifier"
    assert repository.session_exists("synthetic-session-hash")


def test_duplicate_batch_preserves_original_snapshot(repository: Repository) -> None:
    repository.save_source(Source("123", "public_channel", "Example", True, True))
    original = Post(1, "original", "2026-01-01T00:00:00Z")
    progress = Progress(newest_id=1, oldest_id=1)
    repository.commit_batch("123", [original], progress)
    repository.commit_batch(
        "123", [Post(1, "edited", "2026-01-01T00:00:00Z")], progress
    )
    assert repository.list_posts("123") == [original]
    assert repository.get_progress("123") == progress


def test_invalid_batch_rolls_back_both_posts_and_progress(
    repository: Repository,
) -> None:
    repository.save_source(Source("123", "public_channel", "Example", True, True))
    previous = repository.get_progress("123")
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "CREATE TRIGGER reject_second BEFORE INSERT ON posts "
            "WHEN NEW.message_id = 2 BEGIN SELECT RAISE(ABORT, 'test failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        repository.commit_batch(
            "123",
            [
                Post(1, "first", "2026-01-01T00:00:00Z"),
                Post(2, "second", "2026-01-01T00:00:00Z"),
            ],
            Progress(newest_id=2, oldest_id=1),
        )
    assert repository.list_posts("123") == []
    assert repository.get_progress("123") == previous


def test_cooldown_is_persisted_across_repository_instances(
    repository: Repository,
) -> None:
    deadline = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=60)
    repository.set_cooldown(deadline)

    assert Repository(repository.database).get_cooldown() == deadline


def test_imported_private_channel_without_username_is_stored(
    repository: Repository,
) -> None:
    source = Source("987654321", None, "Закрытый синтетический канал", True, False)
    posts = [Post(7, "единственная запись", "2026-02-01T00:00:00Z")]

    created = repository.save_import(source, posts)

    assert created == 1
    assert repository.source_enabled("987654321") is True
    assert repository.list_posts("987654321") == posts


def test_repeated_import_creates_no_duplicates_and_keeps_first_version(
    repository: Repository,
) -> None:
    source = Source("1234567890", None, "Synthetic Channel", True, True)
    original = Post(10, "original text", "2026-01-01T00:00:00Z")
    assert repository.save_import(source, [original]) == 1

    created = repository.save_import(
        source,
        [
            Post(10, "edited text", "2026-01-01T00:00:00Z"),
            Post(13, "new post", "2026-01-02T00:00:00Z"),
        ],
    )

    assert created == 1
    assert repository.list_posts("1234567890") == [
        original,
        Post(13, "new post", "2026-01-02T00:00:00Z"),
    ]


def test_inbox_import_records_hash_atomically_without_storing_file_paths(
    repository: Repository,
) -> None:
    source = Source("1234567890", None, "Synthetic Channel", True, True)
    content_hash = "a" * 64

    assert (
        repository.save_inbox_import(
            source,
            [Post(10, "synthetic post", "2026-01-01T00:00:00Z")],
            content_hash,
            skipped_messages=2,
        )
        == 1
    )
    assert repository.has_imported_export(content_hash)

    with sqlite3.connect(repository.database) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(export_imports)")
        }
        assert not {"path", "file_path", "filename", "file_name"} & columns


def test_failed_inbox_save_rolls_back_both_posts_and_import_hash(
    repository: Repository,
) -> None:
    content_hash = "b" * 64

    with pytest.raises(ValueError):
        repository.save_inbox_import(
            Source("1234567890", None, "Synthetic Channel", True, True),
            [Post(0, "invalid synthetic post", "2026-01-01T00:00:00Z")],
            content_hash,
            skipped_messages=0,
        )

    assert not repository.has_imported_export(content_hash)
    assert repository.list_posts("1234567890") == []


def test_import_with_invalid_post_changes_nothing(repository: Repository) -> None:
    source = Source("1234567890", None, "Synthetic Channel", True, True)

    with pytest.raises(ValueError):
        repository.save_import(
            source,
            [
                Post(10, "valid", "2026-01-01T00:00:00Z"),
                Post(0, "invalid identifier", "2026-01-01T00:00:00Z"),
            ],
        )

    assert repository.source_enabled("1234567890") is None
    assert repository.count_posts() == 0


def test_import_does_not_touch_sync_cursors_or_cooldown(
    repository: Repository,
) -> None:
    source = Source("1234567890", None, "Synthetic Channel", True, True)

    repository.save_import(source, [Post(10, "text", "2026-01-01T00:00:00Z")])

    assert repository.get_progress("1234567890") == Progress()
    assert repository.get_cooldown() is None


def test_source_enabled_distinguishes_missing_and_disabled(
    repository: Repository,
) -> None:
    assert repository.source_enabled("1234567890") is None

    repository.save_import(
        Source("1234567890", None, "Synthetic Channel", True, True), []
    )
    repository.set_enabled("1234567890", False)

    assert repository.source_enabled("1234567890") is False


def test_discussion_group_can_store_original_channel_posts(
    repository: Repository,
) -> None:
    discussion = Source("700000001", None, "Synthetic Discussion Group", False, True)
    posts = [
        Post(101, "channel post", "2026-03-01T03:00:00Z"),
        Post(102, "caption", "2026-03-01T04:00:00Z"),
    ]

    assert repository.save_import(discussion, posts) == 2
    assert repository.source_enabled("700000001") is True
    assert repository.list_posts("700000001") == posts


def test_repeated_discussion_import_preserves_the_first_post_version(
    repository: Repository,
) -> None:
    discussion = Source("700000001", None, "Synthetic Discussion Group", False, True)
    original = Post(101, "original post", "2026-03-01T03:00:00Z")
    repository.save_import(discussion, [original])

    assert (
        repository.save_import(
            discussion,
            [
                Post(101, "edited post", "2026-03-01T03:00:00Z"),
                Post(102, "new post", "2026-03-01T04:00:00Z"),
            ],
        )
        == 1
    )
    assert repository.list_posts("700000001") == [
        original,
        Post(102, "new post", "2026-03-01T04:00:00Z"),
    ]


def test_invalid_discussion_import_rolls_back_source_and_posts(
    repository: Repository,
) -> None:
    discussion = Source("700000001", None, "Synthetic Discussion Group", False, True)
    original = Post(101, "original post", "2026-03-01T03:00:00Z")
    assert repository.save_import(discussion, [original]) == 1

    with pytest.raises(ValueError):
        repository.save_import(
            discussion,
            [
                Post(102, "valid post", "2026-03-01T04:00:00Z"),
                Post(0, "invalid", "2026-03-01T05:00:00Z"),
            ],
        )

    assert repository.source_enabled("700000001") is True
    assert repository.list_posts("700000001") == [original]


def test_tags_can_be_created_from_scratch_and_listed(
    knowledge_repository: Repository,
) -> None:
    tag = knowledge_repository.create_tag("Python", "python", "#3572A5")
    second = knowledge_repository.create_tag("Израиль", "израиль", None)

    assert tag.name == "Python"
    assert tag.key == "python"
    assert knowledge_repository.list_tags() == [tag, second]


def test_tag_keys_are_unique_without_text_in_the_error(
    knowledge_repository: Repository,
) -> None:
    secret = "private-python-name"
    knowledge_repository.create_tag(secret, "python", None)

    with pytest.raises(ValueError) as error:
        knowledge_repository.create_tag("Other private name", "python", None)

    assert secret not in str(error.value)
    assert "Other private name" not in str(error.value)


def test_automatic_tags_recompute_for_existing_posts_and_respect_enabled(
    knowledge_repository: Repository,
) -> None:
    tag = knowledge_repository.create_tag("Python", "python", None)
    rule = knowledge_repository.create_tag_rule(tag.id, "python")

    before = knowledge_repository.query_posts(PostQuery(tag_keys=("python",)))
    assert [(record.source_id, record.post.message_id) for record in before.items] == [
        ("1001", 1),
        ("1001", 3),
    ]

    knowledge_repository.set_tag_rule_enabled(rule.id, False)
    after = knowledge_repository.query_posts(PostQuery(tag_keys=("python",)))
    assert after.items == []


def test_manual_tag_survives_disabling_automatic_rule(
    knowledge_repository: Repository,
) -> None:
    tag = knowledge_repository.create_tag("Python", "python", None)
    rule = knowledge_repository.create_tag_rule(tag.id, "python")
    knowledge_repository.set_manual_tag("1001", 1, tag.id, True)
    knowledge_repository.set_tag_rule_enabled(rule.id, False)

    page = knowledge_repository.query_posts(PostQuery(tag_keys=("python",)))

    assert [(item.source_id, item.post.message_id) for item in page.items] == [
        ("1001", 1)
    ]
    assert page.items[0].manual_tag_ids == frozenset({tag.id})


def test_filter_include_rules_are_or_and_exclude_is_applied_after(
    knowledge_repository: Repository,
) -> None:
    knowledge_repository.create_filter_rule("include", "python")
    knowledge_repository.create_filter_rule("include", "Израиль")
    knowledge_repository.create_filter_rule("exclude", "реклама")

    page = knowledge_repository.query_posts(PostQuery())

    assert [(item.source_id, item.post.message_id) for item in page.items] == [
        ("1001", 1),
        ("1001", 2),
        ("1002", 1),
        ("1001", 3),
    ]


def test_disabling_the_only_include_filter_restores_non_excluded_posts(
    knowledge_repository: Repository,
) -> None:
    include = knowledge_repository.create_filter_rule("include", "python")
    knowledge_repository.create_filter_rule("exclude", "реклама")
    knowledge_repository.set_filter_rule_enabled(include.id, False)

    page = knowledge_repository.query_posts(PostQuery())

    assert len(page.items) == 4
    assert all("реклама" not in record.post.text.casefold() for record in page.items)


def test_multiple_selected_tags_are_combined_with_or(
    knowledge_repository: Repository,
) -> None:
    python_tag = knowledge_repository.create_tag("Python", "python", None)
    israel_tag = knowledge_repository.create_tag("Израиль", "израиль", None)
    knowledge_repository.create_tag_rule(python_tag.id, "python")
    knowledge_repository.create_tag_rule(israel_tag.id, "израиль")

    page = knowledge_repository.query_posts(PostQuery(tag_keys=("python", "израиль")))

    assert {(item.source_id, item.post.message_id) for item in page.items} == {
        ("1001", 1),
        ("1001", 2),
        ("1001", 3),
        ("1002", 1),
    }


def test_feed_exclusions_apply_before_pagination_and_source_selection(
    repository: Repository,
) -> None:
    sources = (
        (
            Source("3001", None, "Alpha", True, True),
            [
                Post(1, "red good", "2026-01-04T00:00:00Z"),
                Post(2, "blue spam", "2026-01-05T00:00:00Z"),
                Post(3, "blue good", "2026-01-02T00:00:00Z"),
            ],
        ),
        (
            Source("3002", None, "Beta", True, True),
            [Post(1, "red good", "2026-01-06T00:00:00Z")],
        ),
        (
            Source("3003", None, "Gamma", True, True),
            [Post(1, "blue good", "2026-01-07T00:00:00Z")],
        ),
    )
    for source, posts in sources:
        repository.save_import(source, posts)
    red = repository.create_tag("Red", "red", None)
    blue = repository.create_tag("Blue", "blue", None)
    spam = repository.create_tag("Spam", "spam", None)
    repository.create_tag_rule(red.id, "red")
    repository.create_tag_rule(blue.id, "blue")
    repository.create_tag_rule(spam.id, "spam")

    first = repository.query_posts(
        PostQuery(
            tag_keys=("red", "blue"),
            excluded_tag_keys=("spam",),
            source_ids=("3001", "3002"),
            excluded_source_ids=("3002",),
            limit=1,
        )
    )

    assert [(record.source_id, record.post.message_id) for record in first.items] == [
        ("3001", 1)
    ]
    assert first.next_cursor is not None
    second = repository.query_posts(
        PostQuery(
            tag_keys=("red", "blue"),
            excluded_tag_keys=("spam",),
            source_ids=("3001", "3002"),
            excluded_source_ids=("3002",),
            limit=1,
            cursor=first.next_cursor,
        )
    )
    assert [(record.source_id, record.post.message_id) for record in second.items] == [
        ("3001", 3)
    ]
    assert second.next_cursor is None
    excluding_another_match = repository.query_posts(
        PostQuery(
            tag_keys=("red", "blue"),
            excluded_tag_keys=("spam", "red"),
            source_ids=("3001", "3002"),
            excluded_source_ids=("3002",),
        )
    )
    assert [
        (record.source_id, record.post.message_id)
        for record in excluding_another_match.items
    ] == [("3001", 3)]


def test_named_feed_filter_requires_explicit_replacement(
    repository: Repository,
) -> None:
    from telegram_knowledge_base.domain.models import PostQuery

    original = repository.save_feed_filter("Reading", PostQuery(tag_keys=("python",)))

    with pytest.raises(ValueError):
        repository.save_feed_filter(" reading ", PostQuery(tag_keys=("news",)))

    unchanged = repository.list_saved_feed_filters()
    assert len(unchanged) == 1
    assert unchanged[0] == original

    replaced = repository.save_feed_filter(
        " reading ",
        PostQuery(tag_keys=("news",)),
        replace_existing=True,
    )
    assert replaced.id == original.id
    assert replaced.name == "reading"
    assert replaced.criteria.tag_keys == ("news",)


def test_system_source_tags_use_ids_and_do_not_count_as_user_tag_coverage(
    repository: Repository,
) -> None:
    repository.save_import(
        Source("3101", None, "Same title", True, True),
        [Post(1, "plain message", "2026-01-01T00:00:00Z")],
    )
    repository.save_import(
        Source("3102", None, "Same title", True, True),
        [Post(1, "plain message", "2026-01-02T00:00:00Z")],
    )
    user_tag = repository.create_tag("Same title", "same title", None)

    page = repository.query_posts(
        PostQuery(
            source_ids=("3101",),
            excluded_source_ids=("3102",),
            tag_count="0",
        )
    )

    assert [(record.source_id, record.post.message_id) for record in page.items] == [
        ("3101", 1)
    ]
    assert repository.list_tags() == [user_tag]


def test_feed_tag_suppression_hides_all_reasons_for_one_post_only(
    repository: Repository,
) -> None:
    tag = repository.create_tag("Python", "python", None)
    repository.create_tag_rule(tag.id, "python")
    repository.save_import(
        Source("9301", None, "Synthetic", True, True),
        [
            Post(1, "python #python", "2026-01-01T00:00:00Z"),
            Post(2, "python", "2026-01-02T00:00:00Z"),
        ],
    )
    repository.set_manual_tag("9301", 1, tag.id, True)
    repository.process_saved_hashtags_for_source("9301")
    run = repository.save_tagging_analysis(
        "9301",
        "synthetic-engine",
        0.9,
        None,
        [TagAssignment("9301", 1, tag.id, TagOrigin.CONTEXT, 0.95)],
    )
    repository.apply_tagging_run(run.id)

    suppress = getattr(repository, "set_feed_tag_suppressed", None)
    assert callable(suppress), "Storage must suppress a feed tag by post and tag."
    suppress("9301", 1, tag.id, True)

    records = {
        record.post.message_id: record
        for record in repository.query_posts(PostQuery(source_id="9301")).items
    }
    assert records[1].tags == ()
    assert records[2].tags == (tag,)

    suppress("9301", 1, tag.id, False)
    restored = next(
        record
        for record in repository.query_posts(PostQuery(source_id="9301")).items
        if record.post.message_id == 1
    )
    assert restored.tag_origins[0].origins == {
        TagOrigin.MANUAL,
        TagOrigin.RULE,
        TagOrigin.CONTEXT,
        TagOrigin.HASHTAG,
    }


def test_feed_coverage_counts_unique_effective_tags_before_pagination(
    repository: Repository,
) -> None:
    source_id = "9001"
    alpha = repository.create_tag("Alpha", "alpha", None)
    repository.create_tag_rule(alpha.id, "alpha")
    repository.save_import(
        Source(source_id, None, "Synthetic coverage", True, True),
        [
            Post(1, "#alpha #beta #gamma", "2026-01-01T00:00:00Z"),
            Post(2, "#alpha #beta", "2026-01-02T00:00:00Z"),
            Post(3, "#alpha", "2026-01-03T00:00:00Z"),
            Post(4, "plain post with no topic", "2026-01-04T00:00:00Z"),
            Post(5, "another plain post", "2026-01-05T00:00:00Z"),
        ],
    )
    repository.set_manual_tag(source_id, 1, alpha.id, True)
    repository.process_saved_hashtags_for_source(source_id)
    run = repository.save_tagging_analysis(
        source_id,
        "test-engine",
        0.65,
        None,
        [TagAssignment(source_id, 1, alpha.id, TagOrigin.CONTEXT, 0.95)],
    )
    assert repository.apply_tagging_run(run.id) == 1

    expected_ids = {
        "0": {4, 5},
        "1": {3},
        "2": {2},
        "3+": {1},
    }
    for bucket, message_ids in expected_ids.items():
        page = repository.query_posts(PostQuery(source_id=source_id, tag_count=bucket))
        assert {record.post.message_id for record in page.items} == message_ids

    record = repository.query_posts(
        PostQuery(source_id=source_id, tag_count="3+")
    ).items[0]
    alpha_origins = next(
        effective.origins
        for effective in record.tag_origins
        if effective.tag_id == alpha.id
    )
    assert alpha_origins == {
        TagOrigin.MANUAL,
        TagOrigin.RULE,
        TagOrigin.CONTEXT,
        TagOrigin.HASHTAG,
    }

    first_page = repository.query_posts(
        PostQuery(source_id=source_id, tag_count="0", limit=1)
    )
    assert {record.post.message_id for record in first_page.items} == {5}
    assert first_page.next_cursor is not None
    second_page = repository.query_posts(
        PostQuery(
            source_id=source_id,
            tag_count="0",
            limit=1,
            cursor=first_page.next_cursor,
        )
    )
    assert {record.post.message_id for record in second_page.items} == {4}


def _found(repository: Repository, text: str, **criteria: Any) -> set[tuple[str, int]]:
    page = repository.query_posts(PostQuery(text=text, **criteria))
    return {(item.source_id, item.post.message_id) for item in page.items}


def test_full_text_search_handles_cyrillic_case_and_comma_alternatives(
    knowledge_repository: Repository,
) -> None:
    assert _found(knowledge_repository, "ИЗРАИЛЬ") == {("1001", 2), ("1002", 1)}
    # One comma-free part is one continuous substring, not separate words.
    assert _found(knowledge_repository, "python sqlite") == set()
    assert _found(knowledge_repository, "python, sqlite") == {
        ("1001", 1),
        ("1001", 3),
    }


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("YTHO", {("1001", 1), ("1001", 3)}),
        ("ЗРАИЛ", {("1001", 2), ("1002", 1)}),
        ("кономик", {("1001", 2)}),
        ("python новости", {("1001", 1)}),
        ("НОВОСТИ: sql", {("1001", 1)}),
        ("YTHO, кономик", {("1001", 1), ("1001", 2), ("1001", 3)}),
        (" YTHO ,, нет совпадений , ", {("1001", 1), ("1001", 3)}),
    ],
)
def test_udr2_search_finds_case_insensitive_substrings_and_any_comma_part(
    knowledge_repository: Repository, search: str, expected: set[tuple[str, int]]
) -> None:
    assert _found(knowledge_repository, search) == expected


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("NOW()", {("1001", 4)}),
        ('"python"', {("1001", 1), ("1001", 3)}),
        ("нет совпадений", set()),
        ('"; DROP TABLE posts; --', set()),
        ("NEAR(python sqlite)", set()),
        ('a"b"c* OR ^python', set()),
        ("реклама", {("1001", 4), ("1002", 2)}),
    ],
)
def test_search_treats_special_input_as_literal_text_not_syntax(
    knowledge_repository: Repository,
    search: str,
    expected: set[tuple[str, int]],
) -> None:
    assert _found(knowledge_repository, search) == expected
    assert len(knowledge_repository.query_posts(PostQuery()).items) == 6


@pytest.mark.parametrize("search", ["OR", "ок", "a, б", " , xy , "])
def test_udr2_search_parts_shorter_than_three_characters_do_not_narrow_feed(
    knowledge_repository: Repository, search: str
) -> None:
    assert len(knowledge_repository.query_posts(PostQuery(text=search)).items) == 6


def test_udr2_short_parts_are_skipped_but_longer_alternatives_still_apply(
    knowledge_repository: Repository,
) -> None:
    assert _found(knowledge_repository, "ок, YTHO") == {("1001", 1), ("1001", 3)}


def test_udr2_ai_abbreviations_match_whole_words_only(
    knowledge_repository: Repository,
) -> None:
    knowledge_repository.save_import(
        Source("1003", None, "Synthetic AI", True, True),
        [
            Post(1, "Новости ИИ сегодня", "2026-01-05T10:00:00Z"),
            Post(2, "Поэзия ПИИТ без машин", "2026-01-05T11:00:00Z"),
            Post(3, "New AI tools", "2026-01-05T12:00:00Z"),
            Post(4, "He said hello", "2026-01-05T13:00:00Z"),
            Post(5, "Part II of the series", "2026-01-05T14:00:00Z"),
        ],
    )

    assert _found(knowledge_repository, "ии") == {("1003", 1)}
    assert _found(knowledge_repository, "Ai") == {("1003", 3)}
    assert _found(knowledge_repository, "II") == {("1003", 5)}
    assert _found(knowledge_repository, "ИИ, ai, кономик") == {
        ("1003", 1),
        ("1003", 3),
        ("1001", 2),
    }


def test_udr2_search_alternatives_intersect_other_filters_before_pagination(
    knowledge_repository: Repository,
) -> None:
    criteria = PostQuery(text="YTHO, зраил", source_ids=("1001",), limit=2)
    first = knowledge_repository.query_posts(criteria)
    assert len(first.items) == 2 and first.next_cursor is not None
    second = knowledge_repository.query_posts(
        PostQuery(
            text="YTHO, зраил",
            source_ids=("1001",),
            limit=2,
            cursor=first.next_cursor,
        )
    )
    seen = [
        (item.source_id, item.post.message_id) for item in first.items + second.items
    ]
    assert sorted(seen) == [("1001", 1), ("1001", 2), ("1001", 3)]
    assert second.next_cursor is None
    assert _found(
        knowledge_repository, "YTHO, зраил", excluded_source_ids=("1001",)
    ) == {("1002", 1)}


def test_udr2_substring_index_follows_insert_update_delete_and_source_removal(
    knowledge_repository: Repository,
) -> None:
    source = Source("1001", None, "Synthetic Tech", True, True)
    knowledge_repository.save_import(
        source, [Post(5, "новый редкийтермин", "2026-01-04T10:00:00Z")]
    )
    assert _found(knowledge_repository, "едкийтерм") == {("1001", 5)}

    with sqlite3.connect(knowledge_repository.database) as connection:
        connection.execute(
            "UPDATE posts SET text = ? "
            "WHERE source_id = (SELECT id FROM sources WHERE telegram_id = ?) "
            "AND message_id = ?",
            ("заменённыйвариант", "1001", 5),
        )
    assert _found(knowledge_repository, "едкийтерм") == set()
    assert _found(knowledge_repository, "енённыйвар") == {("1001", 5)}

    knowledge_repository.delete_sources(["1001"], exclude_from_import=False)
    assert _found(knowledge_repository, "енённыйвар") == set()
    assert _found(knowledge_repository, "YTHO") == set()
    assert _found(knowledge_repository, "зраил") == {("1002", 1)}


def test_udr2_collection_refresh_uses_the_same_substring_alternatives(
    knowledge_repository: Repository,
) -> None:
    collection = knowledge_repository.create_collection(
        "Alternatives", PostQuery(text="YTHO, ок, кономик")
    )
    knowledge_repository.refresh_collection(collection.id)

    assert {
        (item.source_id, item.post.message_id)
        for item in knowledge_repository.query_collection(collection.id).items
    } == {("1001", 1), ("1001", 2), ("1001", 3)}


def test_empty_search_query_returns_the_unsearched_filtered_feed(
    knowledge_repository: Repository,
) -> None:
    plain = knowledge_repository.query_posts(PostQuery())
    punctuation = knowledge_repository.query_posts(PostQuery(text=" --- !!! "))

    assert [item.post.message_id for item in plain.items] == [
        item.post.message_id for item in punctuation.items
    ]
    assert len(plain.items) == 6


def test_fts_stays_in_sync_after_insert_update_and_delete(
    knowledge_repository: Repository,
) -> None:
    source = Source("1001", None, "Synthetic Tech", True, True)
    knowledge_repository.save_import(
        source,
        [Post(5, "новый редкий термин", "2026-01-04T10:00:00Z")],
    )
    assert (
        len(knowledge_repository.query_posts(PostQuery(text="редкий термин")).items)
        == 1
    )

    with sqlite3.connect(knowledge_repository.database) as connection:
        connection.execute(
            "UPDATE posts SET text = ? "
            "WHERE source_id = (SELECT id FROM sources WHERE telegram_id = ?) "
            "AND message_id = ?",
            ("заменённый текст", "1001", 5),
        )
        connection.execute(
            "DELETE FROM posts WHERE source_id = "
            "(SELECT id FROM sources WHERE telegram_id = ?) AND message_id = ?",
            ("1001", 1),
        )

    assert knowledge_repository.query_posts(PostQuery(text="редкий")).items == []
    assert (
        knowledge_repository.query_posts(PostQuery(text="заменённый"))
        .items[0]
        .post.message_id
        == 5
    )
    assert knowledge_repository.query_posts(PostQuery(text="sqlite")).items == []


def test_bookmarks_are_idempotent_and_can_filter_the_feed(
    knowledge_repository: Repository,
) -> None:
    knowledge_repository.set_bookmark("1001", 2, True)
    knowledge_repository.set_bookmark("1001", 2, True)
    page = knowledge_repository.query_posts(PostQuery(bookmarked_only=True))

    assert [(item.source_id, item.post.message_id) for item in page.items] == [
        ("1001", 2)
    ]
    assert page.items[0].bookmarked is True

    knowledge_repository.set_bookmark("1001", 2, False)
    knowledge_repository.set_bookmark("1001", 2, False)
    assert knowledge_repository.query_posts(PostQuery(bookmarked_only=True)).items == []


def test_query_combines_source_date_search_tag_and_bookmark(
    knowledge_repository: Repository,
) -> None:
    tag = knowledge_repository.create_tag("Python", "python", None)
    knowledge_repository.create_tag_rule(tag.id, "python")
    knowledge_repository.set_bookmark("1001", 1, True)

    page = knowledge_repository.query_posts(
        PostQuery(
            text="sqlite",
            source_id="1001",
            published_from="2026-01-03T00:00:00Z",
            published_to="2026-01-03T23:59:59Z",
            tag_keys=("python",),
            bookmarked_only=True,
        )
    )

    assert [(item.source_id, item.post.message_id) for item in page.items] == [
        ("1001", 1)
    ]


def test_multi_source_query_combines_search_date_or_tags_and_bookmark_state(
    repository: Repository,
) -> None:
    posts = [
        (
            Source("1001", None, "Alpha", True, True),
            [
                Post(1, "red needle", "2026-01-01T00:00:00Z"),
                Post(2, "blue needle", "2026-01-01T00:00:00Z"),
            ],
        ),
        (
            Source("1002", None, "Beta", True, True),
            [
                Post(1, "red needle", "2026-01-01T00:00:00Z"),
                Post(2, "blue needle", "2026-01-02T00:00:00Z"),
            ],
        ),
        (
            Source("1003", None, "Gamma", True, True),
            [Post(1, "blue needle", "2026-01-01T00:00:00Z")],
        ),
    ]
    for source, source_posts in posts:
        repository.save_import(source, source_posts)
    red = repository.create_tag("Red", "red", None)
    blue = repository.create_tag("Blue", "blue", None)
    repository.create_tag_rule(red.id, "red")
    repository.create_tag_rule(blue.id, "blue")
    repository.set_bookmark("1001", 1, True)

    def matching(state: str, *, limit: int = 50, cursor: str | None = None) -> PostPage:
        return repository.query_posts(
            PostQuery(
                text="needle",
                source_ids=("1001", "1002"),
                published_from="2026-01-01T00:00:00Z",
                published_to="2026-01-01T23:59:59Z",
                tag_keys=("red", "blue"),
                bookmark_state=state,  # type: ignore[arg-type]
                limit=limit,
                cursor=cursor,
            )
        )

    def ids(page: PostPage) -> list[tuple[str, int]]:
        return [(record.source_id, record.post.message_id) for record in page.items]

    assert ids(matching("all")) == [("1001", 1), ("1001", 2), ("1002", 1)]
    assert ids(matching("bookmarked")) == [("1001", 1)]
    first = matching("not_bookmarked", limit=1)
    assert ids(first) == [("1001", 2)]
    assert first.next_cursor is not None
    assert ids(matching("not_bookmarked", limit=1, cursor=first.next_cursor)) == [
        ("1002", 1)
    ]


def test_refreshing_collection_keeps_a_snapshot_until_explicit_refresh(
    repository: Repository,
) -> None:
    source = Source("1001", None, "Alpha", True, True)
    repository.save_import(source, [Post(1, "needle one", "2026-01-01T00:00:00Z")])
    collection = repository.create_collection(
        "Needle", criteria=PostQuery(source_ids=("1001",), text="needle")
    )
    repository.refresh_collection(collection.id)
    initial_count = repository.count_posts()
    initial = repository.query_collection(collection.id)
    assert [(item.source_id, item.post.message_id) for item in initial.items] == [
        ("1001", 1)
    ]

    repository.save_import(source, [Post(2, "needle two", "2026-01-02T00:00:00Z")])

    assert [
        (item.source_id, item.post.message_id)
        for item in repository.query_collection(collection.id).items
    ] == [("1001", 1)]
    assert repository.count_posts() == initial_count + 1

    repository.refresh_collection(collection.id)

    assert [
        (item.source_id, item.post.message_id)
        for item in repository.query_collection(collection.id).items
    ] == [("1001", 2), ("1001", 1)]
    assert repository.count_posts() == initial_count + 1


def test_refreshing_a_collection_with_no_matches_saves_an_empty_snapshot(
    repository: Repository,
) -> None:
    repository.save_import(
        Source("1001", None, "Alpha", True, True),
        [Post(1, "something else", "2026-01-01T00:00:00Z")],
    )
    collection = repository.create_collection(
        "No matches", criteria=PostQuery(source_ids=("1001",), text="missing")
    )

    repository.refresh_collection(collection.id)

    assert repository.query_collection(collection.id).items == []


def test_collection_tags_are_scoped_and_survive_inactive_membership(
    repository: Repository,
) -> None:
    repository.save_import(
        Source("1001", None, "Alpha", True, True),
        [Post(1, "needle", "2026-01-01T00:00:00Z")],
    )
    collection = repository.create_collection(
        "Needle", criteria=PostQuery(source_ids=("1001",), text="needle")
    )
    repository.refresh_collection(collection.id)
    original_tags = repository.list_tags()

    repository.set_collection_tag(collection.id, "1001", 1, "Focus", True)
    repository.update_collection(
        collection.id, criteria=PostQuery(source_ids=("1001",), text="absent")
    )
    repository.refresh_collection(collection.id)

    assert repository.query_collection(collection.id).items == []
    assert repository.list_collection_tags(collection.id, "1001", 1) == ("Focus",)
    assert repository.list_tags() == original_tags


def test_child_collection_is_limited_to_parent_snapshot_and_parent_cannot_be_deleted(
    repository: Repository,
) -> None:
    for source, text in [
        ("1001", "red needle"),
        ("1002", "red needle"),
        ("1003", "red needle"),
    ]:
        repository.save_import(
            Source(source, None, source, True, True),
            [Post(1, text, "2026-01-01T00:00:00Z")],
        )
    parent = repository.create_collection(
        "Parent", criteria=PostQuery(source_ids=("1001", "1002"), text="needle")
    )
    repository.refresh_collection(parent.id)
    child = repository.create_collection(
        "Child",
        criteria=PostQuery(text="red"),
        parent_id=parent.id,
    )

    repository.refresh_collection(child.id)

    assert [
        (item.source_id, item.post.message_id)
        for item in repository.query_collection(child.id).items
    ] == [("1001", 1), ("1002", 1)]
    with pytest.raises(ValueError):
        repository.set_collection_parent(parent.id, child.id)
    with pytest.raises(ValueError):
        repository.delete_collection(parent.id)


def test_favorite_expiry_controls_activity_without_a_per_source_limit(
    repository: Repository, tmp_path: Path
) -> None:
    source_a = Source("1001", None, "Alpha", True, True)
    source_b = Source("1002", None, "Beta", True, True)
    repository.save_import(
        source_a,
        [
            Post(message_id, f"post {message_id}", "2026-01-01T00:00:00Z")
            for message_id in range(1, 15)
        ],
    )
    repository.save_import(
        source_b, [Post(2, "same id, another source", "2026-01-01T00:00:00Z")]
    )

    for message_id in range(2, 14):
        repository.set_bookmark(
            "1001", message_id, True, expires_at="2099-01-01T00:00:00Z"
        )
    repository.set_bookmark("1002", 2, True)
    repository.set_bookmark("1001", 1, True, expires_at="2099-01-01T00:00:00Z")
    with pytest.raises(ValueError):
        repository.set_bookmark("1001", 14, True, expires_at="2000-01-01T00:00:00Z")

    with sqlite3.connect(tmp_path / "knowledge.sqlite3") as connection:
        connection.execute(
            "UPDATE bookmarks SET expires_at = '2000-01-01T00:00:00Z' "
            "WHERE message_id = 1"
        )
        assert connection.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0] == 14

    active = {
        (record.source_id, record.post.message_id)
        for record in repository.query_posts(
            PostQuery(bookmark_state="bookmarked", limit=100)
        ).items
    }
    assert active == {("1001", m) for m in range(2, 14)} | {("1002", 2)}
    inactive = {
        (record.source_id, record.post.message_id)
        for record in repository.query_posts(
            PostQuery(bookmark_state="not_bookmarked", limit=100)
        ).items
    }
    assert inactive == {("1001", 1), ("1001", 14)}
    expired = repository.query_posts(PostQuery(source_id="1001", text="post 1")).items
    assert all(
        not record.bookmarked for record in expired if record.post.message_id == 1
    )

    repository.set_bookmark("1001", 1, True)
    readded = next(
        record
        for record in repository.query_posts(
            PostQuery(bookmark_state="bookmarked", limit=100)
        ).items
        if (record.source_id, record.post.message_id) == ("1001", 1)
    )
    assert readded.bookmark_expires_at is None


def test_legacy_pin_state_in_saved_filters_maps_to_favorites(
    repository: Repository, tmp_path: Path
) -> None:
    with sqlite3.connect(tmp_path / "knowledge.sqlite3") as connection:
        connection.execute(
            "UPDATE feed_preferences SET last_filter_json = ? WHERE id = 1",
            (json.dumps({"pin_state": "pinned", "bookmark_state": "all"}),),
        )
        connection.execute(
            "INSERT INTO saved_feed_filters "
            "(name, name_key, criteria_json, created_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z'), "
            "(?, ?, ?, '2026-01-01T00:00:00Z')",
            (
                "Without pins",
                "without pins",
                json.dumps({"pin_state": "not_pinned", "bookmark_state": "all"}),
                "Explicit bookmarks",
                "explicit bookmarks",
                json.dumps({"pin_state": "not_pinned", "bookmark_state": "bookmarked"}),
            ),
        )

    assert repository.get_last_feed_filter().bookmark_state == "bookmarked"
    states = {
        saved.name: saved.criteria.bookmark_state
        for saved in repository.list_saved_feed_filters()
    }
    assert states == {
        "Without pins": "not_bookmarked",
        "Explicit bookmarks": "bookmarked",
    }
    assert not hasattr(repository.get_last_feed_filter(), "pin_state")


def test_legacy_pin_state_in_saved_collection_maps_to_favorites(
    repository: Repository, tmp_path: Path
) -> None:
    with sqlite3.connect(tmp_path / "knowledge.sqlite3") as connection:
        connection.execute(
            "INSERT INTO saved_collections "
            "(name, criteria_json, parent_id, created_at, updated_at) "
            "VALUES ('Legacy pinned', ?, NULL, '2026-01-01T00:00:00Z', "
            "'2026-01-01T00:00:00Z')",
            (json.dumps({"pin_state": "pinned", "bookmark_state": "all"}),),
        )

    (collection,) = repository.list_collections()
    assert collection.criteria.bookmark_state == "bookmarked"
    assert not hasattr(collection.criteria, "pin_state")


def test_pagination_is_stable_for_equal_dates_and_has_no_duplicates(
    knowledge_repository: Repository,
) -> None:
    seen: list[tuple[str, int]] = []
    cursor = None

    while True:
        page = knowledge_repository.query_posts(PostQuery(limit=2, cursor=cursor))
        seen.extend((item.source_id, item.post.message_id) for item in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert len(seen) == 6
    assert len(set(seen)) == 6
    assert seen[:3] == [("1001", 1), ("1001", 2), ("1002", 1)]


def test_search_results_do_not_expose_commenter_fields_or_file_paths(
    knowledge_repository: Repository,
) -> None:
    page = knowledge_repository.query_posts(PostQuery(text="python"))

    rendered = repr(page)
    assert "user987654321" not in rendered
    assert "Private Synthetic Participant" not in rendered
    assert str(knowledge_repository.database) not in rendered


def test_query_does_not_touch_sync_cursors_or_cooldown(
    knowledge_repository: Repository,
) -> None:
    knowledge_repository.query_posts(PostQuery(text="python"))

    assert knowledge_repository.get_cooldown() is None
    with sqlite3.connect(knowledge_repository.database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM sync_state").fetchone() == (0,)


def test_context_apply_is_idempotent_and_block_preserves_manual_origin(
    knowledge_repository: Repository,
) -> None:
    tag = knowledge_repository.create_tag("Python", "python", None)
    first = TagAssignment("1001", 1, tag.id, TagOrigin.CONTEXT, 0.9)
    second = TagAssignment("1001", 3, tag.id, TagOrigin.CONTEXT, 0.85)
    run = knowledge_repository.save_tagging_analysis(
        "1001",
        "test-engine",
        0.8,
        [],
        [first, second],
    )

    assert knowledge_repository.apply_tagging_run(run.id) == 2
    assert knowledge_repository.apply_tagging_run(run.id) == 0
    knowledge_repository.set_manual_tag("1001", 3, tag.id, True)
    knowledge_repository.set_context_tag_blocked("1001", 3, tag.id, True)

    page = knowledge_repository.query_posts(PostQuery(tag_keys=("python",)))

    assert [(item.source_id, item.post.message_id) for item in page.items] == [
        ("1001", 1),
        ("1001", 3),
    ]
    assert page.items[1].manual_tag_ids == frozenset({tag.id})


def test_selected_suggestions_are_rejected_atomically(
    knowledge_repository: Repository,
) -> None:
    run = knowledge_repository.save_tagging_analysis(
        "1001",
        "test-engine",
        0.8,
        [
            TagSuggestionCandidate(
                "First topic",
                "first topic",
                0.8,
                5,
                (("1001", 1),),
            ),
            TagSuggestionCandidate(
                "Second topic",
                "second topic",
                0.75,
                4,
                (("1001", 2),),
            ),
        ],
        [],
    )
    pending = knowledge_repository.list_tag_suggestions("1001", engine_version=None)
    assert pending

    with pytest.raises(ValueError):
        knowledge_repository.reject_tag_suggestions([pending[0].id, run.id + 1_000_000])
    assert {
        item.status
        for item in knowledge_repository.list_tag_suggestions(
            "1001", status=None, engine_version=None
        )
    } == {"pending"}

    assert knowledge_repository.reject_tag_suggestions(
        [item.id for item in pending]
    ) == len(pending)
    assert knowledge_repository.list_tag_suggestions("1001") == []
    assert {
        item.status
        for item in knowledge_repository.list_tag_suggestions(
            "1001", status="rejected", engine_version=None
        )
    } == {"rejected"}


def test_catalog_metadata_search_alias_conflicts_and_exact_examples_are_atomic(
    repository: Repository,
) -> None:
    source_id = "9301"
    repository.save_import(
        Source(source_id, None, "Synthetic catalog", True, True),
        [Post(1, "Python offline evidence; offline evidence", "2026-01-01T00:00:00Z")],
    )
    primary = repository.create_tag("Research", "research", None)
    other = repository.create_tag("Other", "other", None)

    updated = repository.update_tag_catalog(
        primary.id,
        "Offline engineering notes",
        (("Py systems", "py systems"),),
        (("Technology", "technology"),),
        True,
    )
    entries = repository.list_tag_catalog(
        query="PY SYSTEMS",
        group="technology",
        review_state="verified",
    )

    assert updated.definition == "Offline engineering notes"
    assert updated.verified is True
    assert [entry.tag.id for entry in entries] == [primary.id]
    assert entries[0].aliases == ("Py systems",)
    assert repository.list_tag_groups() == ["Technology"]
    with pytest.raises(ValueError):
        repository.update_tag_catalog(
            other.id,
            "Must roll back",
            (("Py systems", "py systems"),),
            (("Unused group", "unused group"),),
            True,
        )
    with pytest.raises(ValueError):
        repository.update_tag_catalog(
            other.id,
            "Must also roll back",
            (("Research", "research"),),
            (),
            True,
        )
    other_entry = next(
        entry for entry in repository.list_tag_catalog() if entry.tag.id == other.id
    )
    assert other_entry.tag.definition == ""
    assert (
        repository.add_tag_example_fragment(
            primary.id, source_id, 1, "offline evidence"
        )
        == 2
    )
    examples = repository.list_tag_catalog(query="offline engineering")[0].examples
    assert [example.text for example in examples] == [
        "offline evidence",
        "offline evidence",
    ]
    for example in examples:
        repository.delete_tag_example(example.id)
    assert repository.list_tag_catalog(query="offline engineering")[0].examples == ()
    repository.update_tag_catalog(
        primary.id,
        "Offline engineering notes",
        (("Py systems", "py systems"),),
        (),
        True,
    )
    assert repository.list_tag_groups() == []


def test_imported_catalog_examples_are_validated_before_any_insert(
    repository: Repository,
) -> None:
    from telegram_knowledge_base.domain.models import TagImportExample, TagImportItem

    source_id = "9302"
    repository.save_import(
        Source(source_id, None, "Synthetic imported catalog", True, True),
        [Post(1, "A precise local fragment", "2026-01-01T00:00:00Z")],
    )
    invalid_items = (
        TagImportItem(
            "First imported topic",
            examples=(TagImportExample(source_id, 1, "precise"),),
        ),
        TagImportItem(
            "Second imported topic",
            examples=(TagImportExample(source_id, 1, "not present"),),
        ),
    )

    with pytest.raises(ValueError):
        repository.create_imported_tag_suggestions(invalid_items)
    assert repository.list_tag_suggestions(status=None) == []

    valid_item = TagImportItem(
        "Imported topic",
        aliases=("Imported variant",),
        definition="A local definition",
        groups=("Research",),
        examples=(TagImportExample(source_id, 1, "precise local fragment"),),
    )
    assert repository.create_imported_tag_suggestions((valid_item,)) == 1
    suggestion = repository.list_tag_suggestions(status=None)[0]
    evidence = repository.get_tag_evidence(suggestion.id)
    assert suggestion.source_id is None
    assert suggestion.origin == "imported"
    assert evidence.complete is True
    assert [
        (
            item.source_id,
            item.message_id,
            item.text[item.spans[0][0] : item.spans[0][1]],
        )
        for item in evidence.items
    ] == [(source_id, 1, "precise local fragment")]
    assert repository.query_posts(PostQuery(source_id=source_id)).items[0].tags == ()


def test_evidence_review_rejects_a_mixed_valid_invalid_batch_without_changes(
    repository: Repository,
) -> None:
    source_id = "9303"
    repository.save_import(
        Source(source_id, None, "Synthetic evidence review", True, True),
        [
            Post(1, "python storage first", "2026-01-01T00:00:00Z"),
            Post(2, "python storage second", "2026-01-02T00:00:00Z"),
        ],
    )
    repository.save_tagging_analysis(
        source_id,
        "test-engine",
        0.65,
        [
            TagSuggestionCandidate(
                "Python storage",
                "python storage",
                1.0,
                2,
                ((source_id, 1), (source_id, 2)),
            )
        ],
        [],
    )
    suggestion = repository.list_tag_suggestions(source_id)[0]

    with pytest.raises(ValueError):
        repository.review_tag_evidence(
            suggestion.id,
            1,
            [(source_id, 1), ("99999", 9)],
            "correct",
        )
    assert all(
        item.review is None for item in repository.get_tag_evidence(suggestion.id).items
    )
    assert (
        repository.review_tag_evidence(
            suggestion.id, 1, [(source_id, 1), (source_id, 2)], "correct"
        )
        == 2
    )
    assert {
        item.review for item in repository.get_tag_evidence(suggestion.id).items
    } == {"correct"}


def test_selected_suggestions_are_approved_atomically_with_one_color(
    knowledge_repository: Repository,
) -> None:
    knowledge_repository.save_tagging_analysis(
        "1001",
        "test-engine",
        0.8,
        [
            TagSuggestionCandidate(
                "First topic",
                "first topic",
                0.8,
                5,
                (("1001", 1),),
            ),
            TagSuggestionCandidate(
                "Second topic",
                "second topic",
                0.75,
                4,
                (("1001", 2),),
            ),
        ],
        [],
    )
    pending = knowledge_repository.list_tag_suggestions("1001")

    with pytest.raises(ValueError):
        knowledge_repository.approve_tag_suggestions(
            [pending[0].id, pending[-1].id + 1_000_000],
            "#0f766e",
        )
    assert knowledge_repository.list_tags() == []

    assert knowledge_repository.approve_tag_suggestions(
        [item.id for item in pending],
        "#0f766e",
    ) == len(pending)
    assert [tag.color for tag in knowledge_repository.list_tags()] == [
        "#0f766e",
        "#0f766e",
    ]


def test_import_reuses_alias_and_deduplicates_casefolded_hashtags(
    repository: Repository,
) -> None:
    source = Source("123", None, "Synthetic", True, True)
    tag = repository.create_tag("Python", "python", "#3572A5")
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "INSERT INTO tag_aliases (tag_id, name, key) VALUES (?, ?, ?)",
            (tag.id, "Py", "py"),
        )

    assert (
        repository.save_import(
            source,
            [Post(1, "Notes #Py #py #Python", "2026-01-01T00:00:00Z")],
        )
        == 1
    )
    repository.set_manual_tag("123", 1, tag.id, True)
    record = repository.query_posts(PostQuery(source_id="123")).items[0]

    assert record.tags == (tag,)
    assert record.tags[0].color == "#3572A5"
    assert len(record.tag_origins) == 1
    assert record.tag_origins[0].origins == {
        TagOrigin.MANUAL,
        TagOrigin.HASHTAG,
    }


def test_import_rolls_back_posts_and_tags_when_hashtag_assignment_fails(
    repository: Repository,
) -> None:
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "CREATE TRIGGER reject_hashtag_assignment "
            "BEFORE INSERT ON tag_assignments WHEN NEW.origin = 'hashtag' "
            "BEGIN SELECT RAISE(ABORT, 'synthetic assignment failure'); END"
        )

    with pytest.raises(sqlite3.IntegrityError):
        repository.save_import(
            Source("123", None, "Synthetic", True, True),
            [Post(1, "Notes #Python", "2026-01-01T00:00:00Z")],
        )

    assert repository.list_posts("123") == []
    assert repository.list_tags() == []


def test_import_processes_the_maximum_collection_batch_without_losing_posts(
    repository: Repository,
) -> None:
    posts = [
        Post(index, f"Topic #{index}", "2026-01-01T00:00:00Z")
        for index in range(1, 501)
    ]

    assert (
        repository.save_import(
            Source("123", None, "Synthetic", True, True),
            posts,
        )
        == 500
    )
    page = repository.query_posts(PostQuery(source_id="123", limit=500))

    assert len(page.items) == 500
    assert [record.post.message_id for record in page.items] == list(range(1, 501))
    assert all(
        len(record.tags) == 1 and record.tag_origins[0].origins == {TagOrigin.HASHTAG}
        for record in page.items
    )


def test_blocking_hashtag_preserves_other_origins_and_can_be_reversed(
    repository: Repository,
) -> None:
    source = Source("123", None, "Synthetic", True, True)
    tag = repository.create_tag("Python", "python", None)
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "INSERT INTO tag_aliases (tag_id, name, key) VALUES (?, ?, ?)",
            (tag.id, "Py", "py"),
        )
    repository.save_import(
        source,
        [Post(1, "Private note #Py #Python", "2026-01-01T00:00:00Z")],
    )
    repository.set_manual_tag("123", 1, tag.id, True)
    repository.create_tag_rule(tag.id, "Private note")
    run = repository.save_tagging_analysis(
        "123",
        "synthetic-engine",
        0.9,
        None,
        [TagAssignment("123", 1, tag.id, TagOrigin.CONTEXT, 0.95)],
    )
    repository.apply_tagging_run(run.id)

    block = getattr(repository, "set_hashtag_blocked", None)
    assert callable(block), "Storage must support reversible hashtag blocks."
    block("123", 1, "py", True)
    blocked = repository.query_posts(PostQuery(source_id="123")).items[0]

    assert blocked.tags == (tag,)
    assert blocked.tag_origins[0].origins == {
        TagOrigin.MANUAL,
        TagOrigin.RULE,
        TagOrigin.CONTEXT,
    }

    block("123", 1, "py", False)
    restored = repository.query_posts(PostQuery(source_id="123")).items[0]

    assert restored.tag_origins[0].origins == {
        TagOrigin.MANUAL,
        TagOrigin.RULE,
        TagOrigin.CONTEXT,
        TagOrigin.HASHTAG,
    }


def test_backfill_rolls_back_all_changes_for_a_failed_source(
    repository: Repository,
) -> None:
    from telegram_knowledge_base.application.ports import HashtagProcessingFailure

    source = Source("123", None, "Synthetic", True, True)
    repository.save_import(source, [])
    with sqlite3.connect(repository.database) as connection:
        connection.executemany(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "SELECT id, ?, ?, ? FROM sources WHERE telegram_id = ?",
            [
                (1, "#First", "2026-01-01T00:00:00Z", "123"),
                (2, "#Second", "2026-01-02T00:00:00Z", "123"),
            ],
        )
        connection.execute(
            "CREATE TRIGGER reject_second_hashtag "
            "BEFORE INSERT ON tag_assignments "
            "WHEN NEW.origin = 'hashtag' AND NEW.message_id = 2 "
            "BEGIN SELECT RAISE(ABORT, 'synthetic storage failure'); END"
        )

    with pytest.raises(HashtagProcessingFailure) as error:
        repository.process_saved_hashtags_for_source("123")

    assert error.value.category == "storage_error"
    assert repository.list_tags() == []
    records = repository.query_posts(PostQuery(source_id="123")).items
    assert all(not record.tag_origins for record in records)


def test_hashtag_blocks_survive_tag_deletion_and_recreation(
    repository: Repository,
) -> None:
    source = Source("123", None, "Synthetic", True, True)
    tag = repository.create_tag("Python", "python", None)
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "INSERT INTO tag_aliases (tag_id, name, key) VALUES (?, ?, ?)",
            (tag.id, "Py", "py"),
        )
    repository.save_import(
        source,
        [Post(1, "Notes #Py #Python", "2026-01-01T00:00:00Z")],
    )
    repository.set_hashtag_blocked("123", 1, "py", True)
    repository.delete_tag(tag.id)
    recreated = repository.create_tag("Python", "python", None)
    with sqlite3.connect(repository.database) as connection:
        connection.execute(
            "INSERT INTO tag_aliases (tag_id, name, key) VALUES (?, ?, ?)",
            (recreated.id, "Py", "py"),
        )

    assert repository.process_saved_hashtags_for_source("123") == (0, 0)
    record = repository.query_posts(PostQuery(source_id="123")).items[0]

    assert record.tags == ()
    assert record.tag_origins == ()
    assert record.blocked_hashtags == ("py", "python")


def test_account_lock_excludes_another_process_and_is_released(tmp_path: Path) -> None:
    lock_path = tmp_path / "account.lock"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[4] / "src")
    script = (
        "import sys, socket\n"
        "from pathlib import Path\n"
        "attempts = []\n"
        "def reject(*args, **kwargs):\n"
        "    attempts.append(True)\n"
        "    raise AssertionError('Network is forbidden')\n"
        "for name in ('connect', 'connect_ex', 'bind', 'listen', 'send', "
        "'sendall', 'sendto'):\n"
        "    setattr(socket.socket, name, reject)\n"
        "for name in ('getaddrinfo', 'gethostbyname', 'gethostbyname_ex', "
        "'gethostbyaddr'):\n"
        "    setattr(socket, name, reject)\n"
        "from telegram_knowledge_base.adapters.storage.lock import "
        "AccountInUse, AccountLock\n"
        "status = 0\n"
        "try:\n"
        "    with AccountLock(Path(sys.argv[1])):\n"
        "        pass\n"
        "except AccountInUse:\n"
        "    status = 2\n"
        "sys.exit(3 if attempts else status)\n"
    )
    with AccountLock(lock_path):
        blocked = subprocess.run(
            [sys.executable, "-c", script, str(lock_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=environment,
        )
        assert blocked.returncode == 2, blocked.stderr

    released = subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        env=environment,
    )
    assert released.returncode == 0, released.stderr


def test_import_directories_persist_reject_duplicates_and_remove_only_path(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    folder = tmp_path / "Telegram Desktop"
    folder.mkdir()
    export = folder / "export.json"
    export.write_text("{}", encoding="utf-8")
    repository.save_inbox_import(
        Source("1001", None, "Synthetic Channel", True, True),
        [Post(1, "kept post", "2026-01-01T00:00:00Z")],
        sha256_file(export),
        skipped_messages=0,
    )

    added = repository.add_import_directory(str(folder), str(folder).casefold())
    with pytest.raises(ValueError):
        repository.add_import_directory(str(folder).upper(), str(folder).casefold())

    reopened = Repository(database)
    assert [item.path for item in reopened.list_import_directories()] == [str(folder)]

    reopened.remove_import_directory(added.id)

    assert reopened.list_import_directories() == []
    assert reopened.count_posts() == 1
    assert reopened.has_imported_export(sha256_file(export))
    assert export.exists()
    with pytest.raises(ValueError):
        reopened.remove_import_directory(added.id)


def test_scheduler_settings_persist_and_reject_invalid_thresholds(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from telegram_knowledge_base.domain.models import (
        KnowledgeJobMode,
        SchedulerFrequency,
    )

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    changed = replace(
        repository.get_scheduler_settings(),
        frequency=SchedulerFrequency.EVERY_6_HOURS,
        mode=KnowledgeJobMode.AUTOTAG,
        minimum_confidence=0.8,
        minimum_suggestion_coverage=0.1,
    )

    repository.save_scheduler_settings(changed)
    repository.set_schedule_enabled(True)

    reopened = Repository(database).get_scheduler_settings()
    assert reopened == replace(changed, enabled=True)
    for invalid in (
        replace(changed, minimum_confidence=1.5),
        replace(changed, minimum_suggestion_coverage=-0.1),
    ):
        with pytest.raises(ValueError):
            repository.save_scheduler_settings(invalid)
    assert Repository(database).get_scheduler_settings() == reopened


@pytest.mark.deferred
def test_telegram_scheduler_is_opt_in_and_keeps_its_own_source_selection(
    repository: Repository,
) -> None:
    repository.save_import(Source("111", None, "Alpha", True, True), [])
    repository.save_import(Source("222", None, "Beta", True, True), [])

    settings = repository.get_scheduler_settings()
    assert settings.telegram_refresh_enabled is False
    assert repository.list_scheduler_telegram_sources() == []

    repository.set_scheduler_telegram_sources(["222", "111", "222"])

    assert repository.list_scheduler_telegram_sources() == ["222", "111"]


def test_scheduler_exclusions_survive_source_deletion_with_unknown_title(
    repository: Repository,
) -> None:
    repository.save_import(Source("111", None, "Alpha", True, True), [])
    repository.save_import(Source("222", None, "Beta", True, True), [])

    repository.set_scheduler_exclusions(["222", "111", "222"])
    repository.delete_sources(["222"])

    exclusions = repository.list_scheduler_exclusions()
    assert [(item.telegram_id, item.title) for item in exclusions] == [
        ("111", "Alpha"),
        ("222", None),
    ]
    assert {source.telegram_id for source in repository.list_sources()} == {"111"}
    assert repository.list_sources()[0].enabled is True

    repository.set_scheduler_exclusions([])

    assert repository.list_scheduler_exclusions() == []


def test_knowledge_job_state_round_trip_and_cancellation(
    repository: Repository,
) -> None:
    from telegram_knowledge_base.domain.models import KnowledgeJobState

    assert repository.get_knowledge_job_state() is None
    state = KnowledgeJobState(
        job_id="job-1",
        status="running",
        stage="analysis",
        started_at="2026-12-01T09:00:00Z",
        updated_at="2026-12-01T09:01:00Z",
        total_bytes=1200,
        completed_bytes=800,
        total_files=4,
        completed_files=3,
        origin="scheduled",
        imported_files=2,
        new_posts=5,
        sources_processed=1,
    )

    repository.save_knowledge_job_state(state)
    assert repository.request_knowledge_job_cancellation("job-1") is True
    assert repository.request_knowledge_job_cancellation("other") is False

    assert repository.get_knowledge_job_state() == state
    assert repository.get_knowledge_job_state().completed_bytes == 800
    assert repository.knowledge_job_cancellation_requested("job-1") is True


def test_taxonomy_application_is_idempotent_and_preserves_user_assignment(
    knowledge_repository: Repository,
) -> None:
    import telegram_knowledge_base.application.tagging as tagging

    parse_seed = getattr(tagging, "parse_tag_taxonomy_seed", None)
    apply_taxonomy = getattr(knowledge_repository, "apply_tag_taxonomy", None)
    list_taxonomy = getattr(knowledge_repository, "list_tag_taxonomy", None)
    assert callable(parse_seed), "The application must validate bundled taxonomy CSVs."
    assert callable(apply_taxonomy), "The repository must apply validated taxonomy."
    assert callable(list_taxonomy), "The repository must return installed taxonomy."

    root = Path(__file__).resolve().parents[4]
    seed = parse_seed(
        (root / "doc" / "reference" / "tag-taxonomy-v1.csv").read_text(
            encoding="utf-8"
        ),
        (root / "doc" / "reference" / "tag-keywords-v1.csv").read_text(
            encoding="utf-8"
        ),
    )
    personal_tag = knowledge_repository.create_tag(
        "Private user tag", "private-user-tag", None
    )
    knowledge_repository.set_manual_tag("1001", 1, personal_tag.id, True)
    before = knowledge_repository.query_posts(PostQuery(tag_keys=("private-user-tag",)))

    apply_taxonomy(seed)
    first_install = list_taxonomy()
    apply_taxonomy(seed)

    assert len(first_install) == 64
    assert list_taxonomy() == first_install
    assert knowledge_repository.find_tag_by_key("private-user-tag") == personal_tag
    assert (
        knowledge_repository.query_posts(PostQuery(tag_keys=("private-user-tag",)))
        == before
    )


def test_dictionary_preview_and_apply_respect_tag_blocks(
    repository: Repository,
) -> None:
    source = Source("123", None, "Synthetic", True, True)
    tag = repository.create_tag("Dictionary topic", "dictionary-topic", None)
    repository.save_import(
        source,
        [
            Post(message_id, "Marker context", "2026-01-01T00:00:00Z")
            for message_id in (1, 2, 3)
        ],
    )
    with sqlite3.connect(repository.database) as connection:
        connection.executemany(
            "INSERT INTO tag_dictionary_rules "
            "(tag_id, stem, strength, weight, match) VALUES (?, ?, ?, ?, ?)",
            [
                (tag.id, "marker", "strong", 3, "whole_word"),
                (tag.id, "context", "weak", 1, "whole_word"),
            ],
        )

    preview = preview_dictionary_tagging(repository, ("123",), threshold=4)
    repository.set_feed_tag_suppressed("123", 1, tag.id, True)
    repository.set_context_tag_blocked("123", 2, tag.id, True)

    assert [
        item.message_id for item in repository.list_dictionary_tag_previews(preview.id)
    ] == [1, 2, 3]
    assert repository.apply_dictionary_tag_run(preview.id) == 1
    assignments = repository.query_posts(
        PostQuery(source_id="123", tag_keys=("dictionary-topic",))
    ).items
    assert [item.post.message_id for item in assignments] == [3]
    assert assignments[0].tag_origins[0].origins == {TagOrigin.DICTIONARY}

    refreshed = preview_dictionary_tagging(repository, ("123",), threshold=4)
    assert [
        item.message_id
        for item in repository.list_dictionary_tag_previews(refreshed.id)
    ] == [3]
