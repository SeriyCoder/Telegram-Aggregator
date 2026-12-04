import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from telegram_knowledge_base.adapters.storage.repository import Repository
from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
from telegram_knowledge_base.domain.models import PostQuery
from telegram_knowledge_base.domain.tagging import (
    TagAssignment,
    TaggingPost,
    TagOrigin,
    TagProfile,
    TagSuggestionCandidate,
)

START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class FakeEngine:
    version = "fake-cycle-engine"

    def __init__(
        self,
        *,
        on_assign: Callable[[str], None] | None = None,
        failing_sources: frozenset[str] = frozenset(),
    ) -> None:
        self.on_assign = on_assign
        self.failing_sources = failing_sources
        self.analyzed: list[str] = []

    def suggest_tags(
        self,
        posts: list[TaggingPost],
        profiles: list[TagProfile],
        excluded_keys: frozenset[str] = frozenset(),
    ) -> list[TagSuggestionCandidate]:
        if not posts:
            return []
        first = posts[0]
        return [
            TagSuggestionCandidate(
                "Синтетическая тема",
                "синтетическая тема",
                0.9,
                len(posts),
                ((first.source_id, first.message_id),),
            )
        ]

    def assign_tags(
        self, posts: list[TaggingPost], profiles: list[TagProfile]
    ) -> list[TagAssignment]:
        source_ids = {post.source_id for post in posts}
        for source_id in source_ids:
            self.analyzed.append(source_id)
            if source_id in self.failing_sources:
                raise ValueError("synthetic source failure")
            if self.on_assign is not None:
                self.on_assign(source_id)
        return [
            TagAssignment(
                post.source_id, post.message_id, profile.tag_id, TagOrigin.CONTEXT, 0.9
            )
            for post in posts
            for profile in profiles
        ]


def _document(channel_id: int, title: str, count: int = 1, offset: int = 0) -> str:
    return json.dumps(
        {
            "id": channel_id,
            "name": title,
            "type": "public_channel",
            "messages": [
                {
                    "id": offset + index + 1,
                    "type": "message",
                    "date_unixtime": str(1_767_225_600 + offset + index),
                    "text": f"synthetic {title} post {offset + index}",
                    "text_entities": [],
                }
                for index in range(count)
            ],
        }
    )


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    database = tmp_path / "knowledge.sqlite3"
    initialize_database(database)
    return Repository(database)


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    folder = tmp_path / "inbox"
    folder.mkdir()
    return folder


def _clock(value: datetime) -> Callable[[], datetime]:
    return lambda: value


def _context_assignments(repository: Repository, source_id: str) -> int:
    page = repository.query_posts(PostQuery(source_id=source_id, limit=100))
    return sum(
        TagOrigin.CONTEXT in effective.origins
        for record in page.items
        for effective in record.tag_origins
    )


@pytest.mark.deferred
def test_new_database_starts_with_schedule_off_preview_and_hourly_interval(
    repository: Repository,
) -> None:
    from telegram_knowledge_base.domain.models import (
        KnowledgeJobMode,
        SchedulerFrequency,
    )

    settings = repository.get_scheduler_settings()

    assert settings.enabled is False
    assert settings.mode is KnowledgeJobMode.PREVIEW
    assert settings.frequency is SchedulerFrequency.HOURLY
    assert settings.minimum_confidence == 0.65
    assert settings.minimum_suggestion_coverage == 0.05
    assert settings.telegram_refresh_enabled is False


def test_scheduler_frequencies_are_the_five_presets() -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    assert [item.minutes for item in SchedulerFrequency] == [15, 60, 360, 720, 1440]


def test_preview_cycle_imports_and_prepares_preview_without_context_assignments(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    tag = repository.create_tag("Approved", "approved", None)
    (inbox / "alpha.json").write_text(_document(111, "Alpha", 2), encoding="utf-8")
    settings = repository.get_scheduler_settings()

    report = run_knowledge_cycle(
        repository, FakeEngine(), inbox, settings=settings, now=_clock(START)
    )

    assert report.status == "completed"
    assert report.imported_files == 1
    assert report.new_posts == 2
    assert report.applied_assignments == 0
    runs = repository.list_tagging_runs("111")
    assert len(runs) == 1
    assert runs[0].status == "preview"
    assert runs[0].assignment_scope == "all"
    assert {item.tag.id for item in repository.list_tag_previews(runs[0].id)} == {
        tag.id
    }
    assert _context_assignments(repository, "111") == 0


def test_udr06_paused_source_skips_import_and_cycle_until_resumed(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.importing import import_export_inbox
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    repository.create_tag("Approved", "approved", None)
    first = inbox / "alpha.json"
    first.write_text(_document(111, "Alpha"), encoding="utf-8")
    assert import_export_inbox(repository, inbox).imported_files == 1
    second = inbox / "alpha-next.json"
    second.write_text(_document(111, "Alpha", offset=10), encoding="utf-8")
    repository.set_enabled("111", False)
    engine = FakeEngine()

    paused = run_knowledge_cycle(
        repository,
        engine,
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START),
    )
    assert paused.new_posts == 0
    assert paused.sources_processed == 0
    assert repository.count_posts() == 1
    assert engine.analyzed == []

    repository.set_enabled("111", True)
    resumed = run_knowledge_cycle(
        repository,
        engine,
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START + timedelta(hours=1)),
    )
    assert resumed.new_posts == 1
    assert resumed.sources_processed == 1
    assert repository.count_posts() == 2
    assert engine.analyzed == ["111"]


def test_autotag_cycle_applies_only_its_own_preview_of_approved_tags(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle
    from telegram_knowledge_base.domain.models import KnowledgeJobMode

    repository.create_tag("Approved", "approved", None)
    (inbox / "alpha.json").write_text(_document(111, "Alpha", 2), encoding="utf-8")
    from telegram_knowledge_base.application.importing import import_export_inbox

    import_export_inbox(repository, inbox)
    old_preview = repository.save_tagging_analysis(
        "111", "manual-engine", 0.5, [], [], 0.05, "all"
    )
    settings = repository.get_scheduler_settings()
    repository.save_scheduler_settings(
        type(settings)(
            enabled=False,
            frequency=settings.frequency,
            mode=KnowledgeJobMode.AUTOTAG,
            minimum_confidence=settings.minimum_confidence,
            minimum_suggestion_coverage=settings.minimum_suggestion_coverage,
        )
    )

    report = run_knowledge_cycle(
        repository,
        FakeEngine(),
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START),
    )

    assert report.applied_assignments == 2
    assert _context_assignments(repository, "111") == 2
    runs = {run.id: run for run in repository.list_tagging_runs("111")}
    assert runs[old_preview.id].status == "preview"
    assert [run.status for run in runs.values() if run.id != old_preview.id] == [
        "applied"
    ]
    pending = repository.list_tag_suggestions("111", status="pending")
    assert [item.name for item in pending] == ["Синтетическая тема"]
    assert [tag.key for tag in repository.list_tags()] == ["approved"]


def test_switching_to_preview_during_cycle_prevents_next_apply(
    repository: Repository, inbox: Path
) -> None:
    from dataclasses import replace

    from telegram_knowledge_base.application.jobs import run_knowledge_cycle
    from telegram_knowledge_base.domain.models import KnowledgeJobMode

    repository.create_tag("Approved", "approved", None)
    (inbox / "alpha.json").write_text(_document(111, "Alpha"), encoding="utf-8")
    autotag = replace(
        repository.get_scheduler_settings(), mode=KnowledgeJobMode.AUTOTAG
    )
    repository.save_scheduler_settings(autotag)

    def switch_to_preview(source_id: str) -> None:
        repository.save_scheduler_settings(
            replace(autotag, mode=KnowledgeJobMode.PREVIEW)
        )

    report = run_knowledge_cycle(
        repository,
        FakeEngine(on_assign=switch_to_preview),
        inbox,
        settings=autotag,
        now=_clock(START),
    )

    assert report.applied_assignments == 0
    assert _context_assignments(repository, "111") == 0


def test_excluded_channel_is_not_imported_or_analyzed_but_counted_separately(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    (inbox / "alpha.json").write_text(_document(111, "Alpha"), encoding="utf-8")
    excluded = inbox / "beta.json"
    excluded.write_text(_document(222, "Beta"), encoding="utf-8")
    repository.set_scheduler_exclusions(["222"])
    engine = FakeEngine()

    report = run_knowledge_cycle(
        repository,
        engine,
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START),
    )

    assert report.imported_files == 1
    assert report.excluded_files == 1
    assert report.error_files == 0
    assert {source.telegram_id for source in repository.list_sources()} == {"111"}
    assert not repository.has_imported_export(sha256_file(excluded))
    assert set(engine.analyzed) == {"111"}


def test_selected_check_processes_only_selected_allowed_sources(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.importing import import_export_inbox
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    for channel_id, title in ((111, "Alpha"), (222, "Beta"), (333, "Gamma")):
        (inbox / f"{title}.json").write_text(
            _document(channel_id, title), encoding="utf-8"
        )
    import_export_inbox(repository, inbox)
    repository.set_scheduler_exclusions(["333"])
    engine = FakeEngine()

    report = run_knowledge_cycle(
        repository,
        engine,
        inbox,
        settings=repository.get_scheduler_settings(),
        selected_source_ids=["111", "333"],
        now=_clock(START),
    )

    assert set(engine.analyzed) == {"111"}
    assert report.sources_processed == 1
    assert [item.telegram_id for item in repository.list_scheduler_exclusions()] == [
        "333"
    ]


def test_empty_selection_is_refused_instead_of_processing_all(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    (inbox / "alpha.json").write_text(_document(111, "Alpha"), encoding="utf-8")
    engine = FakeEngine()

    with pytest.raises(ValueError):
        run_knowledge_cycle(
            repository,
            engine,
            inbox,
            settings=repository.get_scheduler_settings(),
            selected_source_ids=[],
            now=_clock(START),
        )

    assert repository.count_posts() == 0
    assert engine.analyzed == []


def test_manual_full_cycle_drains_finite_backlog_and_tags_each_source_once(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    for index in range(60):
        (inbox / f"{index:02}.json").write_text(
            _document(5000 + index % 3, f"Channel {index % 3}", offset=index),
            encoding="utf-8",
        )
    engine = FakeEngine()
    progress = []

    report = run_knowledge_cycle(
        repository,
        engine,
        inbox,
        settings=repository.get_scheduler_settings(),
        batch_until_exhausted=True,
        now=_clock(START),
        progress_callback=progress.append,
    )

    assert report.imported_files == 60
    assert report.remaining_files == 0
    assert repository.count_posts() == 60
    assert sorted(engine.analyzed) == ["5000", "5001", "5002"]
    assert progress[-1].total_files == 60
    assert progress[-1].completed_files == 60
    assert progress[-1].completed_bytes == progress[-1].total_bytes


def test_single_scheduled_cycle_keeps_the_fifty_file_limit(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    for index in range(60):
        (inbox / f"{index:02}.json").write_text(
            _document(6000 + index, f"Channel {index}"), encoding="utf-8"
        )

    report = run_knowledge_cycle(
        repository,
        FakeEngine(),
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START),
    )

    assert report.imported_files == 50
    assert report.remaining_files == 10


def test_cancellation_stops_before_next_source_and_keeps_finished_work(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    for channel_id, title in ((111, "Alpha"), (222, "Beta")):
        (inbox / f"{title}.json").write_text(
            _document(channel_id, title), encoding="utf-8"
        )
    engine = FakeEngine()

    report = run_knowledge_cycle(
        repository,
        engine,
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START),
        should_cancel=lambda: len(engine.analyzed) >= 1,
    )

    assert report.status == "cancelled"
    assert len(engine.analyzed) == 1
    assert repository.count_posts() == 2
    assert len(repository.list_tagging_runs()) == 1


def test_source_failure_is_reported_without_stopping_other_sources(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    for channel_id, title in ((111, "Alpha"), (222, "Beta")):
        (inbox / f"{title}.json").write_text(
            _document(channel_id, title), encoding="utf-8"
        )

    report = run_knowledge_cycle(
        repository,
        FakeEngine(failing_sources=frozenset({"111"})),
        inbox,
        settings=repository.get_scheduler_settings(),
        now=_clock(START),
    )

    assert report.status == "completed_with_errors"
    assert report.source_errors == 1
    assert report.sources_processed == 1
    assert "synthetic source failure" not in repr(report)
    checked = {
        item.telegram_id: item.last_checked_at
        for item in repository.list_source_check_summaries()
    }
    assert checked["111"] is None
    assert checked["222"] == "2026-12-01T09:00:00Z"


def test_check_times_distinguish_full_selected_and_no_new_data_after_idle_days(
    repository: Repository, inbox: Path
) -> None:
    from telegram_knowledge_base.application.jobs import run_knowledge_cycle

    for channel_id, title in ((111, "Alpha"), (222, "Beta")):
        (inbox / f"{title}.json").write_text(
            _document(channel_id, title), encoding="utf-8"
        )
    settings = repository.get_scheduler_settings()
    run_knowledge_cycle(
        repository, FakeEngine(), inbox, settings=settings, now=_clock(START)
    )
    later = START + timedelta(days=3)

    run_knowledge_cycle(
        repository,
        FakeEngine(),
        inbox,
        settings=settings,
        selected_source_ids=["111"],
        now=_clock(later),
    )

    times = repository.get_scheduler_check_times()
    checked = {
        item.telegram_id: item.last_checked_at
        for item in repository.list_source_check_summaries()
    }
    assert times.last_full_check_at == "2026-12-01T09:00:00Z"
    assert times.last_new_data_at == "2026-12-01T09:00:00Z"
    assert checked == {"111": "2026-12-04T09:00:00Z", "222": "2026-12-01T09:00:00Z"}

    run_knowledge_cycle(
        repository, FakeEngine(), inbox, settings=settings, now=_clock(later)
    )

    times = repository.get_scheduler_check_times()
    assert times.last_full_check_at == "2026-12-04T09:00:00Z"
    assert times.last_new_data_at == "2026-12-01T09:00:00Z"
