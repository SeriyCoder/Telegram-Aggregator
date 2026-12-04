import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

FIXTURES = Path(__file__).parents[1] / "fixtures" / "exports"


@pytest.mark.parametrize("scope", ["untagged", "lt2", "lt3", "all"])
def test_tagging_cli_accepts_each_assignment_scope(scope: str) -> None:
    from telegram_knowledge_base.__main__ import _parser

    arguments = _parser().parse_args(
        ["tagging", "analyze", "9001", "--assignment-scope", scope]
    )

    assert arguments.assignment_scope == scope


def test_tagging_cli_defaults_assignment_scope_to_untagged() -> None:
    from telegram_knowledge_base.__main__ import _parser

    arguments = _parser().parse_args(["tagging", "analyze", "9001"])

    assert arguments.assignment_scope == "untagged"


def test_local_entrypoint_initializes_database_without_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base"])

    assert main() == 0
    assert load_settings().database_path.is_file()


def test_import_inbox_cli_keeps_synchronous_report_contract(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.domain.models import InboxImportItem, InboxImportReport

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import-inbox"])
    called = False

    def synchronous_import(*args: object, **kwargs: object) -> InboxImportReport:
        nonlocal called
        called = True
        return InboxImportReport(
            files=[
                InboxImportItem(
                    status="imported",
                    source_title="Synthetic channel",
                    new_posts=1,
                )
            ],
            remaining_count=0,
        )

    monkeypatch.setattr(
        "telegram_knowledge_base.__main__.import_export_inbox", synchronous_import
    )

    assert main() == 0
    assert called
    assert capsys.readouterr().out.splitlines() == [
        "1. Synthetic channel New: 1 Existing: 0 Skipped: 0",
        "Files: 1; imported: 1; excluded: 0; errors: 0; remaining: 0",
    ]


def test_import_inbox_cli_reports_permanent_exclusions_separately(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.domain.models import InboxImportItem, InboxImportReport

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import-inbox"])
    monkeypatch.setattr(
        "telegram_knowledge_base.__main__.import_export_inbox",
        lambda *args, **kwargs: InboxImportReport(
            files=[
                InboxImportItem(
                    status="imported",
                    source_title="Synthetic channel",
                    new_posts=1,
                )
            ],
            remaining_count=0,
            imported_files=1,
            excluded_files=2,
        ),
    )

    assert main() == 0

    assert capsys.readouterr().out.splitlines() == [
        "1. Synthetic channel New: 1 Existing: 0 Skipped: 0",
        "Files: 1; imported: 1; excluded: 2; errors: 0; remaining: 0",
    ]


def test_direct_import_cli_refuses_a_permanently_excluded_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import Source

    data_dir = tmp_path / "data"
    database = data_dir / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    initialize_database(database)
    repository = Repository(database)
    repository.save_import(
        Source("1234567890", None, "Synthetic Channel", True, True), []
    )
    repository.delete_sources(["1234567890"])
    export = FIXTURES / "public_channel.json"
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", str(export)])

    assert main() != 0

    output = capsys.readouterr()
    assert "excluded" in output.err.lower()
    assert "Synthetic Channel" not in output.out + output.err
    assert repository.list_sources() == []
    assert repository.count_posts() == 0


def test_password_reset_is_local_and_never_echoes_the_password(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    import getpass

    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.auth.passwords import (
        hash_password,
        verify_password,
    )
    from telegram_knowledge_base.adapters.auth.sessions import session_token_hash
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import Post, Source

    data_dir = tmp_path / "data"
    database = data_dir / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    initialize_database(database)
    repository = Repository(database)
    repository.save_password_verifier(hash_password("old-local-password"))
    token_hash = session_token_hash("synthetic-session-token")
    repository.create_session(token_hash)
    repository.save_import(
        Source("123", None, "Example", True, True),
        [Post(1, "private post text", "2026-01-01T00:00:00Z")],
    )
    new_password = "new-local-secret-123"
    answers = iter([new_password, new_password])
    prompts: list[str] = []

    def read_password(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(getpass, "getpass", read_password)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "argv", ["telegram-knowledge-base", "reset-password"])

    try:
        exit_code = main()
    except SystemExit as error:
        exit_code = error.code if isinstance(error.code, int) else 1

    assert len(prompts) == 2
    assert exit_code == 0
    verifier = repository.get_password_verifier()
    assert verifier is not None and verify_password(new_password, verifier)
    assert repository.session_exists(token_hash) is False
    assert repository.list_posts("123") == [
        Post(1, "private post text", "2026-01-01T00:00:00Z")
    ]
    output = capsys.readouterr()
    assert new_password not in output.out + output.err + caplog.text
    assert new_password not in repr(sys.argv)


def test_password_reset_rejects_mismatched_confirmation_without_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import getpass

    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.auth.passwords import hash_password
    from telegram_knowledge_base.adapters.auth.sessions import session_token_hash
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    data_dir = tmp_path / "data"
    database = data_dir / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    initialize_database(database)
    repository = Repository(database)
    original_verifier = hash_password("old-local-password")
    repository.save_password_verifier(original_verifier)
    token_hash = session_token_hash("synthetic-session-token")
    repository.create_session(token_hash)
    answers = iter(["new-local-secret-123", "different-local-secret"])
    prompts: list[str] = []

    def read_password(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(getpass, "getpass", read_password)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "argv", ["telegram-knowledge-base", "reset-password"])

    try:
        exit_code = main()
    except SystemExit as error:
        exit_code = error.code if isinstance(error.code, int) else 1

    assert len(prompts) == 2
    assert exit_code != 0
    output = capsys.readouterr()
    assert "new-local-secret-123" not in output.out + output.err
    assert repository.get_password_verifier() == original_verifier
    assert repository.session_exists(token_hash)


def test_password_reset_refuses_noninteractive_input(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import getpass

    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.auth.passwords import hash_password
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    data_dir = tmp_path / "data"
    database = data_dir / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    initialize_database(database)
    repository = Repository(database)
    original_verifier = hash_password("old-local-password")
    repository.save_password_verifier(original_verifier)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr(
        getpass, "getpass", lambda _prompt: pytest.fail("Password prompt was shown")
    )
    monkeypatch.setattr(sys, "argv", ["telegram-knowledge-base", "reset-password"])

    assert main() != 0

    output = capsys.readouterr()
    assert "interactive local console" in output.err
    assert repository.get_password_verifier() == original_verifier


def test_password_reset_requires_the_web_server_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import getpass

    from telegram_knowledge_base import __main__ as entrypoint
    from telegram_knowledge_base.adapters.auth.passwords import hash_password
    from telegram_knowledge_base.adapters.storage.lock import AccountInUse
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    data_dir = tmp_path / "data"
    database = data_dir / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    initialize_database(database)
    repository = Repository(database)
    original_verifier = hash_password("old-local-password")
    repository.save_password_verifier(original_verifier)

    lock_attempts: list[Path] = []

    class BusyLock:
        def __init__(self, path: Path) -> None:
            lock_attempts.append(path)

        def __enter__(self) -> None:
            raise AccountInUse("busy")

        def __exit__(self, *_args: object) -> None:
            return None

    monkeypatch.setattr(entrypoint, "AccountLock", BusyLock)
    monkeypatch.setattr(
        getpass, "getpass", lambda _prompt: pytest.fail("Prompt shown while busy")
    )
    monkeypatch.setattr(sys, "argv", ["telegram-knowledge-base", "reset-password"])

    try:
        exit_code = entrypoint.main()
    except SystemExit as error:
        exit_code = error.code if isinstance(error.code, int) else 1

    assert lock_attempts == [data_dir / "web-server.lock"]
    assert exit_code != 0
    assert repository.get_password_verifier() == original_verifier


def test_status_reports_counts_without_printing_post_content(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import Post, Progress, Source

    database = tmp_path / "data" / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(database.parent))
    initialize_database(database)
    repository = Repository(database)
    repository.save_source(Source("123", "public_channel", "Example", True, True))
    repository.commit_batch(
        "123",
        [Post(1, "private post text", "2026-01-01T00:00:00Z")],
        Progress(newest_id=1, oldest_id=1),
    )
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "status"])

    assert main() == 0
    output = capsys.readouterr().out
    assert "Sources: 1" in output
    assert "Posts: 1" in output
    assert "private post text" not in output


def test_tagging_cli_keeps_combined_analysis_without_printing_content(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import Post, Source

    database = tmp_path / "data" / "knowledge.sqlite3"
    monkeypatch.setenv("TKB_DATA_DIR", str(database.parent))
    initialize_database(database)
    repository = Repository(database)
    repository.save_import(
        Source("123", None, "Synthetic", True, True),
        [
            Post(1, "Python data SQL", "2026-01-01T00:00:00Z"),
            Post(2, "Python data SQLite", "2026-01-02T00:00:00Z"),
        ],
    )
    repository.create_tag("Python", "python", None)
    monkeypatch.setattr(
        sys, "argv", ["telegram_knowledge_base", "tagging", "analyze", "123"]
    )

    assert main() == 0
    output = capsys.readouterr().out
    run = repository.list_tagging_runs("123")[0]
    assert "python data" in {
        suggestion.key for suggestion in repository.list_tag_suggestions("123")
    }
    assert {preview.message_id for preview in repository.list_tag_previews(run.id)} == {
        1,
        2,
    }
    assert "Suggestions:" in output
    assert "Assignments: 2" in output
    assert "Python data" not in output


def test_invalid_configuration_reports_failure_without_disclosing_secrets(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main

    secret = "synthetic-telegram-secret"
    monkeypatch.setenv("TKB_DATA_DIR", "relative-data")
    monkeypatch.setenv("TKB_API_HASH", secret)
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base"])

    with caplog.at_level(logging.ERROR):
        result = main()

    output = capsys.readouterr()
    assert result != 0
    assert output.err or caplog.records
    assert secret not in output.out
    assert secret not in output.err
    assert secret not in caplog.text


@pytest.mark.parametrize(
    "arguments", [["login"], ["source", "add", "@public"], ["sync", "123"]]
)
def test_telegram_commands_fail_closed_without_exposing_secrets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
) -> None:
    from telegram_knowledge_base.__main__ import main

    secret = "synthetic-telegram-secret"
    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TKB_API_HASH", secret)
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", *arguments])

    with caplog.at_level(logging.ERROR):
        result = main()

    output = capsys.readouterr()
    assert result != 0
    assert output.err
    assert secret not in output.out + output.err + caplog.text


def test_import_command_reports_counts_without_printing_post_text(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "public_channel.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])

    assert main() == 0
    output = capsys.readouterr().out
    assert "Synthetic Channel" in output
    assert "New: 2" in output
    assert "Existing: 0" in output
    assert "Skipped: 2" in output
    assert "Plain synthetic post" not in output
    assert "Синтетическая часть" not in output


def test_repeated_import_reports_existing_posts_and_adds_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "public_channel.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])
    assert main() == 0
    capsys.readouterr()

    assert main() == 0
    output = capsys.readouterr().out
    assert "New: 0" in output
    assert "Existing: 2" in output
    assert Repository(load_settings().database_path).count_posts() == 2


def test_import_inbox_command_imports_exports_without_printing_post_text(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    data_dir = tmp_path / "data"
    inbox_export = data_dir / "inbox" / "first-channel" / "result.json"
    inbox_export.parent.mkdir(parents=True)
    inbox_export.write_bytes((FIXTURES / "public_channel.json").read_bytes())
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import-inbox"])

    assert main() == 0
    output = capsys.readouterr().out
    assert "Synthetic Channel" in output
    assert "New: 2" in output
    assert "Plain synthetic post" not in output
    assert "Синтетическая часть" not in output

    assert main() == 0
    repeated = capsys.readouterr().out
    assert Repository(load_settings().database_path).count_posts() == 2
    assert "Plain synthetic post" not in repeated


@pytest.mark.parametrize("use_inbox", [False, True])
def test_import_commands_do_not_print_extracted_hashtags(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    use_inbox: bool,
) -> None:
    from telegram_knowledge_base.__main__ import main

    marker = "SyntheticPrivateHashtag"
    document = json.loads(
        (FIXTURES / "public_channel.json").read_text(encoding="utf-8")
    )
    message = next(
        item for item in document["messages"] if item.get("type") == "message"
    )
    message["text"] = f"Private sample #{marker}"

    data_dir = tmp_path / "data"
    export = tmp_path / "modified-export.json"
    export.write_text(json.dumps(document), encoding="utf-8")
    if use_inbox:
        inbox_export = data_dir / "inbox" / "channel" / "result.json"
        inbox_export.parent.mkdir(parents=True)
        inbox_export.write_bytes(export.read_bytes())
        arguments = ["telegram_knowledge_base", "import-inbox"]
    else:
        arguments = ["telegram_knowledge_base", "import", str(export)]
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", arguments)

    assert main() == 0

    output = capsys.readouterr()
    assert marker not in output.out + output.err
    assert "Private sample" not in output.out + output.err


def test_import_inbox_error_does_not_echo_file_name_path_or_json_content(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main

    data_dir = tmp_path / "data"
    inbox = data_dir / "inbox"
    inbox.mkdir(parents=True)
    sentinel = "synthetic-private-export-text"
    file_path = inbox / "private-file-name.json"
    file_path.write_text(sentinel, encoding="utf-8")
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import-inbox"])

    with caplog.at_level(logging.ERROR):
        assert main() == 0

    output = capsys.readouterr()
    rendered = output.out + output.err + caplog.text
    assert sentinel not in rendered
    assert str(file_path) not in rendered
    assert file_path.name not in rendered


def test_import_does_not_load_the_telegram_client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from telegram_knowledge_base.__main__ import main

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "public_channel.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])
    before = set(sys.modules)

    assert main() == 0
    loaded = set(sys.modules) - before
    assert not any(
        name == "telethon"
        or name.startswith("telethon.")
        or name.startswith("telegram_knowledge_base.adapters.telegram.")
        for name in loaded
    )


@pytest.mark.parametrize(
    "fixture", ["group.json", "personal_chat.json", "full_account.json"]
)
def test_non_channel_exports_are_refused_without_quoting_messages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fixture: str,
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / fixture)
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])

    assert main() == 1
    output = capsys.readouterr()
    assert output.err
    assert "must never be imported" not in output.out + output.err
    assert Repository(load_settings().database_path).count_posts() == 0


def test_corrupted_export_fails_without_changing_the_database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    good = str(FIXTURES / "public_channel.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", good])
    assert main() == 0
    capsys.readouterr()

    bad = str(FIXTURES / "corrupted.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", bad])
    assert main() == 1
    output = capsys.readouterr()
    assert output.err
    assert "Broken Synthetic Channel" not in output.out + output.err
    assert Repository(load_settings().database_path).count_posts() == 2


def test_import_into_disabled_source_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "public_channel.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])
    assert main() == 0
    capsys.readouterr()
    monkeypatch.setattr(
        sys, "argv", ["telegram_knowledge_base", "source", "disable", "1234567890"]
    )
    assert main() == 0
    capsys.readouterr()

    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])
    assert main() == 1
    assert capsys.readouterr().err
    assert Repository(load_settings().database_path).count_posts() == 2


def test_discussion_group_import_reports_only_safe_counts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "discussion_group.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])

    assert main() == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert "Source: Synthetic Discussion Group" in output.out
    assert "New: 2" in output.out
    assert "Existing: 0" in output.out
    assert "Skipped: 4" in output.out
    assert "synthetic channel post" not in output.out
    assert "private synthetic comment" not in output.out
    assert "Private Synthetic Participant" not in output.out
    assert "user987654321" not in output.out
    repository = Repository(load_settings().database_path)
    assert repository.count_posts() == 2
    assert [post.message_id for post in repository.list_posts("700000001")] == [
        101,
        102,
    ]


def test_repeated_discussion_group_import_reports_existing_posts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "discussion_group.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])
    assert main() == 0
    capsys.readouterr()

    assert main() == 0
    output = capsys.readouterr().out
    assert "New: 0" in output
    assert "Existing: 2" in output
    assert "Skipped: 4" in output
    assert Repository(load_settings().database_path).count_posts() == 2


def test_discussion_import_does_not_load_telegram_or_network_adapter(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.__main__ import main

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "discussion_group.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])
    before = set(sys.modules)

    assert main() == 0
    loaded = set(sys.modules) - before
    assert not any(
        name == "telethon"
        or name.startswith("telethon.")
        or name.startswith("telegram_knowledge_base.adapters.telegram.")
        for name in loaded
    )


def test_unmarked_group_refusal_does_not_reveal_members_or_comments(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main

    monkeypatch.setenv("TKB_DATA_DIR", str(tmp_path / "data"))
    export = str(FIXTURES / "group.json")
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import", export])

    assert main() == 1
    output = capsys.readouterr()
    combined = output.out + output.err
    assert "Synthetic Member" not in combined
    assert "user100" not in combined
    assert "group message that must never be imported" not in combined


def test_import_inbox_command_uses_registered_folders_without_printing_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.config.settings import load_settings

    data_dir = tmp_path / "data"
    folder = tmp_path / "private-desktop-folder"
    export = folder / "Channel" / "ChatExport" / "result.json"
    export.parent.mkdir(parents=True)
    export.write_bytes((FIXTURES / "public_channel.json").read_bytes())
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    database = load_settings().database_path
    initialize_database(database)
    Repository(database).add_import_directory(str(folder), str(folder).casefold())
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "import-inbox"])

    assert main() == 0

    output = capsys.readouterr()
    rendered = output.out + output.err
    assert "New: 2" in rendered
    assert str(folder) not in rendered
    assert folder.name not in rendered
    assert Repository(database).count_posts() == 2


def _forbid_http(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("jobs commands must not start HTTP")

    monkeypatch.setattr(uvicorn, "run", fail)


def _data_with_export(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    export = data_dir / "inbox" / "channel" / "result.json"
    export.parent.mkdir(parents=True)
    export.write_bytes((FIXTURES / "public_channel.json").read_bytes())
    return data_dir


def test_jobs_run_processes_exports_and_prints_only_safe_aggregates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.config.settings import load_settings

    data_dir = _data_with_export(tmp_path)
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "jobs", "run"])
    _forbid_http(monkeypatch)

    assert main() == 0

    output = capsys.readouterr()
    rendered = output.out + output.err
    assert "New posts: 2" in rendered
    assert "Plain synthetic post" not in rendered
    assert str(data_dir) not in rendered
    assert "result.json" not in rendered
    assert Repository(load_settings().database_path).count_posts() == 2


def test_scheduled_run_does_nothing_while_schedule_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository

    data_dir = _data_with_export(tmp_path)
    monkeypatch.delenv("TKB_DATA_DIR", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_knowledge_base",
            "jobs",
            "run",
            "--scheduled",
            "--data-dir",
            str(data_dir),
        ],
    )
    _forbid_http(monkeypatch)

    assert main() == 0

    assert "Scheduled processing is disabled." in capsys.readouterr().out
    assert Repository(data_dir / "knowledge.sqlite3").count_posts() == 0


def test_enabled_scheduled_run_uses_the_registered_data_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    data_dir = _data_with_export(tmp_path)
    other = tmp_path / "unrelated-environment-data"
    database = data_dir / "knowledge.sqlite3"
    initialize_database(database)
    Repository(database).set_schedule_enabled(True)
    monkeypatch.setenv("TKB_DATA_DIR", str(other))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_knowledge_base",
            "jobs",
            "run",
            "--scheduled",
            "--data-dir",
            str(data_dir),
        ],
    )
    _forbid_http(monkeypatch)

    assert main() == 0

    assert Repository(database).count_posts() == 2
    state = Repository(database).get_knowledge_job_state()
    assert state is not None
    assert state.origin == "scheduled"
    assert not (other / "knowledge.sqlite3").exists()


def test_scheduled_run_rejects_relative_data_directory_without_echo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_knowledge_base",
            "jobs",
            "run",
            "--scheduled",
            "--data-dir",
            "relative-private-data",
        ],
    )

    assert main() == 1

    output = capsys.readouterr()
    assert "relative-private-data" not in output.out + output.err
    assert not (tmp_path / "relative-private-data").exists()


def test_jobs_run_reports_busy_without_processing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.lock import AccountLock
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database

    data_dir = _data_with_export(tmp_path)
    initialize_database(data_dir / "knowledge.sqlite3")
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "jobs", "run"])

    with AccountLock(data_dir / "inbox-import.lock"):
        assert main() == 1

    output = capsys.readouterr()
    assert "already running" in output.out + output.err
    assert Repository(data_dir / "knowledge.sqlite3").count_posts() == 0


def test_jobs_status_and_cancel_use_only_safe_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from telegram_knowledge_base.__main__ import main
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
    from telegram_knowledge_base.domain.models import KnowledgeJobState

    data_dir = tmp_path / "data"
    database = data_dir / "knowledge.sqlite3"
    initialize_database(database)
    Repository(database).save_knowledge_job_state(
        KnowledgeJobState(
            job_id="cli-job",
            status="running",
            stage="analysis",
            started_at="2026-12-02T00:00:00Z",
            updated_at="2026-12-02T00:00:01Z",
            new_posts=4,
        )
    )
    monkeypatch.setenv("TKB_DATA_DIR", str(data_dir))

    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "jobs", "status"])
    assert main() == 0
    status = capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["telegram_knowledge_base", "jobs", "cancel"])
    assert main() == 0

    assert "running" in status
    assert "analysis" in status
    assert str(data_dir) not in status
    assert Repository(database).knowledge_job_cancellation_requested("cli-job")
