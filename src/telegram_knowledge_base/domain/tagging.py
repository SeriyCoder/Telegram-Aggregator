import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Literal


class TagOrigin(StrEnum):
    MANUAL = "manual"
    RULE = "rule"
    CONTEXT = "context"
    HASHTAG = "hashtag"
    DICTIONARY = "dictionary"


@dataclass(frozen=True, slots=True)
class DictionaryTagRule:
    tag_key: str
    tag_name: str
    stem: str
    weight: int
    match: Literal["word_start", "whole_word"]
    tag_id: int | None = None


@dataclass(frozen=True, slots=True)
class DictionaryTagScore:
    tag_key: str
    tag_name: str
    score: int
    matched_terms: tuple[str, ...]


_HASHTAG_URLS = re.compile(r"(?:https?://|www\.|t\.me/)\S+", re.IGNORECASE)


def extract_hashtags(text: str) -> tuple[str, ...]:
    url_spans = [match.span() for match in _HASHTAG_URLS.finditer(text)]
    hashtags: list[str] = []
    seen: set[str] = set()
    span_index = 0

    for match in re.finditer("#", text):
        start = match.start()
        while span_index < len(url_spans) and url_spans[span_index][1] <= start:
            span_index += 1
        if span_index < len(url_spans) and url_spans[span_index][0] <= start:
            continue
        if start > 0 and (
            _is_hashtag_character(text[start - 1]) or text[start - 1] == "#"
        ):
            continue

        end = start + 1
        while end < len(text) and _is_hashtag_character(text[end]):
            end += 1
        name = text[start + 1 : end]
        if not name or not any(_is_hashtag_alphanumeric(char) for char in name):
            continue
        if len(name) > 64:
            continue

        key = normalize_hashtag_key(name)
        if key not in seen:
            hashtags.append(name)
            seen.add(key)

    return tuple(hashtags)


def normalize_hashtag_key(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


def _is_hashtag_character(character: str) -> bool:
    return character == "_" or unicodedata.category(character)[0] in {"L", "M", "N"}


def _is_hashtag_alphanumeric(character: str) -> bool:
    return unicodedata.category(character)[0] in {"L", "N"}


@dataclass(frozen=True, slots=True)
class TagAssignment:
    source_id: str
    message_id: int
    tag_id: int
    origin: TagOrigin
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class EffectiveTag:
    tag_id: int
    origins: frozenset[TagOrigin]
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class TaggingPost:
    source_id: str
    message_id: int
    text: str
    effective_tag_count: int = 0


@dataclass(frozen=True, slots=True)
class TagProfile:
    tag_id: int
    name: str
    aliases: tuple[str, ...]
    phrases: tuple[str, ...]
    examples: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TagSuggestionCandidate:
    name: str
    key: str
    score: float
    occurrences: int
    evidence: tuple[tuple[str, int], ...]
    evidence_spans: tuple[tuple[str, int, int, int], ...] = ()


def merge_effective_tags(
    assignments: Iterable[TagAssignment],
) -> tuple[EffectiveTag, ...]:
    merged: dict[int, tuple[set[TagOrigin], list[float]]] = {}
    for assignment in assignments:
        origins, confidences = merged.setdefault(assignment.tag_id, (set(), []))
        origins.add(assignment.origin)
        if assignment.confidence is not None:
            confidences.append(assignment.confidence)
    return tuple(
        EffectiveTag(
            tag_id,
            frozenset(origins),
            max(confidences) if confidences else None,
        )
        for tag_id, (origins, confidences) in sorted(merged.items())
    )


def preview_context_assignments(
    assignments: Iterable[TagAssignment],
    *,
    minimum_confidence: float,
    blocked: frozenset[tuple[str, int, int]],
) -> tuple[TagAssignment, ...]:
    if not 0 <= minimum_confidence <= 1:
        raise ValueError("The confidence threshold must be between zero and one.")
    selected: dict[tuple[str, int, int], TagAssignment] = {}
    for assignment in assignments:
        key = (assignment.source_id, assignment.message_id, assignment.tag_id)
        if assignment.origin is not TagOrigin.CONTEXT or key in blocked:
            continue
        if assignment.confidence is None or assignment.confidence < minimum_confidence:
            continue
        if not 0 <= assignment.confidence <= 1:
            raise ValueError("Assignment confidence must be between zero and one.")
        previous = selected.get(key)
        if previous is None or (previous.confidence or 0) < assignment.confidence:
            selected[key] = assignment
    return tuple(
        selected[key]
        for key in sorted(
            selected,
            key=lambda item: (item[0], item[1], item[2]),
        )
    )


def score_dictionary_tags(
    text: str, rules: Iterable[DictionaryTagRule]
) -> tuple[DictionaryTagScore, ...]:
    folded_text = unicodedata.normalize("NFKC", text).casefold()
    scores: dict[str, tuple[str, int, list[str], set[str]]] = {}
    for rule in rules:
        stem = " ".join(unicodedata.normalize("NFKC", rule.stem).casefold().split())
        if not stem or rule.weight not in {1, 3}:
            raise ValueError("A dictionary rule is invalid.")
        if rule.match not in {"word_start", "whole_word"}:
            raise ValueError("A dictionary rule is invalid.")
        previous = scores.get(rule.tag_key)
        if previous is None:
            current: tuple[str, int, list[str], set[str]] = (
                rule.tag_name,
                0,
                [],
                set(),
            )
        else:
            current = previous
        tag_name, score, matched_terms, seen = current
        if stem in seen:
            continue
        seen.add(stem)
        if _dictionary_pattern(stem, rule.match).search(folded_text):
            matched_terms.append(stem)
            score += rule.weight
        scores[rule.tag_key] = (tag_name, score, matched_terms, seen)
    return tuple(
        DictionaryTagScore(tag_key, tag_name, score, tuple(matched_terms))
        for tag_key, (tag_name, score, matched_terms, _) in sorted(
            scores.items(), key=lambda item: (-item[1][1], item[0])
        )
        if score > 0
    )


@lru_cache(maxsize=2048)
def _dictionary_pattern(stem: str, match: str) -> re.Pattern[str]:
    if match == "word_start":
        expression = rf"(?<!\w){re.escape(stem)}\w*"
    elif match == "whole_word":
        expression = rf"(?<!\w){re.escape(stem)}(?!\w)"
    else:
        raise ValueError("A dictionary rule is invalid.")
    return re.compile(expression)


def assignment_scope_matches(count: int, scope: str) -> bool:
    if scope == "untagged":
        return count == 0
    if scope == "lt2":
        return count < 2
    if scope == "lt3":
        return count < 3
    if scope == "all":
        return True
    raise ValueError("The assignment scope is invalid.")
