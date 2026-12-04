import argparse
import getpass
import os
import sqlite3
import sys
from pathlib import Path

from telegram_knowledge_base.adapters.jobs.runner import (
    KnowledgeJobBusy,
    KnowledgeJobRunner,
)
from telegram_knowledge_base.adapters.storage.lock import AccountInUse, AccountLock
from telegram_knowledge_base.adapters.storage.repository import Repository
from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
from telegram_knowledge_base.adapters.telegram_export.parser import parse_export
from telegram_knowledge_base.application.auth import reset_password
from telegram_knowledge_base.application.importing import (
    SourceDisabledError,
    import_channel_export,
    import_export_inbox,
    registered_import_roots,
)
from telegram_knowledge_base.application.tagging import (
    analyze_source_tags,
    apply_tagging_run,
)
from telegram_knowledge_base.config.settings import Settings, load_settings


def _load_settings_for_arguments(arguments: argparse.Namespace) -> Settings:
    data_dir = getattr(arguments, "data_dir", None)
    if data_dir is None:
        return load_settings()
    candidate = Path(data_dir).expanduser()
    if not candidate.is_absolute():
        raise ValueError("The scheduled data directory must be absolute.")
    previous = os.environ.get("TKB_DATA_DIR")
    os.environ["TKB_DATA_DIR"] = str(candidate)
    try:
        return load_settings()
    finally:
        if previous is None:
            os.environ.pop("TKB_DATA_DIR", None)
        else:
            os.environ["TKB_DATA_DIR"] = previous


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="telegram-knowledge-base")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("login")
    source = commands.add_parser("source")
    source_commands = source.add_subparsers(dest="source_command", required=True)
    add = source_commands.add_parser("add")
    add.add_argument("address")
    source_commands.add_parser("list")
    for action in ("enable", "disable"):
        command = source_commands.add_parser(action)
        command.add_argument("source_id")
    sync = commands.add_parser("sync")
    sync.add_argument("source_id")
    load = commands.add_parser("import")
    load.add_argument("path")
    commands.add_parser("import-inbox")
    tagging = commands.add_parser("tagging")
    tagging_commands = tagging.add_subparsers(dest="tagging_command", required=True)
    analyze = tagging_commands.add_parser("analyze")
    analyze.add_argument("source_id")
    analyze.add_argument("--minimum-confidence", type=float, default=0.65)
    analyze.add_argument("--minimum-coverage", type=float, default=0.05)
    analyze.add_argument(
        "--assignment-scope",
        choices=("untagged", "lt2", "lt3", "all"),
        default="untagged",
    )
    apply = tagging_commands.add_parser("apply")
    apply.add_argument("run_id", type=int)
    jobs = commands.add_parser("jobs")
    job_commands = jobs.add_subparsers(dest="jobs_command", required=True)
    job_run = job_commands.add_parser("run")
    job_run.add_argument("--scheduled", action="store_true")
    job_run.add_argument("--data-dir")
    job_commands.add_parser("status")
    job_commands.add_parser("cancel")
    commands.add_parser("web")
    commands.add_parser("reset-password")
    commands.add_parser("status")
    return parser


def main() -> int:
    arguments = _parser().parse_args()
    if arguments.command in {"login", "sync"} or (
        arguments.command == "source" and arguments.source_command == "add"
    ):
        print(
            "Telegram access is disabled until platform requirements are clarified.",
            file=sys.stderr,
        )
        return 2

    try:
        settings = _load_settings_for_arguments(arguments)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.inbox_dir.mkdir(parents=True, exist_ok=True)
        if arguments.command == "reset-password":
            try:
                with AccountLock(settings.data_dir / "web-server.lock"):
                    initialize_database(settings.database_path)
                    repository = Repository(settings.database_path)
                    if not repository.has_password_verifier():
                        print(
                            "Local password is not configured. "
                            "Complete GUI setup first.",
                            file=sys.stderr,
                        )
                        return 1
                    if not sys.stdin.isatty():
                        print(
                            "Password reset requires an interactive local console.",
                            file=sys.stderr,
                        )
                        return 1
                    password = getpass.getpass("New local password: ")
                    confirmation = getpass.getpass("Confirm new local password: ")
                    if password != confirmation:
                        raise ValueError("The password confirmation does not match.")
                    reset_password(repository, password)
            except AccountInUse:
                print(
                    "The local GUI is running. Stop it before resetting the password.",
                    file=sys.stderr,
                )
                return 1
            except (EOFError, OSError, sqlite3.Error, ValueError):
                print(
                    "Password reset failed. Check the confirmation and local setup.",
                    file=sys.stderr,
                )
                return 1
            print(
                "Local password reset completed. All browser sessions were signed out."
            )
            return 0
        initialize_database(settings.database_path)
        repository = Repository(settings.database_path)
        if arguments.command == "web":
            from uvicorn import run

            from telegram_knowledge_base.web.app import create_app

            with AccountLock(settings.data_dir / "web-server.lock"):
                run(
                    create_app(settings),
                    host=settings.web_host,
                    port=settings.web_port,
                    log_config=None,
                )
            return 0
        if arguments.command == "jobs":
            runner = KnowledgeJobRunner(
                repository,
                LocalTaggingEngine(),
                settings.data_dir,
            )
            if arguments.jobs_command == "run":
                if (
                    arguments.scheduled
                    and not repository.get_scheduler_settings().enabled
                ):
                    print("Scheduled processing is disabled.")
                    return 0
                try:
                    cycle_report = runner.run_sync(scheduled=arguments.scheduled)
                except KnowledgeJobBusy:
                    print("Knowledge processing is already running.", file=sys.stderr)
                    return 1
                except (OSError, sqlite3.Error, ValueError):
                    print(
                        "Local processing failed. Check the exports and local data.",
                        file=sys.stderr,
                    )
                    return 1
                print(f"New posts: {cycle_report.new_posts}")
                print(
                    f"Files: imported {cycle_report.imported_files}; "
                    f"excluded {cycle_report.excluded_files}; "
                    f"errors {cycle_report.error_files}; "
                    f"remaining {cycle_report.remaining_files}"
                )
                print(
                    f"Sources processed: {cycle_report.sources_processed}; "
                    f"source errors: {cycle_report.source_errors}; "
                    f"suggestions: {cycle_report.suggestions}; "
                    f"applied: {cycle_report.applied_assignments}; "
                    f"status: {cycle_report.status}"
                )
                return 0 if cycle_report.status == "completed" else 1
            if arguments.jobs_command == "status":
                job_state = repository.get_knowledge_job_state()
                if job_state is None:
                    print("No processing job has run.")
                else:
                    print(f"Status: {job_state.status}")
                    print(f"Stage: {job_state.stage}")
                    print(f"New posts: {job_state.new_posts}")
                    print(f"Files remaining: {job_state.remaining_files}")
                return 0
            requested = runner.request_cancel()
            print(
                "Cancellation requested." if requested else "No active processing job."
            )
            return 0
        if arguments.command == "source":
            if arguments.source_command == "list":
                for source in repository.list_sources():
                    state = "enabled" if source.enabled else "disabled"
                    print(f"{source.telegram_id}\t{state}\t{source.title}")
            else:
                repository.set_enabled(
                    arguments.source_id, arguments.source_command == "enable"
                )
                print("Source updated.")
            return 0
        if arguments.command == "tagging":
            try:
                with AccountLock(settings.data_dir / "inbox-import.lock"):
                    if arguments.tagging_command == "analyze":
                        tagging_run = analyze_source_tags(
                            repository,
                            LocalTaggingEngine(),
                            arguments.source_id,
                            arguments.minimum_confidence,
                            arguments.minimum_coverage,
                            assignment_scope=arguments.assignment_scope,
                        )
                        print(f"Run: {tagging_run.id}")
                        print(f"Suggestions: {tagging_run.suggestions_count}")
                        print(f"Assignments: {tagging_run.assignments_count}")
                    else:
                        applied = apply_tagging_run(repository, arguments.run_id)
                        print(f"Applied: {applied}")
            except AccountInUse:
                print("Knowledge processing is already running.", file=sys.stderr)
                return 1
            return 0
        if arguments.command == "import":
            try:
                with AccountLock(settings.data_dir / "inbox-import.lock"):
                    export = parse_export(Path(arguments.path))
                    report = import_channel_export(repository, export)
            except AccountInUse:
                print("Knowledge processing is already running.", file=sys.stderr)
                return 1
            except (SourceDisabledError, ValueError) as error:
                print(str(error), file=sys.stderr)
                return 1
            print(f"Source: {report.source_title}")
            print(f"New: {report.new_posts}")
            print(f"Existing: {report.existing_posts}")
            print(f"Skipped: {report.skipped_messages}")
            return 0
        if arguments.command == "import-inbox":
            try:
                with AccountLock(settings.data_dir / "inbox-import.lock"):
                    inbox_report = import_export_inbox(
                        repository,
                        settings.inbox_dir,
                        extra_dirs=registered_import_roots(repository),
                    )
            except AccountInUse:
                print("An inbox import is already running.", file=sys.stderr)
                return 1
            for number, item in enumerate(inbox_report.files, start=1):
                label = item.source_title or item.error_category or item.status
                print(
                    f"{number}. {label} "
                    f"New: {item.new_posts} "
                    f"Existing: {item.existing_posts} "
                    f"Skipped: {item.skipped_messages}"
                )
            imported = sum(item.status == "imported" for item in inbox_report.files)
            failed = sum(item.status == "error" for item in inbox_report.files)
            print(
                f"Files: {len(inbox_report.files)}; imported: {imported}; "
                f"excluded: {inbox_report.excluded_files}; errors: {failed}; "
                f"remaining: {inbox_report.remaining_count}"
            )
            return 0
        if arguments.command == "status":
            print(f"Database: {settings.database_path}")
            print(f"Sources: {len(repository.list_sources())}")
            print(f"Posts: {repository.count_posts()}")
            return 0
    except (OSError, sqlite3.Error, ValueError):
        print(
            "Local database initialization failed. Check the configuration "
            "and data directory.",
            file=sys.stderr,
        )
        return 1

    print("Local database initialized.")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    raise SystemExit(main())
