import pytest

from telegram_knowledge_base.application.tagging import parse_tag_catalog_import


def test_catalog_import_rejects_unknown_fields_duplicate_names_and_size_overflow() -> (
    None
):
    with pytest.raises(ValueError):
        parse_tag_catalog_import('{"tags":[{"name":"Topic","assignments":[]}]}')
    with pytest.raises(ValueError):
        parse_tag_catalog_import('{"tags":[{"name":"Topic","aliases":["topic"]}]}')
    with pytest.raises(ValueError):
        parse_tag_catalog_import('{"tags":[{"name":"Topic"}],"tags":[]}')
    with pytest.raises(ValueError):
        parse_tag_catalog_import(
            '{"tags":[{"name":"Topic","definition":"'
            + ("x" * (2 * 1024 * 1024))
            + '"}]}'
        )


def test_catalog_import_accepts_only_the_declared_structure() -> None:
    items = parse_tag_catalog_import(
        '{"tags":[{"name":"Topic","aliases":["Topic alias"],'
        '"definition":"Local definition","groups":["Research"],"examples":[]}]}'
    )

    assert len(items) == 1
    assert items[0].name == "Topic"
    assert items[0].aliases == ("Topic alias",)
    assert items[0].groups == ("Research",)
