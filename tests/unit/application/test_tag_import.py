import csv
import io
from pathlib import Path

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


def test_bundled_taxonomy_csv_has_expected_shape_and_rule_count() -> None:
    import telegram_knowledge_base.application.tagging as tagging

    parse_seed = getattr(tagging, "parse_tag_taxonomy_seed", None)
    assert callable(parse_seed), "The application must validate bundled taxonomy CSVs."

    root = Path(__file__).resolve().parents[3]
    taxonomy_csv = (root / "doc" / "reference" / "tag-taxonomy-v1.csv").read_text(
        encoding="utf-8"
    )
    keywords_csv = (root / "doc" / "reference" / "tag-keywords-v1.csv").read_text(
        encoding="utf-8"
    )

    seed = parse_seed(taxonomy_csv, keywords_csv)

    assert len({item.level1 for item in seed.tags}) == 9
    assert len({(item.level1, item.level2) for item in seed.tags}) == 26
    assert len(seed.tags) == 64
    assert len(seed.rules) == 897


def test_taxonomy_csv_rejects_keyword_for_unknown_tag() -> None:
    import telegram_knowledge_base.application.tagging as tagging

    parse_seed = getattr(tagging, "parse_tag_taxonomy_seed", None)
    assert callable(parse_seed), "The application must validate bundled taxonomy CSVs."

    root = Path(__file__).resolve().parents[3]
    taxonomy_csv = (root / "doc" / "reference" / "tag-taxonomy-v1.csv").read_text(
        encoding="utf-8"
    )
    keywords_csv = (root / "doc" / "reference" / "tag-keywords-v1.csv").read_text(
        encoding="utf-8"
    )
    rows = list(csv.reader(io.StringIO(keywords_csv)))
    rows[1][0] = "unknown taxonomy tag"
    invalid_keywords = io.StringIO()
    csv.writer(invalid_keywords, lineterminator="\n").writerows(rows)

    with pytest.raises(ValueError):
        parse_seed(taxonomy_csv, invalid_keywords.getvalue())
