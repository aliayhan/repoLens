"""
Append-only audit trail for build pipeline steps.

Every phase (A1, A3, B1, B2, C) writes exactly one row per execution,
whether it ran, was skipped by the user, or failed. This lets us answer
"what happened in build X" without digging through logs, and — critically —
"which build's evidence did B1/C actually use" when a phase was skipped.
"""
import logging
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

_CREATED_BY = "repoLens-pipeline"


async def insert_audit(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    step: str,
    status: str,
    message: str = "",
    items_processed: int = 0,
    items_failed: int = 0,
    source_build_run_id: UUID | None = None,
    duration_ms: int | None = None,
    error: str | None = None,
) -> None:
    """
    Append one audit row. No upsert — audit is append-only, one row per
    step execution.
    """
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO build_audit (
                build_run_id, step, status, message,
                items_processed, items_failed, source_build_run_id,
                duration_ms, error, created_by, modified_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                build_run_id, step, status, message,
                items_processed, items_failed, source_build_run_id,
                duration_ms, error, _CREATED_BY, _CREATED_BY,
            ),
        )
        await conn.commit()
