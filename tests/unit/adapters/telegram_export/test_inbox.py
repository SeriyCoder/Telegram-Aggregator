import hashlib
from pathlib import Path

import pytest


def test_inbox_candidates_include_root_json_and_first_level_result_files(
    tmp_path: Path,
) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import (
        list_inbox_candidates,
    )

    inbox = tmp_path / "inbox"
    nested = inbox / "ChatExport_2026-11-29"
    deep = nested / "deeper"
    deep.mkdir(parents=True)
    root_json = inbox / "manual.json"
    result_json = nested / "result.json"
    ignored_nested = deep / "result.json"
    ignored_text = nested / "notes.txt"
    root_json.write_text("{}", encoding="utf-8")
    result_json.write_text("{}", encoding="utf-8")
    ignored_nested.write_text("{}", encoding="utf-8")
    ignored_text.write_text("{}", encoding="utf-8")

    assert list_inbox_candidates(inbox) == [root_json, result_json]


def test_inbox_candidates_reject_symlinks_and_escaped_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import (
        list_inbox_candidates,
    )

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    safe = inbox / "safe.json"
    unsafe = inbox / "outside.json"
    escaped = inbox / "escaped.json"
    safe.write_text("{}", encoding="utf-8")
    unsafe.write_text("{}", encoding="utf-8")
    escaped.write_text("{}", encoding="utf-8")
    original_is_symlink = Path.is_symlink
    original_resolve = Path.resolve

    def is_symlink(path: Path) -> bool:
        return path == unsafe or original_is_symlink(path)

    def resolve(path: Path, *args: object, **kwargs: object) -> Path:
        if path == escaped:
            return tmp_path / "outside" / escaped.name
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    monkeypatch.setattr(Path, "resolve", resolve)

    assert list_inbox_candidates(inbox) == [safe]


def test_sha256_is_based_on_file_contents_not_its_name(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import sha256_file

    first = tmp_path / "first.json"
    second = tmp_path / "renamed.json"
    content = b'{"synthetic": true}'
    first.write_bytes(content)
    second.write_bytes(content)

    assert sha256_file(first) == hashlib.sha256(content).hexdigest()
    assert sha256_file(second) == sha256_file(first)
