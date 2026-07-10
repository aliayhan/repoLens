"""
Scans a repository root and returns a structural snapshot plus categorised
file paths (entry points, persistence, integration, representative).

Designed for Python/Django codebases but is general enough for others.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

# Directories that are never useful for architectural understanding
_SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", ".mypy_cache",
    ".ruff_cache", ".pytest_cache", "migrations", "locale", "tests",
    "test", "static", "media", "dist", "build", ".idea", ".vscode",
    "src-ui",  # front-end
}

# File-name patterns per category
_ENTRY_POINT_NAMES = re.compile(
    r"(views|viewsets|urls|consumers|tasks|handlers|listeners|"
    r"schedulers|commands|manage|wsgi|asgi|celery)\.py$",
    re.IGNORECASE,
)
_PERSISTENCE_NAMES = re.compile(
    r"(models|repository|repositories|queryset|querysets|dao|"
    r"managers|storage|serializers)\.py$",
    re.IGNORECASE,
)
_INTEGRATION_NAMES = re.compile(
    r"(client|clients|connector|connectors|mail|email|rpc|"
    r"api_client|integrations|signals)\.py$",
    re.IGNORECASE,
)


@dataclass
class RepoStructureSnapshot:
    root: Path
    top_level_items: list[str] = field(default_factory=list)
    python_modules: list[str] = field(default_factory=list)
    entry_points: list[Path] = field(default_factory=list)
    persistence_files: list[Path] = field(default_factory=list)
    integration_files: list[Path] = field(default_factory=list)
    representative_files: list[Path] = field(default_factory=list)

    def summary_text(self) -> str:
        lines = [
            f"Repository root: {self.root}",
            f"Top-level items: {', '.join(self.top_level_items)}",
            f"Python modules/packages: {', '.join(self.python_modules)}",
            f"Entry points ({len(self.entry_points)}): "
            + ", ".join(str(p.relative_to(self.root)) for p in self.entry_points[:20]),
            f"Persistence files ({len(self.persistence_files)}): "
            + ", ".join(str(p.relative_to(self.root)) for p in self.persistence_files[:20]),
            f"Integration files ({len(self.integration_files)}): "
            + ", ".join(str(p.relative_to(self.root)) for p in self.integration_files[:20]),
        ]
        return "\n".join(lines)


def scan_repo(repo_root: Path, max_files_per_category: int = 15) -> RepoStructureSnapshot:
    snapshot = RepoStructureSnapshot(root=repo_root)

    # Top-level items
    snapshot.top_level_items = sorted(
        p.name for p in repo_root.iterdir()
        if not p.name.startswith(".")
    )

    # Python top-level packages (dirs with __init__.py or .py files directly)
    for item in repo_root.iterdir():
        if item.is_dir() and (item / "__init__.py").exists():
            snapshot.python_modules.append(item.name)
        elif item.suffix == ".py":
            snapshot.python_modules.append(item.name)

    # Walk all .py files
    entry: list[Path] = []
    persistence: list[Path] = []
    integration: list[Path] = []
    representative: list[Path] = []

    for py_file in _walk_python_files(repo_root):
        rel = py_file.relative_to(repo_root)
        name = py_file.name

        if _ENTRY_POINT_NAMES.search(name):
            entry.append(py_file)
        elif _PERSISTENCE_NAMES.search(name):
            persistence.append(py_file)
        elif _INTEGRATION_NAMES.search(name):
            integration.append(py_file)
        else:
            # Pick files from the top level of each module as representative
            depth = len(rel.parts)
            if depth <= 3 and not name.startswith("_"):
                representative.append(py_file)

    snapshot.entry_points = entry[:max_files_per_category]
    snapshot.persistence_files = persistence[:max_files_per_category]
    snapshot.integration_files = integration[:max_files_per_category]
    snapshot.representative_files = representative[:max_files_per_category]

    return snapshot


def _walk_python_files(root: Path):
    for item in sorted(root.rglob("*.py")):
        if any(skip in item.relative_to(root).parts for skip in _SKIP_DIRS):
            continue
        yield item
