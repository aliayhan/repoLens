import asyncio
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from app.build.pipeline import run_build
from app.db.connection import get_pool
from app.db.repositories.artifact_repo import list_artifacts, get_artifact
from app.mcp.server import query_repository_context

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@router.get("/health")
async def health():
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

class BuildRequest(BaseModel):
    repo_path: str | None = None
    docs_path: str | None = None
    skip_building_document_chunks: bool | None = False
    skip_building_source_code: bool | None = False


_active_build: asyncio.Task | None = None
_last_stats: dict = {}


@router.post("/build")
async def trigger_build(req: BuildRequest, background_tasks: BackgroundTasks):
    global _active_build
    if _active_build and not _active_build.done():
        return {"status": "already_running", "message": "A build is already in progress."}

    from pathlib import Path

    repo = Path(req.repo_path) if req.repo_path else None
    docs = Path(req.docs_path) if req.docs_path else None
    skip_building_source_code = req.skip_building_source_code if req.skip_building_source_code else False

    async def _run():
        global _last_stats
        _last_stats = await run_build(repo_path=repo, docs_path=docs,
                                      skip_building_source_code=skip_building_source_code)

    _active_build = asyncio.create_task(_run())
    return {"status": "started", "message": "Build pipeline started in background."}


@router.get("/build/status")
async def build_status():
    global _active_build, _last_stats
    if _active_build is None:
        return {"status": "idle", "stats": {}}
    if not _active_build.done():
        return {"status": "running", "stats": _last_stats}
    if _active_build.exception():
        return {"status": "error", "error": str(_active_build.exception()), "stats": _last_stats}
    return {"status": "completed", "stats": _last_stats}


# ---------------------------------------------------------------------------
# Artifacts (convenience REST endpoints — MCP is the primary interface)
# ---------------------------------------------------------------------------

@router.get("/artifacts")
async def list_all_artifacts(artifact_type: str | None = None, limit: int = 50):
    pool = await get_pool()
    types = [artifact_type] if artifact_type else None
    rows = await list_artifacts(pool, artifact_types=types, limit=limit)
    return {"artifacts": rows}


@router.get("/artifacts/{artifact_id}")
async def fetch_artifact(artifact_id: str):
    pool = await get_pool()
    raw = await get_artifact(pool, artifact_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=f"Artifact '{artifact_id}' not found")
    return raw


# ---------------------------------------------------------------------------
# Query (REST mirror of the MCP query_repository_context tool)
# ---------------------------------------------------------------------------

class QueryRequest(BaseModel):
    question: str
    depth: str = "STANDARD"
    artifact_types: list[str] | None = None


@router.post("/query")
async def query(req: QueryRequest):
    return await query_repository_context(
        question=req.question,
        depth=req.depth,
        artifact_types=req.artifact_types,
    )
