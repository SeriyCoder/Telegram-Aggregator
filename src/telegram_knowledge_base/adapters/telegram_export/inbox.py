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


def list_directory_candidates(root: Path, *, max_depth: int = 3) -> list[Path]:
    if not root.exists() or not root.is_dir() or _is_link_or_junction(root):
        return []

    resolved_root = root.resolve()
    candidates: list[Path] = []
    pending: list[tuple[Path, int]] = [(root, 0)]
    while pending:
        directory, depth = pending.pop()
        try:
            children = list(directory.iterdir())
        except OSError:
            continue
        for child in children:
            if _is_link_or_junction(child):
                continue
            if child.is_file():
                is_root_json = depth == 0 and child.suffix.lower() == ".json"
                if is_root_json or (depth > 0 and child.name.lower() == "result.json"):
                    candidates.append(child)
            elif child.is_dir() and depth < max_depth:
                pending.append((child, depth + 1))

    safe_candidates = [
        path for path in candidates if path.resolve().is_relative_to(resolved_root)
    ]
    return sorted(
        safe_candidates,
        key=lambda path: path.relative_to(root).as_posix().casefold(),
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


def inbox_file_size(path: Path) -> int:
    if _is_link_or_junction(path):
        raise InboxFileError("unsafe_path")
    return path.stat().st_size


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()
