from telegram_knowledge_base.domain.tagging import (
    EffectiveTag,
    TagAssignment,
    TagOrigin,
    merge_effective_tags,
    preview_context_assignments,
)


def test_empty_context_preview_has_no_assignments() -> None:
    assert (
        preview_context_assignments([], minimum_confidence=0.8, blocked=frozenset())
        == ()
    )


def test_same_tag_is_visible_once_with_all_origins_preserved() -> None:
    assignments = [
        TagAssignment("1001", 1, 7, TagOrigin.MANUAL),
        TagAssignment("1001", 1, 7, TagOrigin.RULE),
        TagAssignment("1001", 1, 7, TagOrigin.CONTEXT, 0.92),
    ]

    assert merge_effective_tags(assignments) == (
        EffectiveTag(
            7,
            frozenset({TagOrigin.MANUAL, TagOrigin.RULE, TagOrigin.CONTEXT}),
            0.92,
        ),
    )


def test_manual_block_excludes_only_selected_post_tag_from_context_preview() -> None:
    blocked_assignment = TagAssignment("1001", 1, 7, TagOrigin.CONTEXT, 0.95)
    other_assignment = TagAssignment("1001", 2, 7, TagOrigin.CONTEXT, 0.90)

    assert preview_context_assignments(
        [blocked_assignment, other_assignment],
        minimum_confidence=0.8,
        blocked=frozenset({("1001", 1, 7)}),
    ) == (other_assignment,)


def test_context_preview_accepts_threshold_and_deduplicates_maximum_batch() -> None:
    threshold_match = TagAssignment("1001", 1, 7, TagOrigin.CONTEXT, 0.8)
    below_threshold = TagAssignment("1001", 2, 7, TagOrigin.CONTEXT, 0.79)
    repeated = [threshold_match] * 500 + [below_threshold]

    assert preview_context_assignments(
        repeated, minimum_confidence=0.8, blocked=frozenset()
    ) == (threshold_match,)


def test_hashtag_extraction_ignores_empty_and_invalid_tokens() -> None:
    import telegram_knowledge_base.domain.tagging as tagging

    extract = getattr(tagging, "extract_hashtags", None)
    assert callable(extract), "The domain must expose local hashtag extraction."

    longest = "x" * 64
    too_long = "y" * 65
    text = (
        f"#Новости, #topic_2 #A1 #{longest} #{too_long} "
        "https://example.org/#url-fragment x#embedded #_"
    )

    assert extract("") == ()
    assert extract(text) == ("Новости", "topic_2", "A1", longest)


def test_hashtag_origin_keeps_manual_origin_when_effective_tags_are_merged() -> None:
    hashtag = getattr(TagOrigin, "HASHTAG", None)
    assert hashtag is not None, "Hashtag provenance must be a distinct tag origin."

    merged = merge_effective_tags(
        [
            TagAssignment("1001", 1, 7, TagOrigin.MANUAL),
            TagAssignment("1001", 1, 7, hashtag),
        ]
    )

    assert len(merged) == 1
    assert {origin.value for origin in merged[0].origins} == {"manual", "hashtag"}


def test_dictionary_scoring_counts_boundary_checked_markers_once() -> None:
    import telegram_knowledge_base.domain.tagging as tagging

    rule_type = getattr(tagging, "DictionaryTagRule", None)
    score = getattr(tagging, "score_dictionary_tags", None)
    assert callable(rule_type), "Dictionary rules must have a typed domain model."
    assert callable(score), "The domain must expose deterministic dictionary scoring."

    rules = (
        rule_type(
            tag_key="bitcoin",
            tag_name="Биткоин и Ethereum",
            stem="btc",
            weight=3,
            match="whole_word",
        ),
        rule_type(
            tag_key="oil",
            tag_name="Нефть и газ",
            stem="газ",
            weight=1,
            match="word_start",
        ),
    )

    results = score("BTC btcx; BTC, газопровод и магазин", rules)

    assert [(item.tag_key, item.score, item.matched_terms) for item in results] == [
        ("bitcoin", 3, ("btc",)),
        ("oil", 1, ("газ",)),
    ]


def test_dictionary_scoring_returns_no_matches_for_empty_text() -> None:
    import telegram_knowledge_base.domain.tagging as tagging

    rule_type = getattr(tagging, "DictionaryTagRule", None)
    score = getattr(tagging, "score_dictionary_tags", None)
    assert callable(rule_type), "Dictionary rules must have a typed domain model."
    assert callable(score), "The domain must expose deterministic dictionary scoring."

    rule = rule_type(
        tag_key="bitcoin",
        tag_name="Биткоин и Ethereum",
        stem="btc",
        weight=3,
        match="whole_word",
    )

    assert score("", (rule,)) == ()


def test_dictionary_scoring_orders_equal_scores_deterministically() -> None:
    import telegram_knowledge_base.domain.tagging as tagging

    rule_type = getattr(tagging, "DictionaryTagRule", None)
    score = getattr(tagging, "score_dictionary_tags", None)
    assert callable(rule_type), "Dictionary rules must have a typed domain model."
    assert callable(score), "The domain must expose deterministic dictionary scoring."

    rules = (
        rule_type(
            tag_key="zeta",
            tag_name="Zeta",
            stem="zeta",
            weight=1,
            match="whole_word",
        ),
        rule_type(
            tag_key="alpha",
            tag_name="Alpha",
            stem="alpha",
            weight=1,
            match="whole_word",
        ),
    )

    assert [item.tag_key for item in score("zeta alpha", rules)] == ["alpha", "zeta"]
