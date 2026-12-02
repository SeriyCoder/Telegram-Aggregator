from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from telegram_knowledge_base.adapters.telegram_export.inbox import (
    InboxFileError,
    inbox_file_size,
)
from telegram_knowledge_base.application.importing import (
    import_export_inbox,
    inbox_candidate_paths,
)
from telegram_knowledge_base.application.ports import KnowledgeJobStore, TaggingEngine
from telegram_knowledge_base.application.tagging import (
    analyze_source_tags,
    apply_tagging_run,
    process_saved_hashtags,
)
from telegram_knowledge_base.domain.models import (
    ImportProgress,
    KnowledgeCycleReport,
    KnowledgeJobMode,
    SchedulerSettings,
)

_IMPORT_BATCH_SIZE = 50


def run_knowledge_cycle(
    store: KnowledgeJobStore,
    engine: TaggingEngine,
    inbox_dir: Path,
    *,
    settings: SchedulerSettings,
    extra_dirs: Sequence[Path] = (),
    selected_source_ids: Sequence[str] | None = None,
    batch_until_exhausted: bool = False,
    now: Callable[[], datetime],
    should_cancel: Callable[[], bool] | None = None,
    stage_callback: Callable[[str], None] | None = None,
    progress_callback: Callable[[ImportProgress], None] | None = None,
) -> KnowledgeCycleReport:
    if selected_source_ids is not None:
        selected = frozenset(source_id for source_id in selected_source_ids)
        if not selected or any(not source_id.strip() for source_id in selected):
            raise ValueError("Select at least one source.")
    else:
        selected = None

    excluded = frozenset(item.telegram_id for item in store.list_scheduler_exclusions())
    imported_files = excluded_files = error_files = remaining_files = new_posts = 0
    cancelled = False

    def cancelled_now() -> bool:
        return should_cancel is not None and should_cancel()

    if stage_callback is not None:
        stage_callback("import")
    if batch_until_exhausted and selected is None:
        candidates = inbox_candidate_paths(store, inbox_dir)
        candidate_sizes = (
            [_candidate_size(path) for path in candidates]
            if progress_callback is not None
            else []
        )
        total_bytes = sum(candidate_sizes)
        bytes_before_batch = 0
        for offset in range(0, len(candidates), _IMPORT_BATCH_SIZE):
            if cancelled_now():
                cancelled = True
                remaining_files += len(candidates) - offset
                break
            batch = candidates[offset : offset + _IMPORT_BATCH_SIZE]

            def batch_progress(
                progress: ImportProgress,
                *,
                batch_offset: int = offset,
                byte_offset: int = bytes_before_batch,
                prior_imported: int = imported_files,
                prior_excluded: int = excluded_files,
                prior_errors: int = error_files,
            ) -> None:
                if progress_callback is not None:
                    progress_callback(
                        replace(
                            progress,
                            total_bytes=total_bytes,
                            completed_bytes=byte_offset + progress.completed_bytes,
                            total_files=len(candidates),
                            completed_files=batch_offset + progress.completed_files,
                            imported_files=prior_imported + progress.imported_files,
                            excluded_files=prior_excluded + progress.excluded_files,
                            error_files=prior_errors + progress.error_files,
                            remaining_files=max(
                                0,
                                len(candidates)
                                - batch_offset
                                - progress.completed_files,
                            ),
                        )
                    )

            report = import_export_inbox(
                store,
                inbox_dir,
                extra_dirs=extra_dirs,
                excluded_source_ids=excluded,
                candidate_paths=batch,
                cancel_check=cancelled_now,
                progress_callback=batch_progress
                if progress_callback is not None
                else None,
            )
            imported_files += report.imported_files
            excluded_files += report.excluded_files
            error_files += report.error_files
            new_posts += sum(item.new_posts for item in report.files)
            remaining_files += report.remaining_count
            if candidate_sizes:
                bytes_before_batch += sum(candidate_sizes[offset : offset + len(batch)])
            if report.cancelled:
                cancelled = True
                remaining_files += len(candidates) - offset - len(batch)
                break
    else:
        report = import_export_inbox(
            store,
            inbox_dir,
            extra_dirs=extra_dirs,
            excluded_source_ids=excluded,
            selected_source_ids=selected,
            cancel_check=cancelled_now,
            progress_callback=progress_callback,
        )
        imported_files = report.imported_files
        excluded_files = report.excluded_files
        error_files = report.error_files
        remaining_files = report.remaining_count
        new_posts = sum(item.new_posts for item in report.files)
        cancelled = report.cancelled

    enabled_sources = {
        source.telegram_id
        for source in store.list_sources()
        if source.enabled and source.telegram_id not in excluded
    }
    if selected is not None:
        enabled_sources.intersection_update(selected)
    post_counts = store.count_posts_by_source()
    source_ids = sorted(
        source_id for source_id in enabled_sources if post_counts.get(source_id, 0)
    )

    sources_processed = source_errors = suggestions = applied = 0
    successful_sources: list[str] = []
    for source_id in source_ids:
        if cancelled_now():
            cancelled = True
            break
        if stage_callback is not None:
            stage_callback("hashtags")
        hashtag_result = process_saved_hashtags(store, [source_id]).sources[0]
        if hashtag_result.error_category is not None:
            source_errors += 1
            store.save_knowledge_job_source_result(
                source_id,
                tagging_run_id=None,
                new_posts=0,
                suggestions=0,
                applied_assignments=0,
                error_category=hashtag_result.error_category,
            )
            continue
        try:
            if stage_callback is not None:
                stage_callback("analysis")
            run = analyze_source_tags(
                store,
                engine,
                source_id,
                settings.minimum_confidence,
                settings.minimum_suggestion_coverage,
                include_suggestions=True,
                include_assignments=True,
                assignment_scope="all",
            )
            suggestions += run.suggestions_count
            applied_count = 0
            if (
                settings.mode is KnowledgeJobMode.AUTOTAG
                and store.get_scheduler_settings().mode is KnowledgeJobMode.AUTOTAG
            ):
                if stage_callback is not None:
                    stage_callback("apply")
                applied_count = apply_tagging_run(store, run.id)
            applied += applied_count
        except (OSError, ValueError):
            source_errors += 1
            store.save_knowledge_job_source_result(
                source_id,
                tagging_run_id=None,
                new_posts=0,
                suggestions=0,
                applied_assignments=0,
                error_category="source_error",
            )
            continue
        sources_processed += 1
        successful_sources.append(source_id)
        store.save_knowledge_job_source_result(
            source_id,
            tagging_run_id=run.id,
            new_posts=post_counts.get(source_id, 0),
            suggestions=run.suggestions_count,
            applied_assignments=applied_count,
            error_category=None,
        )

    checked_at = _format_timestamp(now())
    store.save_scheduler_check(
        checked_at,
        successful_sources,
        full=selected is None and source_errors == 0 and error_files == 0,
        new_posts=new_posts,
    )

    status: Literal["completed", "completed_with_errors", "cancelled"] = (
        "cancelled"
        if cancelled
        else "completed_with_errors"
        if error_files or source_errors
        else "completed"
    )
    return KnowledgeCycleReport(
        imported_files=imported_files,
        excluded_files=excluded_files,
        error_files=error_files,
        remaining_files=remaining_files,
        new_posts=new_posts,
        sources_processed=sources_processed,
        source_errors=source_errors,
        suggestions=suggestions,
        applied_assignments=applied,
        status=status,
    )


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("The cycle clock must return a timezone-aware timestamp.")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _candidate_size(path: Path | None) -> int:
    if path is None:
        return 0
    try:
        return inbox_file_size(path)
    except (InboxFileError, OSError):
        return 0
