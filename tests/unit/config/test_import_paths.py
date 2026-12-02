from pathlib import Path

import pytest


def test_existing_absolute_directory_is_normalized(tmp_path: Path) -> None:
    from telegram_knowledge_base.config.import_paths import (
        import_directory_key,
        validate_import_directory,
    )

    folder = tmp_path / "Telegram Desktop"
    folder.mkdir()

    result = validate_import_directory(f"  {folder}  ")

    assert result == folder.resolve()
    assert import_directory_key(result) == import_directory_key(
        Path(str(result).upper())
    )


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "relative\\exports",
        "\\\\server\\share\\exports",
        "\\\\?\\C:\\exports",
        "\\\\.\\PhysicalDrive0",
        "C:\\",
    ],
)
def test_unsafe_or_relative_paths_are_rejected_without_echo(raw: str) -> None:
    from telegram_knowledge_base.config.import_paths import (
        ImportPathError,
        validate_import_directory,
    )

    with pytest.raises(ImportPathError) as caught:
        validate_import_directory(raw)

    if raw.strip():
        assert raw.strip() not in str(caught.value)


def test_missing_directory_and_file_are_rejected(tmp_path: Path) -> None:
    from telegram_knowledge_base.config.import_paths import (
        ImportPathError,
        validate_import_directory,
    )

    file_path = tmp_path / "export.json"
    file_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ImportPathError):
        validate_import_directory(str(tmp_path / "missing"))
    with pytest.raises(ImportPathError):
        validate_import_directory(str(file_path))


def test_link_directory_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from telegram_knowledge_base.config.import_paths import (
        ImportPathError,
        validate_import_directory,
    )

    folder = tmp_path / "linked"
    folder.mkdir()
    original = Path.is_symlink

    def is_symlink(path: Path) -> bool:
        return path == folder or original(path)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)

    with pytest.raises(ImportPathError):
        validate_import_directory(str(folder))
