import sqlite3


def test_backfill_reports_source_failure_without_stopping_other_sources() -> None:
    from telegram_knowledge_base.application import tagging
    from telegram_knowledge_base.application.ports import HashtagProcessingFailure

    process = getattr(tagging, "process_saved_hashtags", None)
    assert callable(process), "The application must expose explicit hashtag backfill."

    private_text = "synthetic-private-post-content"

    class Store:
        def process_saved_hashtags_for_source(self, source_id: str) -> tuple[int, int]:
            if source_id == "1002":
                try:
                    raise sqlite3.IntegrityError(private_text)
                except sqlite3.IntegrityError as error:
                    raise HashtagProcessingFailure("storage_error") from error
            return 2, 3

    report = process(Store(), ["1001", "1002"])

    assert [
        (
            result.source_id,
            result.new_tags,
            result.new_assignments,
            result.error_category is not None,
        )
        for result in report.sources
    ] == [
        ("1001", 2, 3, False),
        ("1002", 0, 0, True),
    ]
    assert private_text not in repr(report)
