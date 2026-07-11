import hashlib
import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.config import settings as cfg
from app.db.repositories import evidence_repo
from app.embeddings.openai_client import OpenAIEmbeddingService
from app.build.ingestion.chunker import chunk_markdown, chunk_text
from app.build.ingestion.doc_classifier import (
    DOC_CLASSIFIER_MODEL,
    ChunkClassificationError,
    build_embedding_text,
    classify_chunk,
)
from app.build.ingestion.parsers import markdown_parser, pdf_parser, text_parser
from app.models.evidence import DocumentChunk

logger = logging.getLogger(__name__)

_SKIP_DIRS = {"assets", "screenshots", ".git"}
_SKIP_FILES = {"changelog.md"}
_SUPPORTED = {".md", ".txt", ".pdf"}

_PROVENANCE = {
    ".md":  "Markdown Document",
    ".pdf": "PDF Document",
    ".txt": "Text Document",
}

_CREATED_BY = "repoLens-pipeline"


def _parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".md":
        return markdown_parser.parse(path)
    if suffix == ".pdf":
        return pdf_parser.parse(path)
    return text_parser.parse(path)


def _checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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

    Per chunk: classify (LLM, max retries) → build embedding_text → batch-embed per file → insert.
    Chunks that exhaust retries are written to rejected_evidence and skipped.

    Returns total number of chunks successfully stored.
    """
    docs_path = docs_path or cfg.docs_input
    repo_path = repo_path or cfg.repo

    files_to_ingest: list[tuple[Path, Path, str | None]] = []  # (file, base, provenance_sub)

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
            files_to_ingest.append((f, docs_path, None))
    else:
        logger.warning("docs_input_path does not exist: %s", docs_path)

    readme = repo_path / "README.md"
    if readme.exists() and readme not in {f for f, _, _ in files_to_ingest}:
        files_to_ingest.append((readme, repo_path, "README"))

    total_chunks = 0

    for file_path, base_path, provenance_sub in files_to_ingest:
        try:
            content = _parse_file(file_path)
            if not content:
                continue

            suffix = file_path.suffix.lower()
            rel_path = file_path.relative_to(base_path).as_posix()

            if suffix == ".md":
                sections = chunk_markdown(content, cfg.chunk_size, cfg.chunk_overlap)
                chunks_text = [f"[{heading}]\n{body}" for heading, body in sections]
            else:
                chunks_text = chunk_text(content, cfg.chunk_size, cfg.chunk_overlap)

            if not chunks_text:
                continue

            file_size = file_path.stat().st_size
            checksum = _checksum(file_path)
            provenance = _PROVENANCE.get(suffix, "Document")
            chunk_total = len(chunks_text)

            # Classify each chunk; collect successes, write failures to rejected_evidence
            successful: list[tuple[int, str, list[str], list[str], str]] = []
            # (chunk_no 1-indexed, chunk_text, responsibilities, keywords, embedding_text)

            for idx, text_val in enumerate(chunks_text):
                chunk_no = idx + 1
                try:
                    responsibilities, keywords = await classify_chunk(
                        chunk_text=text_val,
                        file_full_path=rel_path,
                        file_provenance=provenance,
                        chunk_no=chunk_no,
                        chunk_total=chunk_total,
                        chunk_header_categories=None,  # populated when chunker is header-aware
                    )
                    emb_text = build_embedding_text(text_val, responsibilities, keywords)
                    successful.append((chunk_no, text_val, responsibilities, keywords, emb_text))

                except ChunkClassificationError as err:
                    logger.error(
                        "Classification exhausted for %s chunk %d/%d: %s",
                        rel_path, chunk_no, chunk_total, err.rejected_reason,
                    )
                    try:
                        await evidence_repo.insert_rejected_document_chunk(
                            pool=pool,
                            build_run_id=build_run_id,
                            file_full_path=rel_path,
                            file_suffix=suffix,
                            file_words=len(text_val.split()),
                            file_size=file_size,
                            chunk_no=chunk_no,
                            model=DOC_CLASSIFIER_MODEL,
                            rejected_model_input=err.model_input,
                            rejected_model_output=err.last_raw_output,
                            rejected_reason=err.rejected_reason,
                            rejected_validation_errors=err.validation_errors,
                            attempt_count=err.attempt_count,
                        )
                    except Exception:
                        logger.exception(
                            "Failed to write rejected_evidence for %s chunk %d", rel_path, chunk_no
                        )

                except Exception:
                    logger.exception(
                        "Unexpected error classifying %s chunk %d — skipping", rel_path, chunk_no
                    )

            if not successful:
                continue

            # Batch-embed all successful chunks for this file in one API call
            embedding_texts = [emb_text for _, _, _, _, emb_text in successful]
            embeddings = await embedding_service.embed(embedding_texts)

            for (chunk_no, text_val, responsibilities, keywords, emb_text), emb in zip(
                successful, embeddings
            ):
                chunk = DocumentChunk(
                    file_name=file_path.name,
                    file_suffix=suffix,
                    file_full_path=rel_path,
                    file_size_bytes=file_size,
                    file_checksum=checksum,
                    file_provenance=provenance,
                    file_provenance_sub=provenance_sub,
                    file_language="en",
                    chunk_no=chunk_no,
                    chunk_total=chunk_total,
                    chunk_words=len(text_val.split()),
                    chunk_text=text_val,
                    embedding_text=emb_text,
                    model=DOC_CLASSIFIER_MODEL,
                    model_main_responsibilities=responsibilities,
                    model_keywords=keywords,
                )
                await evidence_repo.insert_document_chunk(pool, chunk, emb, build_run_id)

            total_chunks += len(successful)
            logger.info(
                "Ingested %s → %d/%d chunks stored (%d rejected)",
                rel_path, len(successful), chunk_total, chunk_total - len(successful),
            )

        except Exception:
            logger.exception("Failed to ingest %s", file_path)

    logger.info(
        "Doc ingestion complete: %d chunks stored from %d files", total_chunks, len(files_to_ingest)
    )
    return total_chunks
