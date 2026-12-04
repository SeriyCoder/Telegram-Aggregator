import csv
import io
import json
from importlib.resources import files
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
    DictionaryTagCandidate,
    DictionaryTagRun,
    HashtagBackfillReport,
    HashtagBackfillSourceResult,
    Tag,
    TagEvidencePage,
    TaggingRun,
    TagImportExample,
    TagImportItem,
    TagImportPreviewItem,
    TagSuggestion,
    TagTaxonomyItem,
    TagTaxonomyPreviewItem,
    TagTaxonomySeed,
)
from telegram_knowledge_base.domain.tagging import (
    DictionaryTagRule,
    TagAssignment,
    TagSuggestionCandidate,
    assignment_scope_matches,
    preview_context_assignments,
    score_dictionary_tags,
)

_MAX_TAG_IMPORT_BYTES = 2 * 1024 * 1024
_MAX_TAG_IMPORT_ITEMS = 1000
_TAXONOMY_HEADERS = ("level1", "level2", "tag", "aliases", "definition", "keywords")
_DICTIONARY_HEADERS = ("tag", "strength", "weight", "stem", "match")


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


def parse_tag_taxonomy_seed(taxonomy_csv: str, keywords_csv: str) -> TagTaxonomySeed:
    taxonomy_rows = _parse_csv(taxonomy_csv, _TAXONOMY_HEADERS)
    if len(taxonomy_rows) != 64:
        raise ValueError("The tag taxonomy has an invalid number of entries.")

    tags: list[TagTaxonomyItem] = []
    tag_names: dict[str, TagTaxonomyItem] = {}
    level1_names: dict[str, str] = {}
    level2_names: dict[tuple[str, str], str] = {}
    used_aliases: set[str] = set()
    for row in taxonomy_rows:
        level1 = _required_text(row["level1"])
        level2 = _required_text(row["level2"])
        name = _required_text(row["tag"])
        level1_key = normalize_tag_key(level1)
        level2_key = normalize_tag_key(level2)
        tag_key = normalize_tag_key(name)
        if level1_names.setdefault(level1_key, level1) != level1:
            raise ValueError("The tag taxonomy contains conflicting area names.")
        if level2_names.setdefault((level1_key, level2_key), level2) != level2:
            raise ValueError("The tag taxonomy contains conflicting section names.")
        if tag_key in tag_names:
            raise ValueError("The tag taxonomy contains duplicate tag names.")
        if row["keywords"].strip():
            raise ValueError("The tag taxonomy contains unsupported keywords.")
        aliases = tuple(
            dict.fromkeys(
                alias.strip() for alias in row["aliases"].split("|") if alias.strip()
            )
        )
        definition = row["definition"].strip()
        item = TagTaxonomyItem(
            level1,
            level2,
            name,
            tag_key,
            aliases,
            definition,
            level1_key,
            level2_key,
        )
        for candidate in (name, *aliases):
            candidate_key = normalize_tag_key(candidate)
            if candidate_key in used_aliases:
                raise ValueError("The tag taxonomy contains conflicting aliases.")
            used_aliases.add(candidate_key)
        tag_names[tag_key] = item
        tags.append(item)
    if len(level1_names) != 9 or len(level2_names) != 26:
        raise ValueError("The tag taxonomy hierarchy is invalid.")

    rule_rows = _parse_csv(keywords_csv, _DICTIONARY_HEADERS)
    if len(rule_rows) != 897:
        raise ValueError("The tag dictionary has an invalid number of rules.")
    rules: list[DictionaryTagRule] = []
    seen_rules: set[tuple[str, str]] = set()
    for row in rule_rows:
        tag_key = normalize_tag_key(_required_text(row["tag"]))
        matched_tag = tag_names.get(tag_key)
        if matched_tag is None:
            raise ValueError("The tag dictionary references an unknown tag.")
        strength = row["strength"].strip()
        try:
            weight = int(row["weight"])
        except ValueError:
            raise ValueError("The tag dictionary contains an invalid weight.") from None
        if (strength, weight) not in {("strong", 3), ("weak", 1)}:
            raise ValueError("The tag dictionary contains an invalid strength.")
        stem = " ".join(normalize_tag_key(_required_text(row["stem"])).split())
        raw_match = row["match"].strip()
        if raw_match == "word_start":
            match: Literal["word_start", "whole_word"] = "word_start"
        elif raw_match == "whole_word":
            match = "whole_word"
        else:
            raise ValueError("The tag dictionary contains an invalid match mode.")
        rule_key = (tag_key, stem)
        if rule_key in seen_rules:
            raise ValueError("The tag dictionary contains duplicate rules.")
        seen_rules.add(rule_key)
        rules.append(
            DictionaryTagRule(matched_tag.key, matched_tag.name, stem, weight, match)
        )
    return TagTaxonomySeed(tuple(tags), tuple(rules))


def load_builtin_tag_taxonomy() -> TagTaxonomySeed:
    resources = files("telegram_knowledge_base").joinpath("resources")
    taxonomy_csv = resources.joinpath("tag-taxonomy-v1.csv").read_text(encoding="utf-8")
    keywords_csv = resources.joinpath("tag-keywords-v1.csv").read_text(encoding="utf-8")
    return parse_tag_taxonomy_seed(taxonomy_csv, keywords_csv)


def preview_tag_taxonomy_install(
    store: TaggingStore, seed: TagTaxonomySeed
) -> tuple[TagTaxonomyPreviewItem, ...]:
    existing: dict[str, dict[int, Tag]] = {}
    for entry in store.list_tag_catalog():
        for name in (entry.tag.name, *entry.aliases):
            key = normalize_tag_key(name)
            existing.setdefault(key, {})[entry.tag.id] = entry.tag
    matched_items: list[tuple[TagTaxonomyItem, dict[int, Tag]]] = []
    for item in seed.tags:
        matches: dict[int, Tag] = {}
        for name in (item.name, *item.aliases):
            matches.update(existing.get(normalize_tag_key(name), {}))
        matched_items.append((item, matches))
    match_counts: dict[int, int] = {}
    for _, matches in matched_items:
        for tag_id in matches:
            match_counts[tag_id] = match_counts.get(tag_id, 0) + 1
    preview: list[TagTaxonomyPreviewItem] = []
    for item, matches in matched_items:
        ambiguous = len(matches) > 1 or any(
            match_counts[tag_id] > 1 for tag_id in matches
        )
        preview.append(
            TagTaxonomyPreviewItem(
                item,
                tuple(matches[tag_id] for tag_id in sorted(matches)),
                ambiguous,
            )
        )
    return tuple(preview)


def confirm_tag_taxonomy_install(store: TaggingStore, seed: TagTaxonomySeed) -> int:
    if any(item.ambiguous for item in preview_tag_taxonomy_install(store, seed)):
        raise ValueError("The taxonomy has ambiguous tag matches.")
    return store.apply_tag_taxonomy(seed)


def preview_dictionary_tagging(
    store: TaggingStore, source_ids: tuple[str, ...], threshold: int = 4
) -> DictionaryTagRun:
    if threshold not in {3, 4}:
        raise ValueError("The dictionary threshold is invalid.")
    selected_sources = tuple(
        dict.fromkeys(
            source_id.strip() for source_id in source_ids if source_id.strip()
        )
    )
    if not selected_sources:
        raise ValueError("Select at least one source.")
    rules = store.list_tag_dictionary_rules()
    if not rules:
        raise ValueError("The tag dictionary is not installed.")
    tag_ids = {rule.tag_key: rule.tag_id for rule in rules if rule.tag_id is not None}
    if len(tag_ids) != len({rule.tag_key for rule in rules}):
        raise ValueError("The tag dictionary references an invalid tag.")
    candidates: list[DictionaryTagCandidate] = []
    for source_id in selected_sources:
        posts = store.list_tagging_posts(source_id)
        blocked = store.list_dictionary_tag_blocks(source_id)
        for post in posts:
            scores = score_dictionary_tags(post.text, rules)
            candidates.extend(
                DictionaryTagCandidate(
                    post.source_id,
                    post.message_id,
                    score.tag_key,
                    score.score,
                    score.matched_terms,
                )
                for score in scores
                if score.score >= threshold
                and (
                    post.source_id,
                    post.message_id,
                    tag_ids[score.tag_key],
                )
                not in blocked
            )
    return store.save_dictionary_tag_preview(
        selected_sources, threshold, tuple(candidates)
    )


def apply_dictionary_tagging(store: TaggingStore, run_id: int) -> int:
    _positive(run_id, "dictionary run")
    return store.apply_dictionary_tag_run(run_id)


def _parse_csv(raw_csv: str, headers: tuple[str, ...]) -> list[dict[str, str]]:
    try:
        if len(raw_csv.encode("utf-8")) > _MAX_TAG_IMPORT_BYTES:
            raise ValueError("The tag data exceeds the size limit.")
        reader = csv.DictReader(io.StringIO(raw_csv, newline=""), strict=True)
        if tuple(reader.fieldnames or ()) != headers:
            raise ValueError("The tag data has an invalid header.")
        rows: list[dict[str, str]] = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("The tag data contains an invalid row.")
            rows.append({key: str(row[key]) for key in headers})
        return rows
    except (UnicodeEncodeError, csv.Error):
        raise ValueError("The tag data is invalid.") from None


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
