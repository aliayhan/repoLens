import json
import logging
from uuid import UUID
from psycopg_pool import AsyncConnectionPool
from pgvector.psycopg import register_vector_async
from app.models.evidence import EvidenceChunk

logger = logging.getLogger(__name__)


async def _ensure_vector(conn) -> None:
    await register_vector_async(conn)


async def insert_chunk(
    pool: AsyncConnectionPool,
    chunk: EvidenceChunk,
    embedding: list[float],
    build_run_id: UUID,
) -> None:
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        await conn.execute(
            """
            INSERT INTO evidence_chunks
                (build_run_id, source_type, provenance_class, path, symbol,
                 line_start, line_end, content, embedding, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                build_run_id,
                chunk.source_type,
                chunk.provenance_class,
                chunk.path,
                chunk.symbol,
                chunk.line_start,
                chunk.line_end,
                chunk.content,
                embedding,
                json.dumps(chunk.metadata),
            ),
        )
        await conn.commit()


async def search_by_embedding(
    pool: AsyncConnectionPool,
    embedding: list[float],
    limit: int = 5,
    source_type: str | None = None,
) -> list[dict]:
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        if source_type:
            rows = await conn.execute(
                """
                SELECT path, symbol, line_start, line_end, content, source_type,
                       provenance_class,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM evidence_chunks
                WHERE source_type = %s AND embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (embedding, source_type, embedding, limit),
            )
        else:
            rows = await conn.execute(
                """
                SELECT path, symbol, line_start, line_end, content, source_type,
                       provenance_class,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM evidence_chunks
                WHERE embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (embedding, embedding, limit),
            )
        return [dict(zip([d.name for d in rows.description], row)) async for row in rows]


async def count_chunks(pool: AsyncConnectionPool) -> int:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT COUNT(*) FROM evidence_chunks")
        row = await cur.fetchone()
        return row[0] if row else 0
