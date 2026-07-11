"""
Phase B1 — Repo Summary LLM pass.

Produces one REPO_SUMMARY artifact from:
  - 20 doc chunks from evidence_document_chunks (Phase A1)
  - 20 source code summaries from evidence_source_code (Phase A3)
  - __repo_structure__ generated on-the-fly from the scan_repo snapshot (no DB)
"""
import json
import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.build.scanner import scan_repo
from app.config import settings as cfg
from app.db.repositories import artifact_repo, evidence_repo
from app.db.repositories import source_repo
from app.embeddings.openai_client import OpenAIEmbeddingService
from app.llm.openai_client import OpenAIChatModel
from app.validation.validator import validate, extract_json_from_response

logger = logging.getLogger(__name__)

_MAX_EVIDENCE_CHARS = 30_000


def _load_instruction() -> str:
    return (cfg.instructions / "repo_summary.txt").read_text()


def _build_user_prompt(
    doc_chunks: list[dict],
    source_summaries: list[dict],
    structure_snapshot: str,
) -> str:
    parts = ["# REPOSITORY EVIDENCE\n"]

    if structure_snapshot:
        parts.append("## Repository Structure\n" + structure_snapshot + "\n")

    if doc_chunks:
        parts.append("## Human-Authored Documentation (selected)\n")
        for chunk in doc_chunks:
            parts.append(f"### [{chunk['file_full_path']}]\n{chunk['chunk_text']}\n")

    if source_summaries:
        parts.append("## Source Code Summaries (semantically selected)\n")
        for s in source_summaries:
            lang = s.get("source_code_language") or ""
            type_str = s.get("source_code_type") or ""
            subtype = s.get("source_code_subtype") or ""
            type_label = f"{type_str} / {subtype}" if subtype else type_str
            label = f"{type_label}, {lang}" if lang else type_label
            keywords = ", ".join(s.get("model_keywords") or [])
            parts.append(
                f"### [{s['file_full_path']}] ({label})\n"
                f"{s['model_summary']}\n"
                f"Keywords: {keywords}\n"
            )

    return "\n".join(parts)[:_MAX_EVIDENCE_CHARS]


async def build_repo_summary(
    pool: AsyncConnectionPool,
    llm: OpenAIChatModel,
    embedding_service: OpenAIEmbeddingService,
    build_run_id: UUID,
    repo_path: Path,
    doc_evidence_build_id: UUID | None,
    source_evidence_build_id: UUID | None,
) -> dict | None:
    """
    Build and persist the REPO_SUMMARY artifact.

    doc_evidence_build_id / source_evidence_build_id point at the most recent
    build that actually has data in evidence_document_chunks / evidence_source_code —
    not necessarily this build_run_id (A1/A3 may have been skipped this run).
    None means no evidence of that kind exists in the DB yet.

    Returns the artifact dict, or None if all retries failed.
    """
    system_prompt = _load_instruction()

    query_emb = await embedding_service.embed_one(
        "repository overview architecture capabilities features flows"
    )

    doc_chunks: list[dict] = []
    if doc_evidence_build_id is not None:
        doc_chunks = await evidence_repo.search_by_embedding(
            pool, query_emb, doc_evidence_build_id, limit=20
        )

    source_summaries: list[dict] = []
    if source_evidence_build_id is not None:
        source_summaries = await source_repo.search_by_embedding(
            pool, query_emb, source_evidence_build_id, limit=20, include_source_code=False
        )

    # Structure is deterministic — scanned on-the-fly, never stored in DB
    repo_folder_structure = scan_repo(repo_path)
    structure_text = repo_folder_structure.summary_text()

    logger.info(
        "B1 evidence: %d doc chunks, %d source summaries, structure_text=%d chars",
        len(doc_chunks), len(source_summaries), len(structure_text),
    )

    user_prompt = _build_user_prompt(doc_chunks, source_summaries, structure_text)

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
