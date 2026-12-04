import os
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Event

from telegram_knowledge_base.adapters.telegram_export.inbox import (
    InboxFileError,
    inbox_file_size,
    list_directory_candidates,
    list_inbox_candidates,
    sha256_file,
)
from telegram_knowledge_base.adapters.telegram_export.parser import (
    parse_export,
)
from telegram_knowledge_base.application.ports import (
    ImportDirectoryStore,
    ImportSourceExcludedError,
    ImportStore,
)
from telegram_knowledge_base.domain.models import (
    ChannelExport,
    ExportKind,
    ImportProgress,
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
    if store.is_import_excluded(source.telegram_id):
        raise ImportSourceExcludedError("The selected source is excluded from import.")
    if store.source_enabled(source.telegram_id) is False:
        raise SourceDisabledError(
            "The selected source is disabled; enable it before importing."
        )


def import_export_inbox(
    store: ImportStore,
    inbox_dir: Path,
    *,
    limit: int = 50,
    extra_dirs: Sequence[Path] = (),
    progress_callback: Callable[[ImportProgress], None] | None = None,
    cancel_event: Event | None = None,
    excluded_source_ids: frozenset[str] | None = None,
    selected_source_ids: frozenset[str] | None = None,
    candidate_paths: Sequence[Path | None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> InboxImportReport:
    if limit < 1:
        raise ValueError("The inbox import limit must be positive.")

    candidates = (
        list(candidate_paths)
        if candidate_paths is not None
        else _collect_candidates(inbox_dir, extra_dirs)
    )
    candidate_sizes: list[int] = []
    for path in candidates:
        if path is None:
            candidate_sizes.append(0)
            continue
        try:
            candidate_sizes.append(inbox_file_size(path))
        except (InboxFileError, OSError):
            candidate_sizes.append(0)

    total_bytes = sum(candidate_sizes)
    results: list[InboxImportItem] = []
    seen_hashes: set[str] = set()
    attempted = 0
    deferred_hashes: set[str] = set()
    completed_bytes = 0
    completed_files = 0
    cancelled = False
    cancelled_remaining = 0
    imported_files = 0
    duplicate_files = 0
    disabled_files = 0
    error_files = 0
    excluded_files = 0

    def add_result(item: InboxImportItem) -> None:
        nonlocal imported_files, duplicate_files, disabled_files, error_files
        results.append(item)
        if item.status == "imported":
            imported_files += 1
        elif item.status == "duplicate":
            duplicate_files += 1
        elif item.status == "disabled":
            disabled_files += 1
        else:
            error_files += 1

    def process_candidate(path: Path | None) -> None:
        nonlocal attempted, excluded_files
        if path is None:
            add_result(
                InboxImportItem(status="error", error_category="directory_unavailable")
            )
            return
        try:
            content_sha256 = sha256_file(path)
        except InboxFileError as error:
            if attempted >= limit:
                deferred_hashes.add(str(path))
                return
            attempted += 1
            add_result(InboxImportItem(status="error", error_category=error.category))
            return
        except OSError:
            if attempted >= limit:
                deferred_hashes.add(str(path))
                return
            attempted += 1
            add_result(
                InboxImportItem(status="error", error_category="unreadable_file")
            )
            return

        if content_sha256 in seen_hashes:
            add_result(InboxImportItem(status="duplicate"))
            return
        if store.has_imported_export(content_sha256):
            return

        try:
            export = parse_export(path)
        except ValueError:
            if attempted >= limit:
                deferred_hashes.add(content_sha256)
                return
            attempted += 1
            add_result(InboxImportItem(status="error", error_category="invalid_export"))
            return
        except OSError:
            if attempted >= limit:
                deferred_hashes.add(content_sha256)
                return
            attempted += 1
            add_result(
                InboxImportItem(status="error", error_category="unreadable_file")
            )
            return

        if (
            excluded_source_ids is not None
            and export.source.telegram_id in excluded_source_ids
        ) or store.is_import_excluded(export.source.telegram_id):
            excluded_files += 1
            return
        if selected_source_ids is not None and (
            export.source.telegram_id not in selected_source_ids
        ):
            return
        if attempted >= limit:
            deferred_hashes.add(content_sha256)
            return
        seen_hashes.add(content_sha256)

        attempted += 1

        try:
            _validate_export(store, export)
            new_posts = store.save_inbox_import(
                export.source,
                export.posts,
                content_sha256,
                skipped_messages=export.skipped_messages,
            )
        except ImportSourceExcludedError:
            excluded_files += 1
        except SourceDisabledError:
            add_result(InboxImportItem(status="disabled"))
        except ValueError:
            add_result(InboxImportItem(status="error", error_category="invalid_export"))
        except OSError:
            add_result(
                InboxImportItem(status="error", error_category="unreadable_file")
            )
        else:
            add_result(
                InboxImportItem(
                    status="imported",
                    source_title=export.source.title,
                    new_posts=new_posts,
                    existing_posts=len(export.posts) - new_posts,
                    skipped_messages=export.skipped_messages,
                )
            )

    for index, (path, file_size) in enumerate(
        zip(candidates, candidate_sizes, strict=True)
    ):
        if (cancel_event is not None and cancel_event.is_set()) or (
            cancel_check is not None and cancel_check()
        ):
            cancelled = True
            cancelled_remaining = len(candidates) - index
            break

        process_candidate(path)
        completed_files += 1
        completed_bytes = min(total_bytes, completed_bytes + file_size)
        if progress_callback is not None:
            progress_callback(
                ImportProgress(
                    total_bytes=total_bytes,
                    completed_bytes=completed_bytes,
                    total_files=len(candidates),
                    completed_files=completed_files,
                    imported_files=imported_files,
                    duplicate_files=duplicate_files,
                    disabled_files=disabled_files,
                    error_files=error_files,
                    remaining_files=(
                        len(candidates) - completed_files + len(deferred_hashes)
                    ),
                    excluded_files=excluded_files,
                )
            )

    return InboxImportReport(
        files=results,
        remaining_count=len(deferred_hashes) + cancelled_remaining,
        total_bytes=total_bytes,
        completed_bytes=completed_bytes,
        total_files=len(candidates),
        completed_files=completed_files,
        imported_files=imported_files,
        duplicate_files=duplicate_files,
        disabled_files=disabled_files,
        error_files=error_files,
        excluded_files=excluded_files,
        cancelled=cancelled,
    )


def registered_import_roots(store: ImportDirectoryStore) -> list[Path]:
    return [Path(item.path) for item in store.list_import_directories()]


def inbox_has_candidates(store: ImportDirectoryStore, inbox_dir: Path) -> bool:
    return bool(_collect_candidates(inbox_dir, registered_import_roots(store)))


def inbox_candidate_paths(
    store: ImportDirectoryStore, inbox_dir: Path
) -> list[Path | None]:
    return _collect_candidates(inbox_dir, registered_import_roots(store))


def _collect_candidates(
    inbox_dir: Path, extra_dirs: Sequence[Path]
) -> list[Path | None]:
    collected: list[Path | None] = []
    seen_files: set[str] = set()
    seen_roots: set[str] = set()

    def add(paths: list[Path]) -> None:
        for path in paths:
            key = _path_key(path)
            if key not in seen_files:
                seen_files.add(key)
                collected.append(path)

    add(list_inbox_candidates(inbox_dir))
    for root in extra_dirs:
        root_key = _path_key(root)
        if root_key in seen_roots:
            continue
        seen_roots.add(root_key)
        try:
            available = root.is_dir()
        except OSError:
            available = False
        if not available:
            collected.append(None)
            continue
        add(list_directory_candidates(root))
    return collected


def _path_key(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return os.path.normcase(str(resolved)).casefold()
