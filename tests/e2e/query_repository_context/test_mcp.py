"""
E2E tests — query_repository_context via MCP protocol (SSE transport)

These tests call the MCP tool directly using the MCP Python client,
verifying the protocol contract for natural language queries.

Tool contract:
  Input:  question (str), depth (BRIEF|STANDARD|EXPANDED), artifact_types (optional list)
  Output: { status: "OK"|"NO_MATCH"|"ERROR",
            answer_blocks: [...],
            used_artifacts: [...],
            suggested_follow_ups: [...],
            notes: [...] }

Cost note
---------
All tests in this file call the OpenAI API (embedding + chat completion).
Mark: @pytest.mark.llm_cost — skip with: uv run pytest -m "not llm_cost"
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
    return asyncio.run(coro)


def _combined_answer_text(result: dict) -> str:
    blocks = result.get("answer_blocks", [])
    return " ".join(b.get("text", "") for b in blocks).lower()


def _concept_coverage(text: str, concepts_str: str) -> tuple[float, list[str], list[str]]:
    terms = [t.strip().lower() for t in concepts_str.split(",") if t.strip()]
    if not terms:
        return 1.0, [], []
    found = [t for t in terms if t in text]
    missing = [t for t in terms if t not in text]
    return len(found) / len(terms), found, missing


# ---------------------------------------------------------------------------
# Tests — response structure contract
# ---------------------------------------------------------------------------

@pytest.mark.llm_cost
def test_query_returns_ok_status():
    """A valid question returns status=OK."""
    result = _run(_call_tool(
        "query_repository_context",
        {"question": "How does document ingestion work in paperless-ngx?"}
    ))
    assert result["status"] == "OK", f"Expected OK, got: {result.get('status')} — {result}"


@pytest.mark.llm_cost
def test_query_returns_answer_blocks():
    """Response contains at least 1 answer block."""
    result = _run(_call_tool(
        "query_repository_context",
        {"question": "What is the overall architecture of paperless-ngx?"}
    ))
    blocks = result.get("answer_blocks", [])
    assert len(blocks) >= 1, f"Expected at least 1 answer block, got {len(blocks)}"


@pytest.mark.llm_cost
def test_query_answer_blocks_have_confidence():
    """Every answer block has a numeric confidence in [0, 100]."""
    result = _run(_call_tool(
        "query_repository_context",
        {"question": "What are the main features of paperless-ngx?"}
    ))
    blocks = result.get("answer_blocks", [])
    bad = [
        i for i, b in enumerate(blocks)
        if not isinstance(b.get("confidence"), (int, float))
        or not (0 <= b["confidence"] <= 100)
    ]
    assert not bad, f"Answer blocks at indices {bad} have missing or invalid confidence"


@pytest.mark.llm_cost
def test_query_includes_used_artifacts():
    """Response identifies which artifacts were used to synthesize the answer."""
    result = _run(_call_tool(
        "query_repository_context",
        {"question": "How does document ingestion work in paperless-ngx?"}
    ))
    used = result.get("used_artifacts", [])
    assert len(used) >= 1, "Expected at least 1 used_artifact in the response"
    for art in used:
        assert art.get("artifact_id"), f"used_artifact missing artifact_id: {art}"
        assert art.get("artifact_type"), f"used_artifact missing artifact_type: {art}"


@pytest.mark.llm_cost
def test_query_includes_suggested_follow_ups():
    """Response includes suggested follow-up questions."""
    result = _run(_call_tool(
        "query_repository_context",
        {"question": "Give me an overview of paperless-ngx architecture"}
    ))
    follow_ups = result.get("suggested_follow_ups", [])
    assert isinstance(follow_ups, list) and len(follow_ups) > 0, (
        f"Expected suggested_follow_ups but got: {follow_ups}"
    )


# ---------------------------------------------------------------------------
# Tests — depth parameter
# ---------------------------------------------------------------------------

@pytest.mark.llm_cost
def test_brief_depth_returns_fewer_artifacts_than_expanded():
    """BRIEF depth retrieves fewer artifacts than EXPANDED depth."""
    question = "How does paperless-ngx handle document storage?"
    brief = _run(_call_tool("query_repository_context", {"question": question, "depth": "BRIEF"}))
    expanded = _run(_call_tool("query_repository_context", {"question": question, "depth": "EXPANDED"}))
    brief_count = len(brief.get("used_artifacts", []))
    expanded_count = len(expanded.get("used_artifacts", []))
    assert brief_count <= expanded_count, (
        f"BRIEF used {brief_count} artifacts, EXPANDED used {expanded_count}. "
        "EXPANDED should use >= BRIEF."
    )


# ---------------------------------------------------------------------------
# Tests — artifact_types filter
# ---------------------------------------------------------------------------

@pytest.mark.llm_cost
def test_artifact_types_filter_constrains_retrieval():
    """Passing artifact_types limits which artifact types are retrieved."""
    result = _run(_call_tool(
        "query_repository_context",
        {
            "question": "What features does paperless-ngx provide?",
            "artifact_types": ["FEATURE"],
        }
    ))
    assert result["status"] in ("OK", "NO_MATCH")
    if result["status"] == "OK":
        used_types = {a.get("artifact_type") for a in result.get("used_artifacts", [])}
        non_feature = used_types - {"FEATURE"}
        assert not non_feature, (
            f"Non-FEATURE artifact types returned when filter=FEATURE: {non_feature}"
        )


# ---------------------------------------------------------------------------
# Tests — answer quality (concept coverage)
# ---------------------------------------------------------------------------

@pytest.mark.llm_cost
def test_query_about_email_covers_email_concepts():
    """Answer to an email import question covers expected domain terms."""
    result = _run(_call_tool(
        "query_repository_context",
        {"question": "How does paperless-ngx handle email document imports?"}
    ))
    text = _combined_answer_text(result)
    ratio, found, missing = _concept_coverage(text, "email, account, import, rule")
    actual_pct = ratio * 100
    assert actual_pct >= 50, (
        f"Email query concept coverage {actual_pct:.0f}% < 50%.\n"
        f"Found: {found}\nMissing: {missing}\nExcerpt: {text[:300]}"
    )
