import hashlib
from pathlib import Path

from telegram_knowledge_base.adapters.telegram_export.parser import MAX_EXPORT_BYTES


class InboxFileError(ValueError):
    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


def list_inbox_candidates(inbox_dir: Path) -> list[Path]:
    if not inbox_dir.exists() or not inbox_dir.is_dir():
        return []
    if _is_link_or_junction(inbox_dir):
        return []

    root = inbox_dir.resolve()
    candidates: list[Path] = []
    for child in inbox_dir.iterdir():
        if child.is_file() and child.suffix.lower() == ".json":
            candidates.append(child)
            continue
        if child.is_dir() and not _is_link_or_junction(child):
            result = child / "result.json"
            if result.is_file():
                candidates.append(result)

    safe_candidates = [
        path
        for path in candidates
        if not _is_link_or_junction(path) and path.resolve().is_relative_to(root)
    ]
    return sorted(
        safe_candidates,
        key=lambda path: (
            path.name.casefold(),
            path.relative_to(inbox_dir).as_posix().casefold(),
        ),
    )


def sha256_file(path: Path) -> str:
    if _is_link_or_junction(path):
        raise InboxFileError("unsafe_path")
    try:
        size = path.stat().st_size
        if size > MAX_EXPORT_BYTES:
            raise InboxFileError("file_too_large")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            total = 0
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                total += len(chunk)
                if total > MAX_EXPORT_BYTES:
                    raise InboxFileError("file_too_large")
                digest.update(chunk)
    except OSError:
        raise
    return digest.hexdigest()


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()
