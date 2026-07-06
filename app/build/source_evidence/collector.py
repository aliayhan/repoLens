"""
Walks source files in a repository and collects deterministic metadata.
No LLM calls — pure filesystem operations.
"""
import hashlib
from dataclasses import dataclass
from pathlib import Path

_SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", ".mypy_cache",
    ".ruff_cache", ".pytest_cache", "migrations", "locale",
    "static", "media", "dist", "build", ".idea", ".vscode",
    "src-ui",
}

_SOURCE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs",
    ".java", ".kt", ".scala",
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hxx",
    ".cs",
    ".go",
    ".rs",
    ".php",
    ".rb",
    ".swift",
    ".sh", ".bash", ".zsh",
    ".r",
    ".lua",
    ".ex", ".exs",
    ".dart",
    ".zig",
}


@dataclass
class CollectedFile:
    file_name: str
    file_suffix: str
    file_full_path: str   # relative to repo root, forward slashes
    file_size_bytes: int
    file_checksum: str    # SHA-256 of UTF-8 content
    source_code_lines: int
    source_code: str


def collect_source_files(repo_root: Path) -> list[CollectedFile]:
    results = []
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in _SOURCE_EXTENSIONS:
            continue
        rel = path.relative_to(repo_root)
        if any(skip in rel.parts for skip in _SKIP_DIRS):
            continue
        try:
            results.append(_collect_one(path, repo_root))
        except Exception:
            pass  # skip unreadable files silently; ingestion.py logs at higher level
    return results


def _collect_one(path: Path, repo_root: Path) -> CollectedFile:
    content = path.read_text(encoding="utf-8", errors="replace")
    raw = content.encode("utf-8", errors="replace")
    return CollectedFile(
        file_name=path.stem,
        file_suffix=path.suffix,
        file_full_path=path.relative_to(repo_root).as_posix(),
        file_size_bytes=path.stat().st_size,
        file_checksum=hashlib.sha256(raw).hexdigest(),
        source_code_lines=content.count("\n") + 1,
        source_code=content,
    )
