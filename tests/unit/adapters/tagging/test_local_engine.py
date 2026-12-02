from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
from telegram_knowledge_base.domain.tagging import (
    TaggingPost,
    TagProfile,
    preview_context_assignments,
)


def test_local_engine_suggests_repeated_topic_and_assigns_approved_profile() -> None:
    posts = [
        TaggingPost("9001", 1, "Python data SQLite analysis"),
        TaggingPost("9001", 2, "Python data local workflow"),
        TaggingPost("9001", 3, "Economics and policy"),
    ]
    engine = LocalTaggingEngine()

    suggestions = engine.suggest_tags(posts, [])
    python = next(item for item in suggestions if item.key == "python data")
    assignments = engine.assign_tags(
        posts,
        [TagProfile(7, "Python", ("Python",), (), ())],
    )

    assert python.occurrences == 2
    assert {assignment.message_id for assignment in assignments} == {1, 2}


def test_local_engine_returns_all_posts_that_support_a_suggestion() -> None:
    posts = [
        TaggingPost("9001", index, "python storage alpha beta") for index in range(1, 7)
    ] + [
        TaggingPost("9001", index, "economics market gamma delta")
        for index in range(7, 13)
    ]

    suggestion = next(
        item
        for item in LocalTaggingEngine().suggest_tags(posts, [])
        if item.key == "python storage"
    )

    assert suggestion.evidence == tuple(("9001", index) for index in range(1, 7))


def test_suggestion_spans_include_intervening_stopwords_without_losing_offsets() -> (
    None
):
    posts = [
        TaggingPost("9001", 1, "Python and storage alpha beta"),
        TaggingPost("9001", 2, "Python and storage alpha beta"),
        TaggingPost("9001", 3, "economics market gamma delta"),
        TaggingPost("9001", 4, "economics market gamma delta"),
    ]

    suggestion = next(
        item
        for item in LocalTaggingEngine().suggest_tags(posts, [])
        if item.key == "python storage"
    )

    assert tuple(
        posts[message_id - 1].text[start:end]
        for _, message_id, start, end in suggestion.evidence_spans
        if message_id in {1, 2}
    ) == ("Python and storage", "Python and storage")


def test_ten_post_confidence_example_matches_the_explained_thresholds() -> None:
    texts = [
        "Выборы президента",
        "Выборы в стране",
        "Результаты выборов",
        "Выборы парламента",
        "Президент подписал закон",
        "Президент обсудил закон",
        "Закон президента",
        "Экономика",
        "Кино",
        "Погода",
    ]
    posts = [
        TaggingPost("9001", index, text) for index, text in enumerate(texts, start=1)
    ]
    profile = TagProfile(7, "выборы", ("выборы",), (), ("Выборы президента и закон",))

    assignments = LocalTaggingEngine().assign_tags(posts, [profile])

    assert {item.message_id: item.confidence for item in assignments} == {
        1: 0.95,
        2: 0.95,
        3: 0.95,
        4: 0.95,
        5: 0.425,
        6: 0.425,
        7: 0.566667,
    }
    assert (
        len(
            preview_context_assignments(
                assignments, minimum_confidence=0.35, blocked=frozenset()
            )
        )
        == 7
    )
    assert (
        len(
            preview_context_assignments(
                assignments, minimum_confidence=0.65, blocked=frozenset()
            )
        )
        == 4
    )
    assert (
        len(
            preview_context_assignments(
                assignments, minimum_confidence=0.95, blocked=frozenset()
            )
        )
        == 4
    )


def test_single_function_words_never_become_tag_suggestions() -> None:
    posts = [
        TaggingPost("9001", 1, "Того кто уже всё время"),
        TaggingPost("9001", 2, "Его кто ещё вчера"),
    ]

    suggestions = LocalTaggingEngine().suggest_tags(posts, [])

    assert suggestions == []


def test_common_social_phrases_never_become_tag_suggestions() -> None:
    posts = [
        TaggingPost("9001", 1, "Самом деле каждый день"),
        TaggingPost("9001", 2, "Самом деле каждый день"),
        TaggingPost("9001", 3, "Регистрация тут"),
        TaggingPost("9001", 4, "Регистрация тут"),
        TaggingPost("9001", 5, "Шаббат шалом"),
        TaggingPost("9001", 6, "Шаббат шалом"),
        TaggingPost("9001", 7, "Речь идёт о регистрации"),
        TaggingPost("9001", 8, "Речь идёт о регистрации"),
        TaggingPost("9001", 9, "Около тысячи человек"),
        TaggingPost("9001", 10, "Около тысячи человек"),
        TaggingPost("9001", 11, "Светлой памяти"),
        TaggingPost("9001", 12, "Светлой памяти"),
    ]

    assert LocalTaggingEngine().suggest_tags(posts, []) == []


def test_prime_minister_inflections_are_one_canonical_phrase() -> None:
    posts = [
        TaggingPost("9001", 1, "Премьер-министр выступил"),
        TaggingPost("9001", 2, "Премьера министра представили"),
        TaggingPost("9001", 3, "Премьер министра ответил"),
    ]

    suggestions = LocalTaggingEngine().suggest_tags(posts, [])

    canonical = next(item for item in suggestions if item.key == "премьер министр")
    assert canonical.evidence_spans == (
        ("9001", 1, 0, len("Премьер-министр")),
        (
            "9001",
            2,
            0,
            len("Премьера министра"),
        ),
        ("9001", 3, 0, len("Премьер министра")),
    )
    assert all("премьера министр" != item.key for item in suggestions)


def test_rejected_keys_are_excluded_before_top_suggestions_are_selected() -> None:
    posts = [
        TaggingPost("9001", 1, "Python data SQL queries"),
        TaggingPost("9001", 2, "Python data SQL queries"),
        TaggingPost("9001", 3, "Python data SQL queries"),
    ]

    suggestions = LocalTaggingEngine().suggest_tags(
        posts,
        [],
        frozenset({"python data"}),
    )

    assert all(item.key != "python data" for item in suggestions)
    assert any(item.key == "sql queries" for item in suggestions)


def test_ben_gvir_inflection_uses_one_canonical_phrase() -> None:
    posts = [
        TaggingPost("9001", 1, "Бен Гвира выступил"),
        TaggingPost("9001", 2, "Бен Гвир ответил"),
        TaggingPost("9001", 3, "О Бен Гвире сообщили"),
    ]

    suggestions = LocalTaggingEngine().suggest_tags(posts, [])

    canonical = next(item for item in suggestions if item.key == "бен гвир")
    assert tuple(
        (message_id, posts[message_id - 1].text[start:end])
        for _, message_id, start, end in canonical.evidence_spans
    ) == (
        (1, "Бен Гвира"),
        (2, "Бен Гвир"),
        (3, "Бен Гвире"),
    )
    assert all(item.key != "бен гвира" for item in suggestions)


def test_channel_footer_and_subscribe_are_not_suggestions() -> None:
    posts = [
        TaggingPost(
            "9001",
            1,
            "Новости рынка\nПелливерт\nПодписаться",
        ),
        TaggingPost(
            "9001",
            2,
            "Рынок растёт\nПелливерт\nПодписаться",
        ),
        TaggingPost(
            "9001",
            3,
            "Рынок меняется\nПелливерт\nПодписаться",
        ),
    ]

    suggestions = LocalTaggingEngine().suggest_tags(posts, [])
    keys = {suggestion.key for suggestion in suggestions}

    assert "пелливерт" not in keys
    assert "пелливерт подписаться" not in keys
    assert "подписаться" not in keys


def test_common_words_and_source_wide_single_terms_are_not_suggestions() -> None:
    posts = [
        TaggingPost(
            "9001",
            index,
            "Уже лет все обсуждают события",
        )
        for index in range(1, 121)
    ]
    for index in range(1, 25):
        posts[index - 1] = TaggingPost(
            "9001",
            index,
            f"{posts[index - 1].text} Израиль политика безопасности",
        )

    suggestions = LocalTaggingEngine().suggest_tags(posts, [])
    keys = {suggestion.key for suggestion in suggestions}

    assert keys.isdisjoint({"уже", "лет", "все"})
    assert "израиль" not in keys
    assert "политика безопасность" in keys


def test_url_only_and_link_with_short_caption_are_not_tagged() -> None:
    posts = [
        TaggingPost("9001", 1, "https://youtu.be/bJ2L5LVcwhc?si=private"),
        TaggingPost("9001", 2, "Видео: https://youtu.be/bJ2L5LVcwhc"),
        TaggingPost("9001", 3, "Python анализ данных в SQLite"),
    ]
    engine = LocalTaggingEngine()

    assert not any(
        suggestion.key in {"youtu", "https", "видео"}
        for suggestion in engine.suggest_tags(posts, [])
    )
    assignments = engine.assign_tags(
        posts,
        [TagProfile(7, "Python", ("Python",), (), ())],
    )
    assert {assignment.message_id for assignment in assignments} == {3}


def test_t_me_link_only_posts_are_excluded_from_tagging() -> None:
    posts = [
        TaggingPost("9001", 1, "t.me/python_data"),
        TaggingPost("9001", 2, "t.me/python"),
    ]
    engine = LocalTaggingEngine()

    assert engine.suggest_tags(posts, []) == []
    assert (
        engine.assign_tags(
            posts,
            [TagProfile(7, "Python", ("Python",), (), ())],
        )
        == []
    )
