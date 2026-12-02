from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path


class FolderDialogBusy(Exception):
    pass


class FolderDialogUnavailable(Exception):
    pass


def _ask_with_tk() -> str:
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        downloads = Path.home() / "Downloads"
        initial = downloads if downloads.is_dir() else Path.home()
        return filedialog.askdirectory(
            parent=root,
            title="Выберите папку с экспортами Telegram",
            initialdir=str(initial),
            mustexist=True,
        )
    finally:
        root.destroy()


class FolderDialog:
    """Opens one native folder picker at a time on the local desktop."""

    def __init__(self, ask: Callable[[], str] | None = None) -> None:
        self._ask = ask or _ask_with_tk
        self._lock = threading.Lock()

    def __call__(self) -> str | None:
        if not self._lock.acquire(blocking=False):
            raise FolderDialogBusy
        try:
            try:
                selected = self._ask()
            except Exception:
                raise FolderDialogUnavailable from None
            return str(Path(selected)) if selected else None
        finally:
            self._lock.release()
