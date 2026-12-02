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


def test_extra_folder_candidates_reach_three_nested_levels(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import (
        list_directory_candidates,
    )

    root = tmp_path / "Telegram Desktop"
    level1 = root / "ChannelA" / "result.json"
    level2 = root / "ChannelB" / "ChatExport_2026-12-01" / "result.json"
    level3 = root / "Group" / "ChannelC" / "ChatExport" / "result.json"
    too_deep = root / "a" / "b" / "c" / "d" / "result.json"
    nested_other = root / "ChannelA" / "notes.json"
    for path in (level1, level2, level3, too_deep, nested_other):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    root_json = root / "manual.json"
    root_json.write_text("{}", encoding="utf-8")

    candidates = list_directory_candidates(root)

    assert set(candidates) == {root_json, level1, level2, level3}
    assert candidates == list_directory_candidates(root)


def test_extra_folder_walk_skips_linked_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import (
        list_directory_candidates,
    )

    root = tmp_path / "exports"
    safe = root / "safe" / "result.json"
    linked = root / "linked" / "result.json"
    for path in (safe, linked):
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
    original = Path.is_symlink

    def is_symlink(path: Path) -> bool:
        return path == linked.parent or original(path)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)

    assert list_directory_candidates(root) == [safe]


def test_missing_extra_folder_has_no_candidates(tmp_path: Path) -> None:
    from telegram_knowledge_base.adapters.telegram_export.inbox import (
        list_directory_candidates,
    )

    assert list_directory_candidates(tmp_path / "missing") == []
