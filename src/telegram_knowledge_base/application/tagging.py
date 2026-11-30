from telegram_knowledge_base.application.ports import (
    HashtagProcessingFailure,
    HashtagStore,
    TaggingEngine,
    TaggingStore,
)
from telegram_knowledge_base.domain.filtering import normalize_phrase, normalize_tag_key
from telegram_knowledge_base.domain.models import (
    HashtagBackfillReport,
    HashtagBackfillSourceResult,
    Tag,
    TaggingRun,
    TagSuggestion,
)
from telegram_knowledge_base.domain.tagging import (
    TagAssignment,
    TagSuggestionCandidate,
    preview_context_assignments,
)


def analyze_source_tags(
    store: TaggingStore,
    engine: TaggingEngine,
    source_id: str,
    minimum_confidence: float = 0.65,
    minimum_suggestion_coverage: float = 0.05,
    *,
    include_suggestions: bool = True,
    include_assignments: bool = True,
) -> TaggingRun:
    if not source_id.strip():
        raise ValueError("The source identifier is invalid.")
    if not 0 <= minimum_confidence <= 1:
        raise ValueError("The confidence threshold must be between zero and one.")
    if not 0 <= minimum_suggestion_coverage <= 1:
        raise ValueError("The suggestion coverage must be between zero and one.")
    if not include_suggestions and not include_assignments:
        raise ValueError("Select at least one tagging analysis.")
    posts = store.list_tagging_posts(source_id)
    profiles = store.list_tag_profiles(source_id)
    suggestions: list[TagSuggestionCandidate] | None = None
    if include_suggestions:
        excluded_keys = frozenset(
            suggestion.key
            for suggestion in store.list_tag_suggestions(
                source_id, status="rejected", engine_version=None
            )
        )
        suggestions = [
            suggestion
            for suggestion in engine.suggest_tags(posts, profiles, excluded_keys)
            if suggestion.score >= minimum_suggestion_coverage
        ]
    preview: list[TagAssignment] | None = None
    if include_assignments:
        assignments = engine.assign_tags(posts, profiles)
        preview = list(
            preview_context_assignments(
                assignments,
                minimum_confidence=minimum_confidence,
                blocked=store.list_tag_blocks(source_id),
            )
        )
    return store.save_tagging_analysis(
        source_id,
        engine.version,
        minimum_confidence,
        suggestions,
        preview,
        minimum_suggestion_coverage,
    )


def process_saved_hashtags(
    store: HashtagStore, source_ids: list[str]
) -> HashtagBackfillReport:
    selected_sources = list(dict.fromkeys(source_ids))
    if not selected_sources:
        raise ValueError("Select at least one source.")
    if any(not source_id.strip() for source_id in selected_sources):
        raise ValueError("The source identifier is invalid.")

    results: list[HashtagBackfillSourceResult] = []
    for source_id in selected_sources:
        try:
            new_tags, new_assignments = store.process_saved_hashtags_for_source(
                source_id
            )
        except HashtagProcessingFailure as error:
            results.append(
                HashtagBackfillSourceResult(
                    source_id=source_id,
                    error_category=error.category,
                )
            )
        else:
            results.append(
                HashtagBackfillSourceResult(
                    source_id=source_id,
                    new_tags=new_tags,
                    new_assignments=new_assignments,
                )
            )
    return HashtagBackfillReport(tuple(results))


def set_hashtag_blocked(
    store: HashtagStore,
    source_id: str,
    message_id: int,
    tag_key: str,
    blocked: bool,
) -> None:
    if not source_id.strip():
        raise ValueError("The source identifier is invalid.")
    _positive(message_id, "message")
    key = normalize_tag_key(tag_key)
    store.set_hashtag_blocked(source_id, message_id, key, blocked)


def approve_tag_suggestion(
    store: TaggingStore,
    suggestion_id: int,
    name: str,
    merge_tag_id: int | None = None,
) -> Tag:
    _positive(suggestion_id, "suggestion")
    if merge_tag_id is not None:
        _positive(merge_tag_id, "tag")
    display_name = normalize_phrase(name)
    return store.approve_tag_suggestion(
        suggestion_id,
        display_name,
        normalize_tag_key(display_name),
        merge_tag_id,
    )


def reject_tag_suggestion(store: TaggingStore, suggestion_id: int) -> TagSuggestion:
    _positive(suggestion_id, "suggestion")
    return store.reject_tag_suggestion(suggestion_id)


def approve_tag_suggestions(
    store: TaggingStore, suggestion_ids: list[int], color: str
) -> int:
    normalized = list(dict.fromkeys(suggestion_ids))
    if not normalized:
        raise ValueError("At least one tag suggestion must be selected.")
    for suggestion_id in normalized:
        _positive(suggestion_id, "suggestion")
    return store.approve_tag_suggestions(normalized, normalize_color(color))


def reject_tag_suggestions(store: TaggingStore, suggestion_ids: list[int]) -> int:
    normalized = list(dict.fromkeys(suggestion_ids))
    if not normalized:
        raise ValueError("At least one tag suggestion must be selected.")
    for suggestion_id in normalized:
        _positive(suggestion_id, "suggestion")
    return store.reject_tag_suggestions(normalized)


def apply_tagging_run(store: TaggingStore, run_id: int) -> int:
    _positive(run_id, "tagging run")
    return store.apply_tagging_run(run_id)


def set_context_tag_blocked(
    store: TaggingStore,
    source_id: str,
    message_id: int,
    tag_id: int,
    blocked: bool,
) -> None:
    if not source_id.strip():
        raise ValueError("The source identifier is invalid.")
    _positive(message_id, "message")
    _positive(tag_id, "tag")
    store.set_context_tag_blocked(source_id, message_id, tag_id, blocked)


def _positive(value: int, label: str) -> None:
    if value < 1:
        raise ValueError(f"The {label} identifier is invalid.")


def normalize_color(color: str) -> str:
    value = color.strip().casefold()
    if (
        len(value) != 7
        or not value.startswith("#")
        or not all(character in "0123456789abcdef" for character in value[1:])
    ):
        raise ValueError("The tag color is invalid.")
    return value
