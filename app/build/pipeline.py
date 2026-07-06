"""
Main build pipeline orchestrator.

Phase A1 → Phase A2 → Phase B1 → Phase B2 → Phase C (artifact builder)
"""
import asyncio
import json
import logging
import uuid
from pathlib import Path

from psycopg_pool import AsyncConnectionPool

from app.build.artifact_builder import build_artifact
from app.build.planner import plan_artifacts
from app.build.repo_summary import build_repo_summary
from app.build.source_evidence.ingestion import ingest_source_code
from app.code_evidence.extractor import extract_and_store_code_evidence
from app.code_evidence.scanner import scan_repo
from app.config import settings as cfg
from app.db.connection import get_pool
from app.db.repositories.artifact_repo import get_repo_summary
from app.embeddings.openai_client import get_embedding_service
from app.ingestion.doc_ingestion import ingest_docs
from app.llm.openai_client import get_llm

logger = logging.getLogger(__name__)


async def _create_build_run(pool: AsyncConnectionPool, repo_path: str) -> uuid.UUID:
    build_run_id = uuid.uuid4()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO build_runs (id, repo_path) VALUES (%s, %s)",
            (build_run_id, repo_path),
        )
        await conn.commit()
    return build_run_id


async def _update_build_run(
    pool: AsyncConnectionPool,
    build_run_id: uuid.UUID,
    status: str,
    stats: dict | None = None,
    error: str | None = None,
) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE build_runs
            SET status = %s,
                completed_at = NOW(),
                stats = %s,
                error = %s
            WHERE id = %s
            """,
            (status, json.dumps(stats or {}), error, build_run_id),
        )
        await conn.commit()


async def run_build(repo_path: Path | None = None, docs_path: Path | None = None) -> dict:
    """
    Execute the full build pipeline.
    Returns a stats dict with counts and the build_run_id.
    """
    repo_path = repo_path or cfg.repo
    docs_path = docs_path or cfg.docs_input

    pool = await get_pool()
    llm = get_llm()
    embedding_service = get_embedding_service()

    build_run_id = await _create_build_run(pool, str(repo_path))
    logger.info("Build run started: %s", build_run_id)

    stats: dict = {
        "build_run_id": str(build_run_id),
        "doc_chunks": 0,
        "code_chunks": 0,
        "source_files": 0,
        "artifacts_built": 0,
        "artifacts_rejected": 0,
        "repo_summary_ok": False,
    }

    try:
        # Phase A1 — doc ingestion
        logger.info("Phase A1: doc ingestion")
        stats["doc_chunks"] = await ingest_docs(
            pool, embedding_service, build_run_id, docs_path, repo_path
        )

        # Phase A2 — code evidence extraction
        logger.info("Phase A2: code evidence extraction")
        snapshot = scan_repo(repo_path)
        stats["code_chunks"] = await extract_and_store_code_evidence(
            pool, embedding_service, snapshot, build_run_id
        )

        # Phase A3 — source code evidence (evidence_source_code table)
        logger.info("Phase A3: source code evidence ingestion")
        stats["source_files"] = await ingest_source_code(
            pool, embedding_service, build_run_id, repo_path
        )

        # Phase B1 — repo summary
        logger.info("Phase B1: repo summary pass")
        repo_summary = await build_repo_summary(pool, llm, embedding_service, build_run_id)
        stats["repo_summary_ok"] = repo_summary is not None

        if repo_summary is None:
            # Attempt to load any existing repo summary as fallback
            repo_summary = await get_repo_summary(pool)

        if repo_summary is None:
            logger.error("No repo summary available — artifact builder will be skipped")
            await _update_build_run(pool, build_run_id, "failed", stats, "Repo summary unavailable")
            return stats

        # Phase B2 — planning pass
        logger.info("Phase B2: artifact planning")
        plans = await plan_artifacts(repo_summary, llm)
        logger.info("Planned %d artifacts", len(plans))

        # Phase C — artifact builder (sequentially to avoid rate limits)
        logger.info("Phase C: artifact builder (%d artifacts)", len(plans))
        for plan in plans:
            success = await build_artifact(
                plan, repo_summary, pool, llm, embedding_service, build_run_id
            )
            if success:
                stats["artifacts_built"] += 1
            else:
                stats["artifacts_rejected"] += 1

        await _update_build_run(pool, build_run_id, "completed", stats)
        logger.info("Build complete: %s", stats)
        return stats

    except Exception as exc:
        logger.exception("Build pipeline failed")
        await _update_build_run(pool, build_run_id, "failed", stats, str(exc))
        stats["error"] = str(exc)
        return stats
