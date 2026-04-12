"""
E2E tests — list_repository_artifacts via REST API (GET /artifacts)

Business use case: a developer wants to orient themselves in an unfamiliar
codebase by browsing what structured knowledge is available.
"""
import httpx
from pytest_bdd import scenarios, when, then, parsers

scenarios("catalog.feature")


# ---------------------------------------------------------------------------
# When steps
# ---------------------------------------------------------------------------

@when("I list all artifacts")
def when_list_all(client: httpx.Client, context: dict) -> None:
    resp = client.get("/artifacts")
    assert resp.status_code == 200, f"GET /artifacts failed: {resp.text}"
    context["artifacts"] = resp.json()["artifacts"]


@when(parsers.parse('I list artifacts filtered by type "{artifact_type}"'))
def when_list_filtered(artifact_type: str, client: httpx.Client, context: dict) -> None:
    resp = client.get("/artifacts", params={"artifact_type": artifact_type})
    assert resp.status_code == 200, f"GET /artifacts?artifact_type={artifact_type} failed: {resp.text}"
    context["artifacts"] = resp.json()["artifacts"]


# ---------------------------------------------------------------------------
# Then steps — catalog list assertions
# ---------------------------------------------------------------------------

@then(parsers.parse('the catalog has at least {n:d} artifact of type "{artifact_type}"'))
def then_catalog_has_type(n: int, artifact_type: str, context: dict) -> None:
    matches = [a for a in context["artifacts"] if a["artifact_type"] == artifact_type]
    assert len(matches) >= n, (
        f"Expected at least {n} artifact(s) of type {artifact_type}, "
        f"got {len(matches)}. Types present: {[a['artifact_type'] for a in context['artifacts']]}"
    )


@then(parsers.parse('every artifact has a non-empty "{field}"'))
def then_every_has_field(field: str, context: dict) -> None:
    missing = [a["artifact_id"] for a in context["artifacts"] if not a.get(field)]
    assert not missing, f"Artifacts missing non-empty '{field}': {missing}"


@then("every artifact has a confidence between 0 and 100")
def then_confidence_range(context: dict) -> None:
    bad = [
        a["artifact_id"]
        for a in context["artifacts"]
        if not isinstance(a.get("confidence"), (int, float))
        or not (0 <= a["confidence"] <= 100)
    ]
    assert not bad, f"Artifacts with out-of-range confidence: {bad}"


@then(parsers.parse('every artifact has a "{field}"'))
def then_every_has_any_field(field: str, context: dict) -> None:
    missing = [a["artifact_id"] for a in context["artifacts"] if field not in a]
    assert not missing, f"Artifacts missing field '{field}': {missing}"


@then(parsers.parse('all returned artifacts have type "{artifact_type}"'))
def then_all_have_type(artifact_type: str, context: dict) -> None:
    wrong = [a["artifact_id"] for a in context["artifacts"] if a["artifact_type"] != artifact_type]
    assert not wrong, f"Artifacts with unexpected type (expected {artifact_type}): {wrong}"


@then(parsers.parse("at least {n:d} artifacts are returned"))
def then_at_least_n(n: int, context: dict) -> None:
    count = len(context["artifacts"])
    assert count >= n, f"Expected at least {n} artifacts, got {count}"


@then('no artifact has type "REPO_SUMMARY"')
def then_no_repo_summary(context: dict) -> None:
    repo_summaries = [a for a in context["artifacts"] if a["artifact_type"] == "REPO_SUMMARY"]
    assert not repo_summaries, (
        "Default listing should not include REPO_SUMMARY artifacts. "
        f"Found: {[a['artifact_id'] for a in repo_summaries]}"
    )


# ---------------------------------------------------------------------------
# Then steps — single artifact assertions
# ---------------------------------------------------------------------------

@then(parsers.parse("the fetch status is {status_code:d}"))
def then_fetch_status(status_code: int, context: dict) -> None:
    assert context["fetch_status"] == status_code, (
        f"Expected HTTP {status_code}, got {context['fetch_status']}"
    )


@then(parsers.parse('the artifact has type "{expected_type}"'))
def then_artifact_type(expected_type: str, context: dict) -> None:
    actual = context["artifact"].get("artifact_type")
    assert actual == expected_type, f"Expected artifact_type={expected_type}, got {actual}"


@then(parsers.parse('the artifact title contains "{substring}"'))
def then_title_contains(substring: str, context: dict) -> None:
    title = context["artifact"].get("title", "")
    assert substring.lower() in title.lower(), (
        f"Expected title to contain '{substring}', got: '{title}'"
    )
