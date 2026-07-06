"""
Phase B2 — Repo Summary LLM pass.

Produces one REPO_SUMMARY artifact from docs + code structure evidence.
"""
import json
import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool
from tenacity import retry, stop_after_attempt, wait_exponential, before_log

from app.config import settings as cfg
from app.db.repositories import artifact_repo, evidence_repo
from app.embeddings.openai_client import OpenAIEmbeddingService
from app.llm.openai_client import OpenAIChatModel
from app.validation.validator import validate, extract_json_from_response

logger = logging.getLogger(__name__)

_MAX_EVIDENCE_CHARS = 30_000  # rough cap on evidence sent to LLM


def _load_instruction() -> str:
    return (cfg.instructions / "repo_summary.txt").read_text()


def _build_user_prompt(
    doc_chunks: list[dict],
    code_chunks: list[dict],
    structure_snapshot: str,
) -> str:
    parts = ["# REPOSITORY EVIDENCE\n"]

    if structure_snapshot:
        parts.append("## Repository Structure\n" + structure_snapshot + "\n")

    if doc_chunks:
        parts.append("## Human-Authored Documentation (selected)\n")
        for chunk in doc_chunks:
            parts.append(f"### [{chunk['path']}]\n{chunk['content']}\n")

    if code_chunks:
        parts.append("## Code Evidence (selected)\n")
        for chunk in code_chunks:
            label = chunk.get("metadata", {}).get("label", "code") if isinstance(chunk.get("metadata"), dict) else "code"
            parts.append(f"### [{chunk['path']}] ({label})\n{chunk['content']}\n")

    return "\n".join(parts)[:_MAX_EVIDENCE_CHARS]


async def build_repo_summary(
    pool: AsyncConnectionPool,
    llm: OpenAIChatModel,
    embedding_service: OpenAIEmbeddingService,
    build_run_id: UUID,
) -> dict | None:
    """
    Build and persist the REPO_SUMMARY artifact.
    Returns the artifact dict, or None if all retries failed.
    """
    system_prompt = _load_instruction()

    # Retrieve a broad sample of evidence
    # Use a generic query embedding to get representative chunks
    query_emb = await embedding_service.embed_one(
        "repository overview architecture capabilities features flows"
    )
    doc_chunks = await evidence_repo.search_by_embedding(pool, query_emb, limit=15, source_type="doc")
    code_chunks = await evidence_repo.search_by_embedding(pool, query_emb, limit=20, source_type="code")

    # Find the structure snapshot chunk
    structure_text = ""
    for chunk in code_chunks:
        if chunk.get("path") == "__repo_structure__":
            structure_text = chunk["content"]
            code_chunks = [c for c in code_chunks if c.get("path") != "__repo_structure__"]
            break

    user_prompt = _build_user_prompt(doc_chunks, code_chunks, structure_text)

    last_error = ""
    for attempt in range(cfg.builder_max_retries):
        try:
            raw = await llm.complete(system_prompt, user_prompt, temperature=0.1)
            raw_json = extract_json_from_response(raw)
            is_valid, error, data = validate(raw_json, allow_repo_summary=True)

            if is_valid and data["artifact_type"] == "REPO_SUMMARY":
                embedding = await embedding_service.embed_one(
                    data["title"] + " " + data["summary"]
                )
                await artifact_repo.insert_artifact(pool, data, embedding, build_run_id)
                logger.info("Repo summary built: %s (confidence=%s)", data["artifact_id"], data["confidence"])
                return data
            else:
                last_error = error or f"artifact_type was {data.get('artifact_type') if data else 'unknown'}"
                logger.warning("Repo summary attempt %d failed validation: %s", attempt + 1, last_error)

        except Exception as exc:
            last_error = str(exc)
            logger.warning("Repo summary attempt %d exception: %s", attempt + 1, exc)

    logger.error("Repo summary failed after %d attempts. Last error: %s", cfg.builder_max_retries, last_error)
    return None
