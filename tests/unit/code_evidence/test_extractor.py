"""
Unit tests for the code evidence extractor.

Verifies that extract_and_store_code_evidence correctly stores chunks in the DB,
using mocks for the connection pool and embedding service.

Key assertions:
  - At least one code chunk (source_type="code") is stored per source file
  - The __repo_structure__ synthetic chunk is always stored
  - Total chunk count > 1 when the snapshot contains files
  - All code chunks carry provenance_class="PRIMARY_EVIDENCE" and a valid label
"""
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.code_evidence.extractor import extract_and_store_code_evidence
from app.code_evidence.scanner import RepoStructureSnapshot


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def build_run_id():
    return uuid.uuid4()


@pytest.fixture
def mock_pool():
    """DB pool — not called directly by the extractor; passed through to evidence_repo."""
    return AsyncMock()


@pytest.fixture
def mock_embedding_service():
    """Embedding service that returns a correctly-sized vector per text."""
    service = AsyncMock()
    service.embed_one.return_value = [0.0] * 1536

    async def _embed_batch(texts):
        return [[0.0] * 1536 for _ in texts]

    service.embed.side_effect = _embed_batch
    return service


@pytest.fixture
def snapshot_with_two_files(tmp_path):
    """A snapshot whose files physically exist on disk so the extractor can read them."""
    repo_root = tmp_path / "tests" / "testbed" / "my-project"
    src = repo_root / "src"
    src.mkdir(parents=True)

    views = src / "views.py"
    views.write_text("def index(request):\n    return HttpResponse('ok')\n")

    models = src / "models.py"
    models.write_text("class Document:\n    title: str\n    content: str\n")

    snap = RepoStructureSnapshot(root=repo_root)
    snap.entry_points = [views]
    snap.persistence_files = [models]
    snap.integration_files = []
    snap.representative_files = []
    return snap


@pytest.fixture
def empty_snapshot(tmp_path):
    root = tmp_path / "empty-repo"
    root.mkdir()
    return RepoStructureSnapshot(root=root)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
class TestExtractAndStoreCodeEvidence:

    async def test_always_stores_structure_snapshot(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        """The __repo_structure__ chunk must always be stored, even before any file is read."""
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock) as mock_insert:
            await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        stored_paths = [call.args[1].path for call in mock_insert.call_args_list]
        assert "__repo_structure__" in stored_paths

    async def test_stores_code_chunks_for_source_files(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        """
        Regression: when the scanner silently found zero files, this count was 0.
        At least one code chunk must be stored per file in the snapshot.
        """
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock) as mock_insert:
            await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        code_chunks = [
            call.args[1] for call in mock_insert.call_args_list
            if call.args[1].source_type == "code"
        ]
        assert len(code_chunks) > 0, (
            "No code chunks were stored. The scanner may have filtered all files."
        )

    async def test_total_count_exceeds_structure_snapshot_alone(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        """
        The return value must be > 1 (structure snapshot = 1). Any additional source
        files must contribute at least one chunk each.
        """
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock):
            total = await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        assert total > 1, (
            f"Expected more than 1 chunk (got {total}). "
            "Only the structure snapshot was stored — source files were not chunked."
        )

    async def test_code_chunks_have_primary_evidence_provenance(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock) as mock_insert:
            await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        code_chunks = [
            call.args[1] for call in mock_insert.call_args_list
            if call.args[1].source_type == "code"
        ]
        for chunk in code_chunks:
            assert chunk.provenance_class == "PRIMARY_EVIDENCE", (
                f"Code chunk at {chunk.path} has provenance {chunk.provenance_class!r}, "
                "expected PRIMARY_EVIDENCE"
            )

    async def test_code_chunks_have_valid_label(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        valid_labels = {"entry_point", "persistence", "integration", "representative"}

        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock) as mock_insert:
            await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        code_chunks = [
            call.args[1] for call in mock_insert.call_args_list
            if call.args[1].source_type == "code"
        ]
        for chunk in code_chunks:
            label = chunk.metadata.get("label")
            assert label in valid_labels, (
                f"Code chunk at {chunk.path} has unexpected label {label!r}"
            )

    async def test_empty_snapshot_returns_one(
        self, mock_pool, mock_embedding_service, build_run_id, empty_snapshot
    ):
        """Empty repo: only the structure snapshot is stored, total = 1."""
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock) as mock_insert:
            total = await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, empty_snapshot, build_run_id
            )

        assert total == 1
        stored_paths = [call.args[1].path for call in mock_insert.call_args_list]
        assert stored_paths == ["__repo_structure__"]

    async def test_insert_chunk_called_with_correct_build_run_id(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock) as mock_insert:
            await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        for call in mock_insert.call_args_list:
            assert call.args[3] == build_run_id

    async def test_embedding_called_for_each_file(
        self, mock_pool, mock_embedding_service, build_run_id, snapshot_with_two_files
    ):
        """embed() must be called once per source file (not zero times)."""
        with patch("app.code_evidence.extractor.evidence_repo.insert_chunk", new_callable=AsyncMock):
            await extract_and_store_code_evidence(
                mock_pool, mock_embedding_service, snapshot_with_two_files, build_run_id
            )

        # embed_one for the structure snapshot + embed() for each file
        assert mock_embedding_service.embed_one.call_count == 1
        assert mock_embedding_service.embed.call_count == 2  # one per file in snapshot
