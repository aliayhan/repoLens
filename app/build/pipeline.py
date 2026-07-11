"""
Main build pipeline orchestrator.

Phase A1 → Phase A3 → Phase B1 → Phase B2 → Phase C (artifact builder)

Every phase writes to two places, with distinct purposes:
  - build_run_steps: business-logic state, upserted, authoritative "current
    status of step X for build Y." This is what B1/C query to resolve which
    build's evidence to use.
  - build_audit: pure append-only log for humans — message, duration, error
    detail. Never queried for control flow; safe to archive or prune.

A1/A3 populate evidence tables tagged with this build's build_run_id. B1/C
never assume that data exists for *this* build — they resolve the most recent
build where that step's build_run_steps status is SUCCESS
(doc_evidence_build_id / source_evidence_build_id) and use that. This means
skipping A1 or A3 (e.g. because it's slow) does not starve downstream phases —
they fall back to the last successfully-completed evidence and both tables
record exactly which build was used.
"""
import asyncio
import json
import logging
import time
import uuid
from pathlib import Path

from psycopg_pool import AsyncConnectionPool

from app.build.artifact_builder import build_artifact
from app.build.planner import plan_artifacts
from app.build.repo_summary import build_repo_summary
from app.build.source_evidence.ingestion import ingest_source_code
from app.config import settings as cfg
from app.db.connection import get_pool
from app.db.repositories import audit_repo, build_step_repo, evidence_repo, source_repo
from app.db.repositories.artifact_repo import get_repo_summary
from app.embeddings.openai_client import get_embedding_service
from app.build.ingestion.doc_ingestion import ingest_docs
from app.llm.openai_client import get_llm

logger = logging.getLogger(__name__)


def _elapsed_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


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


async def run_build(repo_path: Path | None = None, docs_path: Path | None = None,
                    skip_building_document_chunks: bool = False,
                    skip_building_source_code: bool = False) -> dict:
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
        "source_files": 0,
        "artifacts_built": 0,
        "artifacts_rejected": 0,
        "repo_summary_ok": False,
    }

    try:
        # Phase A1 — doc ingestion
        step_start = time.monotonic()
        if not skip_building_document_chunks:
            logger.info("Phase A1: doc ingestion")
            try:
                stats["doc_chunks"] = await ingest_docs(
                    pool, embedding_service, build_run_id, docs_path, repo_path
                )
                await build_step_repo.upsert_step(
                    pool, build_run_id, "A1", "SUCCESS",
                    items_processed=stats["doc_chunks"],
                )
                await audit_repo.insert_audit(
                    pool, build_run_id, "A1", "SUCCESS",
                    message=f"Ingested {stats['doc_chunks']} doc chunks",
                    items_processed=stats["doc_chunks"],
                    duration_ms=_elapsed_ms(step_start),
                )
            except Exception as exc:
                logger.exception("Phase A1 failed")
                await build_step_repo.upsert_step(pool, build_run_id, "A1", "FAILED")
                await audit_repo.insert_audit(
                    pool, build_run_id, "A1", "FAILED",
                    message="Doc ingestion raised an exception",
                    duration_ms=_elapsed_ms(step_start),
                    error=str(exc),
                )
        else:
            logger.info("Phase A1: doc ingestion skipped (skip_building_document_chunks=True)")
            await build_step_repo.upsert_step(pool, build_run_id, "A1", "SKIPPED")
            await audit_repo.insert_audit(
                pool, build_run_id, "A1", "SKIPPED",
                message="Skipped by user (skip_building_document_chunks=True)",
            )

        # Phase A2 was removed. It extracted a shallow heuristic subset of source files,
        # chunked them (losing semantic context), and stored __repo_structure__ in the DB.
        # Replaced by Phase A3 (full source indexing) and on-the-fly structure generation in B1.

        # Phase A3 — source code evidence (indexes all source files into evidence_source_code)
        step_start = time.monotonic()
        if not skip_building_source_code:
            logger.info("Phase A3: source code evidence ingestion")
            try:
                stats["source_files"] = await ingest_source_code(
                    pool, embedding_service, build_run_id, repo_path
                )
                await build_step_repo.upsert_step(
                    pool, build_run_id, "A3", "SUCCESS",
                    items_processed=stats["source_files"],
                )
                await audit_repo.insert_audit(
                    pool, build_run_id, "A3", "SUCCESS",
                    message=f"Indexed {stats['source_files']} source files",
                    items_processed=stats["source_files"],
                    duration_ms=_elapsed_ms(step_start),
                )
            except Exception as exc:
                logger.exception("Phase A3 failed")
                await build_step_repo.upsert_step(pool, build_run_id, "A3", "FAILED")
                await audit_repo.insert_audit(
                    pool, build_run_id, "A3", "FAILED",
                    message="Source code ingestion raised an exception",
                    duration_ms=_elapsed_ms(step_start),
                    error=str(exc),
                )
        else:
            logger.info("Phase A3: source code evidence ingestion skipped (skip_building_source_code=True)")
            await build_step_repo.upsert_step(pool, build_run_id, "A3", "SKIPPED")
            await audit_repo.insert_audit(
                pool, build_run_id, "A3", "SKIPPED",
                message="Skipped by user (skip_building_source_code=True)",
            )

        # Resolve which build's evidence B1/C should actually use. If this build
        # skipped or failed A1/A3, this naturally falls back to the most recent
        # prior build that has data — no evidence is lost, and the audit trail
        # below records exactly which build was used.
        doc_evidence_build_id = await evidence_repo.get_latest_build_with_data(pool)
        source_evidence_build_id = await source_repo.get_latest_build_with_data(pool)
        logger.info(
            "Evidence resolution: doc_evidence_build_id=%s, source_evidence_build_id=%s",
            doc_evidence_build_id, source_evidence_build_id,
        )

        # Phase B1 — repo summary
        step_start = time.monotonic()
        logger.info("Phase B1: repo summary pass")
        repo_summary = await build_repo_summary(
            pool, llm, embedding_service, build_run_id, repo_path,
            doc_evidence_build_id, source_evidence_build_id,
        )
        stats["repo_summary_ok"] = repo_summary is not None
        b1_status = "SUCCESS" if repo_summary is not None else "FAILED"
        await build_step_repo.upsert_step(
            pool, build_run_id, "B1", b1_status,
            items_processed=1 if repo_summary is not None else 0,
            items_failed=0 if repo_summary is not None else 1,
        )
        await audit_repo.insert_audit(
            pool, build_run_id, "B1", b1_status,
            message=(
                f"Used doc evidence from build {doc_evidence_build_id}, "
                f"source evidence from build {source_evidence_build_id}"
            ),
            items_processed=1 if repo_summary is not None else 0,
            items_failed=0 if repo_summary is not None else 1,
            duration_ms=_elapsed_ms(step_start),
        )

        if repo_summary is None:
            repo_summary = await get_repo_summary(pool)

        if repo_summary is None:
            logger.error("No repo summary available — artifact builder will be skipped")
            await _update_build_run(pool, build_run_id, "failed", stats, "Repo summary unavailable")
            return stats

        # Phase B2 — planning pass
        step_start = time.monotonic()
        logger.info("Phase B2: artifact planning")
        plans = await plan_artifacts(repo_summary, llm)
        logger.info("Planned %d artifacts", len(plans))
        await build_step_repo.upsert_step(
            pool, build_run_id, "B2", "SUCCESS", items_processed=len(plans),
        )
        await audit_repo.insert_audit(
            pool, build_run_id, "B2", "SUCCESS",
            message=f"Planned {len(plans)} artifacts",
            items_processed=len(plans),
            duration_ms=_elapsed_ms(step_start),
        )

        # Phase C — artifact builder (sequentially to avoid rate limits)
        step_start = time.monotonic()
        logger.info("Phase C: artifact builder (%d artifacts)", len(plans))
        for plan in plans:
            success = await build_artifact(
                plan, repo_summary, pool, llm, embedding_service, build_run_id,
                doc_evidence_build_id, source_evidence_build_id,
            )
            if success:
                stats["artifacts_built"] += 1
            else:
                stats["artifacts_rejected"] += 1

        c_status = "SUCCESS" if stats["artifacts_rejected"] == 0 else "PARTIAL"
        await build_step_repo.upsert_step(
            pool, build_run_id, "C", c_status,
            items_processed=stats["artifacts_built"],
            items_failed=stats["artifacts_rejected"],
        )
        await audit_repo.insert_audit(
            pool, build_run_id, "C", c_status,
            message=(
                f"Built {stats['artifacts_built']}/{len(plans)} artifacts using "
                f"doc evidence from build {doc_evidence_build_id}, "
                f"source evidence from build {source_evidence_build_id}"
            ),
            items_processed=stats["artifacts_built"],
            items_failed=stats["artifacts_rejected"],
            duration_ms=_elapsed_ms(step_start),
        )

        await _update_build_run(pool, build_run_id, "completed", stats)
        logger.info("Build complete: %s", stats)
        return stats

    except Exception as exc:
        logger.exception("Build pipeline failed")
        try:
            await audit_repo.insert_audit(
                pool, build_run_id, "PIPELINE", "FAILED",
                message="Unhandled exception aborted the build",
                error=str(exc),
            )
        except Exception:
            logger.exception("Failed to write PIPELINE audit row")
        await _update_build_run(pool, build_run_id, "failed", stats, str(exc))
        stats["error"] = str(exc)
        return stats
