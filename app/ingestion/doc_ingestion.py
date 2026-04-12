import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.config import settings as cfg
from app.embeddings.openai_client import OpenAIEmbeddingService
from app.ingestion.chunker import chunk_markdown, chunk_text
from app.ingestion.parsers import markdown_parser, pdf_parser, text_parser
from app.models.evidence import EvidenceChunk
from app.db.repositories import evidence_repo

logger = logging.getLogger(__name__)

# Files / dirs to skip inside the docs folder
_SKIP_DIRS = {"assets", "screenshots", ".git"}
_SKIP_FILES = {"changelog.md"}  # very long, low signal
_SUPPORTED = {".md", ".txt", ".pdf"}


def _parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".md":
        return markdown_parser.parse(path)
    if suffix == ".pdf":
        return pdf_parser.parse(path)
    return text_parser.parse(path)


async def ingest_docs(
    pool: AsyncConnectionPool,
    embedding_service: OpenAIEmbeddingService,
    build_run_id: UUID,
    docs_path: Path | None = None,
    repo_path: Path | None = None,
) -> int:
    """
    Phase A1: ingest all supported docs from docs_path.
    Also ingests README.md from repo_path root if present.
    Returns total number of chunks stored.
    """
    docs_path = docs_path or cfg.docs_input
    repo_path = repo_path or cfg.repo

    files_to_ingest: list[tuple[Path, Path]] = []  # (file, base_for_relative_path)

    # Collect docs from the configured docs folder
    if docs_path.exists():
        for f in docs_path.rglob("*"):
            if f.is_dir():
                continue
            if any(part in _SKIP_DIRS for part in f.parts):
                continue
            if f.name.lower() in _SKIP_FILES:
                continue
            if f.suffix.lower() not in _SUPPORTED:
                continue
            files_to_ingest.append((f, docs_path))
    else:
        logger.warning("docs_input_path does not exist: %s", docs_path)

    # Always try README.md at repo root
    readme = repo_path / "README.md"
    if readme.exists() and readme not in {f for f, _ in files_to_ingest}:
        files_to_ingest.append((readme, repo_path))

    total_chunks = 0

    for file_path, base_path in files_to_ingest:
        try:
            content = _parse_file(file_path)
            if not content:
                continue

            rel_path = str(file_path.relative_to(base_path))

            if file_path.suffix.lower() == ".md":
                sections = chunk_markdown(content, cfg.chunk_size, cfg.chunk_overlap)
                chunks_text = [f"[{heading}]\n{body}" for heading, body in sections]
            else:
                chunks_text = chunk_text(content, cfg.chunk_size, cfg.chunk_overlap)

            if not chunks_text:
                continue

            embeddings = await embedding_service.embed(chunks_text)
            for chunk_text_val, emb in zip(chunks_text, embeddings):
                chunk = EvidenceChunk(
                    source_type="doc",
                    provenance_class="HUMAN_AUTHORED_DOC",
                    path=rel_path,
                    content=chunk_text_val,
                    metadata={"file": file_path.name},
                )
                await evidence_repo.insert_chunk(pool, chunk, emb, build_run_id)

            total_chunks += len(chunks_text)
            logger.info("Ingested doc %s → %d chunks", rel_path, len(chunks_text))

        except Exception:
            logger.exception("Failed to ingest %s", file_path)

    logger.info("Doc ingestion complete: %d total chunks from %d files", total_chunks, len(files_to_ingest))
    return total_chunks
