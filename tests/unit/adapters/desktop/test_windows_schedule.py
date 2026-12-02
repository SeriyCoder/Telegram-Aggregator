from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pytest

PYTHONW = Path(r"C:\Program Files\Python313\pythonw.exe")
DATA_DIR = Path(r"C:\Local Data\Telegram Knowledge Base")
COMMAND = (
    f'"{PYTHONW}" -m telegram_knowledge_base jobs run --scheduled '
    f'--data-dir "{DATA_DIR}"'
)


class FakeRunner:
    def __init__(self, *responses: tuple[int, bytes]) -> None:
        self.responses = list(responses) or [(0, b"")]
        self.calls: list[list[str]] = []

    def __call__(self, arguments: Sequence[str]) -> tuple[int, bytes]:
        self.calls.append(list(arguments))
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def _scheduler(runner: FakeRunner):
    from telegram_knowledge_base.adapters.desktop.windows_schedule import (
        WindowsTaskScheduler,
    )

    return WindowsTaskScheduler(
        run=runner, python_executable=PYTHONW, data_dir=DATA_DIR
    )


def _task_xml(
    *,
    interval: str | None = "PT1H",
    enabled: str = "true",
    arguments: str = (
        f'-m telegram_knowledge_base jobs run --scheduled --data-dir "{DATA_DIR}"'
    ),
    daily: bool = False,
) -> bytes:
    if daily:
        trigger = (
            "<CalendarTrigger><StartBoundary>2026-12-01T09:00:00</StartBoundary>"
            "<Enabled>true</Enabled><ScheduleByDay><DaysInterval>1</DaysInterval>"
            "</ScheduleByDay></CalendarTrigger>"
        )
    else:
        trigger = (
            "<TimeTrigger><Repetition>"
            f"<Interval>{interval}</Interval>"
            "<StopAtDurationEnd>false</StopAtDurationEnd></Repetition>"
            "<StartBoundary>2026-12-01T09:00:00</StartBoundary>"
            "<Enabled>true</Enabled></TimeTrigger>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<Task version="1.2" '
        'xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
        f"<Triggers>{trigger}</Triggers>"
        f"<Settings><Enabled>{enabled}</Enabled></Settings>"
        f"<Actions><Exec><Command>{PYTHONW}</Command>"
        f"<Arguments>{arguments}</Arguments></Exec></Actions></Task>"
    ).encode("utf-16")


@pytest.mark.parametrize(
    ("frequency", "schedule"),
    [
        ("15m", ["/SC", "MINUTE", "/MO", "15"]),
        ("1h", ["/SC", "HOURLY", "/MO", "1"]),
        ("6h", ["/SC", "HOURLY", "/MO", "6"]),
        ("12h", ["/SC", "HOURLY", "/MO", "12"]),
        ("24h", ["/SC", "DAILY", "/MO", "1"]),
    ],
)
def test_register_builds_safe_schtasks_command_for_each_preset(
    frequency: str, schedule: list[str]
) -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    runner = FakeRunner()

    _scheduler(runner).register(SchedulerFrequency(frequency))

    [call] = runner.calls
    assert call[:2] == ["schtasks", "/Create"]
    assert "/F" in call
    assert call[call.index("/TR") + 1] == COMMAND
    sc = call.index("/SC")
    assert call[sc : sc + 4] == schedule
    for forbidden in ("/RU", "/RP", "/NP", "/Z"):
        assert forbidden not in call


def test_disable_changes_existing_task_without_deleting_it() -> None:
    runner = FakeRunner()

    _scheduler(runner).disable()

    [call] = runner.calls
    assert call[:2] == ["schtasks", "/Change"]
    assert "/DISABLE" in call
    assert "/Delete" not in call


def test_failed_registration_raises_generic_error_without_command_output() -> None:
    from telegram_knowledge_base.adapters.desktop.windows_schedule import (
        ScheduleUnavailable,
    )
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    runner = FakeRunner((1, "ОШИБКА: secret C:\\private\\path".encode()))

    with pytest.raises(ScheduleUnavailable) as error:
        _scheduler(runner).register(SchedulerFrequency.HOURLY)

    assert "private" not in str(error.value)
    assert "secret" not in str(error.value)


def test_status_reports_missing_task() -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    status = _scheduler(FakeRunner((1, b""))).status(
        SchedulerFrequency.HOURLY, now=datetime(2026, 12, 1, 10, 30)
    )

    assert status.state == "missing"
    assert status.next_run_at is None


def test_status_reports_ready_task_and_next_run_from_its_interval() -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    runner = FakeRunner((0, _task_xml()))

    status = _scheduler(runner).status(
        SchedulerFrequency.HOURLY, now=datetime(2026, 12, 1, 10, 30)
    )

    assert runner.calls[0][:2] == ["schtasks", "/Query"]
    assert "/XML" in runner.calls[0]
    assert status.state == "ready"
    assert status.next_run_at == datetime(2026, 12, 1, 11, 0)


def test_status_reports_daily_task_next_run() -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    status = _scheduler(FakeRunner((0, _task_xml(daily=True)))).status(
        SchedulerFrequency.DAILY, now=datetime(2026, 12, 3, 10, 0)
    )

    assert status.state == "ready"
    assert status.next_run_at == datetime(2026, 12, 4, 9, 0)


def test_status_reports_disabled_task() -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    status = _scheduler(FakeRunner((0, _task_xml(enabled="false")))).status(
        SchedulerFrequency.HOURLY, now=datetime(2026, 12, 1, 10, 30)
    )

    assert status.state == "disabled"
    assert status.next_run_at is None


@pytest.mark.parametrize(
    "xml",
    [
        _task_xml(interval="PT6H"),
        _task_xml(arguments="-m telegram_knowledge_base serve"),
        b"not xml",
    ],
)
def test_status_reports_mismatch_for_changed_or_unreadable_task(xml: bytes) -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    status = _scheduler(FakeRunner((0, xml))).status(
        SchedulerFrequency.HOURLY, now=datetime(2026, 12, 1, 10, 30)
    )

    assert status.state == "mismatch"
    assert status.next_run_at is None
