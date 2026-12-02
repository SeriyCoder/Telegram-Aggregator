import json
from typing import Literal

from telegram_knowledge_base.application.ports import (
    HashtagProcessingFailure,
    HashtagStore,
    TaggingEngine,
    TaggingStore,
)
from telegram_knowledge_base.domain.filtering import (
    normalize_phrase,
    normalize_tag_key,
)
from telegram_knowledge_base.domain.models import (
    HashtagBackfillReport,
    HashtagBackfillSourceResult,
    Tag,
    TagEvidencePage,
    TaggingRun,
    TagImportExample,
    TagImportItem,
    TagImportPreviewItem,
    TagSuggestion,
)
from telegram_knowledge_base.domain.tagging import (
    TagAssignment,
    TagSuggestionCandidate,
    assignment_scope_matches,
    preview_context_assignments,
)

_MAX_TAG_IMPORT_BYTES = 2 * 1024 * 1024
_MAX_TAG_IMPORT_ITEMS = 1000


class _DuplicateJSONKey(ValueError):
    pass


def analyze_source_tags(
    store: TaggingStore,
    engine: TaggingEngine,
    source_id: str,
    minimum_confidence: float = 0.65,
    minimum_suggestion_coverage: float = 0.05,
    *,
    include_suggestions: bool = True,
    include_assignments: bool = True,
    assignment_scope: Literal["untagged", "lt2", "lt3", "all"] = "untagged",
) -> TaggingRun:
    if not source_id.strip():
        raise ValueError("The source identifier is invalid.")
    if not 0 <= minimum_confidence <= 1:
        raise ValueError("The confidence threshold must be between zero and one.")
    if not 0 <= minimum_suggestion_coverage <= 1:
        raise ValueError("The suggestion coverage must be between zero and one.")
    if not include_suggestions and not include_assignments:
        raise ValueError("Select at least one tagging analysis.")
    if assignment_scope not in {"untagged", "lt2", "lt3", "all"}:
        raise ValueError("The assignment scope is invalid.")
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
        eligible = {
            (post.source_id, post.message_id)
            for post in posts
            if assignment_scope_matches(post.effective_tag_count, assignment_scope)
        }
        preview = list(
            preview_context_assignments(
                (
                    assignment
                    for assignment in assignments
                    if (assignment.source_id, assignment.message_id) in eligible
                ),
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
        assignment_scope,
    )


def preview_tag_catalog_import(
    store: TaggingStore, raw_json: str
) -> tuple[TagImportPreviewItem, ...]:
    items = parse_tag_catalog_import(raw_json)
    store.validate_tag_import(items)
    existing: dict[str, str] = {}
    for entry in store.list_tag_catalog():
        existing[entry.tag.key] = entry.tag.name
        existing.update(
            (normalize_tag_key(alias), entry.tag.name) for alias in entry.aliases
        )
    return tuple(
        TagImportPreviewItem(
            item,
            next(
                (
                    existing[key]
                    for candidate in (item.name, *item.aliases)
                    if (key := normalize_tag_key(candidate)) in existing
                ),
                None,
            ),
        )
        for item in items
    )


def confirm_tag_catalog_import(store: TaggingStore, raw_json: str) -> int:
    items = parse_tag_catalog_import(raw_json)
    return store.create_imported_tag_suggestions(items)


def get_tag_evidence(
    store: TaggingStore, suggestion_id: int, page: int
) -> TagEvidencePage:
    _positive(suggestion_id, "suggestion")
    _positive(page, "evidence page")
    return store.get_tag_evidence(suggestion_id, page)


def review_tag_evidence(
    store: TaggingStore,
    suggestion_id: int,
    page: int,
    evidence_refs: list[str],
    decision: str,
) -> int:
    _positive(suggestion_id, "suggestion")
    _positive(page, "evidence page")
    if decision not in {"correct", "incorrect"}:
        raise ValueError("The evidence review decision is invalid.")
    evidence_ids: list[tuple[str, int]] = []
    for reference in evidence_refs:
        source_id, separator, raw_message_id = reference.rpartition(":")
        if not separator or not source_id:
            raise ValueError("The evidence reference is invalid.")
        try:
            message_id = int(raw_message_id)
        except ValueError:
            raise ValueError("The evidence reference is invalid.") from None
        _positive(message_id, "message")
        evidence_ids.append((source_id, message_id))
    return store.review_tag_evidence(suggestion_id, page, evidence_ids, decision)


def parse_tag_catalog_import(raw_json: str) -> tuple[TagImportItem, ...]:
    try:
        byte_count = len(raw_json.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError("The tag import is invalid.") from None
    if byte_count > _MAX_TAG_IMPORT_BYTES:
        raise ValueError("The tag import exceeds the size limit.")
    try:
        payload = json.loads(raw_json, object_pairs_hook=_unique_json_object)
    except (json.JSONDecodeError, _DuplicateJSONKey):
        raise ValueError("The tag import is invalid.") from None
    if not isinstance(payload, dict) or set(payload) != {"tags"}:
        raise ValueError("The tag import structure is invalid.")
    raw_items = payload["tags"]
    if (
        not isinstance(raw_items, list)
        or not raw_items
        or len(raw_items) > _MAX_TAG_IMPORT_ITEMS
    ):
        raise ValueError("The tag import is empty or exceeds its limit.")
    items: list[TagImportItem] = []
    seen_keys: set[str] = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, dict) or not set(raw_item).issubset(
            {"name", "aliases", "definition", "groups", "examples"}
        ):
            raise ValueError("The tag import contains unsupported fields.")
        name = _required_text(raw_item.get("name"))
        aliases = _text_list(raw_item.get("aliases", []), "aliases")
        definition = raw_item.get("definition", "")
        if not isinstance(definition, str):
            raise ValueError("The tag import definition is invalid.")
        groups = _text_list(raw_item.get("groups", []), "groups")
        raw_examples = raw_item.get("examples", [])
        if not isinstance(raw_examples, list):
            raise ValueError("The tag import examples are invalid.")
        examples: list[TagImportExample] = []
        for raw_example in raw_examples:
            if not isinstance(raw_example, dict) or set(raw_example) != {
                "source_id",
                "message_id",
                "text",
            }:
                raise ValueError("The tag import example is invalid.")
            source_id = _required_text(raw_example.get("source_id"))
            message_id = raw_example.get("message_id")
            text = raw_example.get("text")
            if (
                isinstance(message_id, bool)
                or not isinstance(message_id, int)
                or message_id < 1
                or not isinstance(text, str)
                or not text.strip()
            ):
                raise ValueError("The tag import example is invalid.")
            examples.append(TagImportExample(source_id, message_id, text))
        item = TagImportItem(name, aliases, definition, groups, tuple(examples))
        for candidate in (name, *aliases):
            key = normalize_tag_key(candidate)
            if key in seen_keys:
                raise ValueError("The tag import contains conflicting names.")
            seen_keys.add(key)
        items.append(item)
    return tuple(items)


def _required_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("The tag import contains an empty required value.")
    return value.strip()


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey
        result[key] = value
    return result


def _text_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"The tag import {field} field is invalid.")
    result: list[str] = []
    for item in value:
        value_text = _required_text(item)
        if value_text not in result:
            result.append(value_text)
    return tuple(result)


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
    decision: str,
    merge_tag_id: int | None = None,
) -> Tag:
    _positive(suggestion_id, "suggestion")
    if decision not in {"create", "merge"}:
        raise ValueError("The tag decision is invalid.")
    if decision == "create" and merge_tag_id is not None:
        raise ValueError("A merge target is not valid for tag creation.")
    if decision == "merge" and merge_tag_id is None:
        raise ValueError("Select an existing tag to merge.")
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
