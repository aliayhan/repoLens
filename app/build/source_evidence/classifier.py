"""
LLM-based classifier for source code files (Phase A3).

Uses gpt-4o-mini with OpenAI structured outputs (Pydantic schema enforcement).

Guardrail layers (in order, applied after every LLM response):
  1. Pydantic structured output — enforces correct JSON shape and field types
  2. Content validation — rejects empty required text fields before they reach the DB
  3. Token ceiling — rejects embedding_text exceeding the embedding model's safe limit

On each failed attempt the retry prompt is augmented with specific instructions
to fix the problem. After BUILDER_MAX_RETRIES exhausted attempts, raises
ClassificationError with full context so the caller can write to rejected_evidence.
"""
import json
import logging
from dataclasses import dataclass, field

import tiktoken
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.config import settings

logger = logging.getLogger(__name__)

CLASSIFIER_MODEL = "gpt-4o-mini"
_MAX_EMBEDDING_TOKENS = 1500
_ENCODING = tiktoken.get_encoding("cl100k_base")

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
        _instruction = (settings.instructions / "source_classifier.txt").read_text(encoding="utf-8")
    return _instruction


class SourceClassification(BaseModel):
    source_code_language: str
    source_code_type: str
    source_code_subtype: str
    source_code_imports: list[str]
    source_code_symbols: list[str]
    model_summary: str
    model_main_responsibilities: list[str]
    model_keywords: list[str]


@dataclass
class ClassificationError(Exception):
    """Raised when all retry attempts are exhausted."""
    file_full_path: str
    attempt_count: int
    rejected_reason: str
    validation_errors: list[str] = field(default_factory=list)
    last_raw_output: str = ""
    model_input: str = ""

    def __str__(self) -> str:
        return (
            f"Classification failed after {self.attempt_count} attempts "
            f"for {self.file_full_path}: {self.rejected_reason}"
        )


def build_embedding_text(c: SourceClassification) -> str:
    parts = [c.model_summary]
    if c.model_keywords:
        parts.append("Keywords: " + ", ".join(c.model_keywords))
    type_line = c.source_code_type
    if c.source_code_subtype:
        type_line += f" / {c.source_code_subtype}"
    parts.append(f"Type: {type_line}")
    return "\n\n".join(parts)


def _count_tokens(text: str) -> int:
    return len(_ENCODING.encode(text))


def _validate(c: SourceClassification) -> list[str]:
    """
    Application-layer content check — runs after Pydantic type validation.
    Returns a list of human-readable error strings. Empty list = valid.
    """
    errors = []
    if not c.model_summary.strip():
        errors.append("model_summary is empty")
    if not c.source_code_language.strip():
        errors.append("source_code_language is empty")
    if not c.source_code_type.strip():
        errors.append("source_code_type is empty")
    return errors


async def classify_file(
    file_full_path: str,
    source_code: str,
) -> tuple[SourceClassification, str]:
    """
    Classify one source file.

    Returns (classification, embedding_text) on success.
    Raises ClassificationError after all retries are exhausted — caller is
    responsible for writing to rejected_evidence.
    """
    system_prompt = _load_instruction()
    client = _get_client()
    extra = ""
    last_raw = ""
    last_reason = "unknown"
    last_errors: list[str] = []
    last_input = ""

    for attempt in range(1, settings.builder_max_retries + 1):
        user_prompt = f"File: {file_full_path}\n\n{extra}{source_code}"
        last_input = user_prompt
        try:
            response = await client.beta.chat.completions.parse(
                model=CLASSIFIER_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format=SourceClassification,
                temperature=0.1,
            )
            classification = response.choices[0].message.parsed
            last_raw = response.choices[0].message.content or ""

            if classification is None:
                last_reason = "Structured output returned None"
                last_errors = []
                extra = "IMPORTANT: You must return a valid JSON object. Do not return null.\n\n"
                logger.warning("Attempt %d/%d — None response for %s", attempt, settings.builder_max_retries, file_full_path)
                continue

            # Layer 2: content validation
            validation_errors = _validate(classification)
            if validation_errors:
                last_reason = "Content validation failed"
                last_errors = validation_errors
                extra = (
                    f"IMPORTANT: Your previous response had empty required fields: "
                    f"{', '.join(validation_errors)}. "
                    f"These fields are mandatory — you must provide non-empty values.\n\n"
                )
                logger.warning(
                    "Attempt %d/%d — validation failed for %s: %s",
                    attempt, settings.builder_max_retries, file_full_path, validation_errors,
                )
                continue

            # Layer 3: token ceiling
            embedding_text = build_embedding_text(classification)
            token_count = _count_tokens(embedding_text)
            if token_count > _MAX_EMBEDDING_TOKENS:
                last_reason = f"embedding_text too long ({token_count} tokens, limit {_MAX_EMBEDDING_TOKENS})"
                last_errors = [last_reason]
                extra = (
                    f"IMPORTANT: Your previous model_summary produced {token_count} tokens "
                    f"when combined with keywords and type (limit {_MAX_EMBEDDING_TOKENS}). "
                    f"Keep model_summary under 250 words and model_keywords under 8 entries.\n\n"
                )
                logger.warning(
                    "Attempt %d/%d — embedding_text for %s is %d tokens (limit %d)",
                    attempt, settings.builder_max_retries, file_full_path, token_count, _MAX_EMBEDDING_TOKENS,
                )
                continue

            return classification, embedding_text

        except Exception as exc:
            last_raw = str(exc)
            last_reason = f"API or parse error: {exc}"
            last_errors = []
            logger.warning(
                "Attempt %d/%d — API/parse error for %s: %s",
                attempt, settings.builder_max_retries, file_full_path, exc,
            )

    raise ClassificationError(
        file_full_path=file_full_path,
        attempt_count=settings.builder_max_retries,
        rejected_reason=last_reason,
        validation_errors=last_errors,
        last_raw_output=last_raw,
        model_input=last_input,
    )
