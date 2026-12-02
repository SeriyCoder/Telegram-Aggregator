import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from telegram_knowledge_base.domain.models import SchedulerFrequency

_TASK_NAME = r"\TelegramKnowledgeBase-ExportProcessing"
_NAMESPACE = {"task": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class ScheduleUnavailable(Exception):
    pass


@dataclass(frozen=True, slots=True)
class ScheduleStatus:
    state: Literal["missing", "ready", "disabled", "mismatch"]
    next_run_at: datetime | None


def _run(arguments: Sequence[str]) -> tuple[int, bytes]:
    try:
        completed = subprocess.run(
            arguments,
            check=False,
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        raise ScheduleUnavailable(
            "The Windows scheduled task is unavailable."
        ) from None
    return completed.returncode, completed.stdout


class WindowsTaskScheduler:
    def __init__(
        self,
        run: Callable[[Sequence[str]], tuple[int, bytes]] = _run,
        python_executable: Path | None = None,
        data_dir: Path | None = None,
    ) -> None:
        if python_executable is None or data_dir is None:
            raise ValueError(
                "A local Python executable and data directory are required."
            )
        if not python_executable.is_absolute() or not data_dir.is_absolute():
            raise ValueError("Task paths must be absolute.")
        self._run = run
        self._python_executable = python_executable
        self._data_dir = data_dir
        if any(
            '"' in str(item) or "\n" in str(item)
            for item in (python_executable, data_dir)
        ):
            raise ValueError("Task paths are invalid.")

    @property
    def _command(self) -> str:
        return f'"{self._python_executable}" {self._task_arguments}'

    @property
    def _task_arguments(self) -> str:
        return (
            "-m telegram_knowledge_base jobs run --scheduled "
            f'--data-dir "{self._data_dir}"'
        )

    def register(self, frequency: SchedulerFrequency) -> None:
        arguments = [
            "schtasks",
            "/Create",
            "/TN",
            _TASK_NAME,
            "/TR",
            self._command,
        ]
        if frequency is SchedulerFrequency.QUARTER_HOUR:
            arguments.extend(["/SC", "MINUTE", "/MO", "15"])
        elif frequency is SchedulerFrequency.DAILY:
            arguments.extend(["/SC", "DAILY", "/MO", "1"])
        else:
            arguments.extend(["/SC", "HOURLY", "/MO", str(frequency.minutes // 60)])
        arguments.append("/F")
        self._invoke(arguments)

    def disable(self) -> None:
        self._invoke(["schtasks", "/Change", "/TN", _TASK_NAME, "/DISABLE"])

    def status(self, frequency: SchedulerFrequency, now: datetime) -> ScheduleStatus:
        try:
            code, output = self._run(["schtasks", "/Query", "/TN", _TASK_NAME, "/XML"])
        except (OSError, subprocess.SubprocessError, ScheduleUnavailable):
            return ScheduleStatus("mismatch", None)
        if code != 0:
            return ScheduleStatus("missing", None)
        try:
            root = ET.fromstring(output)
            settings_enabled = (
                root.findtext("task:Settings/task:Enabled", namespaces=_NAMESPACE)
                == "true"
            )
            if not settings_enabled:
                return ScheduleStatus("disabled", None)
            command = root.findtext(
                "task:Actions/task:Exec/task:Command", namespaces=_NAMESPACE
            )
            args = root.findtext(
                "task:Actions/task:Exec/task:Arguments", namespaces=_NAMESPACE
            )
            if (
                command is None
                or args is None
                or Path(command).resolve() != self._python_executable.resolve()
                or args != self._task_arguments
            ):
                return ScheduleStatus("mismatch", None)
            trigger = root.find("task:Triggers/*", _NAMESPACE)
            if trigger is None:
                return ScheduleStatus("mismatch", None)
            trigger_enabled = trigger.findtext("task:Enabled", namespaces=_NAMESPACE)
            if trigger_enabled == "false":
                return ScheduleStatus("disabled", None)
            start_text = trigger.findtext("task:StartBoundary", namespaces=_NAMESPACE)
            if start_text is None:
                return ScheduleStatus("mismatch", None)
            start = datetime.fromisoformat(start_text.replace("Z", "+00:00"))
            if start.tzinfo is not None and now.tzinfo is None:
                now = now.astimezone(start.tzinfo).replace(tzinfo=None)
            elif start.tzinfo is None and now.tzinfo is not None:
                now = now.replace(tzinfo=None)
            if frequency is SchedulerFrequency.DAILY:
                if trigger.tag.rsplit("}", 1)[-1] != "CalendarTrigger":
                    return ScheduleStatus("mismatch", None)
                interval_text = trigger.findtext(
                    "task:ScheduleByDay/task:DaysInterval",
                    namespaces=_NAMESPACE,
                )
                if interval_text != "1":
                    return ScheduleStatus("mismatch", None)
                next_run = start
                while next_run <= now:
                    next_run += timedelta(days=1)
            else:
                interval_text = trigger.findtext(
                    "task:Repetition/task:Interval", namespaces=_NAMESPACE
                )
                expected_interval = (
                    f"PT{frequency.minutes // 60}H"
                    if frequency.minutes % 60 == 0
                    else f"PT{frequency.minutes}M"
                )
                if interval_text != expected_interval:
                    return ScheduleStatus("mismatch", None)
                interval = timedelta(minutes=frequency.minutes)
                next_run = start
                if next_run <= now:
                    elapsed = now - next_run
                    next_run += (elapsed // interval + 1) * interval
            return ScheduleStatus("ready", next_run)
        except (ET.ParseError, OSError, TypeError, ValueError, OverflowError):
            return ScheduleStatus("mismatch", None)

    def _invoke(self, arguments: list[str]) -> None:
        try:
            code, _ = self._run(arguments)
        except (OSError, subprocess.SubprocessError, ScheduleUnavailable):
            raise ScheduleUnavailable(
                "The Windows scheduled task could not be changed."
            ) from None
        if code != 0:
            raise ScheduleUnavailable(
                "The Windows scheduled task could not be changed."
            )
