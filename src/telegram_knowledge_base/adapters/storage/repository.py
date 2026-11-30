import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

from telegram_knowledge_base.adapters.storage.lock import AccountLock
from telegram_knowledge_base.application.ports import HashtagProcessingFailure
from telegram_knowledge_base.domain.filtering import (
    decode_cursor,
    encode_cursor,
    normalize_tag_key,
    parse_search_tokens,
    validate_query,
)
from telegram_knowledge_base.domain.models import (
    ExportImportRecord,
    FilterRule,
    Post,
    PostPage,
    PostQuery,
    PostRecord,
    Progress,
    Source,
    Tag,
    TaggingRun,
    TagPreview,
    TagRule,
    TagSuggestion,
)
from telegram_knowledge_base.domain.tagging import (
    TagAssignment,
    TaggingPost,
    TagOrigin,
    TagProfile,
    TagSuggestionCandidate,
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
                "SELECT id, name, key, color FROM tags ORDER BY key, id"
            ).fetchall()
        return [Tag(row[0], row[1], row[2], row[3]) for row in rows]

    def find_tag_by_key(self, key: str) -> Tag | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT tags.id, tags.name, tags.key, tags.color "
                "FROM tags LEFT JOIN tag_aliases ON tag_aliases.tag_id = tags.id "
                "WHERE tags.key = ? OR tag_aliases.key = ? "
                "ORDER BY CASE WHEN tags.key = ? THEN 0 ELSE 1 END, tags.id "
                "LIMIT 1",
                (key, key, key),
            ).fetchone()
        return None if row is None else Tag(row[0], row[1], row[2], row[3])

    def list_manual_tags(self) -> list[Tag]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT DISTINCT tags.id, tags.name, tags.key, tags.color "
                "FROM tags JOIN tag_assignments "
                "ON tag_assignments.tag_id = tags.id "
                "WHERE tag_assignments.origin = 'manual' "
                "ORDER BY tags.key, tags.id"
            ).fetchall()
        return [Tag(row[0], row[1], row[2], row[3]) for row in rows]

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

    def query_posts(self, query: PostQuery) -> PostPage:
        query = validate_query(query)
        tokens = parse_search_tokens(query.text)
        conditions: list[str] = []
        parameters: list[object] = []
        if tokens:
            conditions.append(
                "posts.rowid IN (SELECT rowid FROM posts_fts WHERE posts_fts MATCH ?)"
            )
            parameters.append(" AND ".join(f'"{token}"' for token in tokens))
        if query.source_id is not None:
            conditions.append("sources.telegram_id = ?")
            parameters.append(query.source_id)
        if query.published_from is not None:
            conditions.append("posts.published_at >= ?")
            parameters.append(query.published_from)
        if query.published_to is not None:
            conditions.append("posts.published_at <= ?")
            parameters.append(query.published_to)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = (
            "SELECT posts.rowid, posts.source_id, sources.telegram_id, "
            "sources.title, posts.message_id, posts.text, posts.published_at, "
            "EXISTS (SELECT 1 FROM bookmarks "
            "WHERE bookmarks.source_id = posts.source_id "
            "AND bookmarks.message_id = posts.message_id) "
            "FROM posts JOIN sources ON sources.id = posts.source_id"
            f"{where}"
        )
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
        tags = {row[0]: Tag(row[0], row[1], row[2], row[3]) for row in tag_rows}
        automatic_rules: dict[int, list[str]] = {}
        for tag_id, phrase in rule_rows:
            automatic_rules.setdefault(tag_id, []).append(phrase.casefold())
        stored_assignments: dict[tuple[int, int], list[TagAssignment]] = {}
        blocked = {
            (int(source_db_id), int(message_id), int(tag_id))
            for source_db_id, message_id, tag_id in blocked_rows
        }
        blocked_hashtags: dict[tuple[int, int], list[str]] = {}
        for source_db_id, message_id, normalized_hashtag in hashtag_block_rows:
            blocked_hashtags.setdefault(
                (int(source_db_id), int(message_id)), []
            ).append(str(normalized_hashtag))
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
        include_phrases = [
            phrase.casefold() for kind, phrase in filter_rows if kind == "include"
        ]
        exclude_phrases = [
            phrase.casefold() for kind, phrase in filter_rows if kind == "exclude"
        ]
        records: list[PostRecord] = []
        for row in rows:
            _, source_db_id, telegram_id, title, message_id, text, published, marked = (
                row
            )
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
            effective_tags = merge_effective_tags(assignments)
            matched_ids = {tag.tag_id for tag in effective_tags}
            manual_ids = {
                assignment.tag_id
                for assignment in assignments
                if assignment.origin is TagOrigin.MANUAL
            }
            record_tags = tuple(tags[tag_id] for tag_id in sorted(matched_ids))
            if query.tag_keys and not any(
                tag.key in query.tag_keys for tag in record_tags
            ):
                continue
            if query.bookmarked_only and not marked:
                continue
            records.append(
                PostRecord(
                    telegram_id,
                    title or "",
                    Post(message_id, text, published),
                    record_tags,
                    frozenset(manual_ids),
                    bool(marked),
                    effective_tags,
                    tuple(sorted(blocked_hashtags.get((source_db_id, message_id), ()))),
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
                "SELECT sources.telegram_id, posts.message_id, posts.text "
                "FROM posts JOIN sources ON sources.id = posts.source_id "
                "WHERE sources.telegram_id = ? "
                "ORDER BY posts.published_at, posts.message_id",
                (source_id,),
            ).fetchall()
        if not rows:
            raise ValueError("The selected source has no stored posts.")
        return [TaggingPost(str(row[0]), int(row[1]), row[2]) for row in rows]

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

    def save_tagging_analysis(
        self,
        source_id: str,
        engine_version: str,
        minimum_confidence: float,
        suggestions: list[TagSuggestionCandidate] | None,
        assignments: list[TagAssignment] | None,
        minimum_suggestion_coverage: float = 0.05,
    ) -> TaggingRun:
        if suggestions is None and assignments is None:
            raise ValueError("Select at least one tagging analysis.")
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
                "minimum_suggestion_coverage, "
                "suggestions_count, assignments_count, analysis_target, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_db_id,
                    engine_version,
                    minimum_confidence,
                    minimum_suggestion_coverage,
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
                    connection.execute(
                        "DELETE FROM tag_suggestions "
                        "WHERE source_id = ? AND status = 'pending' "
                        f"AND key NOT IN ({placeholders})",
                        (source_db_id, *sorted(candidate_keys)),
                    )
                else:
                    connection.execute(
                        "DELETE FROM tag_suggestions "
                        "WHERE source_id = ? AND status = 'pending'",
                        (source_db_id,),
                    )
                for suggestion in suggestions:
                    connection.execute(
                        "INSERT INTO tag_suggestions "
                        "(source_id, run_id, name, key, score, occurrences, "
                        "evidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT (source_id, key) DO UPDATE SET "
                        "run_id = excluded.run_id, score = excluded.score, "
                        "occurrences = excluded.occurrences, "
                        "evidence = excluded.evidence "
                        "WHERE tag_suggestions.status = 'pending'",
                        (
                            source_db_id,
                            run_id,
                            suggestion.name,
                            suggestion.key,
                            suggestion.score,
                            suggestion.occurrences,
                            json.dumps(suggestion.evidence, ensure_ascii=False),
                            now,
                        ),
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
                "tag_suggestions.status, tag_suggestions.tag_id "
                "FROM tag_suggestions JOIN sources "
                "ON sources.id = tag_suggestions.source_id"
                " LEFT JOIN tagging_runs ON tagging_runs.id = tag_suggestions.run_id"
                f"{where} ORDER BY tag_suggestions.score DESC, tag_suggestions.id",
                parameters,
            ).fetchall()
        return [
            TagSuggestion(
                int(row[0]),
                str(row[1]),
                str(row[2]),
                str(row[3]),
                float(row[4]),
                int(row[5]),
                self._decode_evidence(row[6]),
                cast(Literal["pending", "approved", "merged", "rejected"], row[7]),
                int(row[8]) if row[8] is not None else None,
            )
            for row in rows
        ]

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
                "tagging_runs.applied_at, tagging_runs.analysis_target "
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
        with self._connection() as connection, connection:
            return self._approve_tag_suggestion(
                connection,
                suggestion_id,
                name,
                key,
                merge_tag_id,
                None,
            )

    def approve_tag_suggestions(self, suggestion_ids: list[int], color: str) -> int:
        unique_ids = list(dict.fromkeys(suggestion_ids))
        if not unique_ids:
            raise ValueError("At least one tag suggestion must be selected.")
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
            "SELECT name, key, status FROM tag_suggestions WHERE id = ?",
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
                target_id = int(existing[0])
            else:
                cursor = connection.execute(
                    "INSERT INTO tags (name, key, color, updated_at) "
                    "VALUES (?, ?, ?, ?)",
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
        connection.execute(
            "UPDATE tag_suggestions SET status = ?, tag_id = ?, "
            "resolved_at = ? WHERE id = ?",
            (
                "merged" if str(suggestion[1]) != str(target[1]) else "approved",
                target_id,
                now,
                suggestion_id,
            ),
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
                "SELECT analysis_target FROM tagging_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise ValueError("The selected tagging run does not exist.")
            if run[0] == "suggestions":
                raise ValueError("The selected run has no assignment preview.")
            rows = connection.execute(
                "SELECT preview.source_id, preview.message_id, preview.tag_id, "
                "preview.confidence "
                "FROM tag_assignment_previews AS preview "
                "LEFT JOIN tag_review_overrides AS overrides "
                "ON overrides.source_id = preview.source_id "
                "AND overrides.message_id = preview.message_id "
                "AND overrides.tag_id = preview.tag_id "
                "AND overrides.blocked = 1 "
                "WHERE preview.run_id = ? AND preview.applied_at IS NULL "
                "AND overrides.tag_id IS NULL",
                (run_id,),
            ).fetchall()
            applied = 0
            for source_db_id, message_id, tag_id, confidence in rows:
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

    @staticmethod
    def _tag_exists(connection: sqlite3.Connection, tag_id: int) -> bool:
        return (
            connection.execute("SELECT 1 FROM tags WHERE id = ?", (tag_id,)).fetchone()
            is not None
        )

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
