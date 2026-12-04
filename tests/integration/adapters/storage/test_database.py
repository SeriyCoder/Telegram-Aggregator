import sqlite3
from pathlib import Path
from typing import Any

import pytest


def test_reinitializing_a_database_preserves_existing_posts(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)

    with sqlite3.connect(database) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        assert version > 0
        connection.execute(
            "INSERT INTO sources (id, telegram_id) VALUES (?, ?)", (1, 123)
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (?, ?, ?, ?)",
            (1, 10, "example", "2026-01-01T00:00:00Z"),
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version
        assert connection.execute("SELECT text FROM posts").fetchall() == [("example",)]


def test_export_target_migration_preserves_existing_posts(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 17:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 17")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved post', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name = 'export_targets'"
        ).fetchone() == ("export_targets",)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_version_eighteen_migration_preserves_import_and_job_state(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import (
        ImportJobState,
        Post,
        PostQuery,
        Source,
    )

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    repository = Repository(database)
    export_hash = "a" * 64
    post = Post(10, "preserved post", "2026-01-01T00:00:00Z")
    repository.save_inbox_import(
        Source("123", None, "Preserved", True, True),
        [post],
        export_hash,
        skipped_messages=0,
    )
    tag = repository.create_tag("Preserved tag", "preserved tag", None)
    repository.set_manual_tag("123", 10, tag.id, True)
    repository.set_bookmark("123", 10, True)
    collection = repository.create_collection(
        "Preserved collection", PostQuery(source_ids=("123",))
    )
    repository.refresh_collection(collection.id)
    repository.set_scheduler_exclusions(["456"])
    repository.save_import_job_state(
        ImportJobState(
            job_id="preserved-job",
            status="completed",
            started_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:01Z",
            imported_files=1,
        )
    )

    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE import_exclusions")
        connection.execute("ALTER TABLE import_job_state DROP COLUMN excluded_files")
        connection.execute("DROP INDEX bookmarks_expiration_idx")
        connection.execute("ALTER TABLE bookmarks DROP COLUMN expires_at")
        connection.execute("PRAGMA user_version = 18")

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute("SELECT name FROM tags").fetchall() == [
            ("Preserved tag",)
        ]
        assert connection.execute(
            "SELECT COUNT(*) FROM tag_assignments"
        ).fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM bookmarks").fetchone() == (1,)
        assert connection.execute(
            "SELECT COUNT(*) FROM saved_collection_items"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT content_sha256 FROM export_imports"
        ).fetchall() == [(export_hash,)]
        assert connection.execute(
            "SELECT telegram_id FROM scheduler_exclusions"
        ).fetchall() == [("456",)]
        assert connection.execute(
            "SELECT excluded_files FROM import_job_state"
        ).fetchall() == [(0,)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert Repository(database).list_import_exclusions() == []
    job = Repository(database).get_import_job_state()
    assert job is not None
    assert job.job_id == "preserved-job"


@pytest.mark.deferred
def test_version_fourteen_database_migrates_scheduler_tables_without_losing_posts(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 14:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 14")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved post', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    settings = Repository(database).get_scheduler_settings()
    assert settings.enabled is False
    assert settings.mode == "preview"


def test_version_fifteen_database_adds_job_progress_without_losing_state(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 15:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 15")
        connection.execute(
            "INSERT INTO knowledge_job_state "
            "(id, job_id, status, stage, started_at, updated_at, imported_files) "
            "VALUES (1, 'existing-job', 'completed', 'completed', 'start', 'end', 2)"
        )

    initialize_database(database)

    state = Repository(database).get_knowledge_job_state()
    assert state is not None
    assert state.job_id == "existing-job"
    assert state.imported_files == 2
    assert state.total_bytes == 0
    assert state.completed_bytes == 0
    assert state.total_files == 0
    assert state.completed_files == 0
    assert state.origin == "manual"


@pytest.mark.deferred
def test_version_thirteen_database_migrates_import_job_state_without_losing_posts(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 13:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 13")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved post', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name = 'import_job_state'"
        ).fetchone() == ("import_job_state",)


def test_existing_unversioned_database_receives_initial_schema(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    sqlite3.connect(database).close()

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] > 0
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {"sources", "posts"} <= tables


def test_message_ids_are_unique_per_source(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)

    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO sources (id, telegram_id) VALUES (?, ?)", [(1, 123), (2, 456)]
        )
        insert = (
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (?, ?, ?, ?)"
        )
        connection.execute(insert, (1, 10, "first", "2026-01-01T00:00:00Z"))
        connection.execute(insert, (2, 10, "other source", "2026-01-01T00:00:00Z"))

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, (1, 10, "duplicate", "2026-01-01T00:00:00Z"))


def test_newer_unknown_schema_is_rejected_without_changing_data(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE preserved (value TEXT NOT NULL)")
        connection.execute("INSERT INTO preserved (value) VALUES (?)", ("keep",))
        connection.execute("PRAGMA user_version = 1000000")

    with pytest.raises(ValueError):
        initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1000000
        assert connection.execute("SELECT value FROM preserved").fetchall() == [
            ("keep",)
        ]


@pytest.mark.deferred
def test_version_seven_database_migrates_import_journal_without_losing_posts(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("000*.sql")):
            if int(migration.name[:4]) <= 7:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 7")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved",)
        ]
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name = 'export_imports'"
        ).fetchone() == ("export_imports",)


@pytest.mark.deferred
def test_version_twelve_database_migrates_feed_workspace_without_losing_posts(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 12:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 12")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) VALUES (1, '123', 'Kept')"
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved post', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]


def test_version_one_database_is_migrated_without_losing_posts(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migration = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
        / "0001_initial.sql"
    )
    with sqlite3.connect(database) as connection:
        connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 1")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] >= 2
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved",)
        ]


@pytest.mark.deferred
def test_version_two_database_backfills_search_and_knowledge_schema(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        connection.executescript((migrations / "0001_initial.sql").read_text("utf-8"))
        connection.executescript((migrations / "0002_sync.sql").read_text("utf-8"))
        connection.execute("PRAGMA user_version = 2")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'Синтетический Python и SQLite', "
            "'2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        }
        assert {
            "tags",
            "tag_rules",
            "filter_rules",
            "tag_assignments",
            "bookmarks",
            "posts_fts",
        } <= tables
        assert connection.execute(
            "SELECT COUNT(*) FROM posts_fts WHERE posts_fts MATCH 'python'"
        ).fetchone() == (1,)


def test_unavailable_fts5_rejects_migration_without_partial_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import telegram_knowledge_base.adapters.storage.sqlite as sqlite_module

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        connection.executescript((migrations / "0001_initial.sql").read_text("utf-8"))
        connection.executescript((migrations / "0002_sync.sql").read_text("utf-8"))
        connection.execute("PRAGMA user_version = 2")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved', '2026-01-01T00:00:00Z')"
        )

    original_connect = sqlite3.connect

    class NoFtsConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self.connection = connection

        def __enter__(self) -> "NoFtsConnection":
            self.connection.__enter__()
            return self

        def __exit__(self, *args: Any) -> bool | None:
            return self.connection.__exit__(*args)

        def close(self) -> None:
            self.connection.close()

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

        def executescript(self, script: str) -> None:
            if "USING fts5" in script:
                raise sqlite3.OperationalError("FTS5 is unavailable")
            self.connection.executescript(script)

    def connect_without_fts(*args: Any, **kwargs: Any) -> NoFtsConnection:
        return NoFtsConnection(original_connect(*args, **kwargs))

    monkeypatch.setattr(sqlite_module.sqlite3, "connect", connect_without_fts)
    with pytest.raises(sqlite3.OperationalError, match="FTS5 is unavailable"):
        sqlite_module.initialize_database(database)

    monkeypatch.setattr(sqlite_module.sqlite3, "connect", original_connect)
    with original_connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved",)
        ]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "tags" not in tables


@pytest.mark.deferred
def test_version_sixteen_migrates_taxonomy_without_losing_existing_state(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 16:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 16")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved post', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tags (id, name, key, color) "
            "VALUES (1, 'Personal', 'personal', NULL)"
        )
        connection.execute(
            "INSERT INTO tag_aliases (tag_id, name, key) "
            "VALUES (1, 'My personal alias', 'my-personal-alias')"
        )
        connection.execute(
            "INSERT INTO tag_assignments "
            "(source_id, message_id, tag_id, origin, created_at) "
            "VALUES (1, 10, 1, 'manual', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tag_review_overrides "
            "(source_id, message_id, tag_id, blocked, created_at) "
            "VALUES (1, 10, 1, 1, '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute(
            "SELECT name, key FROM tags WHERE id = 1"
        ).fetchone() == ("Personal", "personal")
        assert connection.execute(
            "SELECT name, key FROM tag_aliases WHERE tag_id = 1"
        ).fetchall() == [("My personal alias", "my-personal-alias")]
        assert connection.execute(
            "SELECT origin FROM tag_assignments WHERE tag_id = 1"
        ).fetchall() == [("manual",)]
        assert connection.execute(
            "SELECT blocked FROM tag_review_overrides WHERE tag_id = 1"
        ).fetchall() == [(1,)]
        assert connection.execute(
            "SELECT COUNT(*) FROM tag_taxonomy_nodes"
        ).fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.deferred
def test_version_three_database_adds_web_auth_without_losing_knowledge(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for filename in (
            "0001_initial.sql",
            "0002_sync.sql",
            "0003_knowledge.sql",
        ):
            connection.executescript(
                (migrations / filename).read_text(encoding="utf-8")
            )
        connection.execute("PRAGMA user_version = 3")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) VALUES (1, '123', 'Local')"
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 1, 'preserved post', '2026-01-01T00:00:00Z')"
        )
        connection.execute("INSERT INTO tags (name, key) VALUES ('Python', 'python')")

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"web_auth", "web_sessions", "tags", "posts"} <= tables
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute("SELECT key FROM tags").fetchall() == [("python",)]


@pytest.mark.deferred
def test_version_four_database_migrates_manual_tags_to_context_schema(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for filename in (
            "0001_initial.sql",
            "0002_sync.sql",
            "0003_knowledge.sql",
            "0004_web_auth.sql",
        ):
            connection.executescript(
                (migrations / filename).read_text(encoding="utf-8")
            )
        connection.execute("PRAGMA user_version = 4")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) VALUES (1, '123', 'Local')"
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 1, 'preserved post', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tags (id, name, key) VALUES (1, 'Python', 'python')"
        )
        connection.execute(
            "INSERT INTO manual_post_tags (source_id, message_id, tag_id) "
            "VALUES (1, 1, 1)"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "tag_aliases",
            "tag_suggestions",
            "tagging_runs",
            "tag_assignments",
            "tag_review_overrides",
        } <= tables
        assert "manual_post_tags" not in tables
        assert connection.execute(
            "SELECT source_id, message_id, tag_id, origin FROM tag_assignments"
        ).fetchall() == [(1, 1, 1, "manual")]


@pytest.mark.deferred
def test_version_six_preserves_suggestions_and_assignment_preview(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for number in range(1, 7):
            migration = next(migrations.glob(f"{number:04d}_*.sql"))
            connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 6")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) VALUES (1, '123', 'Local')"
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 1, 'preserved post', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tags (id, name, key) VALUES (1, 'Python', 'python')"
        )
        connection.execute(
            "INSERT INTO tagging_runs "
            "(id, source_id, engine_version, minimum_confidence, "
            "minimum_suggestion_coverage, suggestions_count, assignments_count, "
            "created_at) VALUES (1, 1, 'old-engine', 0.65, 0.05, 1, 1, "
            "'2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tag_suggestions "
            "(source_id, run_id, name, key, score, occurrences, created_at) "
            "VALUES (1, 1, 'Python data', 'python data', 0.5, 2, "
            "'2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tag_assignment_previews "
            "(run_id, source_id, message_id, tag_id, confidence) "
            "VALUES (1, 1, 1, 1, 0.95)"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute(
            "SELECT analysis_target FROM tagging_runs WHERE id = 1"
        ).fetchone() == ("combined",)
    repository = Repository(database)
    assert repository.list_tag_suggestions("123", engine_version=None)[0].key == (
        "python data"
    )
    assert [preview.message_id for preview in repository.list_tag_previews(1)] == [1]


@pytest.mark.deferred
def test_version_eight_migration_preserves_assignments_and_blocks(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import PostQuery

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("000*.sql")):
            if int(migration.name[:4]) <= 8:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 8")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) "
            "VALUES (1, '123', 'Synthetic')"
        )
        connection.executemany(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, ?, ?, '2026-01-01T00:00:00Z')",
            [(1, "preserved post"), (2, "blocked post")],
        )
        connection.execute(
            "INSERT INTO tags (id, name, key, color) "
            "VALUES (1, 'Python', 'python', '#3572A5')"
        )
        connection.executemany(
            "INSERT INTO tag_assignments "
            "(source_id, message_id, tag_id, origin, created_at) "
            "VALUES (1, 1, 1, ?, '2026-01-01T00:00:00Z')",
            [("manual",), ("context",)],
        )
        connection.execute(
            "INSERT INTO tag_review_overrides "
            "(source_id, message_id, tag_id, blocked, created_at) "
            "VALUES (1, 2, 1, 1, '2026-01-01T00:00:00Z')"
        )
        assert connection.execute(
            "SELECT origin FROM tag_assignments ORDER BY origin"
        ).fetchall() == [("context",), ("manual",)]
        assert connection.execute(
            "SELECT message_id, blocked FROM tag_review_overrides"
        ).fetchall() == [(2, 1)]

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute(
            "SELECT origin FROM tag_assignments ORDER BY origin"
        ).fetchall() == [("context",), ("manual",)]
        assert connection.execute(
            "SELECT blocked FROM tag_review_overrides"
        ).fetchall() == [(1,)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert Repository(database).query_posts(PostQuery(text="preserved post")).items[
        0
    ].post.text == ("preserved post")


@pytest.mark.deferred
def test_version_ten_migration_adds_collections_and_pins_without_losing_posts(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 10:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 10")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) "
            "VALUES (1, '1001', 'Synthetic source')"
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 1, 'preserved post', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "saved_collections",
            "saved_collection_items",
            "collection_tags",
            "collection_tag_assignments",
            "pins",
        } <= tables
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.deferred
def test_version_nine_migration_preserves_assignments_and_marks_old_runs_all(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("000*.sql")):
            if int(migration.name[:4]) <= 9:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 9")
        connection.execute(
            "INSERT INTO sources (id, telegram_id, title) "
            "VALUES (1, '9001', 'Synthetic')"
        )
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 1, 'preserved post', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tags (id, name, key, color, updated_at) "
            "VALUES (1, 'Python', 'python', '#3572A5', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tag_assignments "
            "(source_id, message_id, tag_id, origin, created_at) "
            "VALUES (1, 1, 1, 'manual', '2026-01-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO tagging_runs "
            "(id, source_id, engine_version, minimum_confidence, "
            "minimum_suggestion_coverage, suggestions_count, assignments_count, "
            "status, created_at, analysis_target) "
            "VALUES (1, 1, 'old-engine', 0.65, 0.05, 0, 1, 'preview', "
            "'2026-01-01T00:00:00Z', 'assignments')"
        )
        connection.execute(
            "INSERT INTO tag_assignment_previews "
            "(run_id, source_id, message_id, tag_id, confidence) "
            "VALUES (1, 1, 1, 1, 0.95)"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute(
            "SELECT name, key, color FROM tags WHERE id = 1"
        ).fetchone() == ("Python", "python", "#3572A5")
        assert connection.execute("SELECT origin FROM tag_assignments").fetchall() == [
            ("manual",)
        ]
        assert connection.execute(
            "SELECT message_id, tag_id FROM tag_assignment_previews WHERE run_id = 1"
        ).fetchall() == [(1, 1)]
        assert connection.execute(
            "SELECT assignment_scope FROM tagging_runs WHERE id = 1"
        ).fetchone() == ("all",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.deferred
def test_import_directories_migration_preserves_data_and_adds_table(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 11:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 11")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT telegram_id FROM sources").fetchall() == [
            ("123",)
        ]
        count = connection.execute("SELECT COUNT(*) FROM import_directories")
        assert count.fetchone() == (0,)


@pytest.mark.deferred
def test_version_seventeen_database_migrates_telegram_scheduler_defaults(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 17:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 17")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, 10, 'preserved post', '2026-01-01T00:00:00Z')"
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("SELECT text FROM posts").fetchall() == [
            ("preserved post",)
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    repository = Repository(database)
    assert repository.get_scheduler_settings().telegram_refresh_enabled is False
    assert repository.list_scheduler_telegram_sources() == []


def test_udr2_version_nineteen_database_backfills_substring_search_index(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import PostQuery

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 19:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 19")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.executemany(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, ?, ?, '2026-01-01T00:00:00Z')",
            [(10, "Preserved HALACHIC post"), (11, "unrelated text")],
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"posts_fts", "posts_trigram"} <= tables
        assert connection.execute("SELECT count(*) FROM posts").fetchone() == (2,)
    page = Repository(database).query_posts(PostQuery(text="alach"))
    assert [item.post.message_id for item in page.items] == [10]


def test_version_twenty_migration_moves_pins_into_favorites_without_loss(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import PostQuery

    database = tmp_path / "knowledge.sqlite3"
    migrations = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "telegram_knowledge_base"
        / "adapters"
        / "storage"
        / "migrations"
    )
    with sqlite3.connect(database) as connection:
        for migration in sorted(migrations.glob("*.sql")):
            if int(migration.name[:4]) <= 20:
                connection.executescript(migration.read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 20")
        connection.execute("INSERT INTO sources (id, telegram_id) VALUES (1, '123')")
        connection.executemany(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "VALUES (1, ?, ?, '2026-01-01T00:00:00Z')",
            [(m, f"synthetic post {m}") for m in range(10, 15)],
        )
        connection.executemany(
            "INSERT INTO bookmarks (source_id, message_id, created_at) "
            "VALUES (1, ?, '2026-01-02T00:00:00Z')",
            [(10,), (11,)],
        )
        pins = [
            (11, "2099-01-01T00:00:00Z", "2026-01-03T00:00:00Z"),
            (12, "2099-01-01T00:00:00Z", "2026-01-03T00:00:00Z"),
            (13, None, "2026-01-03T00:00:00Z"),
            (14, "2000-01-01T00:00:00Z", "2026-01-03T00:00:00Z"),
        ]
        connection.executemany(
            "INSERT INTO pins (source_id, message_id, expires_at, created_at) "
            "VALUES (1, ?, ?, ?)",
            pins,
        )

    initialize_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute(
            "SELECT message_id, expires_at FROM bookmarks ORDER BY message_id"
        ).fetchall() == [
            (10, None),
            (11, None),
            (12, "2099-01-01T00:00:00Z"),
            (13, None),
            (14, "2000-01-01T00:00:00Z"),
        ]
        assert (
            connection.execute(
                "SELECT message_id, expires_at, created_at FROM pins "
                "ORDER BY message_id"
            ).fetchall()
            == pins
        )
        assert connection.execute("SELECT count(*) FROM posts").fetchone() == (5,)

    active = Repository(database).query_posts(PostQuery(bookmark_state="bookmarked"))
    assert {item.post.message_id for item in active.items} == {10, 11, 12, 13}
    expiring = next(item for item in active.items if item.post.message_id == 12)
    assert expiring.bookmark_expires_at == "2099-01-01T00:00:00Z"
