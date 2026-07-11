"""
Phase C — Artifact Builder pass.

For each ArtifactPlan:
  1. Retrieve relevant evidence: doc chunks (evidence_chunks) + full source files (evidence_source_code)
  2. Build LLM prompt (system=builder.txt, user=evidence bundle)
  3. Call LLM, validate JSON
  4. Retry up to max_retries on failure
  5. Persist valid artifact; persist rejected artifact on final failure
"""
import json
import logging
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.config import settings as cfg
from app.db.repositories import artifact_repo, evidence_repo
from app.db.repositories import source_repo
from app.embeddings.openai_client import OpenAIEmbeddingService
from app.llm.openai_client import OpenAIChatModel
from app.models.artifact import ArtifactPlan
from app.validation.validator import validate, extract_json_from_response

logger = logging.getLogger(__name__)

_MAX_EVIDENCE_CHARS = 28_000


def _load_instruction() -> str:
    return (cfg.instructions / "builder.txt").read_text()


def _build_user_prompt(
    repo_summary: dict,
    target_type: str,
    target_concept: str,
    doc_chunks: list[dict],
    source_files: list[dict],
) -> str:
    parts = [
        f"# TARGET ARTIFACT TYPE: {target_type}",
        f"# TARGET CONCEPT: {target_concept}",
        "",
        "# REPOSITORY SUMMARY",
        json.dumps(repo_summary, indent=2),
        "",
    ]

    if doc_chunks:
        parts.append("# DOCUMENTATION EVIDENCE")
        for chunk in doc_chunks:
            header = f"[{chunk['file_provenance']}] {chunk['file_full_path']}"
            parts.append(f"\n## {header}\n{chunk['chunk_text']}")

    if source_files:
        parts.append("\n# SOURCE CODE")
        for s in source_files:
            lang = s.get("source_code_language") or ""
            type_str = s.get("source_code_type") or ""
            subtype = s.get("source_code_subtype") or ""
            type_label = f"{type_str} / {subtype}" if subtype else type_str
            label = f"{type_label}, {lang}" if lang else type_label
            parts.append(f"\n## [{s['file_full_path']}] ({label})\n{s['source_code']}")

    return "\n".join(parts)[:_MAX_EVIDENCE_CHARS]


async def _save_rejected(
    pool: AsyncConnectionPool,
    build_run_id: UUID,
    plan: ArtifactPlan,
    attempted_output: str,
    validation_error: str,
    retry_count: int,
) -> None:
    await artifact_repo.insert_rejected(
        pool,
        build_run_id,
        plan.artifact_type.value,
        plan.concept,
        attempted_output,
        validation_error,
        retry_count,
    )
    rejected_dir = cfg.rejected
    rejected_dir.mkdir(exist_ok=True)
    safe_name = plan.concept.replace(" ", "_").replace("/", "_")[:60]
    out_file = rejected_dir / f"{plan.artifact_type.value}_{safe_name}.json"
    out_file.write_text(
        json.dumps({
            "target_artifact_type": plan.artifact_type.value,
            "target_concept": plan.concept,
            "validation_error": validation_error,
            "retry_count": retry_count,
            "attempted_output": attempted_output,
        }, indent=2)
    )


async def build_artifact(
    plan: ArtifactPlan,
    repo_summary: dict,
    pool: AsyncConnectionPool,
    llm: OpenAIChatModel,
    embedding_service: OpenAIEmbeddingService,
    build_run_id: UUID,
    doc_evidence_build_id: UUID | None,
    source_evidence_build_id: UUID | None,
) -> bool:
    """
    Build and persist one artifact.

    doc_evidence_build_id / source_evidence_build_id point at the most recent
    build that actually has data in evidence_document_chunks / evidence_source_code —
    not necessarily this build_run_id (A1/A3 may have been skipped this run).
    None means no evidence of that kind exists in the DB yet.

    Returns True on success, False if all retries exhausted.
    """
    system_prompt = _load_instruction()

    concept_emb = await embedding_service.embed_one(
        f"{plan.artifact_type.value} {plan.concept}"
    )

    # Doc chunks from evidence_document_chunks (Phase A1 — human-authored documentation)
    doc_chunks: list[dict] = []
    if doc_evidence_build_id is not None:
        doc_chunks = await evidence_repo.search_by_embedding(
            pool, concept_emb, doc_evidence_build_id, limit=10
        )

    # Full source files from evidence_source_code (Phase A3 — replaces former A2 code chunks)
    # Limit keeps memory and token usage predictable; _MAX_EVIDENCE_CHARS caps the final prompt
    source_files: list[dict] = []
    if source_evidence_build_id is not None:
        source_files = await source_repo.search_by_embedding(
            pool, concept_emb, source_evidence_build_id, limit=10, include_source_code=True
        )

    user_prompt = _build_user_prompt(
        repo_summary,
        plan.artifact_type.value,
        plan.concept,
        doc_chunks,
        source_files,
    )

    last_raw = ""
    last_error = ""

    for attempt in range(cfg.builder_max_retries):
        try:
            raw = await llm.complete(system_prompt, user_prompt, temperature=0.2)
            raw_json = extract_json_from_response(raw)
            last_raw = raw_json
            is_valid, error, data = validate(raw_json)

            if is_valid:
                embedding = await embedding_service.embed_one(
                    data["title"] + " " + data["summary"]
                )
                await artifact_repo.insert_artifact(pool, data, embedding, build_run_id)
                logger.info(
                    "Built artifact %s [%s] confidence=%s",
                    data["artifact_id"], data["artifact_type"], data["confidence"],
                )
                return True
            else:
                last_error = error
                logger.warning(
                    "Artifact %s/%s attempt %d failed: %s",
                    plan.artifact_type.value, plan.concept, attempt + 1, error,
                )

        except Exception as exc:
            last_error = str(exc)
            logger.warning(
                "Artifact %s/%s attempt %d exception: %s",
                plan.artifact_type.value, plan.concept, attempt + 1, exc,
            )

    logger.error(
        "Artifact %s/%s rejected after %d attempts: %s",
        plan.artifact_type.value, plan.concept, cfg.builder_max_retries, last_error,
    )
    await _save_rejected(pool, build_run_id, plan, last_raw, last_error, cfg.builder_max_retries)
    return False
