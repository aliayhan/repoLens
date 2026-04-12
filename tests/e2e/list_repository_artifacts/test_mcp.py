"""
E2E tests — list_repository_artifacts via MCP protocol (SSE transport)

These tests call the MCP tool directly using the MCP Python client,
exercising the actual protocol contract rather than the REST mirror.

MCP endpoint: GET /mcp/sse  (SSE stream)
             POST /mcp/messages/  (tool call messages)

Tool contract:
  Input:  artifact_types (optional list), limit (optional int, default 20)
  Output: { status: "OK"|"NO_MATCH"|"ERROR", artifacts: [...], notes: [...] }
"""
import asyncio
import json

import pytest

MCP_SSE_URL = "http://localhost:8000/mcp/sse"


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
    """Run an async coroutine synchronously (avoids pytest-asyncio config)."""
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_list_all_artifacts_returns_ok():
    """list_repository_artifacts with no filter returns status=OK and non-empty list."""
    result = _run(_call_tool("list_repository_artifacts", {}))
    assert result["status"] == "OK", f"Expected status=OK, got: {result}"
    artifacts = result.get("artifacts", [])
    assert len(artifacts) >= 10, (
        f"Expected at least 10 artifacts, got {len(artifacts)}"
    )


def test_list_artifacts_have_required_fields():
    """Every artifact in the MCP response has the required summary fields."""
    result = _run(_call_tool("list_repository_artifacts", {}))
    artifacts = result.get("artifacts", [])
    for art in artifacts:
        assert art.get("artifact_id"), f"Missing artifact_id: {art}"
        assert art.get("artifact_type"), f"Missing artifact_type: {art}"
        assert art.get("title"), f"Missing title: {art}"
        assert isinstance(art.get("confidence"), (int, float)), (
            f"confidence missing or not numeric: {art}"
        )


def test_list_artifacts_excludes_repo_summary_by_default():
    """Default listing must not include REPO_SUMMARY (same contract as REST API)."""
    result = _run(_call_tool("list_repository_artifacts", {}))
    types = [a.get("artifact_type") for a in result.get("artifacts", [])]
    assert "REPO_SUMMARY" not in types, (
        f"REPO_SUMMARY should be excluded from default listing. Got types: {types}"
    )


def test_filter_by_feature_type():
    """Filtering by FEATURE returns only feature artifacts."""
    result = _run(_call_tool("list_repository_artifacts", {"artifact_types": ["FEATURE"]}))
    assert result["status"] == "OK"
    artifacts = result.get("artifacts", [])
    assert len(artifacts) >= 1, "Expected at least 1 FEATURE artifact"
    wrong_type = [a for a in artifacts if a.get("artifact_type") != "FEATURE"]
    assert not wrong_type, (
        f"Non-FEATURE artifacts returned when filtering for FEATURE: "
        f"{[a['artifact_id'] for a in wrong_type]}"
    )


def test_filter_by_architecture_type():
    """Filtering by ARCHITECTURE returns only architecture artifacts."""
    result = _run(_call_tool("list_repository_artifacts", {"artifact_types": ["ARCHITECTURE"]}))
    assert result["status"] == "OK"
    artifacts = result.get("artifacts", [])
    assert len(artifacts) >= 2, "Expected at least 2 ARCHITECTURE artifacts"
    wrong_type = [a for a in artifacts if a.get("artifact_type") != "ARCHITECTURE"]
    assert not wrong_type, (
        f"Non-ARCHITECTURE artifacts returned: "
        f"{[a['artifact_id'] for a in wrong_type]}"
    )


def test_limit_parameter_is_respected():
    """The limit parameter caps the number of returned artifacts."""
    result = _run(_call_tool("list_repository_artifacts", {"limit": 3}))
    artifacts = result.get("artifacts", [])
    assert len(artifacts) <= 3, (
        f"Expected at most 3 artifacts with limit=3, got {len(artifacts)}"
    )


def test_confidence_values_in_valid_range():
    """All confidence values are in [0, 100]."""
    result = _run(_call_tool("list_repository_artifacts", {}))
    bad = [
        a["artifact_id"]
        for a in result.get("artifacts", [])
        if not (0 <= a.get("confidence", -1) <= 100)
    ]
    assert not bad, f"Artifacts with out-of-range confidence: {bad}"
