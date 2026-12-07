"""Tests for LocalFileSystem root configuration and path traversal protections."""

from __future__ import annotations

from pathlib import Path

import pytest

from plugins.local_files import LocalFileSystem


@pytest.fixture()
def sample_root(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "hello.txt").write_text("hello world", encoding="utf-8")
    sub = root / "nested"
    sub.mkdir()
    (sub / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    return root


def test_root_configured_via_env_var(monkeypatch: pytest.MonkeyPatch, sample_root: Path) -> None:
    monkeypatch.setenv("FILESYSTEM_ROOT", str(sample_root))
    fs = LocalFileSystem()
    assert fs.root == sample_root.resolve()


def test_missing_root_raises_error(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    with pytest.raises(FileNotFoundError):
        LocalFileSystem(root=missing)


def test_file_search_and_max_results(sample_root: Path) -> None:
    for idx in range(5):
        (sample_root / f"log_{idx}.txt").write_text("x", encoding="utf-8")

    fs = LocalFileSystem(root=sample_root, max_results=3)
    results = fs.file_search("log_")
    assert len(results) == 3

    dockerfiles = fs.file_search("dockerfile")
    assert len(dockerfiles) == 1
    assert dockerfiles[0].endswith("Dockerfile")


def test_file_search_rejects_empty_keyword(sample_root: Path) -> None:
    fs = LocalFileSystem(root=sample_root)
    with pytest.raises(ValueError, match="non-empty"):
        fs.file_search("   ")


def test_open_file_and_manipulation_actions(sample_root: Path) -> None:
    fs = LocalFileSystem(root=sample_root)

    assert fs.open_file("hello.txt") == "hello world"
    assert fs.open_file("Dockerfile", path="nested") == "FROM python:3.12-slim\n"
    assert fs.file_system_manipulation("exists", "hello.txt")["exists"] is True
    assert fs.file_system_manipulation("list", ".")["entries"] == ["hello.txt", "nested"]
    info = fs.file_system_manipulation("info", "hello.txt")
    assert info["is_file"] is True
    assert info["size"] == len("hello world")

    with pytest.raises(ValueError, match="Unsupported action"):
        fs.file_system_manipulation("delete", "hello.txt")


@pytest.mark.parametrize(
    "bad_path",
    [
        "../outside.txt",
        "nested/../../outside.txt",
        "/etc/passwd",
        "~/secret.txt",
        "bad\x00path",
    ],
)
def test_path_traversal_and_unsafe_paths_blocked(
    tmp_path: Path, sample_root: Path, bad_path: str
) -> None:
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")
    fs = LocalFileSystem(root=sample_root)

    with pytest.raises(ValueError):
        fs.file_system_manipulation("exists", bad_path)
    with pytest.raises(ValueError):
        fs.file_search("secret", path=bad_path)
    with pytest.raises(ValueError):
        fs.open_file(bad_path)


def test_symlink_escape_blocked(tmp_path: Path, sample_root: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    escape_link = sample_root / "escape.txt"
    escape_link.symlink_to(outside)

    fs = LocalFileSystem(root=sample_root)
    with pytest.raises(ValueError, match="inside the plugin root"):
        fs.open_file("escape.txt")
    assert fs.file_search("escape") == []


def test_open_file_enforces_size_limit_and_utf8(sample_root: Path) -> None:
    (sample_root / "big.txt").write_text("a" * 200, encoding="utf-8")
    (sample_root / "binary.bin").write_bytes(b"\xff\xfe\x00\x01")

    fs = LocalFileSystem(root=sample_root, max_file_bytes=50)
    with pytest.raises(ValueError, match="maximum readable size"):
        fs.open_file("big.txt")
    with pytest.raises(ValueError, match="not valid UTF-8"):
        fs.open_file("binary.bin")
