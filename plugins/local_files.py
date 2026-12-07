"""Read-only local file system plugin."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_MAX_RESULTS = 50
DEFAULT_MAX_FILE_BYTES = 1_048_576  # 1 MiB safety limit for open_file


class LocalFileSystem:
    """Expose safe, read-only file-system actions confined to a configured root."""

    def __init__(
        self,
        root: str | Path | None = None,
        max_results: int = DEFAULT_MAX_RESULTS,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    ):
        configured_root = root if root is not None else os.getenv("FILESYSTEM_ROOT")
        resolved_root = Path(configured_root or Path.home()).expanduser().resolve()
        if not resolved_root.exists():
            raise FileNotFoundError(
                f"Configured filesystem root does not exist: {resolved_root}"
            )
        if not resolved_root.is_dir():
            raise NotADirectoryError(
                f"Configured filesystem root is not a directory: {resolved_root}"
            )

        self.root = resolved_root
        self.max_results = max_results
        self.max_file_bytes = max_file_bytes

    def _validate_relative_input(self, path: str | Path) -> Path:
        if not isinstance(path, (str, Path)):
            raise TypeError("Path must be a string or Path.")
        raw = str(path)
        if "\x00" in raw:
            raise ValueError("Path must not contain null bytes.")
        if raw.startswith("~"):
            raise ValueError("Home directory expansion is not allowed in tool paths.")
        parsed = Path(raw)
        if parsed.is_absolute():
            raise ValueError("Absolute paths are not allowed; path must be relative to root.")
        return parsed

    def _resolve(self, path: str | Path) -> Path:
        relative = self._validate_relative_input(path)
        candidate = (self.root / relative).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("Path must stay inside the plugin root.")
        return candidate

    def file_search(self, keyword: str, path: str | Path = ".") -> list[str]:
        """Return up to ``max_results`` files whose names contain ``keyword``."""
        if not isinstance(keyword, str) or not keyword.strip():
            raise ValueError("keyword must be a non-empty string.")

        search_root = self._resolve(path)
        if not search_root.is_dir():
            raise NotADirectoryError(f"Search path is not a directory: {search_root}")

        folded_keyword = keyword.casefold()
        matches: list[Path] = []
        for item in search_root.rglob("*"):
            try:
                resolved_item = item.resolve()
                if not resolved_item.is_relative_to(self.root):
                    continue
                if resolved_item.is_file() and folded_keyword in item.name.casefold():
                    matches.append(item)
            except OSError:
                continue

        return [str(item) for item in sorted(matches)[: self.max_results]]

    def file_system_manipulation(self, action: str, path: str | Path = ".") -> dict:
        """Inspect a path without modifying the file system."""
        if not isinstance(action, str):
            raise ValueError("action must be a string.")
        target = self._resolve(path)
        if action == "exists":
            return {"path": str(target), "exists": target.exists()}
        if action == "list":
            if not target.is_dir():
                raise NotADirectoryError(f"Path is not a directory: {target}")
            return {
                "path": str(target),
                "entries": sorted(item.name for item in target.iterdir()),
            }
        if action == "info":
            if not target.exists():
                return {"path": str(target), "exists": False}
            return {
                "path": str(target),
                "exists": True,
                "is_file": target.is_file(),
                "is_directory": target.is_dir(),
                "size": target.stat().st_size if target.is_file() else None,
            }
        raise ValueError("Unsupported action. Use 'exists', 'list', or 'info'.")

    def open_file(self, filename: str | Path, path: str | Path = ".") -> str:
        """Read a UTF-8 text file below the plugin root."""
        rel_dir = self._validate_relative_input(path)
        rel_file = self._validate_relative_input(filename)
        if str(rel_file) in ("", "."):
            raise ValueError("filename must refer to a file.")

        target = self._resolve(rel_dir / rel_file)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")

        size = target.stat().st_size
        if size > self.max_file_bytes:
            raise ValueError(
                f"File exceeds maximum readable size ({size} > {self.max_file_bytes} bytes)."
            )

        try:
            return target.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"File is not valid UTF-8 text: {target}") from exc


# Keep the original name available while callers migrate to the standard form.
Local_File_system = LocalFileSystem
