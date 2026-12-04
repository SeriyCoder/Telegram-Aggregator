from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from telegram_knowledge_base.domain.tagging import DictionaryTagRule, EffectiveTag


@dataclass(frozen=True, slots=True)
class Source:
    telegram_id: str
    username: str | None
    title: str
    is_channel: bool
    is_public: bool
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class ExportTarget:
    id: int
    name: str
    username: str | None = None


@dataclass(frozen=True, slots=True)
class Post:
    message_id: int
    text: str
    published_at: str
    ephemeral: bool = False


@dataclass(frozen=True, slots=True)
class Progress:
    newest_id: int | None = None
    oldest_id: int | None = None
    backfill_complete: bool = False
    next_direction: str = "older"


class ExportKind(StrEnum):
    CHANNEL = "channel"
    DISCUSSION_GROUP = "discussion_group"


@dataclass(frozen=True, slots=True)
class ChannelExport:
    source: Source
    posts: list[Post]
    skipped_messages: int
    kind: ExportKind = ExportKind.CHANNEL


@dataclass(frozen=True, slots=True)
class ImportReport:
    channel_title: str
    new_posts: int
    existing_posts: int
    skipped_messages: int

    @property
    def source_title(self) -> str:
        return self.channel_title


@dataclass(frozen=True, slots=True)
class InboxImportItem:
    status: Literal["imported", "duplicate", "disabled", "error"]
    source_title: str | None = None
    new_posts: int = 0
    existing_posts: int = 0
    skipped_messages: int = 0
    error_category: str | None = None


@dataclass(frozen=True, slots=True)
class InboxImportReport:
    files: list[InboxImportItem]
    remaining_count: int
    total_bytes: int = 0
    completed_bytes: int = 0
    total_files: int = 0
    completed_files: int = 0
    imported_files: int = 0
    duplicate_files: int = 0
    disabled_files: int = 0
    excluded_files: int = 0
    error_files: int = 0
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class ImportProgress:
    total_bytes: int
    completed_bytes: int
    total_files: int
    completed_files: int
    imported_files: int
    duplicate_files: int
    disabled_files: int
    error_files: int
    remaining_files: int
    excluded_files: int = 0


ImportJobStatus = Literal[
    "queued",
    "running",
    "cancel_requested",
    "completed",
    "completed_with_errors",
    "cancelled",
    "interrupted",
    "failed",
]
ImportJobErrorCategory = Literal[
    "file_errors", "unexpected_error", "worker_start_failed"
]


@dataclass(frozen=True, slots=True)
class ImportJobState:
    job_id: str
    status: ImportJobStatus
    started_at: str
    updated_at: str
    error_category: ImportJobErrorCategory | None = None
    total_bytes: int = 0
    completed_bytes: int = 0
    total_files: int = 0
    completed_files: int = 0
    imported_files: int = 0
    duplicate_files: int = 0
    disabled_files: int = 0
    excluded_files: int = 0
    error_files: int = 0
    remaining_files: int = 0


class SchedulerFrequency(StrEnum):
    QUARTER_HOUR = "15m"
    HOURLY = "1h"
    EVERY_6_HOURS = "6h"
    EVERY_12_HOURS = "12h"
    DAILY = "24h"

    @property
    def minutes(self) -> int:
        return {
            SchedulerFrequency.QUARTER_HOUR: 15,
            SchedulerFrequency.HOURLY: 60,
            SchedulerFrequency.EVERY_6_HOURS: 360,
            SchedulerFrequency.EVERY_12_HOURS: 720,
            SchedulerFrequency.DAILY: 1440,
        }[self]


class KnowledgeJobMode(StrEnum):
    PREVIEW = "preview"
    AUTOTAG = "autotag"


KnowledgeJobStatus = Literal[
    "queued",
    "running",
    "cancel_requested",
    "completed",
    "completed_with_errors",
    "cancelled",
    "interrupted",
    "failed",
]
KnowledgeJobStage = Literal[
    "queued", "import", "hashtags", "analysis", "apply", "completed"
]


@dataclass(frozen=True, slots=True)
class SchedulerSettings:
    enabled: bool = False
    frequency: SchedulerFrequency = SchedulerFrequency.HOURLY
    mode: KnowledgeJobMode = KnowledgeJobMode.PREVIEW
    minimum_confidence: float = 0.65
    minimum_suggestion_coverage: float = 0.05


@dataclass(frozen=True, slots=True)
class SchedulerExclusion:
    telegram_id: str
    title: str | None = None


@dataclass(frozen=True, slots=True)
class ImportExclusion:
    telegram_id: str
    title: str


@dataclass(frozen=True, slots=True)
class KnowledgeJobState:
    job_id: str
    status: KnowledgeJobStatus
    stage: KnowledgeJobStage
    started_at: str
    updated_at: str
    origin: Literal["manual", "scheduled"] = "manual"
    error_category: str | None = None
    total_bytes: int = 0
    completed_bytes: int = 0
    total_files: int = 0
    completed_files: int = 0
    imported_files: int = 0
    excluded_files: int = 0
    error_files: int = 0
    remaining_files: int = 0
    new_posts: int = 0
    sources_processed: int = 0
    source_errors: int = 0
    suggestions: int = 0
    applied_assignments: int = 0


@dataclass(frozen=True, slots=True)
class KnowledgeCycleReport:
    imported_files: int = 0
    excluded_files: int = 0
    error_files: int = 0
    remaining_files: int = 0
    new_posts: int = 0
    sources_processed: int = 0
    source_errors: int = 0
    suggestions: int = 0
    applied_assignments: int = 0
    status: Literal["completed", "completed_with_errors", "cancelled"] = "completed"


@dataclass(frozen=True, slots=True)
class SchedulerCheckTimes:
    last_full_check_at: str | None = None
    last_new_data_at: str | None = None


@dataclass(frozen=True, slots=True)
class SourceCheckSummary:
    telegram_id: str
    title: str
    enabled: bool
    last_checked_at: str | None = None
    last_imported_at: str | None = None
    latest_published_at: str | None = None
    post_count: int = 0


@dataclass(frozen=True, slots=True)
class ImportDirectory:
    id: int
    path: str


@dataclass(frozen=True, slots=True)
class HashtagBackfillSourceResult:
    source_id: str
    new_tags: int = 0
    new_assignments: int = 0
    error_category: str | None = None


@dataclass(frozen=True, slots=True)
class HashtagBackfillReport:
    sources: tuple[HashtagBackfillSourceResult, ...]


@dataclass(frozen=True, slots=True)
class ExportImportRecord:
    source_title: str
    new_posts: int
    existing_posts: int
    skipped_messages: int
    imported_at: str


@dataclass(frozen=True, slots=True)
class SourceDeletionSummary:
    source_id: str
    source_title: str
    post_count: int
    tag_assignment_count: int
    bookmark_count: int
    pin_count: int
    collection_item_count: int
    import_count: int


@dataclass(frozen=True, slots=True)
class Tag:
    id: int
    name: str
    key: str
    color: str | None = None
    definition: str = ""
    verified: bool = False


@dataclass(frozen=True, slots=True)
class TagExample:
    id: int
    source_id: str
    message_id: int
    text: str
    fragment_start: int
    fragment_end: int


@dataclass(frozen=True, slots=True)
class TagCatalogEntry:
    tag: Tag
    aliases: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    examples: tuple[TagExample, ...] = ()


@dataclass(frozen=True, slots=True)
class TagTaxonomyItem:
    level1: str
    level2: str
    name: str
    key: str
    aliases: tuple[str, ...] = ()
    definition: str = ""
    level1_key: str = ""
    level2_key: str = ""
    level1_id: int | None = None
    level2_id: int | None = None
    node_id: int | None = None
    tag_id: int | None = None
    canonical_tag_key: str = ""


@dataclass(frozen=True, slots=True)
class TagTaxonomyPreviewItem:
    item: TagTaxonomyItem
    matching_tags: tuple[Tag, ...] = ()
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class TagTaxonomySeed:
    tags: tuple[TagTaxonomyItem, ...]
    rules: tuple[DictionaryTagRule, ...]


@dataclass(frozen=True, slots=True)
class DictionaryTagCandidate:
    source_id: str
    message_id: int
    tag_key: str
    score: int
    matched_terms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DictionaryTagRun:
    id: int
    threshold: int
    source_ids: tuple[str, ...]
    status: Literal["preview", "applied"]
    created_at: str
    applied_at: str | None = None


@dataclass(frozen=True, slots=True)
class DictionaryTagPreview:
    run_id: int
    source_id: str
    message_id: int
    tag: Tag
    score: int
    matched_terms: tuple[str, ...]
    applied: bool = False


@dataclass(frozen=True, slots=True)
class TagEvidenceItem:
    source_id: str
    source_title: str
    message_id: int
    text: str
    spans: tuple[tuple[int, int], ...] = ()
    review: Literal["correct", "incorrect"] | None = None


@dataclass(frozen=True, slots=True)
class TagEvidencePage:
    items: tuple[TagEvidenceItem, ...]
    page: int
    page_count: int
    total_posts: int
    total_occurrences: int
    complete: bool


@dataclass(frozen=True, slots=True)
class TagRule:
    id: int
    tag_id: int
    phrase: str
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class TagSuggestion:
    id: int
    source_id: str | None
    name: str
    key: str
    score: float
    occurrences: int
    evidence: tuple[tuple[str, int], ...]
    status: Literal["pending", "approved", "merged", "rejected"]
    tag_id: int | None = None
    evidence_complete: bool = False
    origin: Literal["local", "imported"] = "local"
    stale: bool = False
    definition: str = ""
    aliases: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TaggingRun:
    id: int
    source_id: str
    engine_version: str
    minimum_confidence: float
    minimum_suggestion_coverage: float
    suggestions_count: int
    assignments_count: int
    status: Literal["preview", "applied"]
    created_at: str
    applied_at: str | None = None
    analysis_target: Literal["combined", "suggestions", "assignments"] = "combined"
    assignment_scope: Literal["untagged", "lt2", "lt3", "all"] = "all"


@dataclass(frozen=True, slots=True)
class TagPreview:
    run_id: int
    source_id: str
    message_id: int
    tag: Tag
    confidence: float
    applied: bool = False


@dataclass(frozen=True, slots=True)
class FilterRule:
    id: int
    kind: Literal["include", "exclude"]
    phrase: str
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class PostQuery:
    text: str | None = None
    source_id: str | None = None
    published_from: str | None = None
    published_to: str | None = None
    tag_keys: tuple[str, ...] = ()
    tag_count: Literal["0", "1", "2", "3+"] | None = None
    bookmarked_only: bool = False
    limit: int = 50
    cursor: str | None = None
    source_ids: tuple[str, ...] = ()
    bookmark_state: Literal["all", "bookmarked", "not_bookmarked"] = "all"
    pin_state: Literal["all", "pinned", "not_pinned"] = "all"
    collection_tag_keys: tuple[str, ...] = ()
    excluded_tag_keys: tuple[str, ...] = ()
    excluded_source_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SavedFeedFilter:
    id: int
    name: str
    criteria: PostQuery
    created_at: str


@dataclass(frozen=True, slots=True)
class FeedHistoryState:
    can_undo: bool
    can_redo: bool


@dataclass(frozen=True, slots=True)
class SystemSourceTag:
    source_id: str
    title: str

    @property
    def label(self) -> str:
        return f"Источник: {self.title}"


@dataclass(frozen=True, slots=True)
class SavedCollection:
    id: int
    name: str
    criteria: PostQuery
    parent_id: int | None
    created_at: str
    refreshed_at: str | None = None


@dataclass(frozen=True, slots=True)
class Pin:
    source_id: str
    message_id: int
    expires_at: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class PostRecord:
    source_id: str
    source_title: str
    post: Post
    tags: tuple[Tag, ...] = ()
    manual_tag_ids: frozenset[int] = frozenset()
    bookmarked: bool = False
    tag_origins: tuple[EffectiveTag, ...] = ()
    blocked_hashtags: tuple[str, ...] = ()
    pinned: bool = False
    collection_tags: tuple[str, ...] = ()
    system_source_tag: SystemSourceTag | None = None


@dataclass(frozen=True, slots=True)
class PostPage:
    items: list[PostRecord]
    next_cursor: str | None = None


@dataclass(frozen=True, slots=True)
class TagImportExample:
    source_id: str
    message_id: int
    text: str


@dataclass(frozen=True, slots=True)
class TagImportItem:
    name: str
    aliases: tuple[str, ...] = ()
    definition: str = ""
    groups: tuple[str, ...] = ()
    examples: tuple[TagImportExample, ...] = ()


@dataclass(frozen=True, slots=True)
class TagImportPreviewItem:
    item: TagImportItem
    matching_tag: str | None = None
