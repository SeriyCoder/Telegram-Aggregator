import secrets
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal, cast

from telegram_knowledge_base.domain.filtering import validate_query
from telegram_knowledge_base.domain.models import PostQuery

FormValue = str | Sequence[str]


def parse_post_query(values: Mapping[str, FormValue]) -> PostQuery:
    raw_sources = _form_values(values, "sources")
    raw_excluded_sources = _form_values(values, "excluded_sources")
    raw_collection_tags = _form_value(values, "collection_tags")
    bookmark_state = _bookmark_state(values)
    pin_state = _pin_state(values)
    return validate_query(
        PostQuery(
            text=_form_value(values, "q") or None,
            source_id=_form_value(values, "source") or None,
            published_from=_utc_datetime_local(_form_value(values, "from")),
            published_to=_utc_datetime_local(_form_value(values, "to")),
            tag_keys=tuple(
                part.strip()
                for part in _form_value(values, "tags").split(",")
                if part.strip()
            ),
            collection_tag_keys=tuple(
                part.strip() for part in raw_collection_tags.split(",") if part.strip()
            ),
            tag_count=_tag_count(_form_value(values, "tag_count")),
            bookmarked_only=bookmark_state == "bookmarked",
            limit=50,
            cursor=_form_value(values, "cursor") or None,
            source_ids=raw_sources,
            excluded_tag_keys=tuple(
                part.strip()
                for part in _form_value(values, "excluded_tags").split(",")
                if part.strip()
            ),
            excluded_source_ids=raw_excluded_sources,
            bookmark_state=bookmark_state,
            pin_state=pin_state,
        )
    )


def _tag_count(value: str | None) -> Literal["0", "1", "2", "3+"] | None:
    if not value:
        return None
    if value == "0":
        return "0"
    if value == "1":
        return "1"
    if value == "2":
        return "2"
    if value == "3+":
        return "3+"
    raise ValueError("The tag coverage filter is invalid.")


def parse_pin_expiration(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("The pin expiration timestamp is invalid.") from None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_csrf(expected: str | None, supplied: str | None) -> None:
    if (
        expected is None
        or supplied is None
        or not secrets.compare_digest(expected, supplied)
    ):
        raise ValueError("The request security token is invalid.")


def validate_origin(origin: str | None, expected_origin: str) -> None:
    if origin is None:
        raise ValueError("The request origin is invalid.")
    if origin == "null":
        return
    if not secrets.compare_digest(origin, expected_origin):
        raise ValueError("The request origin is invalid.")


def _utc_datetime_local(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("The publication timestamp is invalid.") from None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _form_value(values: Mapping[str, FormValue], name: str) -> str:
    value = values.get(name, "")
    if isinstance(value, str):
        return value
    return value[-1] if value else ""


def _form_values(values: Mapping[str, FormValue], name: str) -> tuple[str, ...]:
    value = values.get(name, "")
    candidates = (value,) if isinstance(value, str) else tuple(value)
    return tuple(
        item.strip()
        for candidate in candidates
        for item in candidate.split(",")
        if item.strip()
    )


def _bookmark_state(
    values: Mapping[str, FormValue],
) -> Literal["all", "bookmarked", "not_bookmarked"]:
    state = _form_value(values, "bookmark_state")
    if not state and _form_value(values, "bookmarked") == "on":
        state = "bookmarked"
    if state in {"", "all"}:
        return "all"
    if state in {"bookmarked", "not_bookmarked"}:
        return cast(Literal["bookmarked", "not_bookmarked"], state)
    raise ValueError("The bookmark filter is invalid.")


def _pin_state(
    values: Mapping[str, FormValue],
) -> Literal["all", "pinned", "not_pinned"]:
    state = _form_value(values, "pin_state")
    if state in {"", "all"}:
        return "all"
    if state in {"pinned", "not_pinned"}:
        return cast(Literal["pinned", "not_pinned"], state)
    raise ValueError("The pin filter is invalid.")
