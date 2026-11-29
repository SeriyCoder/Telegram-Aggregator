from pathlib import Path

from telegram_knowledge_base.adapters.telegram_export.inbox import (
    InboxFileError,
    list_inbox_candidates,
    sha256_file,
)
from telegram_knowledge_base.adapters.telegram_export.parser import (
    parse_export,
)
from telegram_knowledge_base.application.ports import ImportStore
from telegram_knowledge_base.domain.models import (
    ChannelExport,
    ExportKind,
    ImportReport,
    InboxImportItem,
    InboxImportReport,
)


class SourceDisabledError(Exception):
    pass


def import_channel_export(store: ImportStore, export: ChannelExport) -> ImportReport:
    _validate_export(store, export)
    source = export.source
    new_posts = store.save_import(source, export.posts)
    return ImportReport(
        channel_title=source.title,
        new_posts=new_posts,
        existing_posts=len(export.posts) - new_posts,
        skipped_messages=export.skipped_messages,
    )


def _validate_export(store: ImportStore, export: ChannelExport) -> None:
    source = export.source
    valid_channel = export.kind is ExportKind.CHANNEL and source.is_channel
    valid_discussion = (
        export.kind is ExportKind.DISCUSSION_GROUP and not source.is_channel
    )
    if not valid_channel and not valid_discussion:
        raise ValueError("Only channel exports can be imported.")
    if store.source_enabled(source.telegram_id) is False:
        raise SourceDisabledError(
            "The selected source is disabled; enable it before importing."
        )


def import_export_inbox(
    store: ImportStore, inbox_dir: Path, *, limit: int = 50
) -> InboxImportReport:
    if limit < 1:
        raise ValueError("The inbox import limit must be positive.")

    results: list[InboxImportItem] = []
    seen_hashes: set[str] = set()
    attempted = 0
    deferred_hashes: set[str] = set()

    for path in list_inbox_candidates(inbox_dir):
        try:
            content_sha256 = sha256_file(path)
        except InboxFileError as error:
            if attempted >= limit:
                deferred_hashes.add(str(path))
                continue
            attempted += 1
            results.append(
                InboxImportItem(status="error", error_category=error.category)
            )
            continue
        except OSError:
            if attempted >= limit:
                deferred_hashes.add(str(path))
                continue
            attempted += 1
            results.append(
                InboxImportItem(status="error", error_category="unreadable_file")
            )
            continue

        if content_sha256 in seen_hashes:
            results.append(InboxImportItem(status="duplicate"))
            continue
        if store.has_imported_export(content_sha256):
            continue
        seen_hashes.add(content_sha256)

        if attempted >= limit:
            deferred_hashes.add(content_sha256)
            continue
        attempted += 1

        try:
            export = parse_export(path)
            _validate_export(store, export)
            new_posts = store.save_inbox_import(
                export.source,
                export.posts,
                content_sha256,
                skipped_messages=export.skipped_messages,
            )
        except SourceDisabledError:
            results.append(InboxImportItem(status="disabled"))
        except ValueError:
            results.append(
                InboxImportItem(status="error", error_category="invalid_export")
            )
        except OSError:
            results.append(
                InboxImportItem(status="error", error_category="unreadable_file")
            )
        else:
            results.append(
                InboxImportItem(
                    status="imported",
                    source_title=export.source.title,
                    new_posts=new_posts,
                    existing_posts=len(export.posts) - new_posts,
                    skipped_messages=export.skipped_messages,
                )
            )

    return InboxImportReport(
        files=results,
        remaining_count=len(deferred_hashes),
    )
