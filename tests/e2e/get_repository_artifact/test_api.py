"""
E2E tests — get_repository_artifact via REST API (GET /artifacts/{id})

Business use case: verifying that artifacts are genuinely useful knowledge,
not just structurally valid placeholders.

Quality scoring approach
------------------------
We use *concept coverage*: the fraction of expected domain terms that
appear in the artifact's title + summary text (case-insensitive substring
match). This is objective, deterministic, and costs nothing extra.
"""
import pytest
import httpx
from pytest_bdd import scenarios, when, then, parsers

scenarios("quality.feature")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _concept_coverage(text: str, concepts_str: str) -> tuple[float, list[str], list[str]]:
    """
    Returns (coverage_ratio, found_terms, missing_terms).
    coverage_ratio is in [0.0, 1.0].
    """
    text_lower = text.lower()
    terms = [t.strip().lower() for t in concepts_str.split(",") if t.strip()]
    if not terms:
        return 1.0, [], []
    found = [t for t in terms if t in text_lower]
    missing = [t for t in terms if t not in text_lower]
    return len(found) / len(terms), found, missing


def _artifact_full_text(artifact: dict) -> str:
    """Combine title + summary for concept matching."""
    return (artifact.get("title", "") + " " + artifact.get("summary", "")).lower()


# ---------------------------------------------------------------------------
# When step — dynamic lookup by type + best concept match
# ---------------------------------------------------------------------------

@when(parsers.parse('I find the best {artifact_type} artifact covering "{concepts}"'))
def when_find_best_artifact(artifact_type: str, concepts: str, client: httpx.Client, context: dict) -> None:
    """
    Fetches all artifacts of the given type and selects the one with the
    highest concept coverage for the given concept list. No hardcoded ID needed —
    works against any build.
    """
    resp = client.get("/artifacts", params={"artifact_type": artifact_type})
    assert resp.status_code == 200, f"GET /artifacts?artifact_type={artifact_type} failed: {resp.text}"
    artifacts = resp.json().get("artifacts", [])
    if not artifacts:
        pytest.skip(f"No {artifact_type} artifacts found — re-run the build pipeline.")

    terms = [t.strip().lower() for t in concepts.split(",") if t.strip()]

    def coverage(a: dict) -> float:
        text = (a.get("title", "") + " " + a.get("summary", "")).lower()
        return sum(1 for t in terms if t in text) / len(terms) if terms else 0.0

    best = max(artifacts, key=coverage)

    # Fetch the full artifact so all fields (including evidence_links) are present
    resp2 = client.get(f"/artifacts/{best['artifact_id']}")
    context["fetch_status"] = resp2.status_code
    if resp2.status_code == 200:
        context["artifact"] = resp2.json()


# ---------------------------------------------------------------------------
# Then steps — concept coverage
# ---------------------------------------------------------------------------

@then(parsers.parse('the artifact text covers at least {min_pct:d}% of the concepts "{concepts}"'))
def then_concept_coverage(min_pct: int, concepts: str, context: dict) -> None:
    artifact = context["artifact"]
    text = _artifact_full_text(artifact)
    ratio, found, missing = _concept_coverage(text, concepts)
    actual_pct = ratio * 100

    assert actual_pct >= min_pct, (
        f"\nArtifact: {artifact.get('artifact_id')}\n"
        f"Concept coverage: {actual_pct:.0f}% (threshold: {min_pct}%)\n"
        f"Found:   {found}\n"
        f"Missing: {missing}\n"
        f"Text excerpt: {text[:300]}"
    )


# ---------------------------------------------------------------------------
# Then steps — confidence
# ---------------------------------------------------------------------------

@then(parsers.parse("the artifact confidence is at least {min_confidence:d}"))
def then_min_confidence(min_confidence: int, context: dict) -> None:
    artifact = context["artifact"]
    confidence = artifact.get("confidence", 0)
    assert confidence >= min_confidence, (
        f"Artifact '{artifact.get('artifact_id')}': "
        f"confidence {confidence} < threshold {min_confidence}"
    )


# ---------------------------------------------------------------------------
# Then steps — evidence links
# ---------------------------------------------------------------------------

@then(parsers.parse("the artifact has at least {min_links:d} evidence links"))
def then_min_evidence_links(min_links: int, context: dict) -> None:
    artifact = context["artifact"]
    links = artifact.get("evidence_links", [])
    assert len(links) >= min_links, (
        f"Artifact '{artifact.get('artifact_id')}': "
        f"expected at least {min_links} evidence link(s), got {len(links)}"
    )


# ---------------------------------------------------------------------------
# Then steps — repo summary specific
# ---------------------------------------------------------------------------

@then("the artifact has key terms")
def then_has_key_terms(context: dict) -> None:
    artifact = context["artifact"]
    key_terms = artifact.get("key_terms", [])
    assert isinstance(key_terms, list) and len(key_terms) > 0, (
        f"Artifact '{artifact.get('artifact_id')}' has no key_terms field or it is empty. "
        f"Got: {key_terms}"
    )


@then("the artifact has tags")
def then_has_tags(context: dict) -> None:
    artifact = context["artifact"]
    tags = artifact.get("tags", [])
    assert isinstance(tags, list) and len(tags) > 0, (
        f"Artifact '{artifact.get('artifact_id')}' has no tags field or it is empty. "
        f"Got: {tags}"
    )
