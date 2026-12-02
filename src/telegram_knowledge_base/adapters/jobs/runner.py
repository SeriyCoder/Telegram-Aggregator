import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread
from typing import cast
from uuid import uuid4

from telegram_knowledge_base.adapters.storage.lock import AccountInUse, AccountLock
from telegram_knowledge_base.application.importing import registered_import_roots
from telegram_knowledge_base.application.jobs import run_knowledge_cycle
from telegram_knowledge_base.application.ports import KnowledgeJobStore, TaggingEngine
from telegram_knowledge_base.domain.models import (
    ImportProgress,
    KnowledgeCycleReport,
    KnowledgeJobStage,
    KnowledgeJobState,
)

_ACTIVE_STATUSES = frozenset({"queued", "running", "cancel_requested"})
_LOGGER = logging.getLogger(__name__)


class KnowledgeJobBusy(Exception):
    pass


class KnowledgeJobRunner:
    def __init__(
        self,
        repository: KnowledgeJobStore,
        engine: TaggingEngine,
        data_dir: Path,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.repository = repository
        self.engine = engine
        self.data_dir = data_dir
        self._now = now
        self._thread: Thread | None = None
        self._cancel_event: Event | None = None

    def run_sync(
        self,
        *,
        selected_source_ids: list[str] | None = None,
        scheduled: bool = False,
    ) -> KnowledgeCycleReport:
        lock = AccountLock(self.data_dir / "inbox-import.lock")
        try:
            lock.__enter__()
        except AccountInUse:
            raise KnowledgeJobBusy from None
        job_id = uuid4().hex
        self._recover_locked()
        state = self._new_state(job_id, scheduled=scheduled)
        self.repository.save_knowledge_job_state(state)
        event = Event()
        try:
            return self._execute(
                job_id,
                selected_source_ids,
                event,
                batch_until_exhausted=not scheduled and selected_source_ids is None,
            )
        finally:
            lock.__exit__(None, None, None)

    def start_background(self, selected_source_ids: list[str] | None = None) -> str:
        lock = AccountLock(self.data_dir / "inbox-import.lock")
        try:
            lock.__enter__()
        except AccountInUse:
            raise KnowledgeJobBusy from None
        job_id = uuid4().hex
        self._recover_locked()
        self.repository.save_knowledge_job_state(self._new_state(job_id))
        event = Event()
        worker = Thread(
            target=self._run_background,
            args=(lock, job_id, selected_source_ids, event),
            name="tkb-knowledge-cycle",
            daemon=True,
        )
        try:
            worker.start()
        except RuntimeError:
            state = self.repository.get_knowledge_job_state()
            if state is not None and state.job_id == job_id:
                self.repository.save_knowledge_job_state(
                    replace(
                        state,
                        status="failed",
                        stage="completed",
                        updated_at=self._timestamp(),
                        error_category="worker_start_failed",
                    )
                )
            lock.__exit__(None, None, None)
            raise RuntimeError(
                "The local processing job could not be started."
            ) from None
        self._thread = worker
        self._cancel_event = event
        return job_id

    def join(self, timeout: float | None = None) -> bool:
        worker = self._thread
        if worker is None:
            return True
        worker.join(timeout)
        return not worker.is_alive()

    def request_cancel(self) -> bool:
        state = self.repository.get_knowledge_job_state()
        if state is None:
            return False
        requested = self.repository.request_knowledge_job_cancellation(state.job_id)
        if requested and self._cancel_event is not None:
            self._cancel_event.set()
        return requested

    def recover_interrupted(self) -> None:
        lock = AccountLock(self.data_dir / "inbox-import.lock")
        try:
            lock.__enter__()
        except AccountInUse:
            return
        try:
            self._recover_locked()
        finally:
            lock.__exit__(None, None, None)

    def _run_background(
        self,
        lock: AccountLock,
        job_id: str,
        selected_source_ids: list[str] | None,
        cancel_event: Event,
    ) -> None:
        try:
            self._execute(
                job_id,
                selected_source_ids,
                cancel_event,
                batch_until_exhausted=selected_source_ids is None,
            )
        except Exception:
            _LOGGER.error("Background knowledge processing failed; details withheld.")
        finally:
            if self._cancel_event is cancel_event:
                self._cancel_event = None
            lock.__exit__(None, None, None)

    def _execute(
        self,
        job_id: str,
        selected_source_ids: list[str] | None,
        cancel_event: Event,
        *,
        batch_until_exhausted: bool,
    ) -> KnowledgeCycleReport:
        state = self.repository.get_knowledge_job_state()
        if state is None or state.job_id != job_id:
            raise RuntimeError("The local processing job state is unavailable.")
        self.repository.save_knowledge_job_state(
            replace(
                state, status="running", stage="import", updated_at=self._timestamp()
            )
        )
        settings = self.repository.get_scheduler_settings()

        def set_stage(stage: str) -> None:
            current = self.repository.get_knowledge_job_state()
            if current is None or current.job_id != job_id:
                return
            self.repository.save_knowledge_job_state(
                replace(
                    current,
                    stage=cast(KnowledgeJobStage, stage),
                    updated_at=self._timestamp(),
                )
            )

        def save_progress(progress: ImportProgress) -> None:
            current = self.repository.get_knowledge_job_state()
            if current is None or current.job_id != job_id:
                return
            self.repository.save_knowledge_job_state(
                replace(
                    current,
                    updated_at=self._timestamp(),
                    total_bytes=progress.total_bytes,
                    completed_bytes=progress.completed_bytes,
                    total_files=progress.total_files,
                    completed_files=progress.completed_files,
                    imported_files=progress.imported_files,
                    excluded_files=progress.excluded_files,
                    error_files=progress.error_files,
                    remaining_files=progress.remaining_files,
                )
            )

        try:
            report = run_knowledge_cycle(
                self.repository,
                self.engine,
                self.data_dir / "inbox",
                settings=settings,
                extra_dirs=registered_import_roots(self.repository),
                selected_source_ids=selected_source_ids,
                batch_until_exhausted=batch_until_exhausted,
                now=self._now,
                should_cancel=lambda: (
                    cancel_event.is_set()
                    or self.repository.knowledge_job_cancellation_requested(job_id)
                ),
                stage_callback=set_stage,
                progress_callback=save_progress,
            )
        except Exception:
            self._finish_failed(job_id)
            raise

        current = self.repository.get_knowledge_job_state()
        if current is not None and current.job_id == job_id:
            self.repository.save_knowledge_job_state(
                replace(
                    current,
                    status=report.status,
                    stage="completed",
                    updated_at=self._timestamp(),
                    error_category=(
                        "cycle_errors"
                        if report.status == "completed_with_errors"
                        else None
                    ),
                    imported_files=report.imported_files,
                    excluded_files=report.excluded_files,
                    error_files=report.error_files,
                    remaining_files=report.remaining_files,
                    new_posts=report.new_posts,
                    sources_processed=report.sources_processed,
                    source_errors=report.source_errors,
                    suggestions=report.suggestions,
                    applied_assignments=report.applied_assignments,
                )
            )
        return report

    def _finish_failed(self, job_id: str) -> None:
        state = self.repository.get_knowledge_job_state()
        if state is not None and state.job_id == job_id:
            self.repository.save_knowledge_job_state(
                replace(
                    state,
                    status="failed",
                    stage="completed",
                    updated_at=self._timestamp(),
                    error_category="unexpected_error",
                )
            )

    def _recover_locked(self) -> None:
        state = self.repository.get_knowledge_job_state()
        if state is not None and state.status in _ACTIVE_STATUSES:
            self.repository.save_knowledge_job_state(
                replace(
                    state,
                    status="interrupted",
                    stage="completed",
                    updated_at=self._timestamp(),
                    error_category="interrupted",
                )
            )

    def _new_state(self, job_id: str, *, scheduled: bool = False) -> KnowledgeJobState:
        timestamp = self._timestamp()
        return KnowledgeJobState(
            job_id=job_id,
            status="queued",
            stage="queued",
            started_at=timestamp,
            updated_at=timestamp,
            origin="scheduled" if scheduled else "manual",
        )

    def _timestamp(self) -> str:
        value = self._now()
        if value.tzinfo is None:
            raise ValueError("The job clock must return a timezone-aware timestamp.")
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
