import pytest

from telegram_knowledge_base.web.forms import (
    parse_pin_expiration,
    parse_post_query,
    validate_csrf,
    validate_origin,
)


def test_search_form_builds_safe_query_from_multiple_values() -> None:
    query = parse_post_query(
        {
            "q": "python sqlite",
            "source": "1001",
            "from": "2026-01-01T00:00:00Z",
            "to": "2026-01-31T23:59:59Z",
            "tags": "python,новости",
            "bookmarked": "on",
            "cursor": "",
        }
    )

    assert query.text == "python sqlite"
    assert query.source_id == "1001"
    assert query.tag_keys == ("python", "новости")
    assert query.bookmarked_only is True
    assert query.cursor is None


def test_empty_form_values_mean_an_unfiltered_feed() -> None:
    query = parse_post_query({})

    assert query.text is None
    assert query.source_id is None
    assert query.tag_keys == ()
    assert query.bookmarked_only is False


@pytest.mark.parametrize("bucket", ["0", "1", "2", "3+"])
def test_post_query_accepts_each_tag_coverage_bucket(bucket: str) -> None:
    query = parse_post_query({"tag_count": bucket})

    assert query.tag_count == bucket


def test_post_query_rejects_unknown_tag_coverage_bucket() -> None:
    with pytest.raises(ValueError):
        parse_post_query({"tag_count": "many"})


def test_datetime_local_values_are_normalized_to_utc() -> None:
    query = parse_post_query(
        {
            "from": "2026-11-09T06:45",
            "to": "2026-11-23T06:45",
        }
    )

    assert query.published_from is not None
    assert query.published_to is not None
    assert query.published_from.endswith("Z")
    assert query.published_to.endswith("Z")


def test_csrf_token_must_be_present_and_exact() -> None:
    validate_csrf("expected", "expected")
    with pytest.raises(ValueError):
        validate_csrf("expected", None)
    with pytest.raises(ValueError):
        validate_csrf("expected", "forged")


@pytest.mark.parametrize(
    "origin", [None, "http://127.0.0.1.evil.invalid", "https://127.0.0.1:8765"]
)
def test_post_origin_must_exactly_match_loopback_origin(origin: str | None) -> None:
    with pytest.raises(ValueError):
        validate_origin(origin, "http://127.0.0.1:8765")


def test_exact_loopback_origin_is_allowed() -> None:
    validate_origin("http://127.0.0.1:8765", "http://127.0.0.1:8765")


def test_opaque_browser_origin_is_allowed_with_separate_csrf_gate() -> None:
    validate_origin("null", "http://127.0.0.1:8765")
    validate_csrf("csrf-token", "csrf-token")


def test_collection_filter_form_parses_multiple_sources_and_bookmark_state() -> None:
    query = parse_post_query(
        {
            "sources": "1001,1002",
            "bookmark_state": "not_bookmarked",
        }
    )

    assert query.source_ids == ("1001", "1002")
    assert query.bookmark_state == "not_bookmarked"


def test_feed_filter_form_parses_inclusion_exclusion_and_source_ids() -> None:
    query = parse_post_query(
        {
            "tags": "Python, новости,python",
            "excluded_tags": "реклама, реклама",
            "sources": ("1001", "1002", "1001"),
            "excluded_sources": ("1003",),
        }
    )

    assert query.tag_keys == ("python", "новости")
    assert query.excluded_tag_keys == ("реклама",)
    assert query.source_ids == ("1001", "1002")
    assert query.excluded_source_ids == ("1003",)


def test_pin_expiration_converts_local_datetime_to_utc() -> None:
    from datetime import UTC, datetime

    value = "2026-11-09T06:45"
    expected = (
        datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    assert parse_pin_expiration(value) == expected
    assert parse_pin_expiration(None) is None


def test_invalid_pin_expiration_does_not_echo_submitted_text() -> None:
    secret_marker = "synthetic-private-time-value"

    with pytest.raises(ValueError) as error:
        parse_pin_expiration(secret_marker)

    assert secret_marker not in str(error.value)
