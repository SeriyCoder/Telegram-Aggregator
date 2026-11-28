from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class TagOrigin(StrEnum):
    MANUAL = "manual"
    RULE = "rule"
    CONTEXT = "context"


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
