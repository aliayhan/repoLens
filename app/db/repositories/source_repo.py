import json
import logging
from uuid import UUID

from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

_CREATED_BY = "repoLens-pipeline"


async def _ensure_vector(conn) -> None:
    await register_vector_async(conn)


async def upsert_source_file(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    data: dict,
) -> None:
    """
    Insert or update one evidence_source_code row.
    ON CONFLICT updates all mutable columns and bumps modified_at.
    Safe to call repeatedly — idempotent for pipeline retries.
    """
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        await conn.execute(
            """
            INSERT INTO evidence_source_code (
                build_run_id,
                file_name, file_suffix, file_full_path,
                file_size_bytes, file_checksum, source_code_lines, source_code,
                source_code_type, source_code_subtype,
                source_code_imports, source_code_symbols, source_code_language,
                model, model_summary, model_main_responsibilities, model_keywords,
                embedding_text, embedding,
                created_by, modified_by
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT (build_run_id, file_full_path) DO UPDATE SET
                file_size_bytes             = EXCLUDED.file_size_bytes,
                file_checksum               = EXCLUDED.file_checksum,
                source_code_lines           = EXCLUDED.source_code_lines,
                source_code                 = EXCLUDED.source_code,
                source_code_type            = EXCLUDED.source_code_type,
                source_code_subtype         = EXCLUDED.source_code_subtype,
                source_code_imports         = EXCLUDED.source_code_imports,
                source_code_symbols         = EXCLUDED.source_code_symbols,
                source_code_language        = EXCLUDED.source_code_language,
                model                       = EXCLUDED.model,
                model_summary               = EXCLUDED.model_summary,
                model_main_responsibilities = EXCLUDED.model_main_responsibilities,
                model_keywords              = EXCLUDED.model_keywords,
                embedding_text              = EXCLUDED.embedding_text,
                embedding                   = EXCLUDED.embedding,
                modified_at                 = NOW(),
                modified_by                 = EXCLUDED.modified_by
            """,
            (
                build_run_id,
                data["file_name"],
                data["file_suffix"],
                data["file_full_path"],
                data["file_size_bytes"],
                data["file_checksum"],
                data["source_code_lines"],
                data["source_code"],
                data["source_code_type"],
                data["source_code_subtype"],
                data["source_code_imports"],
                data["source_code_symbols"],
                data["source_code_language"],
                data["model"],
                data["model_summary"],
                data["model_main_responsibilities"],
                data["model_keywords"],
                data["embedding_text"],
                data["embedding"],
                data["created_by"],
                data["modified_by"],
            ),
        )
        await conn.commit()


async def insert_rejected_source(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    file_full_path: str,
    file_suffix: str,
    file_lines: int,
    file_size: int,
    model: str,
    rejected_model_output: str,
    rejected_reason: str,
    rejected_validation_errors: list[str],
    attempt_count: int,
) -> None:
    """
    Persist a failed source file classification into rejected_evidence.
    ON CONFLICT DO UPDATE so a pipeline retry overwrites the previous failure record.
    """
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO rejected_evidence (
                build_run_id, source_type,
                rejected_model_output, rejected_reason, rejected_validation_errors,
                attempt_count,
                file_full_path, file_suffix, file_lines, file_size,
                model, created_by, modified_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (build_run_id, file_full_path) DO UPDATE SET
                rejected_model_output      = EXCLUDED.rejected_model_output,
                rejected_reason            = EXCLUDED.rejected_reason,
                rejected_validation_errors = EXCLUDED.rejected_validation_errors,
                attempt_count              = EXCLUDED.attempt_count,
                modified_at                = NOW(),
                modified_by                = EXCLUDED.modified_by
            """,
            (
                build_run_id,
                "source_code",
                rejected_model_output,
                rejected_reason,
                rejected_validation_errors,
                attempt_count,
                file_full_path,
                file_suffix,
                file_lines,
                file_size,
                model,
                _CREATED_BY,
                _CREATED_BY,
            ),
        )
        await conn.commit()
