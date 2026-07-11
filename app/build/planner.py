"""
Planner pass — asks the LLM to enumerate specific artifact concepts to build,
given the repo summary.
"""
import json
import logging

from app.config import settings as cfg
from app.llm.openai_client import OpenAIChatModel
from app.models.artifact import ArtifactPlan, ArtifactType
from app.validation.validator import extract_json_from_response

logger = logging.getLogger(__name__)


def _load_instruction() -> str:
    return (cfg.instructions / "planner.txt").read_text()


def _build_user_prompt(repo_summary: dict) -> str:
    return (
        "# REPOSITORY SUMMARY\n\n"
        + json.dumps(repo_summary, indent=2)
    )


async def plan_artifacts(
    repo_summary: dict,
    llm: OpenAIChatModel,
) -> list[ArtifactPlan]:
    """
    Returns a list of ArtifactPlan items describing which artifacts to build.
    Falls back to a minimal hardcoded plan if the LLM call fails.
    """
    system_prompt = _load_instruction()
    user_prompt = _build_user_prompt(repo_summary)

    for attempt in range(cfg.builder_max_retries):
        try:
            raw = await llm.complete(system_prompt, user_prompt, temperature=0.2)
            raw_json = extract_json_from_response(raw)
            data = json.loads(raw_json)

            if not isinstance(data, list):
                raise ValueError("Expected JSON array")

            plans: list[ArtifactPlan] = []
            for item in data:
                try:
                    plan = ArtifactPlan(
                        artifact_type=ArtifactType(item["artifact_type"]),
                        concept=item["concept"],
                    )
                    plans.append(plan)
                except Exception as exc:
                    logger.warning("Skipping invalid plan item %s: %s", item, exc)

            if plans:
                logger.info("Planner produced %d artifact plans", len(plans))
                return plans

        except Exception as exc:
            logger.warning("Planner attempt %d failed: %s", attempt + 1, exc)

    # Hard fallback
    logger.warning("Planner failed — using minimal fallback plan")
    return [
        ArtifactPlan(artifact_type=ArtifactType.FEATURE, concept="Core Document Management"),
        ArtifactPlan(artifact_type=ArtifactType.ARCHITECTURE, concept="Overall System Structure"),
        ArtifactPlan(artifact_type=ArtifactType.FLOW, concept="Document Ingestion Pipeline"),
    ]
