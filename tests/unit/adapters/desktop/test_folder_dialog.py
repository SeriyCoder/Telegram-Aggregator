from __future__ import annotations

import pytest

from telegram_knowledge_base.adapters.desktop.folder_dialog import (
    FolderDialog,
    FolderDialogBusy,
    FolderDialogUnavailable,
)


def test_dialog_returns_selected_path() -> None:
    dialog = FolderDialog(ask=lambda: r"C:\Exports\Telegram Desktop")

    assert dialog() == r"C:\Exports\Telegram Desktop"


def test_dialog_path_uses_windows_separators() -> None:
    dialog = FolderDialog(ask=lambda: "C:/Exports/Telegram Desktop")

    assert dialog() == r"C:\Exports\Telegram Desktop"


def test_cancelled_dialog_returns_none() -> None:
    dialog = FolderDialog(ask=lambda: "")

    assert dialog() is None


def test_second_dialog_while_one_is_open_is_rejected() -> None:
    nested: list[BaseException] = []

    def ask() -> str:
        try:
            dialog()
        except FolderDialogBusy as error:
            nested.append(error)
        return r"C:\Exports"

    dialog = FolderDialog(ask=ask)

    assert dialog() == r"C:\Exports"
    assert len(nested) == 1
    assert dialog() == r"C:\Exports"


def test_dialog_failure_is_reported_without_details() -> None:
    def ask() -> str:
        raise RuntimeError("private-detail")

    dialog = FolderDialog(ask=ask)

    with pytest.raises(FolderDialogUnavailable) as raised:
        dialog()
    assert "private-detail" not in str(raised.value)
