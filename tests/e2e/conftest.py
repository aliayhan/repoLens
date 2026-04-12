"""
Shared fixtures and the universal background step for all e2e scenarios.

Prerequisites (must be running before tests start — tests do not manage these):
  1. Postgres:  docker compose up -d
  2. Server:    uv run uvicorn main:app --host 0.0.0.0 --port 8000
  3. Build:     bash .localdev/build_testbed.sh  (or restore from backup)
"""
import httpx
import pytest
from dotenv import load_dotenv
from pytest_bdd import given, when

# Load .env so OPENAI_API_KEY is available to OpenAI clients instantiated in tests
load_dotenv()

SERVER_URL = "http://localhost:8000"


# ---------------------------------------------------------------------------
# Server pre-condition check
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session", autouse=True)
def server() -> None:
    """
    Verifies the repoLens server is reachable before any test runs.

    The server is external infrastructure — tests do not start or stop it.
    Start it before running the suite:

        docker compose up -d
        uv run uvicorn main:app --host 0.0.0.0 --port 8000
    """
    try:
        resp = httpx.get(f"{SERVER_URL}/health", timeout=2.0)
        if resp.status_code == 200:
            yield
            return
    except Exception:
        pass

    pytest.fail(
        "\n\nrepoLens server is not running on http://localhost:8000\n"
        "Start it before running the e2e suite:\n\n"
        "  docker compose up -d\n"
        "  uv run uvicorn main:app --host 0.0.0.0 --port 8000\n\n"
        "See tests/e2e/HOWTORUN.md for full setup instructions."
    )


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def client(server) -> httpx.Client:
    """Session-scoped sync HTTP client. Depends on server fixture for ordering."""
    with httpx.Client(base_url=SERVER_URL, timeout=30.0) as c:
        yield c


# ---------------------------------------------------------------------------
# Build verification
# ---------------------------------------------------------------------------

_MIN_ARTIFACT_COUNT = 10


@pytest.fixture(scope="session")
def verify_build(client: httpx.Client) -> None:
    """
    Hard pre-condition: the paperless-ngx testbed must have been fully ingested.

    Checks:
    1. A REPO_SUMMARY artifact exists — confirms this testbed was built.
    2. Total artifact count >= 10 — confirms the build completed fully.
    """
    all_resp = client.get("/artifacts")
    artifacts = all_resp.json().get("artifacts", [])
    count = len(artifacts)

    if count < _MIN_ARTIFACT_COUNT:
        pytest.fail(
            f"\n\nIncomplete build: only {count} artifact(s) found "
            f"(expected at least {_MIN_ARTIFACT_COUNT}).\n"
            "The build may have been interrupted. Re-run:\n"
            "  bash .localdev/build_testbed.sh\n"
            "See tests/e2e/HOWTORUN.md for full setup instructions."
        )

    summary_resp = client.get("/artifacts", params={"artifact_type": "REPO_SUMMARY"})
    if not summary_resp.json().get("artifacts"):
        pytest.fail(
            "\n\nTestbed not ingested: no REPO_SUMMARY artifact found.\n"
            "Build the RAG first:\n"
            "  bash .localdev/build_testbed.sh\n"
            "See tests/e2e/HOWTORUN.md for full setup instructions."
        )


@pytest.fixture
def context() -> dict:
    """Per-scenario state bag shared between Given / When / Then steps."""
    return {}


# ---------------------------------------------------------------------------
# Background step (shared across all feature files)
# ---------------------------------------------------------------------------

@given("the paperless-ngx repository has been ingested")
def given_ingested(verify_build) -> None:  # noqa: ARG001
    """Assert build has run. The verify_build fixture does the actual check."""
    pass


# ---------------------------------------------------------------------------
# Shared When steps (used by multiple feature files)
# ---------------------------------------------------------------------------

@when("I fetch the REPO_SUMMARY artifact")
def when_fetch_repo_summary(client: httpx.Client, context: dict) -> None:
    """Look up the REPO_SUMMARY by type, then fetch it by ID. No hardcoded ID needed."""
    resp = client.get("/artifacts", params={"artifact_type": "REPO_SUMMARY"})
    assert resp.status_code == 200, f"GET /artifacts?artifact_type=REPO_SUMMARY failed: {resp.text}"
    artifacts = resp.json().get("artifacts", [])
    if not artifacts:
        pytest.skip("No REPO_SUMMARY artifact found — re-run the build pipeline.")
    artifact_id = artifacts[0]["artifact_id"]
    resp2 = client.get(f"/artifacts/{artifact_id}")
    context["fetch_status"] = resp2.status_code
    if resp2.status_code == 200:
        context["artifact"] = resp2.json()
