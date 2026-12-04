import json
import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

from telegram_knowledge_base.adapters.storage.lock import AccountLock
from telegram_knowledge_base.application.ports import (
    HashtagProcessingFailure,
    ImportSourceExcludedError,
)
from telegram_knowledge_base.domain.filtering import (
    decode_cursor,
    encode_cursor,
    normalize_tag_key,
    parse_search_terms,
    validate_query,
)
from telegram_knowledge_base.domain.models import (
    DictionaryTagCandidate,
    DictionaryTagPreview,
    DictionaryTagRun,
    ExportImportRecord,
    ExportTarget,
    FeedHistoryState,
    FilterRule,
    ImportDirectory,
    ImportExclusion,
    ImportJobErrorCategory,
    ImportJobState,
    ImportJobStatus,
    ImportProgress,
    KnowledgeJobMode,
    KnowledgeJobState,
    KnowledgeJobStatus,
    Pin,
    Post,
    PostPage,
    PostQuery,
    PostRecord,
    Progress,
    SavedCollection,
    SavedFeedFilter,
    SchedulerCheckTimes,
    SchedulerExclusion,
    SchedulerFrequency,
    SchedulerSettings,
    Source,
    SourceCheckSummary,
    SourceDeletionSummary,
    SystemSourceTag,
    Tag,
    TagCatalogEntry,
    TagEvidenceItem,
    TagEvidencePage,
    TagExample,
    TaggingRun,
    TagImportItem,
    TagPreview,
    TagRule,
    TagSuggestion,
    TagTaxonomyItem,
    TagTaxonomySeed,
)
from telegram_knowledge_base.domain.tagging import (
    DictionaryTagRule,
    TagAssignment,
    TaggingPost,
    TagOrigin,
    TagProfile,
    TagSuggestionCandidate,
    assignment_scope_matches,
    extract_hashtags,
    merge_effective_tags,
    normalize_hashtag_key,
)


@dataclass
class Repository:
    database: Path

    def save_source(self, source: Source) -> None:
        if not source.is_channel or not source.is_public or source.username is None:
            raise ValueError("Only public Telegram channels can be stored.")
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT INTO sources (telegram_id, username, title) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT (telegram_id) DO UPDATE SET "
                "username = excluded.username, title = excluded.title",
                (source.telegram_id, source.username, source.title),
            )

    def set_enabled(self, source_id: str, enabled: bool) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE sources SET enabled = ? WHERE telegram_id = ?",
                (int(enabled), source_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("The selected source does not exist.")

    def list_sources(self) -> list[Source]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT telegram_id, username, title, enabled "
                "FROM sources ORDER BY title, telegram_id"
            ).fetchall()
        return [
            Source(row[0], row[1], row[2] or "", True, True, bool(row[3]))
            for row in rows
        ]

    def list_export_targets(self) -> list[ExportTarget]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, name, username FROM export_targets "
                "ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        return [ExportTarget(int(row[0]), str(row[1]), row[2]) for row in rows]

    def add_export_target(self, name: str, username: str | None = None) -> ExportTarget:
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("The export target name cannot be empty.")
        normalized_username = (
            username.strip().removeprefix("@").strip().casefold()
            if username is not None
            else ""
        ) or None
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "INSERT INTO export_targets (name, username) VALUES (?, ?)",
                (normalized_name, normalized_username),
            )
        return ExportTarget(
            int(cursor.lastrowid or 0), normalized_name, normalized_username
        )

    def remove_export_target(self, target_id: int) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "DELETE FROM export_targets WHERE id = ?", (target_id,)
            )
            if cursor.rowcount != 1:
                raise ValueError("The export target does not exist.")

    def list_import_directories(self) -> list[ImportDirectory]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, path FROM import_directories ORDER BY path_key, id"
            ).fetchall()
        return [ImportDirectory(int(row[0]), str(row[1])) for row in rows]

    def add_import_directory(self, path: str, key: str) -> ImportDirectory:
        with self._connection() as connection, connection:
            try:
                cursor = connection.execute(
                    "INSERT INTO import_directories (path, path_key, created_at) "
                    "VALUES (?, ?, ?)",
                    (path, key, datetime.now(UTC).isoformat()),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("Эта папка уже добавлена.") from error
        return ImportDirectory(int(cursor.lastrowid or 0), path)

    def remove_import_directory(self, directory_id: int) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "DELETE FROM import_directories WHERE id = ?", (directory_id,)
            )
            if cursor.rowcount != 1:
                raise ValueError("Папка не найдена.")

    def preview_source_deletion(
        self, source_ids: Sequence[str]
    ) -> tuple[SourceDeletionSummary, ...]:
        selected_ids = _normalize_source_selection(source_ids)
        placeholders = ", ".join("?" for _ in selected_ids)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT sources.telegram_id, sources.title, "
                "(SELECT COUNT(*) FROM posts "
                "WHERE posts.source_id = sources.id), "
                "(SELECT COUNT(*) FROM tag_assignments "
                "WHERE tag_assignments.source_id = sources.id), "
                "(SELECT COUNT(*) FROM bookmarks "
                "WHERE bookmarks.source_id = sources.id), "
                "(SELECT COUNT(*) FROM pins WHERE pins.source_id = sources.id), "
                "(SELECT COUNT(*) FROM saved_collection_items "
                "WHERE saved_collection_items.source_id = sources.id), "
                "(SELECT COUNT(*) FROM export_imports "
                "WHERE export_imports.source_telegram_id = sources.telegram_id) "
                f"FROM sources WHERE sources.telegram_id IN ({placeholders})",
                selected_ids,
            ).fetchall()
        by_source = {str(row[0]): row for row in rows}
        if len(by_source) != len(selected_ids):
            raise ValueError("Один или несколько выбранных источников не найдены.")
        return tuple(
            SourceDeletionSummary(
                source_id=source_id,
                source_title=str(by_source[source_id][1] or ""),
                post_count=int(by_source[source_id][2]),
                tag_assignment_count=int(by_source[source_id][3]),
                bookmark_count=int(by_source[source_id][4]),
                pin_count=int(by_source[source_id][5]),
                collection_item_count=int(by_source[source_id][6]),
                import_count=int(by_source[source_id][7]),
            )
            for source_id in selected_ids
        )

    def delete_sources(
        self,
        source_ids: Sequence[str],
        *,
        exclude_from_import: bool = True,
    ) -> None:
        selected_ids = _normalize_source_selection(source_ids)
        placeholders = ", ".join("?" for _ in selected_ids)
        with self._connection() as connection, connection:
            rows = connection.execute(
                "SELECT telegram_id FROM sources "
                f"WHERE telegram_id IN ({placeholders})",
                selected_ids,
            ).fetchall()
            if len(rows) != len(selected_ids):
                raise ValueError("Один или несколько выбранных источников не найдены.")
            if exclude_from_import:
                titles = connection.execute(
                    "SELECT telegram_id, title FROM sources "
                    f"WHERE telegram_id IN ({placeholders})",
                    selected_ids,
                ).fetchall()
                connection.executemany(
                    "INSERT INTO import_exclusions (telegram_id, title) "
                    "VALUES (?, ?) ON CONFLICT (telegram_id) DO UPDATE SET "
                    "title = excluded.title",
                    ((str(row[0]), str(row[1] or "")) for row in titles),
                )
            connection.executemany(
                "DELETE FROM sources WHERE telegram_id = ?",
                ((source_id,) for source_id in selected_ids),
            )

    def list_import_exclusions(self) -> list[ImportExclusion]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT telegram_id, title FROM import_exclusions "
                "ORDER BY title COLLATE NOCASE, telegram_id"
            ).fetchall()
        return [ImportExclusion(str(row[0]), str(row[1])) for row in rows]

    def remove_import_exclusion(self, telegram_id: str) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                "DELETE FROM import_exclusions WHERE telegram_id = ?",
                (telegram_id,),
            )

    def is_import_excluded(self, telegram_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM import_exclusions WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
        return row is not None

    def is_enabled(self, source_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT enabled FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
        return row is not None and bool(row[0])

    def source_enabled(self, source_id: str) -> bool | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT enabled FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
        return None if row is None else bool(row[0])

    def save_import(self, source: Source, posts: list[Post]) -> int:
        with self._connection() as connection, connection:
            if connection.execute(
                "SELECT 1 FROM import_exclusions WHERE telegram_id = ?",
                (source.telegram_id,),
            ).fetchone():
                raise ImportSourceExcludedError(
                    "The selected source is excluded from import."
                )
            connection.execute(
                "INSERT INTO sources (telegram_id, username, title) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT (telegram_id) DO UPDATE SET "
                "username = COALESCE(excluded.username, username), "
                "title = excluded.title",
                (source.telegram_id, source.username, source.title),
            )
            source_row = connection.execute(
                "SELECT id FROM sources WHERE telegram_id = ?",
                (source.telegram_id,),
            ).fetchone()
            if source_row is None:
                raise sqlite3.DatabaseError("The imported source is unavailable.")
            source_db_id = int(source_row[0])
            created = 0
            for post in posts:
                if post.message_id < 1 or not post.text or not post.published_at:
                    raise ValueError("Invalid post data.")
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO posts "
                    "(source_id, message_id, text, published_at) "
                    "SELECT id, ?, ?, ? FROM sources WHERE telegram_id = ?",
                    (
                        post.message_id,
                        post.text,
                        post.published_at,
                        source.telegram_id,
                    ),
                )
                created += cursor.rowcount
                if cursor.rowcount:
                    self._apply_hashtags_to_post(
                        connection, source_db_id, post.message_id, post.text
                    )
            return created

    def has_imported_export(self, content_sha256: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM export_imports WHERE content_sha256 = ?",
                (content_sha256,),
            ).fetchone()
        return row is not None

    def save_inbox_import(
        self,
        source: Source,
        posts: list[Post],
        content_sha256: str,
        *,
        skipped_messages: int,
    ) -> int:
        if len(content_sha256) != 64 or any(
            character not in "0123456789abcdef" for character in content_sha256
        ):
            raise ValueError("Invalid export content hash.")
        if skipped_messages < 0:
            raise ValueError("Invalid skipped-message count.")

        with self._connection() as connection, connection:
            if connection.execute(
                "SELECT 1 FROM import_exclusions WHERE telegram_id = ?",
                (source.telegram_id,),
            ).fetchone():
                raise ImportSourceExcludedError(
                    "The selected source is excluded from import."
                )
            previous = connection.execute(
                "SELECT 1 FROM export_imports WHERE content_sha256 = ?",
                (content_sha256,),
            ).fetchone()
            if previous is not None:
                return 0

            connection.execute(
                "INSERT INTO sources (telegram_id, username, title) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT (telegram_id) DO UPDATE SET "
                "username = COALESCE(excluded.username, username), "
                "title = excluded.title",
                (source.telegram_id, source.username, source.title),
            )
            source_row = connection.execute(
                "SELECT id FROM sources WHERE telegram_id = ?",
                (source.telegram_id,),
            ).fetchone()
            if source_row is None:
                raise sqlite3.DatabaseError("The imported source is unavailable.")
            source_db_id = int(source_row[0])
            created = 0
            for post in posts:
                if post.message_id < 1 or not post.text or not post.published_at:
                    raise ValueError("Invalid post data.")
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO posts "
                    "(source_id, message_id, text, published_at) "
                    "SELECT id, ?, ?, ? FROM sources WHERE telegram_id = ?",
                    (
                        post.message_id,
                        post.text,
                        post.published_at,
                        source.telegram_id,
                    ),
                )
                created += cursor.rowcount
                if cursor.rowcount:
                    self._apply_hashtags_to_post(
                        connection, source_db_id, post.message_id, post.text
                    )

            connection.execute(
                "INSERT INTO export_imports "
                "(content_sha256, source_telegram_id, new_posts, existing_posts, "
                "skipped_messages, imported_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    content_sha256,
                    source.telegram_id,
                    created,
                    len(posts) - created,
                    skipped_messages,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
            return created

    def list_export_imports(self, limit: int = 10) -> list[ExportImportRecord]:
        if limit < 1:
            raise ValueError("The export-import history limit must be positive.")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT sources.title, export_imports.new_posts, "
                "export_imports.existing_posts, export_imports.skipped_messages, "
                "export_imports.imported_at FROM export_imports "
                "JOIN sources ON sources.telegram_id = "
                "export_imports.source_telegram_id "
                "ORDER BY export_imports.imported_at DESC, "
                "export_imports.content_sha256 LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            ExportImportRecord(
                row[0],
                int(row[1]),
                int(row[2]),
                int(row[3]),
                row[4],
            )
            for row in rows
        ]

    def get_import_job_state(self) -> ImportJobState | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT job_id, status, started_at, updated_at, error_category, "
                "total_bytes, completed_bytes, total_files, completed_files, "
                "imported_files, duplicate_files, disabled_files, excluded_files, "
                "error_files, remaining_files FROM import_job_state WHERE id = 1"
            ).fetchone()
        return _import_job_state_from_row(row)

    def save_import_job_state(self, state: ImportJobState) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT INTO import_job_state "
                "(id, job_id, status, started_at, updated_at, error_category, "
                "total_bytes, completed_bytes, total_files, completed_files, "
                "imported_files, duplicate_files, disabled_files, excluded_files, "
                "error_files, remaining_files) "
                "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET "
                "job_id = excluded.job_id, status = excluded.status, "
                "started_at = excluded.started_at, updated_at = excluded.updated_at, "
                "error_category = excluded.error_category, "
                "total_bytes = excluded.total_bytes, "
                "completed_bytes = excluded.completed_bytes, "
                "total_files = excluded.total_files, "
                "completed_files = excluded.completed_files, "
                "imported_files = excluded.imported_files, "
                "duplicate_files = excluded.duplicate_files, "
                "disabled_files = excluded.disabled_files, "
                "excluded_files = excluded.excluded_files, "
                "error_files = excluded.error_files, "
                "remaining_files = excluded.remaining_files",
                (
                    state.job_id,
                    state.status,
                    state.started_at,
                    state.updated_at,
                    state.error_category,
                    state.total_bytes,
                    state.completed_bytes,
                    state.total_files,
                    state.completed_files,
                    state.imported_files,
                    state.duplicate_files,
                    state.disabled_files,
                    state.excluded_files,
                    state.error_files,
                    state.remaining_files,
                ),
            )

    def update_import_job_progress(
        self, job_id: str, progress: ImportProgress
    ) -> ImportJobState | None:
        with self._connection() as connection, connection:
            connection.execute(
                "UPDATE import_job_state SET updated_at = ?, total_bytes = ?, "
                "completed_bytes = ?, total_files = ?, completed_files = ?, "
                "imported_files = ?, duplicate_files = ?, disabled_files = ?, "
                "excluded_files = ?, error_files = ?, remaining_files = ? "
                "WHERE id = 1 AND job_id = ? AND status IN "
                "('queued', 'running', 'cancel_requested')",
                (
                    _utc_now(),
                    progress.total_bytes,
                    progress.completed_bytes,
                    progress.total_files,
                    progress.completed_files,
                    progress.imported_files,
                    progress.duplicate_files,
                    progress.disabled_files,
                    progress.excluded_files,
                    progress.error_files,
                    progress.remaining_files,
                    job_id,
                ),
            )
            row = connection.execute(
                "SELECT job_id, status, started_at, updated_at, error_category, "
                "total_bytes, completed_bytes, total_files, completed_files, "
                "imported_files, duplicate_files, disabled_files, excluded_files, "
                "error_files, remaining_files FROM import_job_state "
                "WHERE id = 1 AND job_id = ?",
                (job_id,),
            ).fetchone()
        return _import_job_state_from_row(row)

    def request_import_cancellation(self, job_id: str) -> bool:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE import_job_state SET status = 'cancel_requested', "
                "updated_at = ? WHERE id = 1 AND job_id = ? AND status IN "
                "('queued', 'running', 'cancel_requested')",
                (_utc_now(), job_id),
            )
        return cursor.rowcount == 1

    def get_scheduler_settings(self) -> SchedulerSettings:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT enabled, frequency, mode, minimum_confidence, "
                "minimum_suggestion_coverage FROM scheduler_settings WHERE id = 1"
            ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("Scheduler settings are unavailable.")
        return SchedulerSettings(
            enabled=bool(row[0]),
            frequency=SchedulerFrequency(str(row[1])),
            mode=KnowledgeJobMode(str(row[2])),
            minimum_confidence=float(row[3]),
            minimum_suggestion_coverage=float(row[4]),
        )

    def save_scheduler_settings(self, settings: SchedulerSettings) -> None:
        if not 0 <= settings.minimum_confidence <= 1:
            raise ValueError("The confidence threshold must be between zero and one.")
        if not 0 <= settings.minimum_suggestion_coverage <= 1:
            raise ValueError("The suggestion coverage must be between zero and one.")
        with self._connection() as connection, connection:
            connection.execute(
                "UPDATE scheduler_settings SET frequency = ?, mode = ?, "
                "minimum_confidence = ?, minimum_suggestion_coverage = ? WHERE id = 1",
                (
                    settings.frequency.value,
                    settings.mode.value,
                    settings.minimum_confidence,
                    settings.minimum_suggestion_coverage,
                ),
            )

    def set_schedule_enabled(self, enabled: bool) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                "UPDATE scheduler_settings SET enabled = ? WHERE id = 1",
                (int(enabled),),
            )

    def list_scheduler_exclusions(self) -> list[SchedulerExclusion]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT excluded.telegram_id, sources.title "
                "FROM scheduler_exclusions AS excluded "
                "LEFT JOIN sources ON sources.telegram_id = excluded.telegram_id "
                "ORDER BY excluded.telegram_id"
            ).fetchall()
        return [
            SchedulerExclusion(str(row[0]), str(row[1]) if row[1] is not None else None)
            for row in rows
        ]

    def set_scheduler_exclusions(self, source_ids: list[str]) -> None:
        selected = list(dict.fromkeys(source_ids))
        if any(not source_id.strip() for source_id in selected):
            raise ValueError("A scheduler exclusion identifier is invalid.")
        now = _utc_now()
        with self._connection() as connection, connection:
            connection.execute("DELETE FROM scheduler_exclusions")
            connection.executemany(
                "INSERT INTO scheduler_exclusions (telegram_id, created_at) "
                "VALUES (?, ?)",
                ((source_id, now) for source_id in selected),
            )

    def get_knowledge_job_state(self) -> KnowledgeJobState | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT job_id, status, stage, started_at, updated_at, error_category, "
                "total_bytes, completed_bytes, total_files, completed_files, "
                "imported_files, excluded_files, error_files, remaining_files, "
                "new_posts, sources_processed, source_errors, suggestions, "
                "applied_assignments, origin FROM knowledge_job_state WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        return KnowledgeJobState(
            job_id=str(row[0]),
            status=cast(KnowledgeJobStatus, row[1]),
            stage=cast(
                Literal[
                    "queued", "import", "hashtags", "analysis", "apply", "completed"
                ],
                row[2],
            ),
            started_at=str(row[3]),
            updated_at=str(row[4]),
            error_category=str(row[5]) if row[5] is not None else None,
            total_bytes=int(row[6]),
            completed_bytes=int(row[7]),
            total_files=int(row[8]),
            completed_files=int(row[9]),
            imported_files=int(row[10]),
            excluded_files=int(row[11]),
            error_files=int(row[12]),
            remaining_files=int(row[13]),
            new_posts=int(row[14]),
            sources_processed=int(row[15]),
            source_errors=int(row[16]),
            suggestions=int(row[17]),
            applied_assignments=int(row[18]),
            origin=cast(Literal["manual", "scheduled"], row[19]),
        )

    def save_knowledge_job_state(self, state: KnowledgeJobState) -> None:
        with self._connection() as connection, connection:
            existing = connection.execute(
                "SELECT job_id FROM knowledge_job_state WHERE id = 1"
            ).fetchone()
            if existing is None or existing[0] != state.job_id:
                connection.execute("DELETE FROM knowledge_job_sources")
            connection.execute(
                "INSERT INTO knowledge_job_state "
                "(id, job_id, status, stage, started_at, updated_at, error_category, "
                "cancellation_requested, total_bytes, completed_bytes, total_files, "
                "completed_files, imported_files, excluded_files, error_files, "
                "remaining_files, new_posts, sources_processed, source_errors, "
                "suggestions, applied_assignments, origin) "
                "VALUES (1, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?) "
                "ON CONFLICT (id) DO UPDATE SET "
                "job_id = excluded.job_id, status = excluded.status, "
                "stage = excluded.stage, "
                "started_at = excluded.started_at, updated_at = excluded.updated_at, "
                "error_category = excluded.error_category, "
                "cancellation_requested = CASE "
                "WHEN knowledge_job_state.job_id = excluded.job_id "
                "THEN knowledge_job_state.cancellation_requested ELSE 0 END, "
                "total_bytes = excluded.total_bytes, "
                "completed_bytes = excluded.completed_bytes, "
                "total_files = excluded.total_files, "
                "completed_files = excluded.completed_files, "
                "imported_files = excluded.imported_files, "
                "excluded_files = excluded.excluded_files, "
                "error_files = excluded.error_files, "
                "remaining_files = excluded.remaining_files, "
                "new_posts = excluded.new_posts, "
                "sources_processed = excluded.sources_processed, "
                "source_errors = excluded.source_errors, "
                "suggestions = excluded.suggestions, "
                "applied_assignments = excluded.applied_assignments, "
                "origin = excluded.origin",
                (
                    state.job_id,
                    state.status,
                    state.stage,
                    state.started_at,
                    state.updated_at,
                    state.error_category,
                    state.total_bytes,
                    state.completed_bytes,
                    state.total_files,
                    state.completed_files,
                    state.imported_files,
                    state.excluded_files,
                    state.error_files,
                    state.remaining_files,
                    state.new_posts,
                    state.sources_processed,
                    state.source_errors,
                    state.suggestions,
                    state.applied_assignments,
                    state.origin,
                ),
            )

    def request_knowledge_job_cancellation(self, job_id: str) -> bool:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE knowledge_job_state SET cancellation_requested = 1 "
                "WHERE id = 1 AND job_id = ? "
                "AND status IN ('queued', 'running', 'cancel_requested')",
                (job_id,),
            )
        return cursor.rowcount == 1

    def knowledge_job_cancellation_requested(self, job_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT cancellation_requested FROM knowledge_job_state "
                "WHERE id = 1 AND job_id = ?",
                (job_id,),
            ).fetchone()
        return row is not None and bool(row[0])

    def save_scheduler_check(
        self, checked_at: str, source_ids: list[str], *, full: bool, new_posts: int
    ) -> None:
        normalized = _normalize_utc_timestamp(checked_at)
        if new_posts < 0:
            raise ValueError("The new-post count cannot be negative.")
        selected = list(dict.fromkeys(source_ids))
        with self._connection() as connection, connection:
            if full or new_posts:
                connection.execute(
                    "UPDATE scheduler_check_times SET "
                    "last_full_check_at = CASE WHEN ? THEN ? "
                    "ELSE last_full_check_at END, "
                    "last_new_data_at = CASE WHEN ? THEN ? ELSE last_new_data_at END "
                    "WHERE id = 1",
                    (int(full), normalized, int(new_posts > 0), normalized),
                )
            connection.executemany(
                "INSERT INTO scheduler_source_checks (telegram_id, last_checked_at) "
                "VALUES (?, ?) ON CONFLICT (telegram_id) DO UPDATE SET "
                "last_checked_at = excluded.last_checked_at",
                ((source_id, normalized) for source_id in selected),
            )

    def get_scheduler_check_times(self) -> SchedulerCheckTimes:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT last_full_check_at, last_new_data_at "
                "FROM scheduler_check_times WHERE id = 1"
            ).fetchone()
        if row is None:
            return SchedulerCheckTimes()
        return SchedulerCheckTimes(
            str(row[0]) if row[0] is not None else None,
            str(row[1]) if row[1] is not None else None,
        )

    def list_source_check_summaries(self) -> list[SourceCheckSummary]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT sources.telegram_id, sources.title, sources.enabled, "
                "checks.last_checked_at, "
                "(SELECT MAX(imported_at) FROM export_imports "
                "WHERE source_telegram_id = sources.telegram_id), "
                "(SELECT MAX(posts.published_at) FROM posts "
                "WHERE posts.source_id = sources.id), "
                "(SELECT COUNT(*) FROM posts WHERE posts.source_id = sources.id) "
                "FROM sources LEFT JOIN scheduler_source_checks AS checks "
                "ON checks.telegram_id = sources.telegram_id "
                "ORDER BY sources.title, sources.telegram_id"
            ).fetchall()
        return [
            SourceCheckSummary(
                telegram_id=str(row[0]),
                title=str(row[1] or ""),
                enabled=bool(row[2]),
                last_checked_at=str(row[3]) if row[3] is not None else None,
                last_imported_at=str(row[4]) if row[4] is not None else None,
                latest_published_at=str(row[5]) if row[5] is not None else None,
                post_count=int(row[6]),
            )
            for row in rows
        ]

    def save_knowledge_job_source_result(
        self,
        source_id: str,
        *,
        tagging_run_id: int | None,
        new_posts: int,
        suggestions: int,
        applied_assignments: int,
        error_category: str | None,
    ) -> None:
        if min(new_posts, suggestions, applied_assignments) < 0:
            raise ValueError("Knowledge job counts cannot be negative.")
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT INTO knowledge_job_sources "
                "(source_telegram_id, tagging_run_id, new_posts, suggestions, "
                "applied_assignments, error_category) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (source_telegram_id) DO UPDATE SET "
                "tagging_run_id = excluded.tagging_run_id, "
                "new_posts = excluded.new_posts, suggestions = excluded.suggestions, "
                "applied_assignments = excluded.applied_assignments, "
                "error_category = excluded.error_category",
                (
                    source_id,
                    tagging_run_id,
                    new_posts,
                    suggestions,
                    applied_assignments,
                    error_category,
                ),
            )

    def commit_batch(
        self, source_id: str, posts: list[Post], progress: Progress
    ) -> None:
        if progress.next_direction not in {"older", "newer"}:
            raise ValueError("Invalid synchronization direction.")
        if progress.newest_id is not None and progress.newest_id < 1:
            raise ValueError("Invalid newest message identifier.")
        if progress.oldest_id is not None and progress.oldest_id < 1:
            raise ValueError("Invalid oldest message identifier.")
        with self._connection() as connection, connection:
            source = connection.execute(
                "SELECT 1 FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
            if source is None:
                raise ValueError("The selected source does not exist.")
            for post in posts:
                if post.ephemeral:
                    continue
                if post.message_id < 1 or not post.published_at:
                    raise ValueError("Invalid post data.")
                connection.execute(
                    "INSERT OR IGNORE INTO posts "
                    "(source_id, message_id, text, published_at) "
                    "SELECT id, ?, ?, ? FROM sources WHERE telegram_id = ?",
                    (post.message_id, post.text, post.published_at, source_id),
                )
            connection.execute(
                "INSERT INTO sync_state "
                "(source_id, newest_id, oldest_id, backfill_complete, next_direction) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (source_id) DO UPDATE SET "
                "newest_id = excluded.newest_id, "
                "oldest_id = excluded.oldest_id, "
                "backfill_complete = excluded.backfill_complete, "
                "next_direction = excluded.next_direction",
                (
                    source_id,
                    progress.newest_id,
                    progress.oldest_id,
                    int(progress.backfill_complete),
                    progress.next_direction,
                ),
            )

    def get_progress(self, source_id: str) -> Progress:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT newest_id, oldest_id, backfill_complete, next_direction "
                "FROM sync_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        if row is None:
            return Progress()
        return Progress(row[0], row[1], bool(row[2]), row[3])

    def list_posts(self, source_id: str) -> list[Post]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT posts.message_id, posts.text, posts.published_at "
                "FROM posts JOIN sources ON sources.id = posts.source_id "
                "WHERE sources.telegram_id = ? ORDER BY posts.message_id",
                (source_id,),
            ).fetchall()
        return [Post(row[0], row[1], row[2]) for row in rows]

    def count_posts(self) -> int:
        with self._connection() as connection:
            row = connection.execute("SELECT COUNT(*) FROM posts").fetchone()
        if row is None:
            raise sqlite3.DatabaseError("Could not count stored posts.")
        return int(row[0])

    def create_tag(self, name: str, key: str, color: str | None) -> Tag:
        try:
            with self._connection() as connection, connection:
                now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                cursor = connection.execute(
                    "INSERT INTO tags (name, key, color, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (name, key, color, now),
                )
                tag_id = self._insert_id(cursor)
                self._insert_tag_alias(connection, tag_id, name, key)
                return Tag(tag_id, name, key, color)
        except sqlite3.IntegrityError:
            raise ValueError("The tag key already exists.") from None

    def update_tag(self, tag_id: int, name: str, key: str, color: str | None) -> Tag:
        try:
            with self._connection() as connection, connection:
                previous = connection.execute(
                    "SELECT name, key FROM tags WHERE id = ?", (tag_id,)
                ).fetchone()
                if previous is None:
                    raise ValueError("The selected tag does not exist.")
                self._insert_tag_alias(
                    connection, tag_id, str(previous[0]), str(previous[1])
                )
                now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                cursor = connection.execute(
                    "UPDATE tags SET name = ?, key = ?, color = ?, updated_at = ? "
                    "WHERE id = ?",
                    (name, key, color, now, tag_id),
                )
                if cursor.rowcount != 1:
                    raise ValueError("The selected tag does not exist.")
                self._insert_tag_alias(connection, tag_id, name, key)
                return Tag(tag_id, name, key, color)
        except sqlite3.IntegrityError:
            raise ValueError("The tag key already exists.") from None

    def delete_tag(self, tag_id: int) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
            if cursor.rowcount != 1:
                raise ValueError("The selected tag does not exist.")

    def list_tags(self) -> list[Tag]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, name, key, color, definition, verified "
                "FROM tags ORDER BY key, id"
            ).fetchall()
        return [
            Tag(row[0], row[1], row[2], row[3], str(row[4]), bool(row[5]))
            for row in rows
        ]

    def list_tag_catalog(
        self,
        *,
        query: str = "",
        group: str = "",
        review_state: str = "all",
    ) -> list[TagCatalogEntry]:
        if review_state not in {"all", "verified", "unverified"}:
            raise ValueError("The tag review filter is invalid.")
        query_key = normalize_tag_key(query) if query.strip() else ""
        group_key = normalize_tag_key(group) if group.strip() else ""
        with self._connection() as connection:
            tags = connection.execute(
                "SELECT id, name, key, color, definition, verified "
                "FROM tags WHERE hidden = 0 ORDER BY key, id"
            ).fetchall()
            aliases = connection.execute(
                "SELECT tag_id, name, key FROM tag_aliases ORDER BY tag_id, id"
            ).fetchall()
            groups = connection.execute(
                "SELECT tag_group_members.tag_id, tag_groups.name, tag_groups.key "
                "FROM tag_group_members JOIN tag_groups "
                "ON tag_groups.id = tag_group_members.group_id "
                "ORDER BY tag_group_members.tag_id, tag_groups.key"
            ).fetchall()
            examples = connection.execute(
                "SELECT tag_examples.id, tag_examples.tag_id, "
                "sources.telegram_id, posts.message_id, "
                "substr(posts.text, tag_examples.fragment_start + 1, "
                "tag_examples.fragment_end - tag_examples.fragment_start), "
                "tag_examples.fragment_start, tag_examples.fragment_end "
                "FROM tag_examples JOIN posts "
                "ON posts.source_id = tag_examples.source_id "
                "AND posts.message_id = tag_examples.message_id "
                "JOIN sources ON sources.id = posts.source_id "
                "ORDER BY tag_examples.tag_id, tag_examples.id"
            ).fetchall()
        alias_map: dict[int, list[str]] = {}
        for tag_id, name, key in aliases:
            if str(key) != str(next((row[2] for row in tags if row[0] == tag_id), "")):
                alias_map.setdefault(int(tag_id), []).append(str(name))
        group_map: dict[int, list[tuple[str, str]]] = {}
        for tag_id, name, key in groups:
            group_map.setdefault(int(tag_id), []).append((str(name), str(key)))
        example_map: dict[int, list[TagExample]] = {}
        for row in examples:
            example_map.setdefault(int(row[1]), []).append(
                TagExample(
                    int(row[0]),
                    str(row[2]),
                    int(row[3]),
                    str(row[4]),
                    int(row[5]),
                    int(row[6]),
                )
            )
        entries: list[TagCatalogEntry] = []
        for row in tags:
            tag = Tag(
                int(row[0]),
                str(row[1]),
                str(row[2]),
                row[3],
                str(row[4]),
                bool(row[5]),
            )
            tag_aliases = tuple(alias_map.get(tag.id, ()))
            tag_groups = tuple(name for name, _ in group_map.get(tag.id, ()))
            if review_state == "verified" and not tag.verified:
                continue
            if review_state == "unverified" and tag.verified:
                continue
            if group_key and not any(
                key == group_key for _, key in group_map.get(tag.id, ())
            ):
                continue
            if query_key:
                searchable = (
                    tag.name,
                    tag.key,
                    tag.definition,
                    *tag_aliases,
                    *tag_groups,
                )
                if not any(
                    query_key in normalize_tag_key(value)
                    for value in searchable
                    if value.strip()
                ):
                    continue
            entries.append(
                TagCatalogEntry(
                    tag,
                    tag_aliases,
                    tag_groups,
                    tuple(example_map.get(tag.id, ())),
                )
            )
        return entries

    def list_tag_taxonomy(self) -> tuple[TagTaxonomyItem, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT area.id, area.name, area.key, section.id, section.name, "
                "section.key, leaf.id, leaf.name, leaf.key, leaf.definition, "
                "tags.id, tags.key "
                "FROM tag_taxonomy_nodes AS leaf "
                "JOIN tag_taxonomy_nodes AS section ON section.id = leaf.parent_id "
                "JOIN tag_taxonomy_nodes AS area ON area.id = section.parent_id "
                "JOIN tags ON tags.id = leaf.tag_id "
                "WHERE leaf.level = 3 ORDER BY area.key, section.key, leaf.key"
            ).fetchall()
            aliases = connection.execute(
                "SELECT tag_id, name, key FROM tag_aliases ORDER BY tag_id, id"
            ).fetchall()
        alias_map: dict[int, list[str]] = {}
        canonical_keys: dict[int, str] = {int(row[10]): str(row[11]) for row in rows}
        for tag_id, name, key in aliases:
            tag = int(tag_id)
            if canonical_keys.get(tag) != str(key):
                alias_map.setdefault(tag, []).append(str(name))
        return tuple(
            TagTaxonomyItem(
                str(row[1]),
                str(row[4]),
                str(row[7]),
                str(row[8]),
                tuple(alias_map.get(int(row[10]), ())),
                str(row[9]),
                str(row[2]),
                str(row[5]),
                int(row[0]),
                int(row[3]),
                int(row[6]),
                int(row[10]),
                str(row[11]),
            )
            for row in rows
        )

    def apply_tag_taxonomy(
        self,
        seed: TagTaxonomySeed,
    ) -> int:
        now = _utc_now()
        created_tags = 0
        try:
            with self._connection() as connection, connection:
                tag_ids: dict[str, int] = {}
                for item in seed.tags:
                    candidate_keys = tuple(
                        dict.fromkeys(
                            normalize_tag_key(name)
                            for name in (item.name, *item.aliases)
                        )
                    )
                    placeholders = ", ".join("?" for _ in candidate_keys)
                    rows = connection.execute(
                        "SELECT id FROM tags WHERE key IN ("
                        + placeholders
                        + ") UNION SELECT tag_id FROM tag_aliases WHERE key IN ("
                        + placeholders
                        + ")",
                        (*candidate_keys, *candidate_keys),
                    ).fetchall()
                    matches = {int(row[0]) for row in rows}
                    if len(matches) > 1:
                        raise ValueError("The taxonomy has ambiguous tag matches.")
                    if matches:
                        tag_id = next(iter(matches))
                    else:
                        cursor = connection.execute(
                            "INSERT INTO tags "
                            "(name, key, color, definition, updated_at) "
                            "VALUES (?, ?, NULL, ?, ?)",
                            (item.name, item.key, item.definition, now),
                        )
                        tag_id = self._insert_id(cursor)
                        created_tags += 1
                    tag_ids[item.key] = tag_id
                    canonical = connection.execute(
                        "SELECT key FROM tags WHERE id = ?", (tag_id,)
                    ).fetchone()
                    if canonical is None:
                        raise sqlite3.DatabaseError("Could not read the taxonomy tag.")
                    for alias in (item.name, *item.aliases):
                        alias_key = normalize_tag_key(alias)
                        if alias_key != str(canonical[0]):
                            self._insert_tag_alias(connection, tag_id, alias, alias_key)

                    area_id = self._upsert_taxonomy_node(
                        connection, 1, None, item.level1, item.level1_key, "", None
                    )
                    section_id = self._upsert_taxonomy_node(
                        connection,
                        2,
                        area_id,
                        item.level2,
                        item.level2_key,
                        "",
                        None,
                    )
                    self._upsert_taxonomy_node(
                        connection,
                        3,
                        section_id,
                        item.name,
                        item.key,
                        item.definition,
                        tag_id,
                    )

                for rule in seed.rules:
                    rule_tag_id = tag_ids.get(rule.tag_key)
                    if rule_tag_id is None:
                        raise ValueError(
                            "The tag dictionary references an unknown tag."
                        )
                    existing = connection.execute(
                        "SELECT strength, weight, match FROM tag_dictionary_rules "
                        "WHERE tag_id = ? AND stem = ?",
                        (rule_tag_id, rule.stem),
                    ).fetchone()
                    strength = "strong" if rule.weight == 3 else "weak"
                    if existing is not None:
                        if tuple(existing) != (strength, rule.weight, rule.match):
                            raise ValueError(
                                "The installed dictionary rule conflicts with the seed."
                            )
                        continue
                    connection.execute(
                        "INSERT INTO tag_dictionary_rules "
                        "(tag_id, stem, strength, weight, match) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            rule_tag_id,
                            rule.stem,
                            strength,
                            rule.weight,
                            rule.match,
                        ),
                    )
            return created_tags
        except sqlite3.IntegrityError:
            raise ValueError("The taxonomy conflicts with the tag catalog.") from None

    def list_tag_dictionary_rules(self) -> tuple[DictionaryTagRule, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT tags.key, tags.name, rules.stem, rules.weight, "
                "rules.match, tags.id FROM tag_dictionary_rules AS rules "
                "JOIN tags ON tags.id = rules.tag_id "
                "ORDER BY tags.key, rules.stem"
            ).fetchall()
        return tuple(
            DictionaryTagRule(
                str(row[0]),
                str(row[1]),
                str(row[2]),
                int(row[3]),
                cast(Literal["word_start", "whole_word"], row[4]),
                int(row[5]),
            )
            for row in rows
        )

    def save_dictionary_tag_preview(
        self,
        source_ids: tuple[str, ...],
        threshold: int,
        candidates: tuple[DictionaryTagCandidate, ...],
    ) -> DictionaryTagRun:
        selected_sources = tuple(dict.fromkeys(source_ids))
        if not selected_sources or threshold not in {3, 4}:
            raise ValueError("The dictionary preview settings are invalid.")
        now = _utc_now()
        with self._connection() as connection, connection:
            source_rows = connection.execute(
                "SELECT telegram_id, id FROM sources WHERE telegram_id IN ("
                + ", ".join("?" for _ in selected_sources)
                + ")",
                selected_sources,
            ).fetchall()
            source_map = {str(row[0]): int(row[1]) for row in source_rows}
            if set(source_map) != set(selected_sources):
                raise ValueError("One or more selected sources do not exist.")
            cursor = connection.execute(
                "INSERT INTO dictionary_tag_runs "
                "(threshold, source_ids, status, created_at) "
                "VALUES (?, ?, 'preview', ?)",
                (threshold, json.dumps(selected_sources), now),
            )
            run_id = self._insert_id(cursor)
            tag_map = (
                {
                    str(row[0]): int(row[1])
                    for row in connection.execute(
                        "SELECT key, id FROM tags WHERE key IN ("
                        + ", ".join("?" for _ in {item.tag_key for item in candidates})
                        + ")",
                        tuple(sorted({item.tag_key for item in candidates})),
                    ).fetchall()
                }
                if candidates
                else {}
            )
            for candidate in candidates:
                source_db_id = source_map.get(candidate.source_id)
                tag_id = tag_map.get(candidate.tag_key)
                if (
                    source_db_id is None
                    or tag_id is None
                    or candidate.score < threshold
                    or not candidate.matched_terms
                ):
                    raise ValueError("The dictionary preview contains an invalid item.")
                connection.execute(
                    "INSERT INTO dictionary_tag_previews "
                    "(run_id, source_id, message_id, tag_id, score, matched_terms) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        source_db_id,
                        candidate.message_id,
                        tag_id,
                        candidate.score,
                        json.dumps(candidate.matched_terms, ensure_ascii=False),
                    ),
                )
        return DictionaryTagRun(run_id, threshold, selected_sources, "preview", now)

    def list_dictionary_tag_previews(
        self, run_id: int
    ) -> tuple[DictionaryTagPreview, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT previews.run_id, sources.telegram_id, previews.message_id, "
                "tags.id, tags.name, tags.key, tags.color, tags.definition, "
                "tags.verified, previews.score, previews.matched_terms, "
                "previews.applied_at "
                "FROM dictionary_tag_previews AS previews "
                "JOIN sources ON sources.id = previews.source_id "
                "JOIN tags ON tags.id = previews.tag_id "
                "WHERE previews.run_id = ? "
                "ORDER BY previews.score DESC, sources.telegram_id, "
                "previews.message_id, tags.key",
                (run_id,),
            ).fetchall()
        return tuple(
            DictionaryTagPreview(
                int(row[0]),
                str(row[1]),
                int(row[2]),
                Tag(
                    int(row[3]),
                    str(row[4]),
                    str(row[5]),
                    row[6],
                    str(row[7]),
                    bool(row[8]),
                ),
                int(row[9]),
                tuple(str(term) for term in json.loads(str(row[10]))),
                row[11] is not None,
            )
            for row in rows
        )

    def list_dictionary_tag_runs(self) -> tuple[DictionaryTagRun, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, threshold, source_ids, status, created_at, applied_at "
                "FROM dictionary_tag_runs ORDER BY created_at DESC, id DESC"
            ).fetchall()
        runs: list[DictionaryTagRun] = []
        for row in rows:
            source_ids = json.loads(str(row[2]))
            if not isinstance(source_ids, list) or not all(
                isinstance(source_id, str) for source_id in source_ids
            ):
                raise sqlite3.DatabaseError("The dictionary run record is invalid.")
            runs.append(
                DictionaryTagRun(
                    int(row[0]),
                    int(row[1]),
                    tuple(source_ids),
                    cast(Literal["preview", "applied"], row[3]),
                    str(row[4]),
                    str(row[5]) if row[5] is not None else None,
                )
            )
        return tuple(runs)

    def apply_dictionary_tag_run(self, run_id: int) -> int:
        now = _utc_now()
        with self._connection() as connection, connection:
            run = connection.execute(
                "SELECT status FROM dictionary_tag_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise ValueError("The selected dictionary run does not exist.")
            if run[0] == "applied":
                return 0
            rows = connection.execute(
                "SELECT previews.source_id, previews.message_id, previews.tag_id, "
                "overrides.tag_id, suppressions.tag_id "
                "FROM dictionary_tag_previews AS previews "
                "LEFT JOIN tag_review_overrides AS overrides "
                "ON overrides.source_id = previews.source_id "
                "AND overrides.message_id = previews.message_id "
                "AND overrides.tag_id = previews.tag_id AND overrides.blocked = 1 "
                "LEFT JOIN feed_tag_suppressions AS suppressions "
                "ON suppressions.source_id = previews.source_id "
                "AND suppressions.message_id = previews.message_id "
                "AND suppressions.tag_id = previews.tag_id "
                "WHERE previews.run_id = ? AND previews.applied_at IS NULL",
                (run_id,),
            ).fetchall()
            applied = 0
            for source_id, message_id, tag_id, blocked_tag, suppressed_tag in rows:
                if blocked_tag is None and suppressed_tag is None:
                    cursor = connection.execute(
                        "INSERT OR IGNORE INTO tag_assignments "
                        "(source_id, message_id, tag_id, origin, dictionary_run_id, "
                        "created_at) VALUES (?, ?, ?, 'dictionary', ?, ?)",
                        (source_id, message_id, tag_id, run_id, now),
                    )
                    applied += cursor.rowcount
                    connection.execute(
                        "UPDATE dictionary_tag_previews SET applied_at = ? "
                        "WHERE run_id = ? AND source_id = ? AND message_id = ? "
                        "AND tag_id = ?",
                        (now, run_id, source_id, message_id, tag_id),
                    )
            connection.execute(
                "UPDATE dictionary_tag_runs SET status = 'applied', "
                "applied_at = COALESCE(applied_at, ?) WHERE id = ?",
                (now, run_id),
            )
            return applied

    def list_tag_groups(self) -> list[str]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT name FROM tag_groups ORDER BY key"
            ).fetchall()
        return [str(row[0]) for row in rows]

    def update_tag_catalog(
        self,
        tag_id: int,
        definition: str,
        aliases: tuple[tuple[str, str], ...],
        groups: tuple[tuple[str, str], ...],
        verified: bool,
    ) -> Tag:
        try:
            with self._connection() as connection, connection:
                row = connection.execute(
                    "SELECT name, key, color FROM tags WHERE id = ? AND hidden = 0",
                    (tag_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("The selected tag does not exist.")
                connection.execute(
                    "DELETE FROM tag_aliases WHERE tag_id = ?", (tag_id,)
                )
                self._insert_tag_alias(connection, tag_id, str(row[0]), str(row[1]))
                for name, key in aliases:
                    if key != str(row[1]):
                        self._insert_tag_alias(connection, tag_id, name, key)
                connection.execute(
                    "UPDATE tags SET definition = ?, verified = ?, updated_at = ? "
                    "WHERE id = ?",
                    (
                        definition,
                        int(verified),
                        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        tag_id,
                    ),
                )
                connection.execute(
                    "DELETE FROM tag_group_members WHERE tag_id = ?", (tag_id,)
                )
                connection.execute(
                    "DELETE FROM tag_groups "
                    "WHERE NOT EXISTS (SELECT 1 FROM tag_group_members "
                    "WHERE tag_group_members.group_id = tag_groups.id)"
                )
                for name, key in groups:
                    connection.execute(
                        "INSERT INTO tag_groups (name, key) VALUES (?, ?) "
                        "ON CONFLICT (key) DO NOTHING",
                        (name, key),
                    )
                    group_row = connection.execute(
                        "SELECT id FROM tag_groups WHERE key = ?", (key,)
                    ).fetchone()
                    if group_row is None:
                        raise sqlite3.DatabaseError("Could not read the tag group.")
                    connection.execute(
                        "INSERT INTO tag_group_members (tag_id, group_id) "
                        "VALUES (?, ?)",
                        (tag_id, int(group_row[0])),
                    )
                return Tag(
                    tag_id,
                    str(row[0]),
                    str(row[1]),
                    row[2],
                    definition,
                    verified,
                )
        except sqlite3.IntegrityError:
            raise ValueError(
                "A tag alias or group conflicts with an existing entry."
            ) from None

    def add_tag_example(
        self,
        tag_id: int,
        source_id: str,
        message_id: int,
        fragment_start: int,
        fragment_end: int,
    ) -> TagExample:
        if fragment_start < 0 or fragment_end <= fragment_start:
            raise ValueError("The example fragment is invalid.")
        with self._connection() as connection, connection:
            post = connection.execute(
                "SELECT posts.source_id, sources.telegram_id, posts.message_id, "
                "posts.text "
                "FROM posts JOIN sources ON sources.id = posts.source_id "
                "WHERE sources.telegram_id = ? AND posts.message_id = ?",
                (source_id, message_id),
            ).fetchone()
            if (
                post is None
                or fragment_end > len(str(post[3]))
                or not self._tag_exists(connection, tag_id)
            ):
                raise ValueError("The selected example is unavailable.")
            cursor = connection.execute(
                "INSERT INTO tag_examples "
                "(tag_id, source_id, message_id, fragment_start, fragment_end, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    tag_id,
                    int(post[0]),
                    message_id,
                    fragment_start,
                    fragment_end,
                    datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ),
            )
            return TagExample(
                self._insert_id(cursor),
                str(post[1]),
                int(post[2]),
                str(post[3])[fragment_start:fragment_end],
                fragment_start,
                fragment_end,
            )

    def add_tag_example_fragment(
        self, tag_id: int, source_id: str, message_id: int, fragment: str
    ) -> int:
        if not fragment.strip():
            raise ValueError("The example fragment is invalid.")
        with self._connection() as connection, connection:
            post = connection.execute(
                "SELECT posts.source_id, posts.text FROM posts "
                "JOIN sources ON sources.id = posts.source_id "
                "WHERE sources.telegram_id = ? AND posts.message_id = ?",
                (source_id, message_id),
            ).fetchone()
            if post is None or not self._tag_exists(connection, tag_id):
                raise ValueError("The selected example is unavailable.")
            spans = _literal_spans(str(post[1]), fragment)
            if not spans:
                raise ValueError("The example fragment is not exact.")
            now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            cursor = connection.executemany(
                "INSERT OR IGNORE INTO tag_examples "
                "(tag_id, source_id, message_id, fragment_start, fragment_end, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (tag_id, int(post[0]), message_id, start, end, now)
                    for start, end in spans
                ],
            )
            return cursor.rowcount

    def delete_tag_example(self, example_id: int) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "DELETE FROM tag_examples WHERE id = ?", (example_id,)
            )
            if cursor.rowcount != 1:
                raise ValueError("The selected tag example does not exist.")

    def find_tag_by_key(self, key: str) -> Tag | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT tags.id, tags.name, tags.key, tags.color, "
                "tags.definition, tags.verified "
                "FROM tags LEFT JOIN tag_aliases ON tag_aliases.tag_id = tags.id "
                "WHERE tags.key = ? OR tag_aliases.key = ? "
                "ORDER BY CASE WHEN tags.key = ? THEN 0 ELSE 1 END, tags.id "
                "LIMIT 1",
                (key, key, key),
            ).fetchone()
        return (
            None
            if row is None
            else Tag(row[0], row[1], row[2], row[3], str(row[4]), bool(row[5]))
        )

    def list_manual_tags(self) -> list[Tag]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT DISTINCT tags.id, tags.name, tags.key, tags.color, "
                "tags.definition, tags.verified "
                "FROM tags JOIN tag_assignments "
                "ON tag_assignments.tag_id = tags.id "
                "WHERE tag_assignments.origin = 'manual' "
                "ORDER BY tags.key, tags.id"
            ).fetchall()
        return [
            Tag(row[0], row[1], row[2], row[3], str(row[4]), bool(row[5]))
            for row in rows
        ]

    def create_tag_rule(self, tag_id: int, phrase: str) -> TagRule:
        with self._connection() as connection, connection:
            if not self._tag_exists(connection, tag_id):
                raise ValueError("The selected tag does not exist.")
            cursor = connection.execute(
                "INSERT INTO tag_rules (tag_id, phrase, enabled) VALUES (?, ?, 1)",
                (tag_id, phrase),
            )
            return TagRule(self._insert_id(cursor), tag_id, phrase)

    def set_tag_rule_enabled(self, rule_id: int, enabled: bool) -> TagRule:
        with self._connection() as connection, connection:
            row = connection.execute(
                "SELECT tag_id, phrase FROM tag_rules WHERE id = ?", (rule_id,)
            ).fetchone()
            if row is None:
                raise ValueError("The selected tag rule does not exist.")
            connection.execute(
                "UPDATE tag_rules SET enabled = ? WHERE id = ?",
                (int(enabled), rule_id),
            )
            return TagRule(rule_id, row[0], row[1], enabled)

    def delete_tag_rule(self, rule_id: int) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "DELETE FROM tag_rules WHERE id = ?", (rule_id,)
            )
            if cursor.rowcount != 1:
                raise ValueError("The selected tag rule does not exist.")

    def list_tag_rules(self, tag_id: int) -> list[TagRule]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, tag_id, phrase, enabled FROM tag_rules "
                "WHERE tag_id = ? ORDER BY id",
                (tag_id,),
            ).fetchall()
        return [TagRule(row[0], row[1], row[2], bool(row[3])) for row in rows]

    def create_filter_rule(self, kind: str, phrase: str) -> FilterRule:
        if kind not in {"include", "exclude"}:
            raise ValueError("The filter type is invalid.")
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "INSERT INTO filter_rules (kind, phrase, enabled) VALUES (?, ?, 1)",
                (kind, phrase),
            )
            return FilterRule(
                self._insert_id(cursor),
                cast(Literal["include", "exclude"], kind),
                phrase,
            )

    def set_filter_rule_enabled(self, rule_id: int, enabled: bool) -> FilterRule:
        with self._connection() as connection, connection:
            row = connection.execute(
                "SELECT kind, phrase FROM filter_rules WHERE id = ?", (rule_id,)
            ).fetchone()
            if row is None:
                raise ValueError("The selected filter rule does not exist.")
            connection.execute(
                "UPDATE filter_rules SET enabled = ? WHERE id = ?",
                (int(enabled), rule_id),
            )
            return FilterRule(
                rule_id,
                cast(Literal["include", "exclude"], row[0]),
                row[1],
                enabled,
            )

    def delete_filter_rule(self, rule_id: int) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "DELETE FROM filter_rules WHERE id = ?", (rule_id,)
            )
            if cursor.rowcount != 1:
                raise ValueError("The selected filter rule does not exist.")

    def list_filter_rules(self) -> list[FilterRule]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, kind, phrase, enabled FROM filter_rules ORDER BY id"
            ).fetchall()
        return [
            FilterRule(
                row[0],
                cast(Literal["include", "exclude"], row[1]),
                row[2],
                bool(row[3]),
            )
            for row in rows
        ]

    def set_manual_tag(
        self, source_id: str, message_id: int, tag_id: int, present: bool
    ) -> None:
        with self._connection() as connection, connection:
            post_id = self._post_source_key(connection, source_id, message_id)
            if post_id is None:
                raise ValueError("The selected post does not exist.")
            if not self._tag_exists(connection, tag_id):
                raise ValueError("The selected tag does not exist.")
            if present:
                now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                connection.execute(
                    "INSERT OR IGNORE INTO tag_assignments "
                    "(source_id, message_id, tag_id, origin, created_at) "
                    "VALUES (?, ?, ?, 'manual', ?)",
                    (post_id, message_id, tag_id, now),
                )
            else:
                connection.execute(
                    "DELETE FROM tag_assignments "
                    "WHERE source_id = ? AND message_id = ? AND tag_id = ? "
                    "AND origin = 'manual'",
                    (post_id, message_id, tag_id),
                )

    def set_bookmark(self, source_id: str, message_id: int, present: bool) -> None:
        with self._connection() as connection, connection:
            post_id = self._post_source_key(connection, source_id, message_id)
            if post_id is None:
                raise ValueError("The selected post does not exist.")
            if present:
                connection.execute(
                    "INSERT OR IGNORE INTO bookmarks "
                    "(source_id, message_id, created_at) VALUES (?, ?, ?)",
                    (
                        post_id,
                        message_id,
                        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )
            else:
                connection.execute(
                    "DELETE FROM bookmarks WHERE source_id = ? AND message_id = ?",
                    (post_id, message_id),
                )

    def get_last_feed_filter(self) -> PostQuery:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT last_filter_json FROM feed_preferences WHERE id = 1"
            ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("The feed workspace is not initialized.")
        return _deserialize_query(str(row[0]))

    def apply_feed_filter(self, query: PostQuery) -> bool:
        selected = validate_query(replace(query, cursor=None, collection_tag_keys=()))
        with self._connection() as connection, connection:
            row = connection.execute(
                "SELECT last_filter_json FROM feed_preferences WHERE id = 1"
            ).fetchone()
            if row is None:
                raise sqlite3.DatabaseError("The feed workspace is not initialized.")
            previous = _deserialize_query(str(row[0]))
            if previous == selected:
                return False
            self._record_feed_action(
                connection,
                {
                    "kind": "filter",
                    "before": asdict(previous),
                    "after": asdict(selected),
                },
            )
            connection.execute(
                "UPDATE feed_preferences SET last_filter_json = ? WHERE id = 1",
                (_serialize_query(selected),),
            )
            return True

    def list_saved_feed_filters(self) -> list[SavedFeedFilter]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, name, criteria_json, created_at "
                "FROM saved_feed_filters ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        return [
            SavedFeedFilter(
                int(row[0]), str(row[1]), _deserialize_query(str(row[2])), str(row[3])
            )
            for row in rows
        ]

    def save_feed_filter(
        self,
        name: str,
        query: PostQuery,
        *,
        replace_existing: bool = False,
    ) -> SavedFeedFilter:
        normalized_name = name.strip()
        if not normalized_name or len(normalized_name) > 100:
            raise ValueError("The saved filter name is invalid.")
        name_key = normalize_tag_key(normalized_name)
        criteria = validate_query(replace(query, cursor=None, collection_tag_keys=()))
        now = _utc_now()
        with self._connection() as connection, connection:
            existing = connection.execute(
                "SELECT id, created_at FROM saved_feed_filters WHERE name_key = ?",
                (name_key,),
            ).fetchone()
            if existing is not None and not replace_existing:
                raise ValueError("A saved filter with this name already exists.")
            if existing is None:
                cursor = connection.execute(
                    "INSERT INTO saved_feed_filters "
                    "(name, name_key, criteria_json, created_at) VALUES (?, ?, ?, ?)",
                    (normalized_name, name_key, _serialize_query(criteria), now),
                )
                filter_id = self._insert_id(cursor)
                created_at = now
            else:
                filter_id = int(existing[0])
                created_at = str(existing[1])
                connection.execute(
                    "UPDATE saved_feed_filters SET name = ?, criteria_json = ? "
                    "WHERE id = ?",
                    (normalized_name, _serialize_query(criteria), filter_id),
                )
            return SavedFeedFilter(filter_id, normalized_name, criteria, created_at)

    def apply_saved_feed_filter(self, filter_id: int) -> bool:
        with self._connection() as connection, connection:
            row = connection.execute(
                "SELECT criteria_json FROM saved_feed_filters WHERE id = ?",
                (filter_id,),
            ).fetchone()
            if row is None:
                raise ValueError("The selected saved filter does not exist.")
            selected = _deserialize_query(str(row[0]))
            current_row = connection.execute(
                "SELECT last_filter_json FROM feed_preferences WHERE id = 1"
            ).fetchone()
            if current_row is None:
                raise sqlite3.DatabaseError("The feed workspace is not initialized.")
            previous = _deserialize_query(str(current_row[0]))
            if previous == selected:
                return False
            self._record_feed_action(
                connection,
                {
                    "kind": "filter",
                    "before": asdict(previous),
                    "after": asdict(selected),
                },
            )
            connection.execute(
                "UPDATE feed_preferences SET last_filter_json = ? WHERE id = 1",
                (_serialize_query(selected),),
            )
            return True

    def feed_history_state(self) -> FeedHistoryState:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT undo_stack_json, redo_stack_json "
                "FROM feed_preferences WHERE id = 1"
            ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("The feed workspace is not initialized.")
        undo, redo = _decode_feed_stacks(row[0], row[1])
        return FeedHistoryState(bool(undo), bool(redo))

    def apply_feed_bookmark(
        self, source_id: str, message_id: int, present: bool
    ) -> bool:
        with self._connection() as connection, connection:
            post_id = self._post_source_key(connection, source_id, message_id)
            if post_id is None:
                raise ValueError("The selected post does not exist.")
            before = (
                connection.execute(
                    "SELECT 1 FROM bookmarks WHERE source_id = ? AND message_id = ?",
                    (post_id, message_id),
                ).fetchone()
                is not None
            )
            after = bool(present)
            if before == after:
                return False
            if after:
                connection.execute(
                    "INSERT INTO bookmarks (source_id, message_id, created_at) "
                    "VALUES (?, ?, ?)",
                    (post_id, message_id, _utc_now()),
                )
            else:
                connection.execute(
                    "DELETE FROM bookmarks WHERE source_id = ? AND message_id = ?",
                    (post_id, message_id),
                )
            self._record_feed_action(
                connection,
                {
                    "kind": "bookmark",
                    "source_id": source_id,
                    "message_id": message_id,
                    "before": {"present": before},
                    "after": {"present": after},
                },
            )
            return True

    def apply_feed_pin(
        self,
        source_id: str,
        message_id: int,
        *,
        present: bool,
        expires_at: str | None,
        limit_per_source: int,
    ) -> bool:
        if not 1 <= limit_per_source <= 500:
            raise ValueError("The pin limit is invalid.")
        now = _utc_now()
        expiry = (
            _normalize_utc_timestamp(expires_at) if expires_at is not None else None
        )
        with self._connection() as connection, connection:
            source_db_id = self._post_source_key(connection, source_id, message_id)
            if source_db_id is None:
                raise ValueError("The selected post does not exist.")
            before = self._feed_pin_state(connection, source_db_id, message_id, now)
            after = {
                "present": bool(present),
                "expires_at": expiry if present else None,
            }
            if before == after:
                return False
            if present:
                active_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM pins WHERE source_id = ? "
                        "AND (expires_at IS NULL OR expires_at > ?) "
                        "AND message_id != ?",
                        (source_db_id, now, message_id),
                    ).fetchone()[0]
                )
                if expiry is not None and expiry <= now:
                    raise ValueError("The pin expiration must be in the future.")
                if active_count >= limit_per_source:
                    raise ValueError("The pin limit for this source has been reached.")
                connection.execute(
                    "INSERT INTO pins (source_id, message_id, expires_at, created_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (source_id, message_id) DO UPDATE SET "
                    "expires_at = excluded.expires_at",
                    (source_db_id, message_id, expiry, now),
                )
            else:
                connection.execute(
                    "DELETE FROM pins WHERE source_id = ? AND message_id = ?",
                    (source_db_id, message_id),
                )
            self._record_feed_action(
                connection,
                {
                    "kind": "pin",
                    "source_id": source_id,
                    "message_id": message_id,
                    "before": before,
                    "after": after,
                },
            )
            return True

    def apply_feed_tag(
        self, source_id: str, message_id: int, tag_id: int, *, present: bool
    ) -> bool:
        with self._connection() as connection, connection:
            source_db_id = self._post_source_key(connection, source_id, message_id)
            if source_db_id is None:
                raise ValueError("The selected post does not exist.")
            if not self._tag_exists(connection, tag_id):
                raise ValueError("The selected tag does not exist.")
            before = self._feed_tag_state(connection, source_db_id, message_id, tag_id)
            after = dict(before)
            after["manual"] = bool(present)
            if present:
                after["suppressed"] = False
            if before == after:
                return False
            self._set_feed_tag_state(
                connection, source_db_id, message_id, tag_id, after
            )
            self._record_feed_action(
                connection,
                {
                    "kind": "tag",
                    "source_id": source_id,
                    "message_id": message_id,
                    "tag_id": tag_id,
                    "before": before,
                    "after": after,
                },
            )
            return True

    def remove_feed_tag(self, source_id: str, message_id: int, tag_id: int) -> bool:
        with self._connection() as connection, connection:
            source_db_id = self._post_source_key(connection, source_id, message_id)
            if source_db_id is None:
                raise ValueError("The selected post does not exist.")
            if not self._tag_exists(connection, tag_id):
                raise ValueError("The selected tag does not exist.")
            before = self._feed_tag_state(connection, source_db_id, message_id, tag_id)
            automatic = self._feed_tag_has_automatic_origin(
                connection, source_db_id, message_id, tag_id
            )
            after = {"manual": False, "suppressed": automatic}
            if before == after:
                return False
            self._set_feed_tag_state(
                connection, source_db_id, message_id, tag_id, after
            )
            self._record_feed_action(
                connection,
                {
                    "kind": "tag",
                    "source_id": source_id,
                    "message_id": message_id,
                    "tag_id": tag_id,
                    "before": before,
                    "after": after,
                },
            )
            return True

    def set_feed_tag_suppressed(
        self, source_id: str, message_id: int, tag_id: int, suppressed: bool
    ) -> None:
        with self._connection() as connection, connection:
            source_db_id = self._post_source_key(connection, source_id, message_id)
            if source_db_id is None:
                raise ValueError("The selected post does not exist.")
            if not self._tag_exists(connection, tag_id):
                raise ValueError("The selected tag does not exist.")
            state = self._feed_tag_state(connection, source_db_id, message_id, tag_id)
            state["suppressed"] = bool(suppressed)
            self._set_feed_tag_state(
                connection, source_db_id, message_id, tag_id, state
            )

    def undo_feed_action(self, *, limit_per_source: int = 500) -> str:
        return self._move_feed_history(undo=True, limit_per_source=limit_per_source)

    def redo_feed_action(self, *, limit_per_source: int = 500) -> str:
        return self._move_feed_history(undo=False, limit_per_source=limit_per_source)

    def create_collection(
        self, name: str, criteria: PostQuery, parent_id: int | None = None
    ) -> SavedCollection:
        normalized_name = name.strip()
        if not normalized_name or len(normalized_name) > 100:
            raise ValueError("The collection name is invalid.")
        criteria = validate_query(criteria)
        now = _utc_now()
        with self._connection() as connection, connection:
            if parent_id is not None:
                self._get_collection(connection, parent_id)
            cursor = connection.execute(
                "INSERT INTO saved_collections "
                "(name, criteria_json, parent_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    normalized_name,
                    _serialize_query(criteria),
                    parent_id,
                    now,
                    now,
                ),
            )
            collection_id = self._insert_id(cursor)
            return self._get_collection(connection, collection_id)

    def get_collection(self, collection_id: int) -> SavedCollection:
        with self._connection() as connection:
            return self._get_collection(connection, collection_id)

    def list_collections(self) -> list[SavedCollection]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, name, criteria_json, parent_id, created_at, refreshed_at "
                "FROM saved_collections ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        return [_saved_collection(row) for row in rows]

    def update_collection(
        self,
        collection_id: int,
        *,
        name: str | None = None,
        criteria: PostQuery | None = None,
        parent_id: int | None | object = ...,
    ) -> SavedCollection:
        with self._connection() as connection, connection:
            current = self._get_collection(connection, collection_id)
            selected_name = current.name if name is None else name.strip()
            if not selected_name or len(selected_name) > 100:
                raise ValueError("The collection name is invalid.")
            selected_criteria = (
                current.criteria if criteria is None else validate_query(criteria)
            )
            selected_parent = (
                current.parent_id if parent_id is ... else cast(int | None, parent_id)
            )
            self._validate_collection_parent(connection, collection_id, selected_parent)
            connection.execute(
                "UPDATE saved_collections SET name = ?, criteria_json = ?, "
                "parent_id = ?, updated_at = ? WHERE id = ?",
                (
                    selected_name,
                    _serialize_query(selected_criteria),
                    selected_parent,
                    _utc_now(),
                    collection_id,
                ),
            )
            return self._get_collection(connection, collection_id)

    def set_collection_parent(
        self, collection_id: int, parent_id: int | None
    ) -> SavedCollection:
        return self.update_collection(collection_id, parent_id=parent_id)

    def delete_collection(self, collection_id: int) -> None:
        with self._connection() as connection, connection:
            if connection.execute(
                "SELECT 1 FROM saved_collections WHERE parent_id = ? LIMIT 1",
                (collection_id,),
            ).fetchone():
                raise ValueError("A collection with children cannot be deleted.")
            cursor = connection.execute(
                "DELETE FROM saved_collections WHERE id = ?", (collection_id,)
            )
            if cursor.rowcount != 1:
                raise ValueError("The selected collection does not exist.")

    def refresh_collection(self, collection_id: int) -> None:
        collection = self.get_collection(collection_id)
        pairs: list[tuple[int, int]] = []
        with self._connection() as connection:
            source_ids = {
                str(telegram_id): int(source_db_id)
                for source_db_id, telegram_id in connection.execute(
                    "SELECT id, telegram_id FROM sources"
                ).fetchall()
            }
        cursor = None
        while True:
            page = self.query_posts(
                validate_query(replace(collection.criteria, limit=500, cursor=cursor)),
                collection_id=collection_id,
                apply_global_filters=True,
            )
            pairs.extend(
                (
                    source_ids[record.source_id],
                    record.post.message_id,
                )
                for record in page.items
            )
            if page.next_cursor is None:
                break
            cursor = page.next_cursor

        if collection.parent_id is not None:
            parent_pairs = self._current_collection_pairs(collection.parent_id)
            pairs = [pair for pair in pairs if pair in parent_pairs]

        now = _utc_now()
        with self._connection() as connection, connection:
            self._get_collection(connection, collection_id)
            connection.execute(
                "DELETE FROM saved_collection_items WHERE collection_id = ?",
                (collection_id,),
            )
            connection.executemany(
                "INSERT INTO saved_collection_items "
                "(collection_id, source_id, message_id) VALUES (?, ?, ?)",
                [
                    (collection_id, source_id, message_id)
                    for source_id, message_id in pairs
                ],
            )
            connection.execute(
                "UPDATE saved_collections SET refreshed_at = ?, updated_at = ? "
                "WHERE id = ?",
                (now, now, collection_id),
            )

    def query_collection(
        self, collection_id: int, query: PostQuery | None = None
    ) -> PostPage:
        self.get_collection(collection_id)
        return self.query_posts(
            query or PostQuery(),
            collection_id=collection_id,
            snapshot_only=True,
            apply_global_filters=False,
        )

    def set_collection_tag(
        self,
        collection_id: int,
        source_id: str,
        message_id: int,
        name: str,
        present: bool,
    ) -> None:
        key = normalize_tag_key(name)
        normalized_name = " ".join(name.split())
        with self._connection() as connection, connection:
            self._get_collection(connection, collection_id)
            post_id = self._post_source_key(connection, source_id, message_id)
            if post_id is None:
                raise ValueError("The selected post does not exist.")
            if present:
                connection.execute(
                    "INSERT OR IGNORE INTO collection_tags "
                    "(collection_id, name, key) VALUES (?, ?, ?)",
                    (collection_id, normalized_name, key),
                )
                tag_id_row = connection.execute(
                    "SELECT id FROM collection_tags "
                    "WHERE collection_id = ? AND key = ?",
                    (collection_id, key),
                ).fetchone()
                if tag_id_row is None:
                    raise sqlite3.DatabaseError("The collection tag is unavailable.")
                connection.execute(
                    "INSERT OR IGNORE INTO collection_tag_assignments "
                    "(collection_id, tag_id, source_id, message_id) "
                    "VALUES (?, ?, ?, ?)",
                    (collection_id, int(tag_id_row[0]), post_id, message_id),
                )
            else:
                connection.execute(
                    "DELETE FROM collection_tag_assignments "
                    "WHERE collection_id = ? AND source_id = ? AND message_id = ? "
                    "AND tag_id IN (SELECT id FROM collection_tags "
                    "WHERE collection_id = ? AND key = ?)",
                    (collection_id, post_id, message_id, collection_id, key),
                )

    def list_collection_tags(
        self, collection_id: int, source_id: str, message_id: int
    ) -> tuple[str, ...]:
        with self._connection() as connection:
            source_row = connection.execute(
                "SELECT id FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
            if source_row is None:
                return ()
            rows = connection.execute(
                "SELECT tags.name FROM collection_tag_assignments assignments "
                "JOIN collection_tags tags ON tags.id = assignments.tag_id "
                "WHERE assignments.collection_id = ? "
                "AND assignments.source_id = ? AND assignments.message_id = ? "
                "ORDER BY tags.key, tags.id",
                (collection_id, int(source_row[0]), message_id),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def set_pin(
        self,
        source_id: str,
        message_id: int,
        *,
        expires_at: str | None,
        limit_per_source: int,
        now: str | None = None,
    ) -> None:
        if not 1 <= limit_per_source <= 500:
            raise ValueError("The pin limit is invalid.")
        current_time = _normalize_utc_timestamp(now or _utc_now())
        expiry = (
            _normalize_utc_timestamp(expires_at) if expires_at is not None else None
        )
        with self._connection() as connection, connection:
            source_db_id = self._post_source_key(connection, source_id, message_id)
            if source_db_id is None:
                raise ValueError("The selected post does not exist.")
            active_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM pins WHERE source_id = ? "
                    "AND (expires_at IS NULL OR expires_at > ?) "
                    "AND message_id != ?",
                    (source_db_id, current_time, message_id),
                ).fetchone()[0]
            )
            requested_pin_is_active = expiry is None or expiry > current_time
            if requested_pin_is_active and active_count >= limit_per_source:
                raise ValueError("The pin limit for this source has been reached.")
            connection.execute(
                "INSERT INTO pins (source_id, message_id, expires_at, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT (source_id, message_id) DO UPDATE SET "
                "expires_at = excluded.expires_at",
                (source_db_id, message_id, expiry, current_time),
            )

    def remove_pin(self, source_id: str, message_id: int) -> None:
        with self._connection() as connection, connection:
            source = connection.execute(
                "SELECT id FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
            if source is not None:
                connection.execute(
                    "DELETE FROM pins WHERE source_id = ? AND message_id = ?",
                    (int(source[0]), message_id),
                )

    def list_pins(self, *, now: str | None = None) -> list[Pin]:
        current_time = _normalize_utc_timestamp(now or _utc_now())
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT sources.telegram_id, pins.message_id, pins.expires_at, "
                "pins.created_at FROM pins JOIN sources ON sources.id = pins.source_id "
                "WHERE pins.expires_at IS NULL OR pins.expires_at > ? "
                "ORDER BY sources.telegram_id, pins.message_id",
                (current_time,),
            ).fetchall()
        return [Pin(str(row[0]), int(row[1]), row[2], str(row[3])) for row in rows]

    def query_posts(
        self,
        query: PostQuery,
        *,
        collection_id: int | None = None,
        snapshot_only: bool = False,
        apply_global_filters: bool = True,
    ) -> PostPage:
        query = validate_query(query)
        if query.collection_tag_keys and collection_id is None:
            raise ValueError("Collection tags require a collection context.")
        if snapshot_only and collection_id is None:
            raise ValueError("A collection is required for snapshot filtering.")

        now = _utc_now()
        conditions: list[str] = []
        where_parameters: list[object] = []
        terms = parse_search_terms(query.text)
        if terms.active:
            matches: list[str] = []
            if terms.substrings:
                matches.append(
                    "posts.rowid IN (SELECT rowid FROM posts_trigram "
                    "WHERE posts_trigram MATCH ?)"
                )
                where_parameters.append(_fts_alternatives(terms.substrings))
            if terms.words:
                matches.append(
                    "posts.rowid IN (SELECT rowid FROM posts_fts "
                    "WHERE posts_fts MATCH ?)"
                )
                where_parameters.append(_fts_alternatives(terms.words))
            conditions.append(f"({' OR '.join(matches)})")
        if query.source_id is not None:
            conditions.append("sources.telegram_id = ?")
            where_parameters.append(query.source_id)
        if query.source_ids:
            placeholders = ", ".join("?" for _ in query.source_ids)
            conditions.append(f"sources.telegram_id IN ({placeholders})")
            where_parameters.extend(query.source_ids)
        if query.excluded_source_ids:
            placeholders = ", ".join("?" for _ in query.excluded_source_ids)
            conditions.append(f"sources.telegram_id NOT IN ({placeholders})")
            where_parameters.extend(query.excluded_source_ids)
        if query.published_from is not None:
            conditions.append("posts.published_at >= ?")
            where_parameters.append(query.published_from)
        if query.published_to is not None:
            conditions.append("posts.published_at <= ?")
            where_parameters.append(query.published_to)

        cte = ""
        membership_join = ""
        if snapshot_only:
            cte = (
                "WITH RECURSIVE collection_ancestors(id, parent_id) AS ("
                "SELECT id, parent_id FROM saved_collections WHERE id = ? "
                "UNION ALL SELECT parent.id, parent.parent_id "
                "FROM saved_collections parent "
                "JOIN collection_ancestors child ON child.parent_id = parent.id) "
            )
            membership_join = (
                " JOIN saved_collection_items snapshot_items "
                "ON snapshot_items.source_id = posts.source_id "
                "AND snapshot_items.message_id = posts.message_id "
                "AND snapshot_items.collection_id = ?"
            )
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM collection_ancestors ancestor "
                "WHERE ancestor.id != ? AND NOT EXISTS ("
                "SELECT 1 FROM saved_collection_items parent_item "
                "WHERE parent_item.collection_id = ancestor.id "
                "AND parent_item.source_id = posts.source_id "
                "AND parent_item.message_id = posts.message_id))"
            )
            where_parameters.append(collection_id)

        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = (
            f"{cte}SELECT posts.rowid, posts.source_id, sources.telegram_id, "
            "sources.title, posts.message_id, posts.text, posts.published_at, "
            "EXISTS (SELECT 1 FROM bookmarks "
            "WHERE bookmarks.source_id = posts.source_id "
            "AND bookmarks.message_id = posts.message_id), "
            "CASE WHEN pins.source_id IS NOT NULL AND "
            "(pins.expires_at IS NULL OR pins.expires_at > ?) "
            "THEN 1 ELSE 0 END, pins.expires_at "
            "FROM posts JOIN sources ON sources.id = posts.source_id "
            "LEFT JOIN pins ON pins.source_id = posts.source_id "
            "AND pins.message_id = posts.message_id"
            f"{membership_join}{where}"
        )
        parameters: list[object] = []
        if snapshot_only:
            parameters.append(collection_id)
        parameters.append(now)
        if snapshot_only:
            parameters.append(collection_id)
        parameters.extend(where_parameters)

        with self._connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()
            tag_rows = connection.execute(
                "SELECT id, name, key, color FROM tags ORDER BY key, id"
            ).fetchall()
            rule_rows = connection.execute(
                "SELECT tag_id, phrase FROM tag_rules WHERE enabled = 1"
            ).fetchall()
            filter_rows = connection.execute(
                "SELECT kind, phrase FROM filter_rules WHERE enabled = 1"
            ).fetchall()
            assignment_rows = connection.execute(
                "SELECT source_id, message_id, tag_id, origin, confidence "
                "FROM tag_assignments"
            ).fetchall()
            blocked_rows = connection.execute(
                "SELECT source_id, message_id, tag_id FROM tag_review_overrides "
                "WHERE blocked = 1"
            ).fetchall()
            hashtag_block_rows = connection.execute(
                "SELECT source_id, message_id, normalized_hashtag FROM hashtag_blocks"
            ).fetchall()
            suppression_rows = connection.execute(
                "SELECT source_id, message_id, tag_id FROM feed_tag_suppressions"
            ).fetchall()
            collection_tag_rows = (
                connection.execute(
                    "SELECT assignments.source_id, assignments.message_id, tags.name, "
                    "tags.key FROM collection_tag_assignments assignments "
                    "JOIN collection_tags tags ON tags.id = assignments.tag_id "
                    "WHERE assignments.collection_id = ?",
                    (collection_id,),
                ).fetchall()
                if collection_id is not None
                else []
            )
        tags = {row[0]: Tag(row[0], row[1], row[2], row[3]) for row in tag_rows}
        automatic_rules: dict[int, list[str]] = {}
        for tag_id, phrase in rule_rows:
            automatic_rules.setdefault(tag_id, []).append(phrase.casefold())
        stored_assignments: dict[tuple[int, int], list[TagAssignment]] = {}
        blocked = {
            (int(source_db_id), int(message_id), int(tag_id))
            for source_db_id, message_id, tag_id in blocked_rows
        }
        suppressed = {
            (int(source_db_id), int(message_id), int(tag_id))
            for source_db_id, message_id, tag_id in suppression_rows
        }
        blocked_hashtags: dict[tuple[int, int], list[str]] = {}
        for source_db_id, message_id, normalized_hashtag in hashtag_block_rows:
            blocked_hashtags.setdefault(
                (int(source_db_id), int(message_id)), []
            ).append(str(normalized_hashtag))
        collection_tags: dict[tuple[int, int], list[tuple[str, str]]] = {}
        for source_db_id, message_id, name, key in collection_tag_rows:
            collection_tags.setdefault((int(source_db_id), int(message_id)), []).append(
                (str(key), str(name))
            )
        for source_db_id, message_id, tag_id, origin, confidence in assignment_rows:
            source_key = int(source_db_id)
            post_key = int(message_id)
            tag_key = int(tag_id)
            if (
                origin == TagOrigin.CONTEXT.value
                and (
                    source_key,
                    post_key,
                    tag_key,
                )
                in blocked
            ):
                continue
            stored_assignments.setdefault((source_key, post_key), []).append(
                TagAssignment(
                    str(source_db_id),
                    post_key,
                    tag_key,
                    TagOrigin(origin),
                    float(confidence) if confidence is not None else None,
                )
            )
        include_phrases = (
            [phrase.casefold() for kind, phrase in filter_rows if kind == "include"]
            if apply_global_filters
            else []
        )
        exclude_phrases = (
            [phrase.casefold() for kind, phrase in filter_rows if kind == "exclude"]
            if apply_global_filters
            else []
        )
        records: list[PostRecord] = []
        for row in rows:
            (
                _,
                source_db_id,
                telegram_id,
                title,
                message_id,
                text,
                published,
                marked,
                pinned,
                pin_expiration,
            ) = row
            folded_text = text.casefold()
            if include_phrases and not any(
                phrase in folded_text for phrase in include_phrases
            ):
                continue
            if any(phrase in folded_text for phrase in exclude_phrases):
                continue
            automatic_ids = {
                tag_id
                for tag_id, phrases in automatic_rules.items()
                if any(phrase in folded_text for phrase in phrases)
            }
            assignments = list(stored_assignments.get((source_db_id, message_id), ()))
            assignments.extend(
                TagAssignment(
                    telegram_id,
                    message_id,
                    tag_id,
                    TagOrigin.RULE,
                )
                for tag_id in automatic_ids
            )
            effective_tags = [
                tag
                for tag in merge_effective_tags(assignments)
                if (int(source_db_id), int(message_id), tag.tag_id) not in suppressed
            ]
            matched_ids = {tag.tag_id for tag in effective_tags}
            manual_ids = {
                assignment.tag_id
                for assignment in assignments
                if assignment.origin is TagOrigin.MANUAL
                and assignment.tag_id in matched_ids
            }
            record_tags = tuple(tags[tag_id] for tag_id in sorted(matched_ids))
            if query.tag_keys and not any(
                tag.key in query.tag_keys for tag in record_tags
            ):
                continue
            if query.excluded_tag_keys and any(
                tag.key in query.excluded_tag_keys for tag in record_tags
            ):
                continue
            if query.tag_count is not None and not _matches_tag_count(
                len(record_tags), query.tag_count
            ):
                continue
            if query.collection_tag_keys:
                assigned_collection_tags = collection_tags.get(
                    (int(source_db_id), int(message_id)), []
                )
                if not any(
                    key in query.collection_tag_keys
                    for key, _ in assigned_collection_tags
                ):
                    continue
            if (
                query.bookmark_state == "bookmarked" or query.bookmarked_only
            ) and not marked:
                continue
            if query.bookmark_state == "not_bookmarked" and marked:
                continue
            active_pin = bool(pinned)
            if query.pin_state == "pinned" and not active_pin:
                continue
            if query.pin_state == "not_pinned" and active_pin:
                continue
            records.append(
                PostRecord(
                    telegram_id,
                    title or "",
                    Post(message_id, text, published),
                    record_tags,
                    frozenset(manual_ids),
                    bool(marked),
                    tuple(effective_tags),
                    tuple(sorted(blocked_hashtags.get((source_db_id, message_id), ()))),
                    active_pin,
                    tuple(
                        name
                        for _, name in sorted(
                            collection_tags.get(
                                (int(source_db_id), int(message_id)), []
                            )
                        )
                    ),
                    SystemSourceTag(telegram_id, title or ""),
                )
            )
        records.sort(key=lambda record: (record.source_id, record.post.message_id))
        records.sort(key=lambda record: record.post.published_at, reverse=True)
        offset = decode_cursor(query.cursor)
        end = offset + query.limit
        return PostPage(
            records[offset:end],
            encode_cursor(end) if end < len(records) else None,
        )

    def list_tagging_posts(self, source_id: str) -> list[TaggingPost]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT sources.id, sources.telegram_id, posts.message_id, posts.text "
                "FROM posts JOIN sources ON sources.id = posts.source_id "
                "WHERE sources.telegram_id = ? "
                "ORDER BY posts.published_at, posts.message_id",
                (source_id,),
            ).fetchall()
            counts = self._effective_tag_counts(
                connection,
                [(int(row[0]), int(row[2]), str(row[3])) for row in rows],
            )
        if not rows:
            raise ValueError("The selected source has no stored posts.")
        return [
            TaggingPost(
                str(row[1]),
                int(row[2]),
                str(row[3]),
                counts.get((int(row[0]), int(row[2])), 0),
            )
            for row in rows
        ]

    def process_saved_hashtags_for_source(self, source_id: str) -> tuple[int, int]:
        try:
            with self._connection() as connection, connection:
                source = connection.execute(
                    "SELECT id FROM sources WHERE telegram_id = ?", (source_id,)
                ).fetchone()
                if source is None:
                    raise HashtagProcessingFailure("source_unavailable")
                source_db_id = int(source[0])
                posts = connection.execute(
                    "SELECT message_id, text FROM posts "
                    "WHERE source_id = ? ORDER BY message_id",
                    (source_db_id,),
                ).fetchall()
                new_tags = 0
                new_assignments = 0
                for message_id, text in posts:
                    created_tags, created_assignments = self._apply_hashtags_to_post(
                        connection,
                        source_db_id,
                        int(message_id),
                        str(text),
                    )
                    new_tags += created_tags
                    new_assignments += created_assignments
                return new_tags, new_assignments
        except sqlite3.Error:
            raise HashtagProcessingFailure("storage_error") from None

    def list_tag_profiles(self, source_id: str) -> list[TagProfile]:
        with self._connection() as connection:
            source = connection.execute(
                "SELECT id FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
            if source is None:
                raise ValueError("The selected source does not exist.")
            source_db_id = int(source[0])
            tags = connection.execute(
                "SELECT id, name FROM tags WHERE hidden = 0 ORDER BY key, id"
            ).fetchall()
            aliases = connection.execute(
                "SELECT tag_id, name FROM tag_aliases ORDER BY tag_id, id"
            ).fetchall()
            phrases = connection.execute(
                "SELECT tag_id, phrase FROM tag_rules "
                "WHERE enabled = 1 ORDER BY tag_id, id"
            ).fetchall()
            examples = connection.execute(
                "SELECT assignments.tag_id, posts.text "
                "FROM tag_assignments AS assignments "
                "JOIN posts ON posts.source_id = assignments.source_id "
                "AND posts.message_id = assignments.message_id "
                "WHERE assignments.source_id = ? "
                "ORDER BY assignments.tag_id, assignments.created_at",
                (source_db_id,),
            ).fetchall()
        tag_aliases: dict[int, list[str]] = {}
        for tag_id, name in aliases:
            tag_aliases.setdefault(int(tag_id), []).append(str(name))
        tag_phrases: dict[int, list[str]] = {}
        for tag_id, phrase in phrases:
            tag_phrases.setdefault(int(tag_id), []).append(str(phrase))
        tag_examples: dict[int, list[str]] = {}
        for tag_id, text in examples:
            tag_examples.setdefault(int(tag_id), []).append(str(text))
        return [
            TagProfile(
                int(tag_id),
                str(name),
                tuple(tag_aliases.get(int(tag_id), (str(name),))),
                tuple(tag_phrases.get(int(tag_id), ())),
                tuple(tag_examples.get(int(tag_id), ())),
            )
            for tag_id, name in tags
        ]

    def list_tag_blocks(self, source_id: str) -> frozenset[tuple[str, int, int]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT overrides.message_id, overrides.tag_id "
                "FROM tag_review_overrides AS overrides "
                "JOIN sources ON sources.id = overrides.source_id "
                "WHERE sources.telegram_id = ? AND overrides.blocked = 1",
                (source_id,),
            ).fetchall()
        return frozenset((source_id, int(row[0]), int(row[1])) for row in rows)

    def list_dictionary_tag_blocks(
        self, source_id: str
    ) -> frozenset[tuple[str, int, int]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT blocked.message_id, blocked.tag_id "
                "FROM tag_review_overrides AS blocked "
                "JOIN sources ON sources.id = blocked.source_id "
                "WHERE sources.telegram_id = ? AND blocked.blocked = 1 "
                "UNION "
                "SELECT suppressed.message_id, suppressed.tag_id "
                "FROM feed_tag_suppressions AS suppressed "
                "JOIN sources ON sources.id = suppressed.source_id "
                "WHERE sources.telegram_id = ?",
                (source_id, source_id),
            ).fetchall()
        return frozenset((source_id, int(row[0]), int(row[1])) for row in rows)

    def save_tagging_analysis(
        self,
        source_id: str,
        engine_version: str,
        minimum_confidence: float,
        suggestions: list[TagSuggestionCandidate] | None,
        assignments: list[TagAssignment] | None,
        minimum_suggestion_coverage: float = 0.05,
        assignment_scope: Literal["untagged", "lt2", "lt3", "all"] = "all",
    ) -> TaggingRun:
        if suggestions is None and assignments is None:
            raise ValueError("Select at least one tagging analysis.")
        if assignment_scope not in {"untagged", "lt2", "lt3", "all"}:
            raise ValueError("The assignment scope is invalid.")
        if suggestions is None:
            analysis_target: Literal["combined", "suggestions", "assignments"] = (
                "assignments"
            )
        elif assignments is None:
            analysis_target = "suggestions"
        else:
            analysis_target = "combined"
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        suggestion_count = len(suggestions) if suggestions is not None else 0
        assignment_count = len(assignments) if assignments is not None else 0
        with self._connection() as connection, connection:
            source = connection.execute(
                "SELECT id FROM sources WHERE telegram_id = ?", (source_id,)
            ).fetchone()
            if source is None:
                raise ValueError("The selected source does not exist.")
            source_db_id = int(source[0])
            cursor = connection.execute(
                "INSERT INTO tagging_runs "
                "(source_id, engine_version, minimum_confidence, "
                "minimum_suggestion_coverage, assignment_scope, "
                "suggestions_count, assignments_count, analysis_target, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_db_id,
                    engine_version,
                    minimum_confidence,
                    minimum_suggestion_coverage,
                    assignment_scope,
                    suggestion_count,
                    assignment_count,
                    analysis_target,
                    now,
                ),
            )
            run_id = self._insert_id(cursor)
            if suggestions is not None:
                candidate_keys = {suggestion.key for suggestion in suggestions}
                if candidate_keys:
                    placeholders = ", ".join("?" for _ in candidate_keys)
                    parameters: tuple[object, ...] = (
                        source_db_id,
                        *sorted(candidate_keys),
                    )
                    connection.execute(
                        "DELETE FROM tag_suggestions "
                        "WHERE source_id = ? AND status = 'pending' "
                        "AND origin = 'local' AND stale = 0 "
                        f"AND key NOT IN ({placeholders}) "
                        "AND NOT EXISTS (SELECT 1 FROM tag_evidence_reviews "
                        "WHERE tag_evidence_reviews.suggestion_id = "
                        "tag_suggestions.id)",
                        parameters,
                    )
                    connection.execute(
                        "UPDATE tag_suggestions SET stale = 1 "
                        "WHERE source_id = ? AND status = 'pending' "
                        "AND origin = 'local' AND stale = 0 "
                        f"AND key NOT IN ({placeholders}) "
                        "AND EXISTS (SELECT 1 FROM tag_evidence_reviews "
                        "WHERE tag_evidence_reviews.suggestion_id = "
                        "tag_suggestions.id)",
                        parameters,
                    )
                else:
                    connection.execute(
                        "DELETE FROM tag_suggestions "
                        "WHERE source_id = ? AND status = 'pending' "
                        "AND origin = 'local' "
                        "AND NOT EXISTS (SELECT 1 FROM tag_evidence_reviews "
                        "WHERE tag_evidence_reviews.suggestion_id = "
                        "tag_suggestions.id)",
                        (source_db_id,),
                    )
                    connection.execute(
                        "UPDATE tag_suggestions SET stale = 1 "
                        "WHERE source_id = ? AND status = 'pending' "
                        "AND origin = 'local' "
                        "AND EXISTS (SELECT 1 FROM tag_evidence_reviews "
                        "WHERE tag_evidence_reviews.suggestion_id = "
                        "tag_suggestions.id)",
                        (source_db_id,),
                    )
                for suggestion in suggestions:
                    evidence: list[tuple[str, int]] = []
                    evidence_spans: list[tuple[int, int, int, int]] = []
                    evidence_complete = bool(suggestion.evidence)
                    candidate_spans: dict[tuple[str, int], list[tuple[int, int]]] = {}
                    for (
                        evidence_source_id,
                        message_id,
                        fragment_start,
                        fragment_end,
                    ) in suggestion.evidence_spans:
                        candidate_spans.setdefault(
                            (evidence_source_id, message_id), []
                        ).append((fragment_start, fragment_end))
                    for evidence_source_id, message_id in suggestion.evidence:
                        evidence_source_key = self._post_source_key(
                            connection, evidence_source_id, message_id
                        )
                        if evidence_source_key is None:
                            evidence_complete = False
                            continue
                        post = connection.execute(
                            "SELECT text FROM posts "
                            "WHERE source_id = ? AND message_id = ?",
                            (evidence_source_key, message_id),
                        ).fetchone()
                        if post is None:
                            evidence_complete = False
                            continue
                        text = str(post[0])
                        spans = tuple(
                            (start, end)
                            for start, end in candidate_spans.get(
                                (evidence_source_id, message_id), []
                            )
                            if 0 <= start < end <= len(text) and text[start:end].strip()
                        )
                        if not spans:
                            spans = _literal_spans(
                                text, suggestion.key, case_sensitive=False
                            )
                        if not spans:
                            evidence_complete = False
                        evidence.append((evidence_source_id, message_id))
                        evidence_spans.extend(
                            (
                                evidence_source_key,
                                message_id,
                                start,
                                end,
                            )
                            for start, end in spans
                        )
                    connection.execute(
                        "INSERT INTO tag_suggestions "
                        "(source_id, run_id, name, key, score, occurrences, "
                        "evidence, evidence_complete, origin, stale, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'local', 0, ?) "
                        "ON CONFLICT (source_id, key) DO UPDATE SET "
                        "run_id = excluded.run_id, score = excluded.score, "
                        "occurrences = excluded.occurrences, "
                        "evidence = excluded.evidence, "
                        "evidence_complete = excluded.evidence_complete, "
                        "stale = 0 "
                        "WHERE tag_suggestions.status = 'pending' "
                        "AND tag_suggestions.origin = 'local'",
                        (
                            source_db_id,
                            run_id,
                            suggestion.name,
                            suggestion.key,
                            suggestion.score,
                            suggestion.occurrences,
                            json.dumps(evidence, ensure_ascii=False),
                            int(evidence_complete),
                            now,
                        ),
                    )
                    suggestion_row = connection.execute(
                        "SELECT id FROM tag_suggestions "
                        "WHERE source_id = ? AND key = ? AND origin = 'local'",
                        (source_db_id, suggestion.key),
                    ).fetchone()
                    if suggestion_row is None:
                        raise sqlite3.DatabaseError(
                            "Could not read the saved tag suggestion."
                        )
                    suggestion_id = int(suggestion_row[0])
                    connection.execute(
                        "DELETE FROM tag_suggestion_evidence_spans "
                        "WHERE suggestion_id = ?",
                        (suggestion_id,),
                    )
                    connection.executemany(
                        "INSERT INTO tag_suggestion_evidence_spans "
                        "(suggestion_id, source_id, message_id, fragment_start, "
                        "fragment_end) VALUES (?, ?, ?, ?, ?)",
                        [
                            (suggestion_id, *evidence_span)
                            for evidence_span in evidence_spans
                        ],
                    )
            if assignments is not None:
                for assignment in assignments:
                    connection.execute(
                        "INSERT OR IGNORE INTO tag_assignment_previews "
                        "(run_id, source_id, message_id, tag_id, confidence) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            run_id,
                            source_db_id,
                            assignment.message_id,
                            assignment.tag_id,
                            assignment.confidence,
                        ),
                    )
        return TaggingRun(
            run_id,
            source_id,
            engine_version,
            minimum_confidence,
            minimum_suggestion_coverage,
            suggestion_count,
            assignment_count,
            "preview",
            now,
            analysis_target=analysis_target,
            assignment_scope=assignment_scope,
        )

    def list_tag_suggestions(
        self,
        source_id: str | None = None,
        status: str | None = "pending",
        engine_version: str | None = None,
    ) -> list[TagSuggestion]:
        if status is not None and status not in {
            "pending",
            "approved",
            "merged",
            "rejected",
        }:
            raise ValueError("The suggestion status is invalid.")
        conditions: list[str] = []
        parameters: list[object] = []
        if source_id is not None:
            conditions.append("sources.telegram_id = ?")
            parameters.append(source_id)
        if status is not None:
            conditions.append("tag_suggestions.status = ?")
            parameters.append(status)
        if engine_version is not None:
            conditions.append("tagging_runs.engine_version = ?")
            parameters.append(engine_version)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT tag_suggestions.id, sources.telegram_id, "
                "tag_suggestions.name, tag_suggestions.key, tag_suggestions.score, "
                "tag_suggestions.occurrences, tag_suggestions.evidence, "
                "tag_suggestions.status, tag_suggestions.tag_id, "
                "tag_suggestions.evidence_complete, tag_suggestions.origin, "
                "tag_suggestions.stale, tag_suggestions.definition, "
                "tag_suggestions.aliases_json, tag_suggestions.groups_json "
                "FROM tag_suggestions LEFT JOIN sources "
                "ON sources.id = tag_suggestions.source_id"
                " LEFT JOIN tagging_runs ON tagging_runs.id = tag_suggestions.run_id"
                f"{where} ORDER BY tag_suggestions.score DESC, tag_suggestions.id",
                parameters,
            ).fetchall()
        return [
            TagSuggestion(
                int(row[0]),
                str(row[1]) if row[1] is not None else None,
                str(row[2]),
                str(row[3]),
                float(row[4]),
                int(row[5]),
                self._decode_evidence(row[6]),
                cast(Literal["pending", "approved", "merged", "rejected"], row[7]),
                int(row[8]) if row[8] is not None else None,
                bool(row[9]),
                cast(Literal["local", "imported"], row[10]),
                bool(row[11]),
                str(row[12]),
                tuple(str(value) for value in json.loads(str(row[13]))),
                tuple(str(value) for value in json.loads(str(row[14]))),
            )
            for row in rows
        ]

    def create_imported_tag_suggestions(self, items: tuple[TagImportItem, ...]) -> int:
        self._validate_tag_import_items(items)
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            validated_examples = self._validated_tag_import_examples(connection, items)
            inserted = 0
            for item, examples in zip(items, validated_examples, strict=True):
                key = normalize_tag_key(item.name)
                occurrences = sum(len(spans) for _, _, spans in examples)
                try:
                    cursor = connection.execute(
                        "INSERT INTO tag_suggestions "
                        "(source_id, run_id, name, key, score, occurrences, evidence, "
                        "evidence_complete, origin, definition, aliases_json, "
                        "groups_json, created_at) "
                        "VALUES (NULL, NULL, ?, ?, 0, ?, '[]', ?, 'imported', "
                        "?, ?, ?, ?)",
                        (
                            item.name,
                            key,
                            occurrences,
                            int(bool(examples)),
                            item.definition,
                            json.dumps(item.aliases, ensure_ascii=False),
                            json.dumps(item.groups, ensure_ascii=False),
                            now,
                        ),
                    )
                except sqlite3.IntegrityError:
                    raise ValueError(
                        "A matching imported suggestion already exists."
                    ) from None
                suggestion_id = self._insert_id(cursor)
                for source_db_id, message_id, spans in examples:
                    connection.executemany(
                        "INSERT INTO tag_suggestion_examples "
                        "(suggestion_id, source_id, message_id, fragment_start, "
                        "fragment_end) VALUES (?, ?, ?, ?, ?)",
                        [
                            (
                                suggestion_id,
                                source_db_id,
                                message_id,
                                start,
                                end,
                            )
                            for start, end in spans
                        ],
                    )
                inserted += 1
            return inserted

    def validate_tag_import(self, items: tuple[TagImportItem, ...]) -> None:
        self._validate_tag_import_items(items)
        with self._connection() as connection:
            self._validated_tag_import_examples(connection, items)

    def get_tag_evidence(
        self, suggestion_id: int, page: int = 1, page_size: int = 50
    ) -> TagEvidencePage:
        if suggestion_id < 1 or page < 1 or page_size != 50:
            raise ValueError("The evidence page is invalid.")
        with self._connection() as connection:
            suggestion = connection.execute(
                "SELECT source_id, key, evidence, evidence_complete, origin, "
                "occurrences FROM tag_suggestions WHERE id = ?",
                (suggestion_id,),
            ).fetchone()
            if suggestion is None:
                raise ValueError("The selected tag suggestion does not exist.")
            if suggestion[4] == "imported":
                pair_rows = connection.execute(
                    "SELECT DISTINCT tag_suggestion_examples.source_id, "
                    "sources.telegram_id, tag_suggestion_examples.message_id "
                    "FROM tag_suggestion_examples JOIN sources "
                    "ON sources.id = tag_suggestion_examples.source_id "
                    "WHERE suggestion_id = ? "
                    "ORDER BY sources.telegram_id, message_id",
                    (suggestion_id,),
                ).fetchall()
            else:
                pair_rows = []
                for item_source, message_id in self._decode_evidence(suggestion[2]):
                    post_source = self._post_source_key(
                        connection, item_source, message_id
                    )
                    source = connection.execute(
                        "SELECT telegram_id FROM sources WHERE id = ?",
                        (post_source,),
                    ).fetchone()
                    if post_source is not None and source is not None:
                        pair_rows.append((post_source, str(source[0]), message_id))
            pairs = sorted(
                {(int(row[0]), str(row[1]), int(row[2])) for row in pair_rows},
                key=lambda item: (item[1], item[2]),
            )
            total_posts = len(pairs)
            page_count = max(1, (total_posts + page_size - 1) // page_size)
            if page > page_count:
                raise ValueError("The evidence page is unavailable.")
            selected = pairs[(page - 1) * page_size : page * page_size]
            result: list[TagEvidenceItem] = []
            for source_db_id, source_id, message_id in selected:
                post = connection.execute(
                    "SELECT sources.title, posts.text FROM posts "
                    "JOIN sources ON sources.id = posts.source_id "
                    "WHERE posts.source_id = ? AND posts.message_id = ?",
                    (source_db_id, message_id),
                ).fetchone()
                if post is None:
                    continue
                if suggestion[4] == "imported":
                    span_rows = connection.execute(
                        "SELECT fragment_start, fragment_end "
                        "FROM tag_suggestion_examples "
                        "WHERE suggestion_id = ? AND source_id = ? "
                        "AND message_id = ? ORDER BY fragment_start",
                        (suggestion_id, source_db_id, message_id),
                    ).fetchall()
                else:
                    span_rows = connection.execute(
                        "SELECT fragment_start, fragment_end "
                        "FROM tag_suggestion_evidence_spans "
                        "WHERE suggestion_id = ? AND source_id = ? "
                        "AND message_id = ? ORDER BY fragment_start",
                        (suggestion_id, source_db_id, message_id),
                    ).fetchall()
                spans = tuple((int(row[0]), int(row[1])) for row in span_rows)
                if not spans and suggestion[3] and suggestion[4] != "imported":
                    spans = _literal_spans(
                        str(post[1]), str(suggestion[1]), case_sensitive=False
                    )
                review = connection.execute(
                    "SELECT state FROM tag_evidence_reviews "
                    "WHERE suggestion_id = ? AND source_id = ? AND message_id = ?",
                    (suggestion_id, source_db_id, message_id),
                ).fetchone()
                result.append(
                    TagEvidenceItem(
                        source_id,
                        str(post[0] or ""),
                        message_id,
                        str(post[1]),
                        spans,
                        cast(
                            Literal["correct", "incorrect"] | None,
                            str(review[0]) if review is not None else None,
                        ),
                    )
                )
        return TagEvidencePage(
            tuple(result),
            page,
            page_count,
            total_posts,
            int(suggestion[5]),
            bool(suggestion[3]),
        )

    def review_tag_evidence(
        self,
        suggestion_id: int,
        page: int,
        evidence_ids: list[tuple[str, int]],
        decision: str,
    ) -> int:
        if suggestion_id < 1 or page < 1:
            raise ValueError("The evidence review request is invalid.")
        if decision not in {"correct", "incorrect"}:
            raise ValueError("The evidence review decision is invalid.")
        selected_ids = list(dict.fromkeys(evidence_ids))
        if not selected_ids or len(selected_ids) > 50:
            raise ValueError("Select evidence from the current page.")
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            suggestion = connection.execute(
                "SELECT source_id, evidence, origin, tag_id "
                "FROM tag_suggestions WHERE id = ?",
                (suggestion_id,),
            ).fetchone()
            if suggestion is None:
                raise ValueError("The selected tag suggestion does not exist.")
            evidence_page = self.get_tag_evidence(suggestion_id, page)
            page_ids = {
                (item.source_id, item.message_id) for item in evidence_page.items
            }
            if not set(selected_ids).issubset(page_ids):
                raise ValueError("Review selection is outside the current page.")
            for source_text, message_id in selected_ids:
                source = connection.execute(
                    "SELECT id FROM sources WHERE telegram_id = ?", (source_text,)
                ).fetchone()
                if source is None:
                    raise ValueError("The selected evidence is unavailable.")
                source_db_id = int(source[0])
                connection.execute(
                    "INSERT INTO tag_evidence_reviews "
                    "(suggestion_id, source_id, message_id, state, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (suggestion_id, source_id, message_id) "
                    "DO UPDATE SET state = excluded.state, "
                    "updated_at = excluded.updated_at",
                    (
                        suggestion_id,
                        source_db_id,
                        message_id,
                        decision,
                        now,
                    ),
                )
                if decision == "correct" and suggestion[3] is not None:
                    spans_table = (
                        "tag_suggestion_examples"
                        if suggestion[2] == "imported"
                        else "tag_suggestion_evidence_spans"
                    )
                    connection.execute(
                        "INSERT OR IGNORE INTO tag_examples "
                        "(tag_id, source_id, message_id, fragment_start, "
                        "fragment_end, created_at) "
                        "SELECT ?, source_id, message_id, fragment_start, "
                        f"fragment_end, ? FROM {spans_table} "
                        "WHERE suggestion_id = ? AND source_id = ? AND message_id = ?",
                        (
                            int(suggestion[3]),
                            now,
                            suggestion_id,
                            source_db_id,
                            message_id,
                        ),
                    )
            return len(selected_ids)

    def list_tagging_runs(self, source_id: str | None = None) -> list[TaggingRun]:
        parameters: tuple[object, ...] = ()
        where = ""
        if source_id is not None:
            where = " WHERE sources.telegram_id = ?"
            parameters = (source_id,)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT tagging_runs.id, sources.telegram_id, "
                "tagging_runs.engine_version, tagging_runs.minimum_confidence, "
                "tagging_runs.minimum_suggestion_coverage, "
                "tagging_runs.suggestions_count, tagging_runs.assignments_count, "
                "tagging_runs.status, tagging_runs.created_at, "
                "tagging_runs.applied_at, tagging_runs.analysis_target, "
                "tagging_runs.assignment_scope "
                "FROM tagging_runs JOIN sources ON sources.id = tagging_runs.source_id"
                f"{where} ORDER BY tagging_runs.created_at DESC, tagging_runs.id DESC",
                parameters,
            ).fetchall()
        return [
            TaggingRun(
                int(row[0]),
                str(row[1]),
                str(row[2]),
                float(row[3]),
                float(row[4]),
                int(row[5]),
                int(row[6]),
                cast(Literal["preview", "applied"], row[7]),
                str(row[8]),
                str(row[9]) if row[9] is not None else None,
                cast(Literal["combined", "suggestions", "assignments"], row[10]),
                cast(Literal["untagged", "lt2", "lt3", "all"], row[11]),
            )
            for row in rows
        ]

    def list_tag_previews(self, run_id: int) -> list[TagPreview]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT preview.run_id, sources.telegram_id, preview.message_id, "
                "tags.id, tags.name, tags.key, tags.color, preview.confidence, "
                "preview.applied_at "
                "FROM tag_assignment_previews AS preview "
                "JOIN sources ON sources.id = preview.source_id "
                "JOIN tags ON tags.id = preview.tag_id "
                "WHERE preview.run_id = ? "
                "ORDER BY preview.confidence DESC, preview.message_id, tags.key",
                (run_id,),
            ).fetchall()
        return [
            TagPreview(
                int(row[0]),
                str(row[1]),
                int(row[2]),
                Tag(int(row[3]), str(row[4]), str(row[5]), row[6]),
                float(row[7]),
                row[8] is not None,
            )
            for row in rows
        ]

    def approve_tag_suggestion(
        self,
        suggestion_id: int,
        name: str,
        key: str,
        merge_tag_id: int | None,
    ) -> Tag:
        try:
            with self._connection() as connection, connection:
                return self._approve_tag_suggestion(
                    connection,
                    suggestion_id,
                    name,
                    key,
                    merge_tag_id,
                    None,
                )
        except sqlite3.IntegrityError:
            raise ValueError(
                "The tag or its aliases conflict with the catalog."
            ) from None

    def approve_tag_suggestions(self, suggestion_ids: list[int], color: str) -> int:
        unique_ids = list(dict.fromkeys(suggestion_ids))
        if not unique_ids:
            raise ValueError("At least one tag suggestion must be selected.")
        try:
            with self._connection() as connection, connection:
                for suggestion_id in unique_ids:
                    row = connection.execute(
                        "SELECT name, key FROM tag_suggestions "
                        "WHERE id = ? AND status = 'pending'",
                        (suggestion_id,),
                    ).fetchone()
                    if row is None:
                        raise ValueError(
                            "One or more selected tag suggestions are not pending."
                        )
                    self._approve_tag_suggestion(
                        connection,
                        suggestion_id,
                        str(row[0]),
                        str(row[1]),
                        None,
                        color,
                    )
                return len(unique_ids)
        except sqlite3.IntegrityError:
            raise ValueError(
                "The selected suggestions contain a catalog conflict."
            ) from None

    def _approve_tag_suggestion(
        self,
        connection: sqlite3.Connection,
        suggestion_id: int,
        name: str,
        key: str,
        merge_tag_id: int | None,
        color: str | None,
    ) -> Tag:
        suggestion = connection.execute(
            "SELECT name, key, status, origin, definition, aliases_json, "
            "groups_json FROM tag_suggestions WHERE id = ?",
            (suggestion_id,),
        ).fetchone()
        if suggestion is None or suggestion[2] != "pending":
            raise ValueError("The selected tag suggestion is not pending.")
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        target_id = merge_tag_id
        if target_id is None:
            existing = connection.execute(
                "SELECT tags.id, tags.name, tags.key, tags.color "
                "FROM tags LEFT JOIN tag_aliases ON tag_aliases.tag_id = tags.id "
                "WHERE tags.key = ? OR tag_aliases.key = ? LIMIT 1",
                (key, key),
            ).fetchone()
            if existing is not None:
                raise ValueError(
                    "The selected name already exists; choose an explicit merge."
                )
            cursor = connection.execute(
                "INSERT INTO tags (name, key, color, updated_at) VALUES (?, ?, ?, ?)",
                (name, key, color, now),
            )
            target_id = self._insert_id(cursor)
        target = connection.execute(
            "SELECT name, key, color FROM tags WHERE id = ?", (target_id,)
        ).fetchone()
        if target is None:
            raise ValueError("The selected tag does not exist.")
        self._insert_tag_alias(
            connection, target_id, str(suggestion[0]), str(suggestion[1])
        )
        self._insert_tag_alias(connection, target_id, name, key)
        if merge_tag_id is None and suggestion[3] == "imported":
            connection.execute(
                "UPDATE tags SET definition = ?, updated_at = ? WHERE id = ?",
                (str(suggestion[4]), now, target_id),
            )
            for alias in json.loads(str(suggestion[5])):
                alias_name = str(alias)
                self._insert_tag_alias(
                    connection,
                    target_id,
                    alias_name,
                    normalize_tag_key(alias_name),
                )
            for group in json.loads(str(suggestion[6])):
                group_name = str(group)
                group_key = normalize_tag_key(group_name)
                connection.execute(
                    "INSERT INTO tag_groups (name, key) VALUES (?, ?) "
                    "ON CONFLICT (key) DO NOTHING",
                    (group_name, group_key),
                )
                group_row = connection.execute(
                    "SELECT id FROM tag_groups WHERE key = ?", (group_key,)
                ).fetchone()
                if group_row is None:
                    raise sqlite3.DatabaseError("Could not read the tag group.")
                connection.execute(
                    "INSERT OR IGNORE INTO tag_group_members (tag_id, group_id) "
                    "VALUES (?, ?)",
                    (target_id, int(group_row[0])),
                )
        connection.execute(
            "UPDATE tag_suggestions SET status = ?, tag_id = ?, "
            "resolved_at = ? WHERE id = ?",
            (
                "merged" if merge_tag_id is not None else "approved",
                target_id,
                now,
                suggestion_id,
            ),
        )
        example_table = (
            "tag_suggestion_examples"
            if suggestion[3] == "imported"
            else "tag_suggestion_evidence_spans"
        )
        connection.execute(
            "INSERT OR IGNORE INTO tag_examples "
            "(tag_id, source_id, message_id, fragment_start, fragment_end, created_at) "
            f"SELECT ?, spans.source_id, spans.message_id, spans.fragment_start, "
            f"spans.fragment_end, ? FROM {example_table} AS spans "
            "JOIN tag_evidence_reviews AS reviews "
            "ON reviews.suggestion_id = spans.suggestion_id "
            "AND reviews.source_id = spans.source_id "
            "AND reviews.message_id = spans.message_id "
            "WHERE spans.suggestion_id = ? AND reviews.state = 'correct'",
            (target_id, now, suggestion_id),
        )
        return Tag(target_id, str(target[0]), str(target[1]), target[2])

    def reject_tag_suggestion(self, suggestion_id: int) -> TagSuggestion:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE tag_suggestions SET status = 'rejected', resolved_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (now, suggestion_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("The selected tag suggestion is not pending.")
            row = connection.execute(
                "SELECT tag_suggestions.id, sources.telegram_id, "
                "tag_suggestions.name, tag_suggestions.key, tag_suggestions.score, "
                "tag_suggestions.occurrences, tag_suggestions.evidence, "
                "tag_suggestions.status, tag_suggestions.tag_id "
                "FROM tag_suggestions JOIN sources "
                "ON sources.id = tag_suggestions.source_id "
                "WHERE tag_suggestions.id = ?",
                (suggestion_id,),
            ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("Could not read the rejected suggestion.")
        return TagSuggestion(
            int(row[0]),
            str(row[1]),
            str(row[2]),
            str(row[3]),
            float(row[4]),
            int(row[5]),
            self._decode_evidence(row[6]),
            "rejected",
            int(row[8]) if row[8] is not None else None,
        )

    def reject_tag_suggestions(self, suggestion_ids: list[int]) -> int:
        unique_ids = list(dict.fromkeys(suggestion_ids))
        if not unique_ids:
            raise ValueError("At least one tag suggestion must be selected.")
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        placeholders = ", ".join("?" for _ in unique_ids)
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE tag_suggestions SET status = 'rejected', resolved_at = ? "
                f"WHERE id IN ({placeholders}) AND status = 'pending'",
                (now, *unique_ids),
            )
            if cursor.rowcount != len(unique_ids):
                raise ValueError(
                    "One or more selected tag suggestions are not pending."
                )
            return cursor.rowcount

    def apply_tagging_run(self, run_id: int) -> int:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            run = connection.execute(
                "SELECT analysis_target, assignment_scope "
                "FROM tagging_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            if run is None:
                raise ValueError("The selected tagging run does not exist.")
            if run[0] == "suggestions":
                raise ValueError("The selected run has no assignment preview.")
            scope = str(run[1])
            rows = connection.execute(
                "SELECT preview.source_id, preview.message_id, preview.tag_id, "
                "preview.confidence, posts.text, overrides.tag_id "
                "FROM tag_assignment_previews AS preview "
                "JOIN posts ON posts.source_id = preview.source_id "
                "AND posts.message_id = preview.message_id "
                "LEFT JOIN tag_review_overrides AS overrides "
                "ON overrides.source_id = preview.source_id "
                "AND overrides.message_id = preview.message_id "
                "AND overrides.tag_id = preview.tag_id "
                "AND overrides.blocked = 1 "
                "WHERE preview.run_id = ? AND preview.applied_at IS NULL",
                (run_id,),
            ).fetchall()
            counts = self._effective_tag_counts(
                connection,
                [
                    (int(source_db_id), int(message_id), str(text))
                    for source_db_id, message_id, _, _, text, _ in rows
                ],
            )
            post_scopes: dict[tuple[int, int], bool] = {}
            for source_db_id, message_id, _, _, _, _ in rows:
                post_key = (int(source_db_id), int(message_id))
                if post_key not in post_scopes:
                    post_scopes[post_key] = assignment_scope_matches(
                        counts.get(post_key, 0), scope
                    )
            if not all(post_scopes.values()):
                raise ValueError("The assignment preview no longer matches its scope.")
            applied = 0
            for source_db_id, message_id, tag_id, confidence, _, blocked_tag in rows:
                if blocked_tag is not None:
                    continue
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO tag_assignments "
                    "(source_id, message_id, tag_id, origin, confidence, run_id, "
                    "created_at) VALUES (?, ?, ?, 'context', ?, ?, ?)",
                    (
                        source_db_id,
                        message_id,
                        tag_id,
                        confidence,
                        run_id,
                        now,
                    ),
                )
                applied += cursor.rowcount
                connection.execute(
                    "UPDATE tag_assignment_previews SET applied_at = ? "
                    "WHERE run_id = ? AND source_id = ? AND message_id = ? "
                    "AND tag_id = ?",
                    (now, run_id, source_db_id, message_id, tag_id),
                )
            connection.execute(
                "UPDATE tagging_runs SET status = 'applied', applied_at = "
                "COALESCE(applied_at, ?) WHERE id = ?",
                (now, run_id),
            )
            return applied

    def set_context_tag_blocked(
        self, source_id: str, message_id: int, tag_id: int, blocked: bool
    ) -> None:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            post_id = self._post_source_key(connection, source_id, message_id)
            if post_id is None:
                raise ValueError("The selected post does not exist.")
            if blocked:
                connection.execute(
                    "INSERT INTO tag_review_overrides "
                    "(source_id, message_id, tag_id, blocked, created_at) "
                    "VALUES (?, ?, ?, 1, ?) "
                    "ON CONFLICT (source_id, message_id, tag_id) "
                    "DO UPDATE SET blocked = 1, created_at = excluded.created_at",
                    (post_id, message_id, tag_id, now),
                )
                connection.execute(
                    "DELETE FROM tag_assignments "
                    "WHERE source_id = ? AND message_id = ? AND tag_id = ? "
                    "AND origin = 'context'",
                    (post_id, message_id, tag_id),
                )
            else:
                connection.execute(
                    "DELETE FROM tag_review_overrides "
                    "WHERE source_id = ? AND message_id = ? AND tag_id = ?",
                    (post_id, message_id, tag_id),
                )

    def set_hashtag_blocked(
        self, source_id: str, message_id: int, tag_key: str, blocked: bool
    ) -> None:
        normalized_tag_key = normalize_tag_key(tag_key)
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            post = connection.execute(
                "SELECT posts.source_id, posts.text FROM posts "
                "JOIN sources ON sources.id = posts.source_id "
                "WHERE sources.telegram_id = ? AND posts.message_id = ?",
                (source_id, message_id),
            ).fetchone()
            if post is None:
                raise ValueError("The selected post does not exist.")
            post_id = int(post[0])
            text = str(post[1])
            target_tag = self._find_hashtag_tag(connection, normalized_tag_key)
            hashtag_keys = [
                normalize_hashtag_key(name)
                for name in extract_hashtags(text)
                if (matched := self._find_hashtag_tag(connection, name)) is not None
                and target_tag is not None
                and matched.id == target_tag.id
            ]

            if blocked:
                if target_tag is None or not hashtag_keys:
                    raise ValueError("The selected tag is not a hashtag on this post.")
                for hashtag_key in hashtag_keys:
                    connection.execute(
                        "INSERT OR IGNORE INTO hashtag_blocks "
                        "(source_id, message_id, normalized_hashtag, created_at) "
                        "VALUES (?, ?, ?, ?)",
                        (post_id, message_id, hashtag_key, now),
                    )
                connection.execute(
                    "DELETE FROM tag_assignments "
                    "WHERE source_id = ? AND message_id = ? AND tag_id = ? "
                    "AND origin = 'hashtag'",
                    (post_id, message_id, target_tag.id),
                )
                return

            blocked_keys = set(hashtag_keys)
            blocked_keys.add(
                normalize_hashtag_key(normalized_tag_key.removeprefix("#"))
            )
            for hashtag_key in blocked_keys:
                connection.execute(
                    "DELETE FROM hashtag_blocks "
                    "WHERE source_id = ? AND message_id = ? "
                    "AND normalized_hashtag = ?",
                    (post_id, message_id, hashtag_key),
                )
            self._apply_hashtags_to_post(connection, post_id, message_id, text)

    @staticmethod
    def _decode_evidence(value: object) -> tuple[tuple[str, int], ...]:
        decoded = json.loads(str(value))
        if not isinstance(decoded, list):
            raise sqlite3.DatabaseError("Stored tag suggestion evidence is invalid.")
        return tuple((str(item[0]), int(item[1])) for item in decoded)

    @staticmethod
    def _validate_tag_import_items(items: tuple[TagImportItem, ...]) -> None:
        if not items or len(items) > 1000:
            raise ValueError("The tag import is empty or exceeds its limit.")
        seen_keys: set[str] = set()
        for item in items:
            for name in (item.name, *item.aliases):
                key = normalize_tag_key(name)
                if key in seen_keys:
                    raise ValueError("The tag import contains conflicting names.")
                seen_keys.add(key)

    @staticmethod
    def _validated_tag_import_examples(
        connection: sqlite3.Connection, items: tuple[TagImportItem, ...]
    ) -> list[list[tuple[int, int, tuple[tuple[int, int], ...]]]]:
        validated: list[list[tuple[int, int, tuple[tuple[int, int], ...]]]] = []
        for item in items:
            examples: list[tuple[int, int, tuple[tuple[int, int], ...]]] = []
            seen: set[tuple[str, int, str]] = set()
            for example in item.examples:
                marker = (example.source_id, example.message_id, example.text)
                if marker in seen:
                    raise ValueError("The tag import contains a duplicate example.")
                seen.add(marker)
                post = connection.execute(
                    "SELECT posts.source_id, posts.text FROM posts "
                    "JOIN sources ON sources.id = posts.source_id "
                    "WHERE sources.telegram_id = ? AND posts.message_id = ?",
                    (example.source_id, example.message_id),
                ).fetchone()
                if post is None:
                    raise ValueError("An imported example references no saved post.")
                spans = _literal_spans(str(post[1]), example.text)
                if not spans:
                    raise ValueError("An imported example fragment is not exact.")
                examples.append((int(post[0]), example.message_id, spans))
            validated.append(examples)
        return validated

    def has_password_verifier(self) -> bool:
        return self.get_password_verifier() is not None

    def save_password_verifier(self, verifier: str) -> None:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT INTO web_auth (id, verifier, created_at, updated_at) "
                "VALUES (1, ?, ?, ?)",
                (verifier, now, now),
            )

    def get_password_verifier(self) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT verifier FROM web_auth WHERE id = 1"
            ).fetchone()
        return str(row[0]) if row is not None else None

    def create_session(
        self, token_hash: str, *, expires_in: timedelta = timedelta(hours=12)
    ) -> None:
        now = datetime.now(UTC)
        expires = now + expires_in
        with self._connection() as connection, connection:
            connection.execute(
                "DELETE FROM web_sessions WHERE expires_at <= ?",
                (now.strftime("%Y-%m-%dT%H:%M:%SZ"),),
            )
            connection.execute(
                "INSERT INTO web_sessions (token_hash, expires_at, created_at) "
                "VALUES (?, ?, ?)",
                (
                    token_hash,
                    expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                ),
            )

    def replace_password_verifier_and_revoke_sessions(self, verifier: str) -> None:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE web_auth SET verifier = ?, updated_at = ? WHERE id = 1",
                (verifier, now),
            )
            if cursor.rowcount != 1:
                raise ValueError("The local password is not configured.")
            connection.execute("DELETE FROM web_sessions")

    def delete_session(self, token_hash: str) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                "DELETE FROM web_sessions WHERE token_hash = ?", (token_hash,)
            )

    def session_exists(self, token_hash: str) -> bool:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as connection, connection:
            connection.execute("DELETE FROM web_sessions WHERE expires_at <= ?", (now,))
            row = connection.execute(
                "SELECT 1 FROM web_sessions WHERE token_hash = ? AND expires_at > ?",
                (token_hash, now),
            ).fetchone()
        return row is not None

    def count_posts_by_source(self) -> dict[str, int]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT sources.telegram_id, COUNT(posts.message_id) "
                "FROM sources LEFT JOIN posts ON posts.source_id = sources.id "
                "GROUP BY sources.id ORDER BY sources.title, sources.telegram_id"
            ).fetchall()
        return {str(row[0]): int(row[1]) for row in rows}

    def get_cooldown(self) -> datetime | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT deadline_utc FROM api_cooldown WHERE id = 1"
            ).fetchone()
        return datetime.fromisoformat(row[0]) if row is not None else None

    def set_cooldown(self, until: datetime) -> None:
        if until.tzinfo is None:
            raise ValueError("Cooldown deadline must include a timezone.")
        deadline = until.astimezone(UTC).isoformat()
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT INTO api_cooldown (id, deadline_utc) VALUES (1, ?) "
                "ON CONFLICT (id) DO UPDATE SET deadline_utc = excluded.deadline_utc",
                (deadline,),
            )

    def account_lock(self) -> "AccountLock":
        return AccountLock(self.database.with_name("telegram-account.lock"))

    def _record_feed_action(
        self, connection: sqlite3.Connection, action: dict[str, object]
    ) -> None:
        undo, _ = self._read_feed_stacks(connection)
        undo.append(action)
        undo = undo[-3:]
        connection.execute(
            "UPDATE feed_preferences SET undo_stack_json = ?, redo_stack_json = '[]' "
            "WHERE id = 1",
            (_serialize_feed_stack(undo),),
        )

    def _move_feed_history(self, *, undo: bool, limit_per_source: int) -> str:
        if not 1 <= limit_per_source <= 500:
            raise ValueError("The pin limit is invalid.")
        with self._connection() as connection, connection:
            undo_stack, redo_stack = self._read_feed_stacks(connection)
            source_stack = undo_stack if undo else redo_stack
            destination_stack = redo_stack if undo else undo_stack
            if not source_stack:
                return "empty"
            action = source_stack[-1]
            expected = action["after"] if undo else action["before"]
            desired = action["before"] if undo else action["after"]
            outcome = self._restore_feed_action(
                connection, action, expected, desired, limit_per_source
            )
            if outcome == "conflict":
                return outcome
            source_stack.pop()
            if outcome == "applied":
                destination_stack.append(action)
                destination_stack[:] = destination_stack[-3:]
            self._write_feed_stacks(connection, undo_stack, redo_stack)
            return outcome

    def _restore_feed_action(
        self,
        connection: sqlite3.Connection,
        action: dict[str, object],
        expected: object,
        desired: object,
        limit_per_source: int,
    ) -> str:
        kind = action.get("kind")
        if kind == "filter":
            current_row = connection.execute(
                "SELECT last_filter_json FROM feed_preferences WHERE id = 1"
            ).fetchone()
            if current_row is None:
                raise sqlite3.DatabaseError("The feed workspace is not initialized.")
            if not isinstance(expected, dict) or not isinstance(desired, dict):
                raise sqlite3.DatabaseError("The feed history entry is invalid.")
            current_query = _deserialize_query(str(current_row[0]))
            expected_query = _query_from_mapping(expected)
            desired_query = _query_from_mapping(desired)
            if current_query != expected_query:
                return "stale"
            connection.execute(
                "UPDATE feed_preferences SET last_filter_json = ? WHERE id = 1",
                (_serialize_query(desired_query),),
            )
            return "applied"

        source_id = action.get("source_id")
        message_id = action.get("message_id")
        if (
            not isinstance(source_id, str)
            or not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or not isinstance(expected, dict)
            or not isinstance(desired, dict)
        ):
            raise sqlite3.DatabaseError("The feed history entry is invalid.")
        source_db_id = self._post_source_key(connection, source_id, message_id)
        if source_db_id is None:
            return "stale"

        if kind == "bookmark":
            current_bookmark = {
                "present": connection.execute(
                    "SELECT 1 FROM bookmarks WHERE source_id = ? AND message_id = ?",
                    (source_db_id, message_id),
                ).fetchone()
                is not None
            }
            if current_bookmark != expected:
                return "stale"
            if desired.get("present") is True:
                connection.execute(
                    "INSERT INTO bookmarks (source_id, message_id, created_at) "
                    "VALUES (?, ?, ?)",
                    (source_db_id, message_id, _utc_now()),
                )
            else:
                connection.execute(
                    "DELETE FROM bookmarks WHERE source_id = ? AND message_id = ?",
                    (source_db_id, message_id),
                )
            return "applied"

        if kind == "pin":
            now = _utc_now()
            current_pin = self._feed_pin_state(
                connection, source_db_id, message_id, now
            )
            if current_pin != expected:
                return "stale"
            if desired.get("present") is True:
                expiry = desired.get("expires_at")
                if expiry is not None and (
                    not isinstance(expiry, str) or expiry <= now
                ):
                    return "stale"
                active_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM pins WHERE source_id = ? "
                        "AND (expires_at IS NULL OR expires_at > ?) "
                        "AND message_id != ?",
                        (source_db_id, now, message_id),
                    ).fetchone()[0]
                )
                if active_count >= limit_per_source:
                    return "conflict"
                connection.execute(
                    "INSERT INTO pins (source_id, message_id, expires_at, created_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (source_id, message_id) DO UPDATE SET "
                    "expires_at = excluded.expires_at",
                    (source_db_id, message_id, expiry, now),
                )
            else:
                connection.execute(
                    "DELETE FROM pins WHERE source_id = ? AND message_id = ?",
                    (source_db_id, message_id),
                )
            return "applied"

        if kind == "tag":
            tag_id = action.get("tag_id")
            if (
                not isinstance(tag_id, int)
                or isinstance(tag_id, bool)
                or not self._tag_exists(connection, tag_id)
            ):
                return "stale"
            current_tag = self._feed_tag_state(
                connection, source_db_id, message_id, tag_id
            )
            if current_tag != expected:
                return "stale"
            if set(desired) != {"manual", "suppressed"} or not all(
                isinstance(desired[key], bool) for key in ("manual", "suppressed")
            ):
                raise sqlite3.DatabaseError("The feed history entry is invalid.")
            self._set_feed_tag_state(
                connection, source_db_id, message_id, tag_id, desired
            )
            return "applied"
        raise sqlite3.DatabaseError("The feed history entry has an unknown action.")

    @staticmethod
    def _read_feed_stacks(
        connection: sqlite3.Connection,
    ) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        row = connection.execute(
            "SELECT undo_stack_json, redo_stack_json FROM feed_preferences WHERE id = 1"
        ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("The feed workspace is not initialized.")
        return _decode_feed_stacks(row[0], row[1])

    @staticmethod
    def _write_feed_stacks(
        connection: sqlite3.Connection,
        undo: list[dict[str, object]],
        redo: list[dict[str, object]],
    ) -> None:
        connection.execute(
            "UPDATE feed_preferences SET undo_stack_json = ?, redo_stack_json = ? "
            "WHERE id = 1",
            (_serialize_feed_stack(undo), _serialize_feed_stack(redo)),
        )

    @staticmethod
    def _feed_pin_state(
        connection: sqlite3.Connection, source_id: int, message_id: int, now: str
    ) -> dict[str, object]:
        row = connection.execute(
            "SELECT expires_at FROM pins WHERE source_id = ? AND message_id = ?",
            (source_id, message_id),
        ).fetchone()
        if row is None or (row[0] is not None and str(row[0]) <= now):
            return {"present": False, "expires_at": None}
        return {"present": True, "expires_at": row[0]}

    @staticmethod
    def _feed_tag_state(
        connection: sqlite3.Connection,
        source_id: int,
        message_id: int,
        tag_id: int,
    ) -> dict[str, bool]:
        manual = (
            connection.execute(
                "SELECT 1 FROM tag_assignments "
                "WHERE source_id = ? AND message_id = ? AND tag_id = ? "
                "AND origin = 'manual'",
                (source_id, message_id, tag_id),
            ).fetchone()
            is not None
        )
        suppressed = (
            connection.execute(
                "SELECT 1 FROM feed_tag_suppressions "
                "WHERE source_id = ? AND message_id = ? AND tag_id = ?",
                (source_id, message_id, tag_id),
            ).fetchone()
            is not None
        )
        return {"manual": manual, "suppressed": suppressed}

    @staticmethod
    def _set_feed_tag_state(
        connection: sqlite3.Connection,
        source_id: int,
        message_id: int,
        tag_id: int,
        state: dict[str, bool],
    ) -> None:
        if state["manual"]:
            connection.execute(
                "INSERT OR IGNORE INTO tag_assignments "
                "(source_id, message_id, tag_id, origin, created_at) "
                "VALUES (?, ?, ?, 'manual', ?)",
                (source_id, message_id, tag_id, _utc_now()),
            )
        else:
            connection.execute(
                "DELETE FROM tag_assignments WHERE source_id = ? AND message_id = ? "
                "AND tag_id = ? AND origin = 'manual'",
                (source_id, message_id, tag_id),
            )
        if state["suppressed"]:
            connection.execute(
                "INSERT OR IGNORE INTO feed_tag_suppressions "
                "(source_id, message_id, tag_id) VALUES (?, ?, ?)",
                (source_id, message_id, tag_id),
            )
        else:
            connection.execute(
                "DELETE FROM feed_tag_suppressions "
                "WHERE source_id = ? AND message_id = ? AND tag_id = ?",
                (source_id, message_id, tag_id),
            )

    @staticmethod
    def _feed_tag_has_automatic_origin(
        connection: sqlite3.Connection,
        source_id: int,
        message_id: int,
        tag_id: int,
    ) -> bool:
        post = connection.execute(
            "SELECT text FROM posts WHERE source_id = ? AND message_id = ?",
            (source_id, message_id),
        ).fetchone()
        if post is None:
            return False
        text = str(post[0]).casefold()
        stored = connection.execute(
            "SELECT 1 FROM tag_assignments WHERE source_id = ? AND message_id = ? "
            "AND tag_id = ? AND origin != 'manual' "
            "AND (origin != 'context' OR NOT EXISTS ("
            "SELECT 1 FROM tag_review_overrides WHERE source_id = ? "
            "AND message_id = ? AND tag_id = ? AND blocked = 1)) LIMIT 1",
            (source_id, message_id, tag_id, source_id, message_id, tag_id),
        ).fetchone()
        if stored is not None:
            return True
        return any(
            phrase.casefold() in text
            for (phrase,) in connection.execute(
                "SELECT phrase FROM tag_rules WHERE tag_id = ? AND enabled = 1",
                (tag_id,),
            ).fetchall()
        )

    @staticmethod
    def _tag_exists(connection: sqlite3.Connection, tag_id: int) -> bool:
        return (
            connection.execute("SELECT 1 FROM tags WHERE id = ?", (tag_id,)).fetchone()
            is not None
        )

    @staticmethod
    def _effective_tag_counts(
        connection: sqlite3.Connection,
        posts: list[tuple[int, int, str]],
    ) -> dict[tuple[int, int], int]:
        if not posts:
            return {}
        source_ids = sorted({source_id for source_id, _, _ in posts})
        placeholders = ", ".join("?" for _ in source_ids)
        assignments: dict[tuple[int, int], list[TagAssignment]] = {}
        for source_id, message_id, tag_id, origin, confidence in connection.execute(
            "SELECT source_id, message_id, tag_id, origin, confidence "
            f"FROM tag_assignments WHERE source_id IN ({placeholders})",
            source_ids,
        ).fetchall():
            assignments.setdefault((int(source_id), int(message_id)), []).append(
                TagAssignment(
                    str(source_id),
                    int(message_id),
                    int(tag_id),
                    TagOrigin(str(origin)),
                    float(confidence) if confidence is not None else None,
                )
            )
        blocked = {
            (int(source_id), int(message_id), int(tag_id))
            for source_id, message_id, tag_id in connection.execute(
                "SELECT source_id, message_id, tag_id FROM tag_review_overrides "
                f"WHERE blocked = 1 AND source_id IN ({placeholders})",
                source_ids,
            ).fetchall()
        }
        suppressed = {
            (int(source_id), int(message_id), int(tag_id))
            for source_id, message_id, tag_id in connection.execute(
                "SELECT source_id, message_id, tag_id FROM feed_tag_suppressions "
                f"WHERE source_id IN ({placeholders})",
                source_ids,
            ).fetchall()
        }
        rules: dict[int, list[str]] = {}
        for tag_id, phrase in connection.execute(
            "SELECT tag_id, phrase FROM tag_rules WHERE enabled = 1"
        ).fetchall():
            rules.setdefault(int(tag_id), []).append(str(phrase).casefold())
        counts: dict[tuple[int, int], int] = {}
        for source_id, message_id, text in posts:
            key = (source_id, message_id)
            current = [
                assignment
                for assignment in assignments.get(key, [])
                if assignment.origin is not TagOrigin.CONTEXT
                or (source_id, message_id, assignment.tag_id) not in blocked
            ]
            folded_text = text.casefold()
            current.extend(
                TagAssignment(
                    str(source_id),
                    message_id,
                    tag_id,
                    TagOrigin.RULE,
                )
                for tag_id, phrases in rules.items()
                if any(phrase in folded_text for phrase in phrases)
            )
            counts[key] = sum(
                1
                for tag in merge_effective_tags(current)
                if (source_id, message_id, tag.tag_id) not in suppressed
            )
        return counts

    @staticmethod
    def _insert_tag_alias(
        connection: sqlite3.Connection, tag_id: int, name: str, key: str
    ) -> None:
        owner = connection.execute(
            "SELECT tag_id FROM tag_aliases WHERE key = ?", (key,)
        ).fetchone()
        if owner is not None and int(owner[0]) != tag_id:
            raise sqlite3.IntegrityError("The tag alias key already exists.")
        connection.execute(
            "INSERT OR IGNORE INTO tag_aliases (tag_id, name, key) VALUES (?, ?, ?)",
            (tag_id, name, key),
        )

    @staticmethod
    def _upsert_taxonomy_node(
        connection: sqlite3.Connection,
        level: int,
        parent_id: int | None,
        name: str,
        key: str,
        definition: str,
        tag_id: int | None,
    ) -> int:
        if parent_id is None:
            row = connection.execute(
                "SELECT id, name, tag_id FROM tag_taxonomy_nodes "
                "WHERE level = ? AND parent_id IS NULL AND key = ?",
                (level, key),
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT id, name, tag_id FROM tag_taxonomy_nodes "
                "WHERE level = ? AND parent_id = ? AND key = ?",
                (level, parent_id, key),
            ).fetchone()
        if row is not None:
            if (
                str(row[1]) != name
                or (int(row[2]) if row[2] is not None else None) != tag_id
            ):
                raise ValueError("The installed taxonomy node conflicts with the seed.")
            return int(row[0])
        cursor = connection.execute(
            "INSERT INTO tag_taxonomy_nodes "
            "(level, parent_id, name, key, definition, tag_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (level, parent_id, name, key, definition, tag_id),
        )
        return Repository._insert_id(cursor)

    @staticmethod
    def _find_tag_by_key(connection: sqlite3.Connection, key: str) -> Tag | None:
        row = connection.execute(
            "SELECT tags.id, tags.name, tags.key, tags.color "
            "FROM tags LEFT JOIN tag_aliases ON tag_aliases.tag_id = tags.id "
            "WHERE tags.key = ? OR tag_aliases.key = ? "
            "ORDER BY CASE WHEN tags.key = ? THEN 0 ELSE 1 END, tags.id "
            "LIMIT 1",
            (key, key, key),
        ).fetchone()
        return None if row is None else Tag(row[0], row[1], row[2], row[3])

    @classmethod
    def _find_hashtag_tag(cls, connection: sqlite3.Connection, name: str) -> Tag | None:
        normalized = normalize_hashtag_key(name.removeprefix("#"))
        tag = cls._find_tag_by_key(connection, normalized)
        if tag is not None:
            return tag
        return cls._find_tag_by_key(connection, f"#{normalized}")

    @classmethod
    def _apply_hashtags_to_post(
        cls,
        connection: sqlite3.Connection,
        source_id: int,
        message_id: int,
        text: str,
    ) -> tuple[int, int]:
        blocked_rows = connection.execute(
            "SELECT normalized_hashtag FROM hashtag_blocks "
            "WHERE source_id = ? AND message_id = ?",
            (source_id, message_id),
        ).fetchall()
        blocked = {str(row[0]) for row in blocked_rows}
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        new_tags = 0
        new_assignments = 0
        for name in extract_hashtags(text):
            key = normalize_hashtag_key(name)
            if key in blocked:
                continue
            tag = cls._find_hashtag_tag(connection, name)
            if tag is None:
                cursor = connection.execute(
                    "INSERT INTO tags (name, key, color, updated_at) "
                    "VALUES (?, ?, NULL, ?)",
                    (name, key, now),
                )
                tag_id = cls._insert_id(cursor)
                cls._insert_tag_alias(connection, tag_id, name, key)
                tag = Tag(tag_id, name, key)
                new_tags += 1
            cursor = connection.execute(
                "INSERT OR IGNORE INTO tag_assignments "
                "(source_id, message_id, tag_id, origin, created_at) "
                "VALUES (?, ?, ?, 'hashtag', ?)",
                (source_id, message_id, tag.id, now),
            )
            new_assignments += cursor.rowcount
        return new_tags, new_assignments

    @staticmethod
    def _insert_id(cursor: sqlite3.Cursor) -> int:
        if cursor.lastrowid is None:
            raise sqlite3.DatabaseError("Could not read the created record identifier.")
        return cursor.lastrowid

    def _get_collection(
        self, connection: sqlite3.Connection, collection_id: int
    ) -> SavedCollection:
        row = connection.execute(
            "SELECT id, name, criteria_json, parent_id, created_at, refreshed_at "
            "FROM saved_collections WHERE id = ?",
            (collection_id,),
        ).fetchone()
        if row is None:
            raise ValueError("The selected collection does not exist.")
        return _saved_collection(row)

    def _validate_collection_parent(
        self,
        connection: sqlite3.Connection,
        collection_id: int,
        parent_id: int | None,
    ) -> None:
        if parent_id is None:
            return
        if parent_id == collection_id:
            raise ValueError("A collection cannot be its own parent.")
        self._get_collection(connection, parent_id)
        ancestor_id: int | None = parent_id
        while ancestor_id is not None:
            if ancestor_id == collection_id:
                raise ValueError("A collection hierarchy cannot contain a cycle.")
            ancestor_id = self._get_collection(connection, ancestor_id).parent_id

    def _current_collection_pairs(self, collection_id: int) -> set[tuple[int, int]]:
        with self._connection() as connection:
            self._get_collection(connection, collection_id)
            rows = connection.execute(
                "WITH RECURSIVE collection_ancestors(id, parent_id) AS ("
                "SELECT id, parent_id FROM saved_collections WHERE id = ? "
                "UNION ALL SELECT parent.id, parent.parent_id "
                "FROM saved_collections parent "
                "JOIN collection_ancestors child ON child.parent_id = parent.id) "
                "SELECT item.source_id, item.message_id "
                "FROM saved_collection_items item "
                "WHERE item.collection_id = ? AND NOT EXISTS ("
                "SELECT 1 FROM collection_ancestors ancestor "
                "WHERE ancestor.id != ? AND NOT EXISTS ("
                "SELECT 1 FROM saved_collection_items parent_item "
                "WHERE parent_item.collection_id = ancestor.id "
                "AND parent_item.source_id = item.source_id "
                "AND parent_item.message_id = item.message_id))",
                (collection_id, collection_id, collection_id),
            ).fetchall()
        return {(int(source_id), int(message_id)) for source_id, message_id in rows}

    @staticmethod
    def _post_source_key(
        connection: sqlite3.Connection, source_id: str, message_id: int
    ) -> int | None:
        row = connection.execute(
            "SELECT posts.source_id FROM posts "
            "JOIN sources ON sources.id = posts.source_id "
            "WHERE sources.telegram_id = ? AND posts.message_id = ?",
            (source_id, message_id),
        ).fetchone()
        return int(row[0]) if row is not None else None

    def _connection(self) -> closing[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, timeout=5)
        connection.execute("PRAGMA foreign_keys = ON")
        return closing(connection)


def _matches_tag_count(count: int, bucket: str) -> bool:
    if bucket == "0":
        return count == 0
    if bucket == "1":
        return count == 1
    if bucket == "2":
        return count == 2
    return count >= 3


def _fts_alternatives(parts: tuple[str, ...]) -> str:
    # Each part is one quoted FTS5 string, so operators and quotes stay literal.
    return " OR ".join('"' + part.replace('"', '""') + '"' for part in parts)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _import_job_state_from_row(row: tuple[object, ...] | None) -> ImportJobState | None:
    if row is None:
        return None
    return ImportJobState(
        job_id=str(row[0]),
        status=cast(ImportJobStatus, row[1]),
        started_at=str(row[2]),
        updated_at=str(row[3]),
        error_category=cast(ImportJobErrorCategory | None, row[4]),
        total_bytes=cast(int, row[5]),
        completed_bytes=cast(int, row[6]),
        total_files=cast(int, row[7]),
        completed_files=cast(int, row[8]),
        imported_files=cast(int, row[9]),
        duplicate_files=cast(int, row[10]),
        disabled_files=cast(int, row[11]),
        excluded_files=cast(int, row[12]),
        error_files=cast(int, row[13]),
        remaining_files=cast(int, row[14]),
    )


def _normalize_utc_timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("The timestamp is invalid.") from None
    if parsed.tzinfo is None:
        raise ValueError("The timestamp must include a timezone.")
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serialize_query(query: PostQuery) -> str:
    return json.dumps(asdict(query), ensure_ascii=False, separators=(",", ":"))


def _query_from_mapping(value: dict[str, object]) -> PostQuery:
    data = dict(value)

    def optional_string(field: str) -> str | None:
        selected = data.get(field)
        if selected is not None and not isinstance(selected, str):
            raise sqlite3.DatabaseError("A saved feed filter is invalid.")
        return selected

    def string_tuple(field: str) -> tuple[str, ...]:
        selected = data.get(field, ())
        if not isinstance(selected, (list, tuple)) or not all(
            isinstance(item, str) for item in selected
        ):
            raise sqlite3.DatabaseError("A saved feed filter is invalid.")
        return tuple(selected)

    text = optional_string("text")
    source_id = optional_string("source_id")
    published_from = optional_string("published_from")
    published_to = optional_string("published_to")
    cursor = optional_string("cursor")
    raw_tag_count = data.get("tag_count")
    if raw_tag_count is not None and (
        not isinstance(raw_tag_count, str) or raw_tag_count not in {"0", "1", "2", "3+"}
    ):
        raise sqlite3.DatabaseError("A saved feed filter is invalid.")
    raw_bookmark_state = data.get("bookmark_state", "all")
    if not isinstance(raw_bookmark_state, str) or raw_bookmark_state not in {
        "all",
        "bookmarked",
        "not_bookmarked",
    }:
        raise sqlite3.DatabaseError("A saved feed filter is invalid.")
    raw_pin_state = data.get("pin_state", "all")
    if not isinstance(raw_pin_state, str) or raw_pin_state not in {
        "all",
        "pinned",
        "not_pinned",
    }:
        raise sqlite3.DatabaseError("A saved feed filter is invalid.")
    bookmarked_only = data.get("bookmarked_only", False)
    if not isinstance(bookmarked_only, bool):
        raise sqlite3.DatabaseError("A saved feed filter is invalid.")
    limit = data.get("limit", 50)
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise sqlite3.DatabaseError("A saved feed filter is invalid.")
    return validate_query(
        PostQuery(
            text=text,
            source_id=source_id,
            published_from=published_from,
            published_to=published_to,
            tag_keys=string_tuple("tag_keys"),
            tag_count=cast(Literal["0", "1", "2", "3+"] | None, raw_tag_count),
            bookmarked_only=bookmarked_only,
            limit=limit,
            cursor=cursor,
            source_ids=string_tuple("source_ids"),
            bookmark_state=cast(
                Literal["all", "bookmarked", "not_bookmarked"], raw_bookmark_state
            ),
            pin_state=cast(Literal["all", "pinned", "not_pinned"], raw_pin_state),
            collection_tag_keys=string_tuple("collection_tag_keys"),
            excluded_tag_keys=string_tuple("excluded_tag_keys"),
            excluded_source_ids=string_tuple("excluded_source_ids"),
        )
    )


def _deserialize_query(value: str) -> PostQuery:
    try:
        data = json.loads(value)
    except json.JSONDecodeError:
        raise sqlite3.DatabaseError("A saved feed filter is invalid.") from None
    if not isinstance(data, dict):
        raise sqlite3.DatabaseError("A saved feed filter is invalid.")
    return _query_from_mapping(data)


def _serialize_feed_stack(stack: list[dict[str, object]]) -> str:
    return json.dumps(stack, ensure_ascii=False, separators=(",", ":"))


def _decode_feed_stacks(
    undo_json: str, redo_json: str
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    try:
        undo = json.loads(undo_json)
        redo = json.loads(redo_json)
    except json.JSONDecodeError:
        raise sqlite3.DatabaseError("The feed history is invalid.") from None
    if (
        not isinstance(undo, list)
        or not isinstance(redo, list)
        or not all(isinstance(item, dict) for item in (*undo, *redo))
    ):
        raise sqlite3.DatabaseError("The feed history is invalid.")
    return undo, redo


def _normalize_source_selection(source_ids: Sequence[str]) -> tuple[str, ...]:
    if not source_ids or any(not source_id.strip() for source_id in source_ids):
        raise ValueError("Выберите хотя бы один корректный источник.")
    return tuple(dict.fromkeys(source_id.strip() for source_id in source_ids))


def _saved_collection(row: tuple[object, ...]) -> SavedCollection:
    try:
        data = json.loads(str(row[2]))
        if not isinstance(data, dict):
            raise ValueError
        for field in (
            "tag_keys",
            "source_ids",
            "collection_tag_keys",
            "excluded_tag_keys",
            "excluded_source_ids",
        ):
            if isinstance(data.get(field), list):
                data[field] = tuple(data[field])
        criteria = validate_query(PostQuery(**data))
    except (TypeError, ValueError, json.JSONDecodeError):
        raise sqlite3.DatabaseError(
            "A saved collection has invalid criteria."
        ) from None
    return SavedCollection(
        cast(int, row[0]),
        cast(str, row[1]),
        criteria,
        cast(int, row[3]) if row[3] is not None else None,
        cast(str, row[4]),
        cast(str, row[5]) if row[5] is not None else None,
    )


def _literal_spans(
    text: str, fragment: str, *, case_sensitive: bool = True
) -> tuple[tuple[int, int], ...]:
    if not fragment:
        return ()
    flags = 0 if case_sensitive else re.IGNORECASE
    return tuple(
        match.span() for match in re.finditer(re.escape(fragment), text, flags=flags)
    )
