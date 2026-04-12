"""
E2E tests — get_repository_artifact via MCP protocol (SSE transport)

These tests call the MCP tool directly using the MCP Python client,
verifying the protocol contract for single-artifact retrieval.

Tool contract:
  Input:  artifact_id (str, required)
  Output: { status: "OK"|"NOT_FOUND"|"ERROR", artifact: {...}|null, notes: [...] }
"""
import asyncio
import json

import pytest

MCP_SSE_URL = "http://localhost:8000/mcp/sse"

_KNOWN_ARTIFACT_ID = "paperless-ngx_repo_summary"
_FEATURE_ARTIFACT_ID = "email-processing-document-import"


# ---------------------------------------------------------------------------
# MCP helper
# ---------------------------------------------------------------------------

async def _call_tool(tool_name: str, arguments: dict) -> dict:
    """Call one MCP tool and return the parsed result dict."""
    from mcp.client.sse import sse_client
    from mcp.client.session import ClientSession

    async with sse_client(MCP_SSE_URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments=arguments)
            for content in result.content:
                if hasattr(content, "text"):
                    return json.loads(content.text)
    pytest.fail(f"MCP tool '{tool_name}' returned no text content")


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Tests — happy path
# ---------------------------------------------------------------------------

def test_get_known_artifact_returns_ok():
    """Fetching a known artifact returns status=OK with artifact data."""
    result = _run(_call_tool("get_repository_artifact", {"artifact_id": _KNOWN_ARTIFACT_ID}))
    assert result["status"] == "OK", f"Expected OK, got: {result}"
    artifact = result.get("artifact")
    assert artifact is not None, "artifact field should not be null on OK status"


def test_get_artifact_returns_full_fields():
    """The returned artifact contains all required fields."""
    result = _run(_call_tool("get_repository_artifact", {"artifact_id": _KNOWN_ARTIFACT_ID}))
    artifact = result["artifact"]
    required_fields = ["artifact_id", "artifact_type", "title", "summary", "confidence", "provenance_class"]
    for field in required_fields:
        assert field in artifact, (
            f"Required field '{field}' missing from artifact. Got keys: {list(artifact.keys())}"
        )


def test_get_repo_summary_accessible():
    """REPO_SUMMARY artifact is accessible by direct ID (excluded from list, not from get)."""
    result = _run(_call_tool("get_repository_artifact", {"artifact_id": _KNOWN_ARTIFACT_ID}))
    assert result["status"] == "OK"
    assert result["artifact"]["artifact_type"] == "REPO_SUMMARY"


def test_get_feature_artifact_has_evidence_links():
    """Feature artifacts include evidence_links pointing back to source files."""
    result = _run(_call_tool("get_repository_artifact", {"artifact_id": _FEATURE_ARTIFACT_ID}))
    if result["status"] == "NOT_FOUND":
        pytest.skip(f"Artifact '{_FEATURE_ARTIFACT_ID}' not in build — re-run build pipeline.")
    assert result["status"] == "OK"
    links = result["artifact"].get("evidence_links", [])
    assert len(links) >= 1, (
        f"Expected at least 1 evidence link for {_FEATURE_ARTIFACT_ID}, got {len(links)}"
    )


# ---------------------------------------------------------------------------
# Tests — NOT_FOUND contract
# ---------------------------------------------------------------------------

def test_get_nonexistent_artifact_returns_not_found():
    """Fetching an ID that does not exist returns status=NOT_FOUND, not an error."""
    result = _run(_call_tool("get_repository_artifact", {"artifact_id": "does-not-exist-xyz-999"}))
    assert result["status"] == "NOT_FOUND", (
        f"Expected NOT_FOUND for unknown artifact_id, got: {result['status']}"
    )
    assert result.get("artifact") is None, (
        "artifact field should be null for NOT_FOUND response"
    )
    assert result.get("notes"), "notes field should explain NOT_FOUND"


def test_get_confidence_in_valid_range():
    """Returned artifact confidence is in [0, 100]."""
    result = _run(_call_tool("get_repository_artifact", {"artifact_id": _KNOWN_ARTIFACT_ID}))
    confidence = result["artifact"].get("confidence")
    assert isinstance(confidence, (int, float)), f"confidence is not numeric: {confidence}"
    assert 0 <= confidence <= 100, f"confidence {confidence} out of [0, 100]"
