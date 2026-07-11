"""
Business-logic state for build pipeline steps.

build_run_steps is the authoritative "what is the current status of step X
for build Y" — upserted in place, queried by B1/C to resolve which build's
evidence to use. This is deliberately separate from build_audit, which is a
pure append-only log for humans and must never be queried for control flow:
a killed or partially-failed run can leave data behind under a FAILED (or
missing) audit row, and the audit table must stay safe to archive or prune
without affecting pipeline behaviour.
"""
import logging
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)


async def upsert_step(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    step: str,
    status: str,
    items_processed: int = 0,
    items_failed: int = 0,
) -> None:
    """
    Record the current status of one step for one build. Safe to call
    multiple times for the same (build_run_id, step) — last write wins.
    """
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO build_run_steps (
                build_run_id, step, status, items_processed, items_failed
            ) VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (build_run_id, step) DO UPDATE SET
                status          = EXCLUDED.status,
                items_processed = EXCLUDED.items_processed,
                items_failed    = EXCLUDED.items_failed,
                updated_at      = NOW()
            """,
            (build_run_id, step, status, items_processed, items_failed),
        )
        await conn.commit()


async def get_latest_successful_build(pool: AsyncConnectionPool, step: str) -> UUID | None:
    """
    Returns the build_run_id of the most recent build where `step` completed
    with status SUCCESS, or None if no such build exists yet.
    """
    async with pool.connection() as conn:
        cur = await conn.execute(
            """
            SELECT build_run_id
            FROM build_run_steps
            WHERE step = %s AND status = 'SUCCESS'
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (step,),
        )
        row = await cur.fetchone()
        return row[0] if row else None
