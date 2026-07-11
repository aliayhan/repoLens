"""
Phase A3 — source code evidence ingestion.

Orchestrates: collect → classify → embed → upsert for every source file
in the repository.

Failure handling:
  - ClassificationError (retries exhausted in classifier): writes to rejected_evidence
  - Any other unexpected exception: logged and skipped, build continues
"""
import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.build.source_evidence.classifier import (
    CLASSIFIER_MODEL,
    ClassificationError,
    classify_file,
)
from app.build.source_evidence.collector import collect_source_files
from app.db.repositories.source_repo import insert_rejected_source, upsert_source_file
from app.embeddings.openai_client import OpenAIEmbeddingService

logger = logging.getLogger(__name__)

_CREATED_BY = "repoLens-pipeline"


async def ingest_source_code(
    pool: AsyncConnectionPool,
    embedding_service: OpenAIEmbeddingService,
    build_run_id: UUID,
    repo_root: Path,
) -> int:
    """
    Index all source files under repo_root into evidence_source_code.
    Returns the count of successfully indexed files.
    """
    files = collect_source_files(repo_root)
    logger.info("Phase A3: %d source files discovered", len(files))

    indexed = 0
    for collected in files:
        try:
            classification, embedding_text = await classify_file(
                collected.file_full_path,
                collected.source_code,
            )
            vector = await embedding_service.embed_one(embedding_text)

            await upsert_source_file(
                pool,
                build_run_id,
                {
                    "file_name": collected.file_name,
                    "file_suffix": collected.file_suffix,
                    "file_full_path": collected.file_full_path,
                    "file_size_bytes": collected.file_size_bytes,
                    "file_checksum": collected.file_checksum,
                    "source_code_lines": collected.source_code_lines,
                    "source_code": collected.source_code,
                    "source_code_type": classification.source_code_type,
                    "source_code_subtype": classification.source_code_subtype,
                    "source_code_imports": classification.source_code_imports,
                    "source_code_symbols": classification.source_code_symbols,
                    "source_code_language": classification.source_code_language,
                    "model": CLASSIFIER_MODEL,
                    "model_summary": classification.model_summary,
                    "model_main_responsibilities": classification.model_main_responsibilities,
                    "model_keywords": classification.model_keywords,
                    "embedding_text": embedding_text,
                    "embedding": vector,
                    "created_by": _CREATED_BY,
                    "modified_by": _CREATED_BY,
                },
            )
            indexed += 1
            logger.debug("Indexed [%d/%d] %s", indexed, len(files), collected.file_full_path)

        except ClassificationError as err:
            logger.error(
                "Classification exhausted for %s after %d attempts: %s",
                err.file_full_path, err.attempt_count, err.rejected_reason,
            )
            try:
                await insert_rejected_source(
                    pool=pool,
                    build_run_id=build_run_id,
                    file_full_path=collected.file_full_path,
                    file_suffix=collected.file_suffix,
                    file_lines=collected.source_code_lines,
                    file_size=collected.file_size_bytes,
                    model=CLASSIFIER_MODEL,
                    rejected_model_input=err.model_input,
                    rejected_model_output=err.last_raw_output,
                    rejected_reason=err.rejected_reason,
                    rejected_validation_errors=err.validation_errors,
                    attempt_count=err.attempt_count,
                )
            except Exception:
                logger.exception("Failed to write rejected_evidence for %s", collected.file_full_path)

        except Exception:
            logger.exception("Unexpected error indexing %s — skipping", collected.file_full_path)

    logger.info("Phase A3: indexed %d/%d source files", indexed, len(files))
    return indexed
