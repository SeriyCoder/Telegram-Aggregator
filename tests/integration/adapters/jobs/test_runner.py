import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from telegram_knowledge_base.adapters.storage.lock import AccountLock
from telegram_knowledge_base.adapters.storage.repository import Repository
from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _document(channel_id: int, title: str) -> str:
    return json.dumps(
        {
            "id": channel_id,
            "name": title,
            "type": "public_channel",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date_unixtime": "1767225600",
                    "text": f"synthetic {title}",
                    "text_entities": [],
                }
            ],
        }
    )


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    (folder / "inbox").mkdir(parents=True)
    (folder / "inbox" / "alpha.json").write_text(
        _document(111, "Alpha"), encoding="utf-8"
    )
    return folder


@pytest.fixture
def repository(data_dir: Path) -> Repository:
    database = data_dir / "knowledge.sqlite3"
    initialize_database(database)
    return Repository(database)


def _runner(repository: Repository, data_dir: Path):
    from telegram_knowledge_base.adapters.jobs.runner import KnowledgeJobRunner

    return KnowledgeJobRunner(
        repository, LocalTaggingEngine(), data_dir, now=lambda: NOW
    )


def _running_state(job_id: str):
    from telegram_knowledge_base.domain.models import KnowledgeJobState

    return KnowledgeJobState(
        job_id=job_id,
        status="running",
        stage="import",
        started_at="2026-12-01T08:00:00Z",
        updated_at="2026-12-01T08:00:00Z",
    )


def test_sync_cycle_records_safe_final_state(
    repository: Repository, data_dir: Path
) -> None:
    report = _runner(repository, data_dir).run_sync()

    state = repository.get_knowledge_job_state()
    assert report.imported_files == 1
    assert state is not None
    assert state.status == "completed"
    assert state.imported_files == 1
    assert state.new_posts == 1
    assert state.total_files == 1
    assert state.completed_files == 1
    assert state.total_bytes == (data_dir / "inbox" / "alpha.json").stat().st_size
    assert state.completed_bytes == state.total_bytes
    assert str(data_dir) not in repr(state)
    assert "synthetic" not in repr(state)


def test_scheduled_cycle_skips_persistently_excluded_channel_and_records_counts(
    repository: Repository, data_dir: Path
) -> None:
    from telegram_knowledge_base.domain.models import Post, Source

    repository.save_import(
        Source("111", None, "Alpha", True, True),
        [Post(1, "synthetic removed post", "2026-01-01T00:00:00Z")],
    )
    repository.delete_sources(["111"])
    (data_dir / "inbox" / "beta.json").write_text(
        _document(222, "Beta"), encoding="utf-8"
    )

    report = _runner(repository, data_dir).run_sync()

    state = repository.get_knowledge_job_state()
    assert report.excluded_files == 1
    assert report.imported_files == 1
    assert {source.telegram_id for source in repository.list_sources()} == {"222"}
    assert state is not None
    assert state.excluded_files == 1
    assert state.imported_files == 1
    assert str(data_dir) not in repr(state)
    assert "synthetic" not in repr(state)


def test_cycle_refuses_to_start_while_import_lock_is_held(
    repository: Repository, data_dir: Path
) -> None:
    from telegram_knowledge_base.adapters.jobs.runner import KnowledgeJobBusy

    runner = _runner(repository, data_dir)
    with AccountLock(data_dir / "inbox-import.lock"):
        with pytest.raises(KnowledgeJobBusy):
            runner.run_sync()
        with pytest.raises(KnowledgeJobBusy):
            runner.start_background()

    assert repository.count_posts() == 0
    assert repository.get_knowledge_job_state() is None


def test_background_cycle_completes_and_releases_lock(
    repository: Repository, data_dir: Path
) -> None:
    runner = _runner(repository, data_dir)

    job_id = runner.start_background()
    assert runner.join(timeout=30)

    state = repository.get_knowledge_job_state()
    assert state is not None
    assert state.job_id == job_id
    assert state.status == "completed"
    with AccountLock(data_dir / "inbox-import.lock"):
        pass


def test_cancel_request_is_stored_for_the_active_job(
    repository: Repository, data_dir: Path
) -> None:
    repository.save_knowledge_job_state(_running_state("active-job"))

    assert _runner(repository, data_dir).request_cancel() is True

    assert repository.knowledge_job_cancellation_requested("active-job") is True


def test_interrupted_running_state_is_marked_without_resuming_work(
    repository: Repository, data_dir: Path
) -> None:
    repository.save_knowledge_job_state(_running_state("lost-job"))

    _runner(repository, data_dir).recover_interrupted()

    state = repository.get_knowledge_job_state()
    assert state is not None
    assert state.job_id == "lost-job"
    assert state.status == "interrupted"
    assert repository.count_posts() == 0
