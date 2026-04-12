"""
Unit tests for the code evidence scanner.

These tests use only tmp_path (no mocking needed — the scanner is pure filesystem logic).

Key regression covered:
    The scanner previously used `item.parts` (absolute path) to check skip directories.
    Any repo whose filesystem path contained a skip-listed segment (e.g. "tests") would
    produce zero code evidence, silently. The fix uses `item.relative_to(root).parts`.
"""
from pathlib import Path

import pytest

from app.code_evidence.scanner import _walk_python_files, scan_repo


# ---------------------------------------------------------------------------
# _walk_python_files
# ---------------------------------------------------------------------------

class TestWalkPythonFiles:
    def test_finds_files_in_plain_repo(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "app.py").write_text("x = 1")

        found = list(_walk_python_files(tmp_path))
        assert len(found) == 1
        assert found[0].name == "app.py"

    def test_regression_root_under_tests_directory(self, tmp_path):
        """
        Regression: scanner skipped ALL files when the repo root path contained
        'tests' as a segment (e.g. tests/testbed/paperless-ngx/).
        """
        repo_root = tmp_path / "tests" / "testbed" / "my-project"
        src = repo_root / "src"
        src.mkdir(parents=True)
        (src / "models.py").write_text("class M: pass")
        (src / "views.py").write_text("def v(): pass")

        found = list(_walk_python_files(repo_root))
        assert len(found) == 2, (
            f"Expected 2 files but got {len(found)}. "
            "The scanner may be filtering on absolute path segments instead of "
            "relative path segments — 'tests' in the root path matches _SKIP_DIRS."
        )

    def test_skips_internal_tests_directory(self, tmp_path):
        """Files inside a tests/ subdirectory within the repo must still be skipped."""
        repo_root = tmp_path / "my-project"
        (repo_root / "src").mkdir(parents=True)
        (repo_root / "src" / "app.py").write_text("x = 1")
        (repo_root / "tests").mkdir()
        (repo_root / "tests" / "test_app.py").write_text("def test_x(): assert True")

        found = list(_walk_python_files(repo_root))
        names = [f.name for f in found]
        assert "app.py" in names
        assert "test_app.py" not in names

    def test_skips_pycache(self, tmp_path):
        repo_root = tmp_path / "repo"
        cache = repo_root / "__pycache__"
        cache.mkdir(parents=True)
        (cache / "app.cpython-311.pyc").write_text("")
        (repo_root / "app.py").write_text("x = 1")

        found = list(_walk_python_files(repo_root))
        assert all("__pycache__" not in str(f) for f in found)
        assert any(f.name == "app.py" for f in found)

    def test_skips_venv(self, tmp_path):
        repo_root = tmp_path / "repo"
        venv = repo_root / ".venv" / "lib"
        venv.mkdir(parents=True)
        (venv / "site.py").write_text("x = 1")
        (repo_root / "app.py").write_text("x = 1")

        found = list(_walk_python_files(repo_root))
        names = [f.name for f in found]
        assert "app.py" in names
        assert "site.py" not in names

    def test_empty_repo_returns_empty(self, tmp_path):
        repo_root = tmp_path / "empty"
        repo_root.mkdir()
        assert list(_walk_python_files(repo_root)) == []


# ---------------------------------------------------------------------------
# scan_repo
# ---------------------------------------------------------------------------

class TestScanRepo:
    def test_regression_nested_under_tests_finds_code(self, tmp_path):
        """
        End-to-end regression: scan_repo must return at least one categorised file
        when the repo root is nested under a path containing 'tests'.
        This is the exact topology of the testbed (tests/testbed/paperless-ngx/).
        """
        repo_root = tmp_path / "tests" / "testbed" / "my-project"
        src = repo_root / "src"
        src.mkdir(parents=True)
        (src / "tasks.py").write_text("def run(): pass")
        (src / "models.py").write_text("class Job: pass")

        snap = scan_repo(repo_root)
        total = (
            len(snap.entry_points)
            + len(snap.persistence_files)
            + len(snap.integration_files)
            + len(snap.representative_files)
        )
        assert total > 0, (
            "scan_repo found zero Python files. The scanner is likely filtering "
            "files based on absolute path segments rather than repo-relative segments."
        )

    def test_categorises_entry_points(self, tmp_path):
        repo_root = tmp_path / "repo"
        src = repo_root / "src"
        src.mkdir(parents=True)
        (src / "views.py").write_text("def index(): pass")
        (src / "tasks.py").write_text("def send_email(): pass")

        snap = scan_repo(repo_root)
        entry_names = [p.name for p in snap.entry_points]
        assert "views.py" in entry_names
        assert "tasks.py" in entry_names

    def test_categorises_persistence_files(self, tmp_path):
        repo_root = tmp_path / "repo"
        src = repo_root / "src"
        src.mkdir(parents=True)
        (src / "models.py").write_text("class Document: pass")
        (src / "serializers.py").write_text("class DocSerializer: pass")

        snap = scan_repo(repo_root)
        persistence_names = [p.name for p in snap.persistence_files]
        assert "models.py" in persistence_names
        assert "serializers.py" in persistence_names

    def test_categorises_integration_files(self, tmp_path):
        repo_root = tmp_path / "repo"
        src = repo_root / "src"
        src.mkdir(parents=True)
        (src / "client.py").write_text("class ApiClient: pass")
        (src / "signals.py").write_text("post_save = None")

        snap = scan_repo(repo_root)
        integration_names = [p.name for p in snap.integration_files]
        assert "client.py" in integration_names
        assert "signals.py" in integration_names

    def test_empty_repo_all_categories_empty(self, tmp_path):
        repo_root = tmp_path / "empty"
        repo_root.mkdir()

        snap = scan_repo(repo_root)
        assert snap.entry_points == []
        assert snap.persistence_files == []
        assert snap.integration_files == []
        assert snap.representative_files == []

    def test_summary_text_includes_counts(self, tmp_path):
        repo_root = tmp_path / "repo"
        src = repo_root / "src"
        src.mkdir(parents=True)
        (src / "views.py").write_text("x = 1")

        snap = scan_repo(repo_root)
        summary = snap.summary_text()
        assert "Entry points" in summary
        assert "Persistence" in summary
