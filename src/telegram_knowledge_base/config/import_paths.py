import ctypes
import os
import sys
from pathlib import Path, PureWindowsPath

_DRIVE_REMOTE = 4


class ImportPathError(ValueError):
    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


def validate_import_directory(raw: str) -> Path:
    text = raw.strip().strip('"').strip()
    if not text or "\x00" in text:
        raise ImportPathError("empty_path")
    if text.startswith(("\\\\", "//")):
        raise ImportPathError("network_or_device_path")
    if sys.platform == "win32":
        windows = PureWindowsPath(text)
        if not windows.drive or not windows.root:
            raise ImportPathError("relative_path")
        if windows == PureWindowsPath(windows.anchor):
            raise ImportPathError("drive_root")
        if _is_remote_drive(windows.anchor):
            raise ImportPathError("network_or_device_path")
    path = Path(text)
    if not path.is_absolute():
        raise ImportPathError("relative_path")
    if path == Path(path.anchor):
        raise ImportPathError("drive_root")
    try:
        if _is_link_or_junction(path):
            raise ImportPathError("unsafe_path")
        if not path.is_dir():
            raise ImportPathError("not_a_directory")
        resolved = path.resolve(strict=True)
    except OSError as error:
        raise ImportPathError("not_a_directory") from error
    if str(resolved).startswith(("\\\\", "//")):
        raise ImportPathError("network_or_device_path")
    return resolved


def import_directory_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path))).casefold()


def _is_remote_drive(anchor: str) -> bool:
    if sys.platform != "win32":
        return False
    get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
    return bool(get_drive_type(anchor) == _DRIVE_REMOTE)


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()
