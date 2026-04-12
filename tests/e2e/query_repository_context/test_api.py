"""
E2E tests — query_repository_context via REST API (POST /query)

Business use case: an AI agent (or developer) asks natural language questions
about a repository and expects grounded, useful answers.

These tests exercise the full pipeline:
  user question → embedding → vector search → LLM synthesis → answer blocks

Cost note
---------
Each @llm_cost scenario makes 1 embedding call + 1 chat completion call
to the OpenAI API. To skip them:
  uv run pytest -m "not llm_cost"
"""
import httpx
from pytest_bdd import scenarios, when, then, parsers

scenarios("query.feature")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _combined_answer_text(response: dict) -> str:
    """Concatenate all answer block texts for concept matching."""
    blocks = response.get("answer_blocks", [])
    return " ".join(b.get("text", "") for b in blocks).lower()


def _concept_coverage(text: str, concepts_str: str) -> tuple[float, list[str], list[str]]:
    text_lower = text.lower()
    terms = [t.strip().lower() for t in concepts_str.split(",") if t.strip()]
    if not terms:
        return 1.0, [], []
    found = [t for t in terms if t in text_lower]
    missing = [t for t in terms if t not in text_lower]
    return len(found) / len(terms), found, missing


# ---------------------------------------------------------------------------
# When step
# ---------------------------------------------------------------------------

@when(parsers.parse('I query "{question}"'))
def when_query(question: str, client: httpx.Client, context: dict) -> None:
    resp = client.post("/query", json={"question": question, "depth": "STANDARD"}, timeout=60.0)
    assert resp.status_code == 200, f"POST /query failed ({resp.status_code}): {resp.text}"
    context["query_response"] = resp.json()


# ---------------------------------------------------------------------------
# Then steps — response structure
# ---------------------------------------------------------------------------

@then(parsers.parse('the query status is "{expected_status}"'))
def then_query_status(expected_status: str, context: dict) -> None:
    actual = context["query_response"].get("status")
    assert actual == expected_status, (
        f"Expected query status '{expected_status}', got '{actual}'. "
        f"Full response: {context['query_response']}"
    )


@then(parsers.parse("at least {n:d} answer block is returned"))
def then_min_answer_blocks(n: int, context: dict) -> None:
    blocks = context["query_response"].get("answer_blocks", [])
    assert len(blocks) >= n, (
        f"Expected at least {n} answer block(s), got {len(blocks)}"
    )


@then("each answer block has a confidence score between 0 and 100")
def then_block_confidence(context: dict) -> None:
    blocks = context["query_response"].get("answer_blocks", [])
    bad = [
        i for i, b in enumerate(blocks)
        if not isinstance(b.get("confidence"), (int, float))
        or not (0 <= b["confidence"] <= 100)
    ]
    assert not bad, f"Answer blocks at indices {bad} have missing or out-of-range confidence"


# ---------------------------------------------------------------------------
# Then steps — quality
# ---------------------------------------------------------------------------

@then(parsers.parse('the combined answer covers at least {min_pct:d}% of the concepts "{concepts}"'))
def then_answer_concept_coverage(min_pct: int, concepts: str, context: dict) -> None:
    text = _combined_answer_text(context["query_response"])
    ratio, found, missing = _concept_coverage(text, concepts)
    actual_pct = ratio * 100
    assert actual_pct >= min_pct, (
        f"\nQuery concept coverage: {actual_pct:.0f}% (threshold: {min_pct}%)\n"
        f"Found:   {found}\n"
        f"Missing: {missing}\n"
        f"Answer excerpt: {text[:400]}"
    )


@then("at least 1 answer block references a known artifact")
def then_block_references_artifact(context: dict) -> None:
    blocks = context["query_response"].get("answer_blocks", [])
    has_reference = any(
        b.get("evidence_links") and len(b["evidence_links"]) > 0
        for b in blocks
    )
    assert has_reference, (
        "No answer block contains evidence_links back to a known artifact. "
        f"Blocks: {[{'confidence': b.get('confidence'), 'links': b.get('evidence_links')} for b in blocks]}"
    )


@then("the response includes suggested follow-up questions")
def then_has_follow_ups(context: dict) -> None:
    follow_ups = context["query_response"].get("suggested_follow_ups", [])
    assert isinstance(follow_ups, list) and len(follow_ups) > 0, (
        "Response should include suggested_follow_ups but got: "
        f"{follow_ups}"
    )
