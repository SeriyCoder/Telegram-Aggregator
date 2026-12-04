from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta
from typing import Literal, Protocol

from telegram_knowledge_base.domain.models import (
    DictionaryTagCandidate,
    DictionaryTagPreview,
    DictionaryTagRun,
    FeedHistoryState,
    FilterRule,
    ImportDirectory,
    ImportExclusion,
    ImportJobState,
    ImportProgress,
    KnowledgeJobState,
    Post,
    PostPage,
    PostQuery,
    Progress,
    SavedCollection,
    SavedFeedFilter,
    SchedulerCheckTimes,
    SchedulerExclusion,
    SchedulerSettings,
    Source,
    SourceCheckSummary,
    SourceDeletionSummary,
    Tag,
    TagCatalogEntry,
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
    TagProfile,
    TagSuggestionCandidate,
)


class TaggingEngine(Protocol):
    version: str

    def suggest_tags(
        self,
        posts: list[TaggingPost],
        profiles: list[TagProfile],
        excluded_keys: frozenset[str] = frozenset(),
    ) -> list[TagSuggestionCandidate]: ...

    def assign_tags(
        self, posts: list[TaggingPost], profiles: list[TagProfile]
    ) -> list[TagAssignment]: ...


class FloodWait(Exception):
    def __init__(self, seconds: int) -> None:
        if seconds < 1:
            raise ValueError("Flood-wait duration must be positive.")
        self.seconds = seconds
        super().__init__(seconds)


class RateLimited(Exception):
    pass


class SourceAccessError(Exception):
    pass


class ImportSourceExcludedError(ValueError):
    pass


class SourceResolver(Protocol):
    async def resolve(self, address: str) -> Source: ...


class SourceStore(Protocol):
    def save_source(self, source: Source) -> None: ...


class SourceDeletionStore(Protocol):
    def preview_source_deletion(
        self, source_ids: tuple[str, ...]
    ) -> tuple[SourceDeletionSummary, ...]: ...

    def delete_sources(
        self, source_ids: tuple[str, ...], *, exclude_from_import: bool = True
    ) -> None: ...

    def list_import_exclusions(self) -> list[ImportExclusion]: ...

    def remove_import_exclusion(self, telegram_id: str) -> None: ...

    def is_import_excluded(self, telegram_id: str) -> bool: ...


class History(Protocol):
    async def fetch(
        self, source_id: str, *, after: int | None, before: int | None, limit: int
    ) -> list[Post]: ...


class SyncStore(Protocol):
    def is_enabled(self, source_id: str) -> bool: ...

    def get_progress(self, source_id: str) -> Progress: ...

    def commit_batch(
        self, source_id: str, posts: list[Post], progress: Progress
    ) -> None: ...

    def get_cooldown(self) -> datetime | None: ...

    def set_cooldown(self, until: datetime) -> None: ...

    def account_lock(self) -> AbstractAsyncContextManager[None]: ...


class ImportStore(Protocol):
    def source_enabled(self, source_id: str) -> bool | None: ...

    def is_import_excluded(self, telegram_id: str) -> bool: ...

    def save_import(self, source: Source, posts: list[Post]) -> int: ...

    def has_imported_export(self, content_sha256: str) -> bool: ...

    def save_inbox_import(
        self,
        source: Source,
        posts: list[Post],
        content_sha256: str,
        *,
        skipped_messages: int,
    ) -> int: ...


class ImportDirectoryStore(Protocol):
    def list_import_directories(self) -> list[ImportDirectory]: ...

    def add_import_directory(self, path: str, key: str) -> ImportDirectory: ...

    def remove_import_directory(self, directory_id: int) -> None: ...


class ImportJobStore(Protocol):
    def get_import_job_state(self) -> ImportJobState | None: ...

    def save_import_job_state(self, state: ImportJobState) -> None: ...

    def update_import_job_progress(
        self, job_id: str, progress: ImportProgress
    ) -> ImportJobState | None: ...

    def request_import_cancellation(self, job_id: str) -> bool: ...


class KnowledgeStore(Protocol):
    def create_tag(self, name: str, key: str, color: str | None) -> Tag: ...

    def update_tag(
        self, tag_id: int, name: str, key: str, color: str | None
    ) -> Tag: ...

    def delete_tag(self, tag_id: int) -> None: ...

    def create_tag_rule(self, tag_id: int, phrase: str) -> TagRule: ...

    def set_tag_rule_enabled(self, rule_id: int, enabled: bool) -> TagRule: ...

    def delete_tag_rule(self, rule_id: int) -> None: ...

    def create_filter_rule(self, kind: str, phrase: str) -> FilterRule: ...

    def set_filter_rule_enabled(self, rule_id: int, enabled: bool) -> FilterRule: ...

    def delete_filter_rule(self, rule_id: int) -> None: ...

    def set_manual_tag(
        self, source_id: str, message_id: int, tag_id: int, present: bool
    ) -> None: ...

    def set_bookmark(self, source_id: str, message_id: int, present: bool) -> None: ...

    def query_posts(self, query: PostQuery) -> PostPage: ...

    def list_tags(self) -> list[Tag]: ...

    def find_tag_by_key(self, key: str) -> Tag | None: ...

    def list_tag_catalog(
        self,
        *,
        query: str = "",
        group: str = "",
        review_state: str = "all",
    ) -> list[TagCatalogEntry]: ...

    def list_tag_groups(self) -> list[str]: ...

    def update_tag_catalog(
        self,
        tag_id: int,
        definition: str,
        aliases: tuple[tuple[str, str], ...],
        groups: tuple[tuple[str, str], ...],
        verified: bool,
    ) -> Tag: ...

    def add_tag_example(
        self,
        tag_id: int,
        source_id: str,
        message_id: int,
        fragment_start: int,
        fragment_end: int,
    ) -> TagExample: ...

    def add_tag_example_fragment(
        self, tag_id: int, source_id: str, message_id: int, fragment: str
    ) -> int: ...

    def delete_tag_example(self, example_id: int) -> None: ...


class FeedWorkspaceStore(Protocol):
    def get_last_feed_filter(self) -> PostQuery: ...

    def apply_feed_filter(self, query: PostQuery) -> bool: ...

    def list_saved_feed_filters(self) -> list[SavedFeedFilter]: ...

    def save_feed_filter(
        self, name: str, query: PostQuery, *, replace_existing: bool = False
    ) -> SavedFeedFilter: ...

    def apply_saved_feed_filter(self, filter_id: int) -> bool: ...

    def feed_history_state(self) -> FeedHistoryState: ...

    def apply_feed_bookmark(
        self, source_id: str, message_id: int, present: bool
    ) -> bool: ...

    def apply_feed_pin(
        self,
        source_id: str,
        message_id: int,
        *,
        present: bool,
        expires_at: str | None,
        limit_per_source: int,
    ) -> bool: ...

    def apply_feed_tag(
        self, source_id: str, message_id: int, tag_id: int, *, present: bool
    ) -> bool: ...

    def remove_feed_tag(self, source_id: str, message_id: int, tag_id: int) -> bool: ...

    def undo_feed_action(self, *, limit_per_source: int) -> str: ...

    def redo_feed_action(self, *, limit_per_source: int) -> str: ...


class CollectionStore(Protocol):
    def create_collection(
        self, name: str, criteria: PostQuery, parent_id: int | None
    ) -> SavedCollection: ...

    def refresh_collection(self, collection_id: int) -> None: ...

    def list_collections(self) -> list[SavedCollection]: ...

    def get_collection(self, collection_id: int) -> SavedCollection: ...

    def query_collection(
        self, collection_id: int, query: PostQuery | None = None
    ) -> PostPage: ...

    def update_collection(
        self,
        collection_id: int,
        *,
        name: str | None = None,
        criteria: PostQuery | None = None,
        parent_id: int | None | object = ...,
    ) -> SavedCollection: ...

    def delete_collection(self, collection_id: int) -> None: ...

    def set_collection_tag(
        self,
        collection_id: int,
        source_id: str,
        message_id: int,
        name: str,
        present: bool,
    ) -> None: ...

    def set_pin(
        self,
        source_id: str,
        message_id: int,
        *,
        expires_at: str | None,
        limit_per_source: int,
        now: str | None = None,
    ) -> None: ...

    def remove_pin(self, source_id: str, message_id: int) -> None: ...


class TaggingStore(Protocol):
    def list_tagging_posts(self, source_id: str) -> list[TaggingPost]: ...

    def list_tag_profiles(self, source_id: str) -> list[TagProfile]: ...

    def list_tag_blocks(self, source_id: str) -> frozenset[tuple[str, int, int]]: ...

    def list_dictionary_tag_blocks(
        self, source_id: str
    ) -> frozenset[tuple[str, int, int]]: ...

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
        """Save a run; None skips a workflow, while an empty list records no results."""
        ...

    def list_tag_suggestions(
        self,
        source_id: str | None = None,
        status: str | None = "pending",
        engine_version: str | None = None,
    ) -> list[TagSuggestion]: ...

    def list_tag_catalog(
        self,
        *,
        query: str = "",
        group: str = "",
        review_state: str = "all",
    ) -> list[TagCatalogEntry]: ...

    def list_tag_taxonomy(self) -> tuple[TagTaxonomyItem, ...]: ...

    def apply_tag_taxonomy(self, seed: TagTaxonomySeed) -> int: ...

    def list_tag_dictionary_rules(self) -> tuple[DictionaryTagRule, ...]: ...

    def save_dictionary_tag_preview(
        self,
        source_ids: tuple[str, ...],
        threshold: int,
        candidates: tuple[DictionaryTagCandidate, ...],
    ) -> DictionaryTagRun: ...

    def list_dictionary_tag_previews(
        self, run_id: int
    ) -> tuple[DictionaryTagPreview, ...]: ...

    def list_dictionary_tag_runs(self) -> tuple[DictionaryTagRun, ...]: ...

    def apply_dictionary_tag_run(self, run_id: int) -> int: ...

    def validate_tag_import(self, items: tuple[TagImportItem, ...]) -> None: ...

    def create_imported_tag_suggestions(
        self, items: tuple[TagImportItem, ...]
    ) -> int: ...

    def get_tag_evidence(
        self, suggestion_id: int, page: int = 1, page_size: int = 50
    ) -> TagEvidencePage: ...

    def review_tag_evidence(
        self,
        suggestion_id: int,
        page: int,
        evidence_ids: list[tuple[str, int]],
        decision: str,
    ) -> int: ...

    def list_tagging_runs(self, source_id: str | None = None) -> list[TaggingRun]: ...

    def list_tag_previews(self, run_id: int) -> list[TagPreview]: ...

    def approve_tag_suggestion(
        self,
        suggestion_id: int,
        name: str,
        key: str,
        merge_tag_id: int | None,
    ) -> Tag: ...

    def approve_tag_suggestions(self, suggestion_ids: list[int], color: str) -> int: ...

    def reject_tag_suggestion(self, suggestion_id: int) -> TagSuggestion: ...

    def reject_tag_suggestions(self, suggestion_ids: list[int]) -> int: ...

    def apply_tagging_run(self, run_id: int) -> int: ...

    def set_context_tag_blocked(
        self, source_id: str, message_id: int, tag_id: int, blocked: bool
    ) -> None: ...


class HashtagProcessingFailure(Exception):
    def __init__(
        self, category: Literal["source_unavailable", "storage_error"]
    ) -> None:
        self.category = category
        super().__init__(category)


class HashtagStore(Protocol):
    def process_saved_hashtags_for_source(self, source_id: str) -> tuple[int, int]: ...

    def set_hashtag_blocked(
        self, source_id: str, message_id: int, tag_key: str, blocked: bool
    ) -> None: ...


class KnowledgeJobStore(
    ImportStore, ImportDirectoryStore, HashtagStore, TaggingStore, Protocol
):
    def list_sources(self) -> list[Source]: ...

    def count_posts_by_source(self) -> dict[str, int]: ...

    def get_scheduler_settings(self) -> SchedulerSettings: ...

    def save_scheduler_settings(self, settings: SchedulerSettings) -> None: ...

    def set_schedule_enabled(self, enabled: bool) -> None: ...

    def list_scheduler_exclusions(self) -> list[SchedulerExclusion]: ...

    def set_scheduler_exclusions(self, source_ids: list[str]) -> None: ...

    def get_knowledge_job_state(self) -> KnowledgeJobState | None: ...

    def save_knowledge_job_state(self, state: KnowledgeJobState) -> None: ...

    def request_knowledge_job_cancellation(self, job_id: str) -> bool: ...

    def knowledge_job_cancellation_requested(self, job_id: str) -> bool: ...

    def save_scheduler_check(
        self, checked_at: str, source_ids: list[str], *, full: bool, new_posts: int
    ) -> None: ...

    def get_scheduler_check_times(self) -> SchedulerCheckTimes: ...

    def list_source_check_summaries(self) -> list[SourceCheckSummary]: ...

    def save_knowledge_job_source_result(
        self,
        source_id: str,
        *,
        tagging_run_id: int | None,
        new_posts: int,
        suggestions: int,
        applied_assignments: int,
        error_category: str | None,
    ) -> None: ...


class AuthStore(Protocol):
    def has_password_verifier(self) -> bool: ...

    def save_password_verifier(self, verifier: str) -> None: ...

    def get_password_verifier(self) -> str | None: ...

    def create_session(self, token_hash: str, *, expires_in: timedelta) -> None: ...

    def delete_session(self, token_hash: str) -> None: ...

    def session_exists(self, token_hash: str) -> bool: ...

    def replace_password_verifier_and_revoke_sessions(self, verifier: str) -> None: ...
