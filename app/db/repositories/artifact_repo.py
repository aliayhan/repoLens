import json
import logging
from uuid import UUID
from psycopg_pool import AsyncConnectionPool
from pgvector.psycopg import register_vector_async

logger = logging.getLogger(__name__)


async def _ensure_vector(conn) -> None:
    await register_vector_async(conn)


async def insert_artifact(
    pool: AsyncConnectionPool,
    artifact_dict: dict,
    embedding: list[float],
    build_run_id: UUID,
) -> None:
    artifact_id = artifact_dict["artifact_id"]
    tags = artifact_dict.get("tags", [])
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        await conn.execute(
            """
            INSERT INTO artifacts
                (artifact_id, artifact_type, title, summary, provenance_class,
                 confidence, evidence_links, tags, raw_json, build_run_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (artifact_id) DO UPDATE SET
                title = EXCLUDED.title,
                summary = EXCLUDED.summary,
                provenance_class = EXCLUDED.provenance_class,
                confidence = EXCLUDED.confidence,
                evidence_links = EXCLUDED.evidence_links,
                tags = EXCLUDED.tags,
                raw_json = EXCLUDED.raw_json,
                build_run_id = EXCLUDED.build_run_id
            """,
            (
                artifact_id,
                artifact_dict["artifact_type"],
                artifact_dict["title"],
                artifact_dict["summary"],
                artifact_dict["provenance_class"],
                artifact_dict["confidence"],
                json.dumps(artifact_dict.get("evidence_links", [])),
                tags,
                json.dumps(artifact_dict),
                build_run_id,
            ),
        )
        # Upsert embedding
        await conn.execute(
            "DELETE FROM artifact_embeddings WHERE artifact_id = %s",
            (artifact_id,),
        )
        await conn.execute(
            "INSERT INTO artifact_embeddings (artifact_id, embedding) VALUES (%s, %s)",
            (artifact_id, embedding),
        )
        await conn.commit()
    logger.info("Stored artifact %s (%s)", artifact_id, artifact_dict["artifact_type"])


async def insert_rejected(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    target_type: str | None,
    target_concept: str | None,
    attempted_output: str,
    validation_error: str,
    retry_count: int,
) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO rejected_artifacts
                (build_run_id, target_artifact_type, target_concept,
                 attempted_output, validation_error, retry_count)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (build_run_id, target_type, target_concept, attempted_output, validation_error, retry_count),
        )
        await conn.commit()


async def get_artifact(pool: AsyncConnectionPool, artifact_id: str) -> dict | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT raw_json FROM artifacts WHERE artifact_id = %s",
            (artifact_id,),
        )
        row = await cur.fetchone()
        return row[0] if row else None


async def get_repo_summary(pool: AsyncConnectionPool) -> dict | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT raw_json FROM artifacts WHERE artifact_type = 'REPO_SUMMARY' ORDER BY created_at DESC LIMIT 1",
        )
        row = await cur.fetchone()
        return row[0] if row else None


async def list_artifacts(
    pool: AsyncConnectionPool,
    artifact_types: list[str] | None = None,
    limit: int = 50,
) -> list[dict]:
    async with pool.connection() as conn:
        if artifact_types:
            rows = await conn.execute(
                """
                SELECT artifact_id, artifact_type, title, summary, provenance_class, confidence
                FROM artifacts
                WHERE artifact_type = ANY(%s)
                ORDER BY confidence DESC
                LIMIT %s
                """,
                (artifact_types, limit),
            )
        else:
            rows = await conn.execute(
                """
                SELECT artifact_id, artifact_type, title, summary, provenance_class, confidence
                FROM artifacts
                WHERE artifact_type != 'REPO_SUMMARY'
                ORDER BY confidence DESC
                LIMIT %s
                """,
                (limit,),
            )
        cols = [d.name for d in rows.description]
        return [dict(zip(cols, row)) async for row in rows]


async def search_by_embedding(
    pool: AsyncConnectionPool,
    embedding: list[float],
    artifact_types: list[str] | None = None,
    limit: int = 8,
) -> list[dict]:
    async with pool.connection() as conn:
        await _ensure_vector(conn)
        if artifact_types:
            rows = await conn.execute(
                """
                SELECT a.artifact_id, a.artifact_type, a.title, a.summary,
                       a.provenance_class, a.confidence, a.evidence_links, a.raw_json,
                       1 - (ae.embedding <=> %s::vector) AS similarity
                FROM artifact_embeddings ae
                JOIN artifacts a ON a.artifact_id = ae.artifact_id
                WHERE a.artifact_type = ANY(%s) AND a.artifact_type != 'REPO_SUMMARY'
                  AND ae.embedding IS NOT NULL
                ORDER BY ae.embedding <=> %s::vector
                LIMIT %s
                """,
                (embedding, artifact_types, embedding, limit),
            )
        else:
            rows = await conn.execute(
                """
                SELECT a.artifact_id, a.artifact_type, a.title, a.summary,
                       a.provenance_class, a.confidence, a.evidence_links, a.raw_json,
                       1 - (ae.embedding <=> %s::vector) AS similarity
                FROM artifact_embeddings ae
                JOIN artifacts a ON a.artifact_id = ae.artifact_id
                WHERE a.artifact_type != 'REPO_SUMMARY'
                  AND ae.embedding IS NOT NULL
                ORDER BY ae.embedding <=> %s::vector
                LIMIT %s
                """,
                (embedding, embedding, limit),
            )
        cols = [d.name for d in rows.description]
        return [dict(zip(cols, row)) async for row in rows]
