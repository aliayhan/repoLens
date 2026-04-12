"""
Extracts code evidence chunks from a RepoStructureSnapshot and stores them
in the vector DB with appropriate provenance metadata.
"""
import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.code_evidence.scanner import RepoStructureSnapshot
from app.config import settings as cfg
from app.db.repositories import evidence_repo
from app.embeddings.openai_client import OpenAIEmbeddingService
from app.ingestion.chunker import chunk_text
from app.models.evidence import EvidenceChunk

logger = logging.getLogger(__name__)

_MAX_FILE_BYTES = 40_000  # skip files larger than ~40 KB


def _read_file(path: Path) -> str | None:
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            # Read just the first ~200 lines for very large files
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[:200]
            return "\n".join(lines)
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        logger.warning("Could not read %s", path)
        return None


def _label_for(path: Path, snapshot: RepoStructureSnapshot) -> str:
    if path in snapshot.entry_points:
        return "entry_point"
    if path in snapshot.persistence_files:
        return "persistence"
    if path in snapshot.integration_files:
        return "integration"
    return "representative"


async def extract_and_store_code_evidence(
    pool: AsyncConnectionPool,
    embedding_service: OpenAIEmbeddingService,
    snapshot: RepoStructureSnapshot,
    build_run_id: UUID,
) -> int:
    """
    Read, chunk and embed all categorised code files.
    Returns the number of chunks stored.
    """
    all_files: list[Path] = (
        snapshot.entry_points
        + snapshot.persistence_files
        + snapshot.integration_files
        + snapshot.representative_files
    )
    # De-duplicate while preserving order
    seen: set[Path] = set()
    unique_files = [f for f in all_files if not (f in seen or seen.add(f))]

    # Also add the structure snapshot itself as a special chunk
    snapshot_chunk = EvidenceChunk(
        source_type="doc",
        provenance_class="DERIVED_FACT",
        path="__repo_structure__",
        content=snapshot.summary_text(),
        metadata={"type": "structure_snapshot"},
    )
    snapshot_emb = await embedding_service.embed_one(snapshot_chunk.content)
    await evidence_repo.insert_chunk(pool, snapshot_chunk, snapshot_emb, build_run_id)

    total = 1
    for file_path in unique_files:
        content = _read_file(file_path)
        if not content:
            continue

        rel_path = str(file_path.relative_to(snapshot.root))
        label = _label_for(file_path, snapshot)
        chunks = chunk_text(content, cfg.chunk_size, cfg.chunk_overlap)

        if not chunks:
            continue

        embeddings = await embedding_service.embed(chunks)
        for idx, (chunk_content, emb) in enumerate(zip(chunks, embeddings)):
            chunk = EvidenceChunk(
                source_type="code",
                provenance_class="PRIMARY_EVIDENCE",
                path=rel_path,
                content=chunk_content,
                metadata={"label": label, "chunk_index": idx},
            )
            await evidence_repo.insert_chunk(pool, chunk, emb, build_run_id)

        total += len(chunks)
        logger.info("Code evidence: %s [%s] → %d chunks", rel_path, label, len(chunks))

    logger.info("Code evidence extraction complete: %d total chunks from %d files", total, len(unique_files))
    return total
