import base64
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from telegram_knowledge_base.domain.models import PostQuery


@dataclass(frozen=True)
class SearchTerms:
    """Feed search text split by commas: substrings, whole words and skipped parts."""

    substrings: tuple[str, ...]
    words: tuple[str, ...]
    skipped: tuple[str, ...]

    @property
    def active(self) -> bool:
        return bool(self.substrings or self.words)


_EDGE_QUOTES = "\"'«»„“”‘’` \t\r\n"
_WORD_EXCEPTIONS = frozenset({"ии", "ai", "ii"})
MIN_SUBSTRING_LENGTH = 3


def parse_search_terms(text: str | None) -> SearchTerms:
    substrings: list[str] = []
    words: list[str] = []
    skipped: list[str] = []
    if text is None:
        return SearchTerms((), (), ())
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for raw_part in normalized.split(","):
        part = " ".join(raw_part.strip(_EDGE_QUOTES).split())
        if not re.search(r"[^\W_]", part):
            continue
        if part in _WORD_EXCEPTIONS:
            target = words
        elif len(part) >= MIN_SUBSTRING_LENGTH:
            target = substrings
        else:
            target = skipped
        if part not in target:
            target.append(part)
    return SearchTerms(tuple(substrings), tuple(words), tuple(skipped))


def normalize_tag_key(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).casefold()
    key = " ".join(normalized.split())
    if not key:
        raise ValueError("A tag name is required.")
    return key


def normalize_phrase(phrase: str) -> str:
    normalized = unicodedata.normalize("NFKC", phrase).strip()
    if not normalized:
        raise ValueError("A literal phrase is required.")
    return normalized


def parse_search_tokens(text: str | None) -> tuple[str, ...]:
    if text is None:
        return ()
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return tuple(re.findall(r"[^\W_]+", normalized, flags=re.UNICODE))


def validate_query(query: PostQuery) -> PostQuery:
    if not 1 <= query.limit <= 500:
        raise ValueError("The page size must be between 1 and 500.")
    source_id = query.source_id
    if source_id is not None:
        if not isinstance(source_id, str):
            raise ValueError("The source identifier is invalid.")
        source_id = source_id.strip()
        if not source_id:
            raise ValueError("The source identifier is invalid.")
    source_ids: list[str] = []
    for raw_source_id in query.source_ids:
        if not isinstance(raw_source_id, str):
            raise ValueError("The source identifier is invalid.")
        source_id_value = raw_source_id.strip()
        if not source_id_value:
            raise ValueError("The source identifier is invalid.")
        if source_id_value not in source_ids:
            source_ids.append(source_id_value)
    excluded_source_ids: list[str] = []
    for raw_source_id in query.excluded_source_ids:
        if not isinstance(raw_source_id, str):
            raise ValueError("The source identifier is invalid.")
        source_id_value = raw_source_id.strip()
        if not source_id_value:
            raise ValueError("The source identifier is invalid.")
        if source_id_value not in excluded_source_ids:
            excluded_source_ids.append(source_id_value)
    if query.published_from is not None:
        _timestamp(query.published_from)
    if query.published_to is not None:
        _timestamp(query.published_to)
    if (
        query.published_from is not None
        and query.published_to is not None
        and query.published_from > query.published_to
    ):
        raise ValueError("The publication range is invalid.")
    if query.tag_count not in {None, "0", "1", "2", "3+"}:
        raise ValueError("The tag coverage filter is invalid.")
    if query.bookmark_state not in {"all", "bookmarked", "not_bookmarked"}:
        raise ValueError("The bookmark filter is invalid.")
    if query.pin_state not in {"all", "pinned", "not_pinned"}:
        raise ValueError("The pin filter is invalid.")

    def normalized_keys(raw_keys: tuple[str, ...]) -> tuple[str, ...]:
        keys: list[str] = []
        for raw_key in raw_keys:
            if not isinstance(raw_key, str):
                raise ValueError("A tag name is invalid.")
            key = normalize_tag_key(raw_key)
            if key not in keys:
                keys.append(key)
        return tuple(keys)

    decode_cursor(query.cursor)
    return PostQuery(
        text=query.text,
        source_id=source_id,
        published_from=query.published_from,
        published_to=query.published_to,
        tag_keys=normalized_keys(query.tag_keys),
        tag_count=query.tag_count,
        bookmarked_only=query.bookmarked_only,
        limit=query.limit,
        cursor=query.cursor,
        source_ids=tuple(source_ids),
        bookmark_state=query.bookmark_state,
        pin_state=query.pin_state,
        collection_tag_keys=normalized_keys(query.collection_tag_keys),
        excluded_tag_keys=normalized_keys(query.excluded_tag_keys),
        excluded_source_ids=tuple(excluded_source_ids),
    )


def encode_cursor(offset: int) -> str:
    if offset < 0:
        raise ValueError("The pagination offset must not be negative.")
    encoded = base64.urlsafe_b64encode(str(offset).encode("ascii"))
    return encoded.decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        padding = "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(cursor + padding).decode("ascii")
        if not decoded.isdigit():
            raise ValueError
        return int(decoded)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("The pagination cursor is invalid.") from None


def _timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("The publication timestamp is invalid.") from None
    if parsed.tzinfo is None:
        raise ValueError("The publication timestamp must include a timezone.")
    return parsed
