"""
LLM-based classifier for document chunks (Phase A1).

Enriches each chunk with model_main_responsibilities and model_keywords,
which are combined with the chunk text to form a richer embedding_text.

Uses gpt-4o-mini with OpenAI structured outputs.

Guardrail layers (in order, applied after every LLM response):
  1. Pydantic structured output — enforces correct JSON shape and field types
  2. Content validation — rejects empty required lists before they reach the DB

On each failed attempt the retry prompt is augmented with specific instructions
to fix the problem. After builder_max_retries exhausted attempts, raises
ChunkClassificationError — caller writes to rejected_evidence.
"""
import logging
from dataclasses import dataclass, field

from openai import AsyncOpenAI
from pydantic import BaseModel

from app.config import settings

logger = logging.getLogger(__name__)

DOC_CLASSIFIER_MODEL = "gpt-4o-mini"

_client: AsyncOpenAI | None = None
_instruction: str | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.openai_api_key)
    return _client


def _load_instruction() -> str:
    global _instruction
    if _instruction is None:
        _instruction = (settings.instructions / "doc_chunk_classifier.txt").read_text(encoding="utf-8")
    return _instruction


class ChunkClassification(BaseModel):
    model_main_responsibilities: list[str]
    model_keywords: list[str]


@dataclass
class ChunkClassificationError(Exception):
    """Raised when all retry attempts for a single chunk are exhausted."""
    file_full_path: str
    chunk_no: int
    chunk_total: int
    attempt_count: int
    rejected_reason: str
    validation_errors: list[str] = field(default_factory=list)
    last_raw_output: str = ""
    model_input: str = ""

    def __str__(self) -> str:
        return (
            f"Chunk classification failed after {self.attempt_count} attempts "
            f"for {self.file_full_path} chunk {self.chunk_no}/{self.chunk_total}: "
            f"{self.rejected_reason}"
        )


def build_embedding_text(
    chunk_text: str,
    responsibilities: list[str],
    keywords: list[str],
) -> str:
    parts = [chunk_text]
    if responsibilities:
        parts.append("Responsibilities: " + "; ".join(responsibilities))
    if keywords:
        parts.append("Keywords: " + ", ".join(keywords))
    return "\n\n".join(parts)


def _validate(c: ChunkClassification) -> list[str]:
    """
    Content check after Pydantic type validation.
    Returns a list of human-readable error strings. Empty list = valid.
    """
    errors = []
    if not c.model_main_responsibilities:
        errors.append("model_main_responsibilities is empty")
    if not c.model_keywords:
        errors.append("model_keywords is empty")
    return errors


async def classify_chunk(
    chunk_text: str,
    file_full_path: str,
    file_provenance: str,
    chunk_no: int,
    chunk_total: int,
    chunk_header_categories: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """
    Classify one document chunk.

    Returns (responsibilities, keywords) on success.
    Raises ChunkClassificationError after all retries are exhausted — caller
    is responsible for writing to rejected_evidence.
    """
    system_prompt = _load_instruction()
    client = _get_client()

    headers_line = (
        "Section headers: " + " > ".join(chunk_header_categories)
        if chunk_header_categories
        else "Section headers: (none)"
    )

    base_user_prompt = (
        f"File: {file_full_path}\n"
        f"Provenance: {file_provenance}\n"
        f"Chunk: {chunk_no} of {chunk_total}\n"
        f"{headers_line}\n\n"
        f"Content:\n{chunk_text}"
    )

    extra = ""
    last_raw = ""
    last_reason = "unknown"
    last_errors: list[str] = []
    last_input = base_user_prompt

    for attempt in range(1, settings.builder_max_retries + 1):
        user_prompt = f"{extra}{base_user_prompt}" if extra else base_user_prompt
        last_input = user_prompt
        try:
            response = await client.beta.chat.completions.parse(
                model=DOC_CLASSIFIER_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format=ChunkClassification,
                temperature=0.1,
            )
            result = response.choices[0].message.parsed
            last_raw = response.choices[0].message.content or ""

            if result is None:
                last_reason = "Structured output returned None"
                last_errors = []
                extra = "IMPORTANT: You must return a valid JSON object. Do not return null.\n\n"
                logger.warning(
                    "Attempt %d/%d — None response for %s chunk %d/%d",
                    attempt, settings.builder_max_retries, file_full_path, chunk_no, chunk_total,
                )
                continue

            validation_errors = _validate(result)
            if validation_errors:
                last_reason = "Content validation failed"
                last_errors = validation_errors
                extra = (
                    f"IMPORTANT: Your previous response had empty required fields: "
                    f"{', '.join(validation_errors)}. "
                    f"Both model_main_responsibilities and model_keywords must be non-empty arrays. "
                    f"If the chunk has any technical content at all, classify it.\n\n"
                )
                logger.warning(
                    "Attempt %d/%d — validation failed for %s chunk %d/%d: %s",
                    attempt, settings.builder_max_retries,
                    file_full_path, chunk_no, chunk_total, validation_errors,
                )
                continue

            return result.model_main_responsibilities, result.model_keywords

        except Exception as exc:
            last_raw = str(exc)
            last_reason = f"API or parse error: {exc}"
            last_errors = []
            logger.warning(
                "Attempt %d/%d — API/parse error for %s chunk %d/%d: %s",
                attempt, settings.builder_max_retries, file_full_path, chunk_no, chunk_total, exc,
            )

    raise ChunkClassificationError(
        file_full_path=file_full_path,
        chunk_no=chunk_no,
        chunk_total=chunk_total,
        attempt_count=settings.builder_max_retries,
        rejected_reason=last_reason,
        validation_errors=last_errors,
        last_raw_output=last_raw,
        model_input=last_input,
    )
