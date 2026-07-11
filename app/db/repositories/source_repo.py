import json
import logging
from uuid import UUID

from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

from app.db.repositories import build_step_repo

logger = logging.getLogger(__name__)

_CREATED_BY = "repoLens-pipeline"


async def _ensure_vector(conn) -> None:
    await register_vector_async(conn)


async def search_by_embedding(
    pool: AsyncConnectionPool,
    embedding: list[float],
    build_run_id: UUID,
    limit: int = 20,
    include_source_code: bool = False,
) -> list[dict]:
    """
    Vector similarity search over evidence_source_code.
    include_source_code=False (B1): returns semantic metadata only.
    include_source_code=True  (C):  also returns full source_code for LLM grounding.
    """
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        if include_source_code:
            rows = await conn.execute(
                """
                SELECT file_full_path, source_code_language,
                       source_code_type, source_code_subtype,
                       model_summary, model_keywords, model_main_responsibilities,
                       source_code,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM evidence_source_code
                WHERE build_run_id = %s AND embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (embedding, build_run_id, embedding, limit),
            )
        else:
            rows = await conn.execute(
                """
                SELECT file_full_path, source_code_language,
                       source_code_type, source_code_subtype,
                       model_summary, model_keywords, model_main_responsibilities,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM evidence_source_code
                WHERE build_run_id = %s AND embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (embedding, build_run_id, embedding, limit),
            )
        return [dict(zip([d.name for d in rows.description], row)) async for row in rows]


async def get_latest_build_with_data(pool: AsyncConnectionPool) -> UUID | None:
    """
    Returns the build_run_id of the most recent build where Phase A3 (source
    code ingestion) completed successfully, per build_run_steps (business-logic
    state — not build_audit, which is a pure log never used for control flow).

    Deliberately does NOT check evidence_source_code for "has any rows" —
    files are upserted incrementally, so a killed or exception-failed run can
    leave partial data behind under a FAILED or missing step status.
    """
    return await build_step_repo.get_latest_successful_build(pool, "A3")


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
    rejected_model_input: str,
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
                rejected_model_input, rejected_model_output,
                rejected_reason, rejected_validation_errors,
                attempt_count,
                file_full_path, file_suffix, file_lines, file_size,
                chunk_no, model, created_by, modified_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (build_run_id, file_full_path, chunk_no) DO UPDATE SET
                rejected_model_input       = EXCLUDED.rejected_model_input,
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
                rejected_model_input,
                rejected_model_output,
                rejected_reason,
                rejected_validation_errors,
                attempt_count,
                file_full_path,
                file_suffix,
                file_lines,
                file_size,
                0,  # chunk_no=0 for source code (not chunked — one record per file)
                model,
                _CREATED_BY,
                _CREATED_BY,
            ),
        )
        await conn.commit()
