"""
Phase C — Artifact Builder pass.

For each ArtifactPlan:
  1. Retrieve relevant evidence from vector DB
  2. Build LLM prompt (system=builder.txt, user=evidence bundle)
  3. Call LLM, validate JSON
  4. Retry up to max_retries on failure
  5. Persist valid artifact; persist rejected artifact on final failure
"""
import json
import logging
from pathlib import Path
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.config import settings as cfg
from app.db.repositories import artifact_repo, evidence_repo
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
    evidence_chunks: list[dict],
) -> str:
    parts = [
        f"# TARGET ARTIFACT TYPE: {target_type}",
        f"# TARGET CONCEPT: {target_concept}",
        "",
        "# REPOSITORY SUMMARY",
        json.dumps(repo_summary, indent=2),
        "",
        "# SELECTED EVIDENCE",
    ]
    for chunk in evidence_chunks:
        header = f"[{chunk['source_type']}] {chunk['path']}"
        if chunk.get("symbol"):
            header += f" :: {chunk['symbol']}"
        parts.append(f"\n## {header}\n{chunk['content']}")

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
    # Also write to REJECTED/ folder for easy inspection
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
) -> bool:
    """
    Build and persist one artifact.
    Returns True on success, False if all retries exhausted.
    """
    system_prompt = _load_instruction()

    # Retrieve evidence relevant to this concept
    concept_emb = await embedding_service.embed_one(
        f"{plan.artifact_type.value} {plan.concept}"
    )
    evidence_chunks = await evidence_repo.search_by_embedding(
        pool, concept_emb, limit=20
    )
    # Filter out the structure snapshot from per-artifact evidence (it's in the summary already)
    evidence_chunks = [c for c in evidence_chunks if c.get("path") != "__repo_structure__"]

    user_prompt = _build_user_prompt(
        repo_summary,
        plan.artifact_type.value,
        plan.concept,
        evidence_chunks,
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

    # All retries exhausted
    logger.error(
        "Artifact %s/%s rejected after %d attempts: %s",
        plan.artifact_type.value, plan.concept, cfg.builder_max_retries, last_error,
    )
    await _save_rejected(pool, build_run_id, plan, last_raw, last_error, cfg.builder_max_retries)
    return False
