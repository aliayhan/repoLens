"""
Integration tests — Metadata consistency

Verifies that every artifact in the database satisfies both the DB-level
constraints (enforced by schema CHECKs) and the business-level rules that
the schema does not enforce:

  - Provenance confidence ceilings
      DERIVED_INTERPRETATION ≤ 75
      DERIVED_FACT           ≤ 90
      HYPOTHESIS             ≤ 50
      PRIMARY_EVIDENCE       ≤ 100
      HUMAN_AUTHORED_DOC     ≤ 100

  - Evidence link coverage (non-REPO_SUMMARY artifacts must have ≥ 1 link)
  - Exactly one REPO_SUMMARY per build

These tests are model-agnostic — they check structural rules that must hold
regardless of which LLM or embedding model was used during the build.
"""
import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

VALID_ARTIFACT_TYPES = {"FEATURE", "ARCHITECTURE", "FLOW", "REPO_SUMMARY"}
VALID_PROVENANCE_CLASSES = {
    "PRIMARY_EVIDENCE",
    "HUMAN_AUTHORED_DOC",
    "DERIVED_FACT",
    "DERIVED_INTERPRETATION",
    "HYPOTHESIS",
}
PROVENANCE_CEILINGS = {
    "PRIMARY_EVIDENCE": 100,
    "HUMAN_AUTHORED_DOC": 100,
    "DERIVED_FACT": 90,
    "DERIVED_INTERPRETATION": 75,
    "HYPOTHESIS": 50,
}


# ---------------------------------------------------------------------------
# Required fields
# ---------------------------------------------------------------------------

def test_all_artifacts_have_non_empty_artifact_id(all_artifacts):
    bad = [a for a in all_artifacts if not a["artifact_id"]]
    assert not bad, f"Artifacts with empty artifact_id: {bad}"


def test_all_artifacts_have_non_empty_title(all_artifacts):
    bad = [a["artifact_id"] for a in all_artifacts if not a["title"] or not a["title"].strip()]
    assert not bad, f"Artifacts with empty title: {bad}"


def test_all_artifacts_have_non_empty_summary(all_artifacts):
    bad = [a["artifact_id"] for a in all_artifacts if not a["summary"] or not a["summary"].strip()]
    assert not bad, f"Artifacts with empty summary: {bad}"


# ---------------------------------------------------------------------------
# Enum validity
# ---------------------------------------------------------------------------

def test_all_artifact_types_are_valid(all_artifacts):
    bad = [
        (a["artifact_id"], a["artifact_type"])
        for a in all_artifacts
        if a["artifact_type"] not in VALID_ARTIFACT_TYPES
    ]
    assert not bad, f"Artifacts with invalid artifact_type: {bad}"


def test_all_provenance_classes_are_valid(all_artifacts):
    bad = [
        (a["artifact_id"], a["provenance_class"])
        for a in all_artifacts
        if a["provenance_class"] not in VALID_PROVENANCE_CLASSES
    ]
    assert not bad, f"Artifacts with invalid provenance_class: {bad}"


# ---------------------------------------------------------------------------
# Confidence range (DB CHECK enforces 0-100, this double-checks)
# ---------------------------------------------------------------------------

def test_all_confidence_values_in_range(all_artifacts):
    bad = [
        (a["artifact_id"], a["confidence"])
        for a in all_artifacts
        if not (0 <= a["confidence"] <= 100)
    ]
    assert not bad, f"Artifacts with confidence outside [0, 100]: {bad}"


# ---------------------------------------------------------------------------
# Provenance confidence ceilings (business rule — NOT enforced by DB schema)
# ---------------------------------------------------------------------------

def test_confidence_does_not_exceed_provenance_ceiling(all_artifacts):
    """
    Each provenance class has a maximum allowed confidence.
    Violating this means the build pipeline assigned a confidence that
    overstates the evidence strength — a correctness regression.
    """
    violations = []
    for a in all_artifacts:
        ceiling = PROVENANCE_CEILINGS.get(a["provenance_class"])
        if ceiling is not None and a["confidence"] > ceiling:
            violations.append(
                f"{a['artifact_id']}: provenance={a['provenance_class']}, "
                f"confidence={a['confidence']} > ceiling={ceiling}"
            )
    assert not violations, (
        "Artifacts exceeding their provenance confidence ceiling:\n"
        + "\n".join(violations)
    )


# ---------------------------------------------------------------------------
# Repo summary uniqueness
# ---------------------------------------------------------------------------

def test_exactly_one_repo_summary(all_artifacts):
    """There must be exactly one REPO_SUMMARY — one per ingested repository."""
    summaries = [a["artifact_id"] for a in all_artifacts if a["artifact_type"] == "REPO_SUMMARY"]
    assert len(summaries) == 1, (
        f"Expected exactly 1 REPO_SUMMARY, found {len(summaries)}: {summaries}"
    )


# ---------------------------------------------------------------------------
# Artifact ID uniqueness (DB UNIQUE constraint — verified explicitly)
# ---------------------------------------------------------------------------

def test_no_duplicate_artifact_ids(all_artifacts):
    ids = [a["artifact_id"] for a in all_artifacts]
    seen, dupes = set(), set()
    for aid in ids:
        if aid in seen:
            dupes.add(aid)
        seen.add(aid)
    assert not dupes, f"Duplicate artifact_ids found: {dupes}"


# ---------------------------------------------------------------------------
# Evidence links coverage
# ---------------------------------------------------------------------------

def test_non_summary_artifacts_have_evidence_links(all_artifacts):
    """
    Every artifact except REPO_SUMMARY must trace back to at least one
    source file. An artifact with no evidence links was synthesised without
    grounding — a build quality regression.
    """
    bad = [
        a["artifact_id"]
        for a in all_artifacts
        if a["artifact_type"] != "REPO_SUMMARY"
        and (not a["evidence_links"] or len(a["evidence_links"]) == 0)
    ]
    assert not bad, (
        f"Non-REPO_SUMMARY artifacts with no evidence links: {bad}\n"
        "These artifacts lack source grounding — check the build pipeline."
    )


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------

def test_all_artifacts_have_tags(all_artifacts):
    bad = [
        a["artifact_id"]
        for a in all_artifacts
        if not a["tags"] or len(a["tags"]) == 0
    ]
    assert not bad, f"Artifacts with no tags: {bad}"


# ---------------------------------------------------------------------------
# Minimum count per type
# ---------------------------------------------------------------------------

def test_minimum_feature_artifacts(all_artifacts):
    count = sum(1 for a in all_artifacts if a["artifact_type"] == "FEATURE")
    assert count >= 3, f"Expected at least 3 FEATURE artifacts, got {count}"


def test_minimum_architecture_artifacts(all_artifacts):
    count = sum(1 for a in all_artifacts if a["artifact_type"] == "ARCHITECTURE")
    assert count >= 2, f"Expected at least 2 ARCHITECTURE artifacts, got {count}"


def test_minimum_flow_artifacts(all_artifacts):
    count = sum(1 for a in all_artifacts if a["artifact_type"] == "FLOW")
    assert count >= 2, f"Expected at least 2 FLOW artifacts, got {count}"
