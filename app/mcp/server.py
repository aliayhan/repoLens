"""
MCP server — exposes 3 tools to downstream LLMs:

1. query_repository_context
2. list_repository_artifacts
3. get_repository_artifact
"""
import json
import logging
from typing import Annotated

from mcp.server.fastmcp import FastMCP

from app.config import settings as cfg
from app.db.connection import get_pool
from app.db.repositories import artifact_repo, evidence_repo
from app.embeddings.openai_client import get_embedding_service
from app.llm.openai_client import get_llm

logger = logging.getLogger(__name__)

mcp = FastMCP(
    "repoLens",
    instructions=(
        "repoLens is a semantic context server for software repositories. "
        "Use query_repository_context for questions, "
        "list_repository_artifacts to discover what knowledge exists, "
        "and get_repository_artifact to fetch one artifact in full."
    ),
)

_MAX_SYNTHESIS_CHARS = 24_000

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _load_query_instruction() -> str:
    return (cfg.instructions / "query_synthesis.txt").read_text()


def _depth_artifact_limit(depth: str) -> int:
    return {"BRIEF": 3, "STANDARD": 6, "EXPANDED": 10}.get(depth.upper(), 6)


def _depth_evidence_limit(depth: str) -> int:
    return {"BRIEF": 2, "STANDARD": 4, "EXPANDED": 8}.get(depth.upper(), 4)


def _build_synthesis_prompt(
    question: str,
    depth: str,
    artifacts: list[dict],
    evidence: list[dict],
) -> str:
    parts = [
        f"# QUESTION\n{question}",
        f"\n# DEPTH\n{depth.upper()}",
        "\n# RELEVANT ARTIFACTS",
    ]
    for art in artifacts:
        raw = art.get("raw_json") or art
        if isinstance(raw, str):
            raw = json.loads(raw)
        parts.append(
            f"\n## [{raw.get('artifact_type')}] {raw.get('title')} (id={raw.get('artifact_id')}, "
            f"confidence={raw.get('confidence')})\n{raw.get('summary', '')}"
        )
        links = raw.get("evidence_links", [])
        if links:
            parts.append("Evidence links: " + ", ".join(
                f"{l.get('path')}::{l.get('symbol') or ''}" for l in links[:5]
            ))

    if evidence:
        parts.append("\n# SUPPORTING EVIDENCE CHUNKS")
        for chunk in evidence:
            parts.append(f"\n## [{chunk['file_provenance']}] {chunk['file_full_path']}\n{chunk['chunk_text'][:800]}")

    return "\n".join(parts)[:_MAX_SYNTHESIS_CHARS]


# ---------------------------------------------------------------------------
# Tool 1 — query_repository_context
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Ask a question about the repository. Returns a synthesised answer with "
        "per-block provenance, confidence, and evidence links. "
        "depth: BRIEF | STANDARD | EXPANDED. "
        "artifact_types filter: list of FEATURE, ARCHITECTURE, FLOW (optional)."
    )
)
async def query_repository_context(
    question: str,
    artifact_types: list[str] | None = None,
    depth: str = "STANDARD",
) -> dict:
    depth = depth.upper()
    if depth not in ("BRIEF", "STANDARD", "EXPANDED"):
        depth = "STANDARD"

    pool = await get_pool()
    embedding_service = get_embedding_service()
    llm = get_llm()

    try:
        question_emb = await embedding_service.embed_one(question)

        artifacts = await artifact_repo.search_by_embedding(
            pool,
            question_emb,
            artifact_types=artifact_types,
            limit=_depth_artifact_limit(depth),
        )
        doc_build_id = await evidence_repo.get_latest_build_with_data(pool)
        evidence_chunks = []
        if doc_build_id is not None:
            evidence_chunks = await evidence_repo.search_by_embedding(
                pool,
                question_emb,
                doc_build_id,
                limit=_depth_evidence_limit(depth),
            )

        if not artifacts:
            return {
                "status": "NO_MATCH",
                "answer_blocks": [],
                "used_artifacts": [],
                "suggested_follow_ups": [],
                "notes": ["No relevant artifacts found. Run the build pipeline first."],
            }

        system_prompt = _load_query_instruction()
        user_prompt = _build_synthesis_prompt(question, depth, artifacts, evidence_chunks)

        raw = await llm.complete(system_prompt, user_prompt, temperature=0.2)

        # Strip markdown fences if present
        from app.validation.validator import extract_json_from_response
        raw_json = extract_json_from_response(raw)

        try:
            synthesis = json.loads(raw_json)
        except json.JSONDecodeError:
            synthesis = {
                "answer_blocks": [{"text": raw, "provenance_class": "DERIVED_INTERPRETATION", "confidence": 50, "evidence_links": []}],
                "suggested_follow_ups": [],
                "notes": ["Response could not be parsed as JSON."],
            }

        used_artifacts = [
            {
                "artifact_id": a.get("artifact_id"),
                "artifact_type": a.get("artifact_type"),
                "title": a.get("title"),
            }
            for a in artifacts
        ]

        return {
            "status": "OK",
            "answer_blocks": synthesis.get("answer_blocks", []),
            "used_artifacts": used_artifacts,
            "suggested_follow_ups": synthesis.get("suggested_follow_ups", []),
            "notes": synthesis.get("notes", []),
        }

    except Exception as exc:
        logger.exception("query_repository_context failed")
        return {"status": "ERROR", "error": str(exc), "answer_blocks": [], "used_artifacts": [], "suggested_follow_ups": [], "notes": []}


# ---------------------------------------------------------------------------
# Tool 2 — list_repository_artifacts
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "List available knowledge artifacts in the repository. "
        "Use this for orientation before asking specific questions. "
        "artifact_types: optional list of FEATURE, ARCHITECTURE, FLOW to filter. "
        "limit: max items to return (default 20)."
    )
)
async def list_repository_artifacts(
    artifact_types: list[str] | None = None,
    limit: int = 20,
) -> dict:
    pool = await get_pool()
    try:
        rows = await artifact_repo.list_artifacts(pool, artifact_types=artifact_types, limit=limit)
        artifacts = [
            {
                "artifact_id": r["artifact_id"],
                "artifact_type": r["artifact_type"],
                "title": r["title"],
                "summary_short": r["summary"][:200] + ("…" if len(r["summary"]) > 200 else ""),
                "provenance_class": r["provenance_class"],
                "confidence": r["confidence"],
            }
            for r in rows
        ]
        status = "OK" if artifacts else "NO_MATCH"
        return {"status": status, "artifacts": artifacts, "notes": []}
    except Exception as exc:
        logger.exception("list_repository_artifacts failed")
        return {"status": "ERROR", "error": str(exc), "artifacts": [], "notes": []}


# ---------------------------------------------------------------------------
# Tool 3 — get_repository_artifact
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Fetch one repository artifact in full by its artifact_id. "
        "Returns the complete artifact including all evidence links and metadata."
    )
)
async def get_repository_artifact(artifact_id: str) -> dict:
    pool = await get_pool()
    try:
        raw = await artifact_repo.get_artifact(pool, artifact_id)
        if raw is None:
            return {"status": "NOT_FOUND", "artifact": None, "notes": [f"No artifact with id '{artifact_id}'"]}
        return {"status": "OK", "artifact": raw, "notes": []}
    except Exception as exc:
        logger.exception("get_repository_artifact failed")
        return {"status": "ERROR", "error": str(exc), "artifact": None, "notes": []}
