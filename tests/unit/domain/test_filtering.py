import pytest

from telegram_knowledge_base.domain.filtering import (
    SearchTerms,
    normalize_phrase,
    normalize_tag_key,
    parse_search_terms,
    parse_search_tokens,
    validate_query,
)
from telegram_knowledge_base.domain.models import PostQuery


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, SearchTerms((), (), ())),
        ("", SearchTerms((), (), ())),
        (" , --- , !!! ,", SearchTerms((), (), ())),
        ("Галах, ИТОН", SearchTerms(("галах", "итон"), (), ())),
        ("  Python   News , «NOW()» ", SearchTerms(("python news", "now()"), (), ())),
        ("\"python\", 'c++'", SearchTerms(("python", "c++"), (), ())),
        ("итон, ИТОН, Итон", SearchTerms(("итон",), (), ())),
        ("ИИ, ai, II, Ai", SearchTerms((), ("ии", "ai", "ii"), ())),
        ("ок, xy, python, ок", SearchTerms(("python",), (), ("ок", "xy"))),
        ("OR", SearchTerms((), (), ("or",))),
        ("ab c", SearchTerms(("ab c",), (), ())),
    ],
)
def test_udr2_search_text_splits_into_substrings_words_and_skipped_parts(
    raw: str | None, expected: SearchTerms
) -> None:
    assert parse_search_terms(raw) == expected


def test_udr2_search_terms_report_whether_text_condition_applies() -> None:
    assert parse_search_terms("итон").active
    assert parse_search_terms("ИИ").active
    assert not parse_search_terms("ок, xy").active
    assert not parse_search_terms(None).active


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Python   News  ", "python news"),
        ("ЁЛКА", "ёлка"),
        ("Israe\u0301l", "israél"),
        ("  política / local  ", "política / local"),
    ],
)
def test_tag_keys_are_stable_unicode_names(raw: str, expected: str) -> None:
    assert normalize_tag_key(raw) == expected


@pytest.mark.parametrize("raw", ["", " ", "\t\r\n"])
def test_empty_tag_name_is_rejected(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_tag_key(raw)


def test_rule_phrase_is_trimmed_and_case_preserving() -> None:
    assert normalize_phrase("  Чистая энергия  ") == "Чистая энергия"


@pytest.mark.parametrize("raw", ["", " ", "\t\r\n"])
def test_empty_literal_phrase_is_rejected(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_phrase(raw)


def test_search_text_becomes_safe_unicode_tokens_without_operators() -> None:
    assert parse_search_tokens('Python "новости" AND now() OR FTS5') == (
        "python",
        "новости",
        "and",
        "now",
        "or",
        "fts5",
    )


@pytest.mark.parametrize("raw", [None, "", " --- !!! "])
def test_empty_or_punctuation_only_search_has_no_tokens(
    raw: str | None,
) -> None:
    assert parse_search_tokens(raw) == ()


def test_query_rejects_invalid_page_size_and_dates() -> None:
    with pytest.raises(ValueError):
        validate_query(PostQuery(limit=0))
    with pytest.raises(ValueError):
        validate_query(PostQuery(limit=501))
    with pytest.raises(ValueError):
        validate_query(
            PostQuery(
                published_from="2026-02-01T00:00:00Z",
                published_to="2026-01-01T00:00:00Z",
            )
        )


def test_query_normalizes_tag_keys_and_preserves_order_without_duplicates() -> None:
    query = validate_query(
        PostQuery(tag_keys=(" Python ", "python", "Политика"), limit=50)
    )

    assert query.tag_keys == ("python", "политика")


def test_query_rejects_a_nonlocal_content_cursor() -> None:
    with pytest.raises(ValueError):
        validate_query(PostQuery(cursor="https://example.invalid/private-post"))


def test_query_preserves_multiple_sources_and_bookmark_state() -> None:
    query = validate_query(
        PostQuery(
            source_ids=("1001", "1002"),
            bookmark_state="not_bookmarked",
            tag_keys=(" Python ",),
        )
    )

    assert query.source_ids == ("1001", "1002")
    assert query.bookmark_state == "not_bookmarked"
    assert query.tag_keys == ("python",)


def test_query_normalizes_excluded_tags_and_sources_without_duplicates() -> None:
    query = validate_query(
        PostQuery(
            tag_keys=(" Python ",),
            excluded_tag_keys=(" SPAM ", "spam", "Новости"),
            source_ids=(" 1001 ", "1002", "1001"),
            excluded_source_ids=(" 1002 ", "1002"),
        )
    )

    assert query.tag_keys == ("python",)
    assert query.excluded_tag_keys == ("spam", "новости")
    assert query.source_ids == ("1001", "1002")
    assert query.excluded_source_ids == ("1002",)


def test_query_rejects_an_unknown_bookmark_state() -> None:
    with pytest.raises(ValueError):
        validate_query(PostQuery(bookmark_state="sometimes"))  # type: ignore[arg-type]


def test_query_accepts_the_maximum_page_size() -> None:
    assert validate_query(PostQuery(limit=500)).limit == 500
