"""
Integration tests — Known artifact classification

Spot-checks that specific paperless-ngx artifacts were classified correctly
by the build pipeline. Each test encodes a concrete expectation derived from
direct source code inspection — the same basis as the offline benchmark
expected answers.

Why this matters
----------------
If the LLM model is swapped or the planner prompt changes, these tests will
catch classification drift: an artifact that was FEATURE becoming ARCHITECTURE,
or a FLOW losing its evidence links, or confidence drifting above its ceiling.

These are intentionally brittle for known artifacts — that brittleness is the
point. For unknown or generated artifact IDs, we rely on test_metadata_consistency.py.
"""
import pytest

# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------

def _get(all_artifacts: list[dict], artifact_id: str) -> dict:
    """Find artifact by exact ID. Fails with pytest.skip if not found (frozen DB required)."""
    matches = [a for a in all_artifacts if a["artifact_id"] == artifact_id]
    if not matches:
        pytest.skip(
            f"Artifact '{artifact_id}' not found in DB. "
            "Integration tests require the frozen DB snapshot — see tests/integration/HOWTORUN.md"
        )
    return matches[0]


def _get_by_type(all_artifacts: list[dict], artifact_type: str) -> dict:
    """Find the first artifact of a given type. ID is LLM-generated, not stable."""
    matches = [a for a in all_artifacts if a["artifact_type"] == artifact_type]
    if not matches:
        pytest.skip(
            f"No artifact of type '{artifact_type}' found. "
            "Re-run the build pipeline: bash .localdev/build_testbed.sh"
        )
    return matches[0]


def _get_by_concepts(all_artifacts: list[dict], artifact_type: str, *concepts: str) -> dict:
    """Find an artifact by type + required concepts in title+summary."""
    matches = [
        a for a in all_artifacts
        if a["artifact_type"] == artifact_type
        and all(c in (a["title"] + " " + a["summary"]).lower() for c in concepts)
    ]
    if not matches:
        pytest.skip(
            f"No {artifact_type} artifact containing concepts {concepts} found. "
            "Re-run the build pipeline: bash .localdev/build_testbed.sh"
        )
    return matches[0]


# ---------------------------------------------------------------------------
# REPO_SUMMARY — looked up by type, not by ID
# ---------------------------------------------------------------------------

def test_repo_summary_type(all_artifacts):
    a = _get_by_type(all_artifacts, "REPO_SUMMARY")
    assert a["artifact_type"] == "REPO_SUMMARY"


def test_repo_summary_provenance(all_artifacts):
    a = _get_by_type(all_artifacts, "REPO_SUMMARY")
    assert a["provenance_class"] == "DERIVED_INTERPRETATION"


def test_repo_summary_confidence_within_ceiling(all_artifacts):
    a = _get_by_type(all_artifacts, "REPO_SUMMARY")
    assert a["confidence"] <= 75, (
        f"REPO_SUMMARY confidence {a['confidence']} exceeds DERIVED_INTERPRETATION ceiling of 75"
    )


def test_repo_summary_title_mentions_paperless(all_artifacts):
    a = _get_by_type(all_artifacts, "REPO_SUMMARY")
    assert "paperless" in a["title"].lower(), (
        f"REPO_SUMMARY title does not mention 'paperless': '{a['title']}'"
    )


# ---------------------------------------------------------------------------
# FEATURE artifacts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("artifact_id", [
    "email-processing-document-import",
    "full-text-search-auto-completion",
    "multi-user-permissions-system",
    "customizable-workflows-and-triggers",
    "rest-api-integration-feature",
])
def test_feature_artifact_type(all_artifacts, artifact_id):
    a = _get(all_artifacts, artifact_id)
    assert a["artifact_type"] == "FEATURE", (
        f"{artifact_id}: expected FEATURE, got {a['artifact_type']}"
    )


@pytest.mark.parametrize("artifact_id", [
    "email-processing-document-import",
    "full-text-search-auto-completion",
    "multi-user-permissions-system",
    "customizable-workflows-and-triggers",
    "rest-api-integration-feature",
])
def test_feature_artifact_confidence(all_artifacts, artifact_id):
    a = _get(all_artifacts, artifact_id)
    assert a["confidence"] >= 80, (
        f"{artifact_id}: confidence {a['confidence']} < 80 — "
        "FEATURE artifacts derived from direct evidence should score high"
    )


# ---------------------------------------------------------------------------
# ARCHITECTURE artifacts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("artifact_id", [
    "task-processor-celery",
    "document-consumer-architecture",
    "rest-api-external-access",
    "database-support-architecture",
    "web-ui-document-management",
])
def test_architecture_artifact_type(all_artifacts, artifact_id):
    a = _get(all_artifacts, artifact_id)
    assert a["artifact_type"] == "ARCHITECTURE", (
        f"{artifact_id}: expected ARCHITECTURE, got {a['artifact_type']}"
    )


@pytest.mark.parametrize("artifact_id", [
    "task-processor-celery",
    "document-consumer-architecture",
    "rest-api-external-access",
    "database-support-architecture",
    "web-ui-document-management",
])
def test_architecture_artifact_has_evidence_links(all_artifacts, artifact_id):
    a = _get(all_artifacts, artifact_id)
    assert len(a["evidence_links"]) >= 1, (
        f"{artifact_id}: ARCHITECTURE artifact has no evidence links — "
        "structural components must trace back to source files"
    )


# ---------------------------------------------------------------------------
# FLOW artifacts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("artifact_id", [
    "document-consumption-processing-pipeline",
    "email-import-processing-flow",
    "workflow-execution-management",
    "user-permission-management-flow",
])
def test_flow_artifact_type(all_artifacts, artifact_id):
    a = _get(all_artifacts, artifact_id)
    assert a["artifact_type"] == "FLOW", (
        f"{artifact_id}: expected FLOW, got {a['artifact_type']}"
    )


@pytest.mark.parametrize("artifact_id,min_confidence", [
    ("document-consumption-processing-pipeline", 60),
    ("email-import-processing-flow", 80),
    ("workflow-execution-management", 80),
    ("user-permission-management-flow", 60),
])
def test_flow_artifact_confidence(all_artifacts, artifact_id, min_confidence):
    a = _get(all_artifacts, artifact_id)
    assert a["confidence"] >= min_confidence, (
        f"{artifact_id}: confidence {a['confidence']} < expected minimum {min_confidence}"
    )
