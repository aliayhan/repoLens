"""
Deterministic validation for builder JSON output.

Checks (in order):
1. parseable JSON
2. mandatory fields present
3. artifact_type is allowed
4. provenance_class is valid
5. confidence is integer in [0, 100]
6. confidence does not exceed provenance ceiling
7. evidence_links present and non-empty
8. each evidence_link has required sub-fields
"""
import json
from typing import Any

ALLOWED_ARTIFACT_TYPES = {"FEATURE", "ARCHITECTURE", "FLOW"}
ALLOWED_REPO_SUMMARY_TYPES = {"REPO_SUMMARY"}
ALLOWED_ALL_TYPES = ALLOWED_ARTIFACT_TYPES | ALLOWED_REPO_SUMMARY_TYPES

ALLOWED_PROVENANCE = {
    "PRIMARY_EVIDENCE",
    "HUMAN_AUTHORED_DOC",
    "DERIVED_FACT",
    "DERIVED_INTERPRETATION",
    "HYPOTHESIS",
}

PROVENANCE_CEILINGS: dict[str, int] = {
    "PRIMARY_EVIDENCE": 100,
    "HUMAN_AUTHORED_DOC": 90,
    "DERIVED_FACT": 85,
    "DERIVED_INTERPRETATION": 75,
    "HYPOTHESIS": 50,
}

MANDATORY_FIELDS = [
    "artifact_id",
    "artifact_type",
    "title",
    "summary",
    "provenance_class",
    "confidence",
    "evidence_links",
]


def validate(raw: str, allow_repo_summary: bool = False) -> tuple[bool, str, dict | None]:
    """
    Validate a raw JSON string from the builder.

    Returns (is_valid, error_message, parsed_dict).
    parsed_dict is None when invalid.
    """
    # 1. Parse JSON
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return False, f"Invalid JSON: {exc}", None

    if not isinstance(data, dict):
        return False, "Top-level value must be a JSON object", None

    # 2. Mandatory fields
    for field in MANDATORY_FIELDS:
        if field not in data:
            return False, f"Missing mandatory field: '{field}'", None

    # 3. artifact_type
    allowed_types = ALLOWED_ALL_TYPES if allow_repo_summary else ALLOWED_ARTIFACT_TYPES
    if data["artifact_type"] not in allowed_types:
        return False, (
            f"Invalid artifact_type '{data['artifact_type']}'. "
            f"Allowed: {sorted(allowed_types)}"
        ), None

    # 4. provenance_class
    if data["provenance_class"] not in ALLOWED_PROVENANCE:
        return False, (
            f"Invalid provenance_class '{data['provenance_class']}'. "
            f"Allowed: {sorted(ALLOWED_PROVENANCE)}"
        ), None

    # 5. confidence range
    confidence = data["confidence"]
    if not isinstance(confidence, int) or isinstance(confidence, bool):
        return False, f"confidence must be an integer, got {type(confidence).__name__}", None
    if not (0 <= confidence <= 100):
        return False, f"confidence must be in [0, 100], got {confidence}", None

    # 6. confidence ceiling
    ceiling = PROVENANCE_CEILINGS[data["provenance_class"]]
    if confidence > ceiling:
        return False, (
            f"confidence {confidence} exceeds ceiling {ceiling} "
            f"for provenance_class '{data['provenance_class']}'"
        ), None

    # 7. evidence_links non-empty
    links = data.get("evidence_links")
    if not isinstance(links, list) or len(links) == 0:
        return False, "evidence_links must be a non-empty list", None

    # 8. evidence_link sub-fields
    for i, link in enumerate(links):
        if not isinstance(link, dict):
            return False, f"evidence_links[{i}] must be an object", None
        if "path" not in link:
            return False, f"evidence_links[{i}] missing 'path'", None
        if "source_type" not in link:
            return False, f"evidence_links[{i}] missing 'source_type'", None

    return True, "", data


def extract_json_from_response(text: str) -> str:
    """
    LLMs sometimes wrap JSON in markdown fences. Strip them.
    Returns the raw JSON string to be validated.
    """
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        # Remove first and last fence lines
        inner = []
        in_block = False
        for line in lines:
            if line.startswith("```") and not in_block:
                in_block = True
                continue
            if line.startswith("```") and in_block:
                break
            if in_block:
                inner.append(line)
        text = "\n".join(inner).strip()
    return text
