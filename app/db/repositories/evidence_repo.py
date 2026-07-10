import logging
from uuid import UUID

from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

from app.db.repositories import build_step_repo
from app.models.evidence import DocumentChunk

logger = logging.getLogger(__name__)

_CREATED_BY = "repoLens-pipeline"


async def _ensure_vector(conn) -> None:
    await register_vector_async(conn)


async def insert_document_chunk(
    pool: AsyncConnectionPool,
    chunk: DocumentChunk,
    embedding: list[float],
    build_run_id: UUID,
) -> None:
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        await conn.execute(
            """
            INSERT INTO evidence_document_chunks (
                build_run_id,
                file_name, file_suffix, file_full_path,
                file_size_bytes, file_checksum,
                file_authors, file_date,
                file_provenance, file_provenance_sub,
                file_language,
                chunk_no, chunk_total, chunk_words,
                chunk_text,
                chunk_header_categories,
                chunk_origin_page, chunk_origin_line_start, chunk_origin_line_end,
                model, model_main_responsibilities, model_keywords,
                embedding_text, embedding,
                created_by, modified_by
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT (build_run_id, file_full_path, chunk_no) DO UPDATE SET
                chunk_text                  = EXCLUDED.chunk_text,
                chunk_words                 = EXCLUDED.chunk_words,
                file_checksum               = EXCLUDED.file_checksum,
                model_main_responsibilities = EXCLUDED.model_main_responsibilities,
                model_keywords              = EXCLUDED.model_keywords,
                embedding_text              = EXCLUDED.embedding_text,
                embedding                   = EXCLUDED.embedding,
                modified_at                 = NOW(),
                modified_by                 = EXCLUDED.modified_by
            """,
            (
                build_run_id,
                chunk.file_name,
                chunk.file_suffix,
                chunk.file_full_path,
                chunk.file_size_bytes,
                chunk.file_checksum,
                chunk.file_authors,
                chunk.file_date,
                chunk.file_provenance,
                chunk.file_provenance_sub,
                chunk.file_language,
                chunk.chunk_no,
                chunk.chunk_total,
                chunk.chunk_words,
                chunk.chunk_text,
                chunk.chunk_header_categories,
                chunk.chunk_origin_page,
                chunk.chunk_origin_line_start,
                chunk.chunk_origin_line_end,
                chunk.model,
                chunk.model_main_responsibilities,
                chunk.model_keywords,
                chunk.embedding_text,
                embedding,
                _CREATED_BY,
                _CREATED_BY,
            ),
        )
        await conn.commit()


async def search_by_embedding(
    pool: AsyncConnectionPool,
    embedding: list[float],
    build_run_id: UUID,
    limit: int = 5,
) -> list[dict]:
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        rows = await conn.execute(
            """
            SELECT file_full_path, file_provenance, file_provenance_sub,
                   file_language, chunk_no, chunk_total, chunk_text,
                   model_main_responsibilities, model_keywords,
                   1 - (embedding <=> %s::vector) AS similarity
            FROM evidence_document_chunks
            WHERE build_run_id = %s AND embedding IS NOT NULL
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """,
            (embedding, build_run_id, embedding, limit),
        )
        return [dict(zip([d.name for d in rows.description], row)) async for row in rows]


async def get_latest_build_with_data(pool: AsyncConnectionPool) -> UUID | None:
    """
    Returns the build_run_id of the most recent build where Phase A1 (doc
    ingestion) completed successfully, per build_run_steps (business-logic
    state — not build_audit, which is a pure log never used for control flow).

    Deliberately does NOT check evidence_document_chunks for "has any rows" —
    chunks are inserted incrementally per file, so a killed or exception-failed
    run can leave partial data behind under a FAILED or missing step status.
    """
    return await build_step_repo.get_latest_successful_build(pool, "A1")


async def insert_rejected_document_chunk(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    file_full_path: str,
    file_suffix: str,
    file_words: int,
    file_size: int,
    chunk_no: int,
    model: str,
    rejected_model_input: str,
    rejected_model_output: str,
    rejected_reason: str,
    rejected_validation_errors: list[str],
    attempt_count: int,
) -> None:
    """
    Persist a failed document chunk classification into rejected_evidence.
    ON CONFLICT upserts so a pipeline retry overwrites the previous failure record.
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
                "document_chunk",
                rejected_model_input,
                rejected_model_output,
                rejected_reason,
                rejected_validation_errors,
                attempt_count,
                file_full_path,
                file_suffix,
                file_words,
                file_size,
                chunk_no,
                model,
                _CREATED_BY,
                _CREATED_BY,
            ),
        )
        await conn.commit()


async def count_chunks(pool: AsyncConnectionPool) -> int:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT COUNT(*) FROM evidence_document_chunks")
        row = await cur.fetchone()
        return row[0] if row else 0
