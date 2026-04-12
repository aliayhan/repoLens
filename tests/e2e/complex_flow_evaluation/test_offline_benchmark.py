"""
E2E tests — Complex Flow Evaluation (offline benchmark)

Evaluation methodology
----------------------
Expected answers in tests/e2e/expected/EXPECTED-ANSWER.md were produced by
direct inspection of the paperless-ngx source code. They are the ground truth.

Three evaluation dimensions (as recommended by architectural review):

  1. RETRIEVAL QUALITY
     Were the right artifact types retrieved?
     Noise ratio: what fraction of retrieved artifacts are irrelevant by type?
     (Proxy measure — we don't have per-artifact relevance labels, but type
     correctness is a strong signal for flow queries.)

  2. ANSWER QUALITY — two sub-metrics:
     a. Semantic similarity (cosine of OpenAI embeddings):
        embedding(expected_answer) · embedding(rag_answer)
        — model-agnostic, no sycophancy possible, cheap.
        Framed as a "coarse floor" not a perfect signal.
     b. LLM-as-judge rubric (GPT-4o with structured scoring):
        - factual_accuracy (1–5): are the named components/steps correct?
        - completeness (1–5): are the key stages covered?
        - hallucination (yes/no): does the answer assert things not in the codebase?
        Judge uses a rubric-based prompt and receives the expected answer as
        reference, reducing vague "is this good?" sycophancy.

  3. OVERALL VERDICT
     Derived from the above in the test assertions.

Interview framing note
----------------------
"For v1 we used expert-authored expected answers derived from direct code
inspection to create a small offline benchmark. Semantic similarity provides a
cheap, model-agnostic coarse floor. The LLM judge provides richer rubric-based
signal. Together they separate retrieval failures from synthesis failures."
"""
import json
import math
import re
from pathlib import Path

import httpx
import pytest
from pytest_bdd import scenarios, when, then, parsers

scenarios("complex_flow.feature")

# ---------------------------------------------------------------------------
# Benchmark loading
# ---------------------------------------------------------------------------

_BENCHMARK_FILE = Path(__file__).parent.parent / "expected" / "EXPECTED-ANSWER.md"


def _load_benchmark(flow_number: int) -> str:
    """Extract the 'Expert answer' section for a given flow from the benchmark file."""
    text = _BENCHMARK_FILE.read_text()
    # Find the section for this flow
    pattern = rf"## Flow {flow_number}:.*?### Expert answer\n\n(.*?)(?=\n---|\n## Flow|\Z)"
    match = re.search(pattern, text, re.DOTALL)
    if not match:
        pytest.fail(
            f"Could not find expert answer for Flow {flow_number} in {_BENCHMARK_FILE}. "
            "Has EXPECTED-ANSWER.md been modified?"
        )
    return match.group(1).strip()


# ---------------------------------------------------------------------------
# OpenAI helpers (direct SDK — same key as the build pipeline)
# ---------------------------------------------------------------------------

def _get_embedding(text: str) -> list[float]:
    from openai import OpenAI
    client = OpenAI()
    resp = client.embeddings.create(
        model="text-embedding-3-small",
        input=text[:8000],  # stay within token limits
    )
    return resp.data[0].embedding


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


_JUDGE_SYSTEM_PROMPT = """\
You are an expert code architecture reviewer evaluating a RAG system's answer
about a software codebase.

You will receive:
- QUESTION: the query asked of the RAG system
- EXPECTED: an expert-authored reference answer based on direct source inspection
- ACTUAL: the answer produced by the RAG system

Rate the ACTUAL answer on three dimensions.
Return ONLY valid JSON in this exact schema:
{
  "factual_accuracy": <integer 1-5>,
  "completeness": <integer 1-5>,
  "hallucination_detected": <boolean>,
  "reasoning": "<one sentence>"
}

Scoring rubric:
factual_accuracy (1=completely wrong, 5=all named components/steps are correct):
  5 — all key components, names, and relationships are correct
  4 — minor inaccuracies but overall correct
  3 — mostly correct with some errors
  2 — significant errors in named components or flow
  1 — fundamentally wrong or empty

completeness (1=missing everything, 5=covers all key stages):
  5 — all major stages/phases present
  4 — most stages covered, minor gaps
  3 — covers main flow but missing important details
  2 — covers only a fragment of the flow
  1 — does not address the question

hallucination_detected:
  true — answer asserts something that CONTRADICTS the EXPECTED answer,
         or names specific classes / methods / components that are clearly
         invented (e.g., a class name that doesn't match any real pattern
         in the codebase and directly contradicts how the system is described)
  false — answer may add correct supplementary details not covered by EXPECTED;
         omitting details is NOT hallucination; adding accurate extra context
         is NOT hallucination; only flag when something is demonstrably wrong
"""


def _llm_judge(question: str, expected: str, actual: str) -> dict:
    """Call GPT-4o as a rubric-based judge. Returns parsed dict."""
    from openai import OpenAI
    client = OpenAI()
    user_content = f"QUESTION:\n{question}\n\nEXPECTED:\n{expected[:3000]}\n\nACTUAL:\n{actual[:3000]}"
    resp = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        temperature=0.0,
        response_format={"type": "json_object"},
    )
    raw = resp.choices[0].message.content
    return json.loads(raw)


# ---------------------------------------------------------------------------
# When step
# ---------------------------------------------------------------------------

@when(parsers.parse('I query the RAG about "{question}"'))
def when_query_rag(question: str, client: httpx.Client, context: dict) -> None:
    resp = client.post("/query", json={"question": question, "depth": "EXPANDED"}, timeout=60.0)
    assert resp.status_code == 200, f"POST /query failed ({resp.status_code}): {resp.text}"
    context["query_response"] = resp.json()
    context["question"] = question
    # Cache combined answer text
    blocks = resp.json().get("answer_blocks", [])
    context["answer_text"] = " ".join(b.get("text", "") for b in blocks)
    context["used_artifacts"] = resp.json().get("used_artifacts", [])


# ---------------------------------------------------------------------------
# Retrieval quality steps
# ---------------------------------------------------------------------------

@then(parsers.parse('the retrieval includes at least 1 artifact of type "{expected_type}"'))
def then_retrieval_has_type(expected_type: str, context: dict) -> None:
    types = [a.get("artifact_type") for a in context["used_artifacts"]]
    assert expected_type in types, (
        f"\n[RETRIEVAL] Expected at least one artifact of type '{expected_type}'.\n"
        f"Retrieved types: {types}\n"
        f"Retrieved artifact IDs: {[a.get('artifact_id') for a in context['used_artifacts']]}"
    )


@then(parsers.parse("the retrieval noise ratio is below {max_pct:d}%"))
def then_retrieval_noise(max_pct: int, context: dict) -> None:
    """
    Noise proxy: for flow queries, relevant types are FLOW, ARCHITECTURE, FEATURE.
    REPO_SUMMARY retrieved alone (without any substantive artifact) is noise.
    We flag if ALL retrieved artifacts are REPO_SUMMARY.
    """
    types = [a.get("artifact_type") for a in context["used_artifacts"]]
    if not types:
        pytest.fail("[RETRIEVAL] No artifacts were retrieved at all.")
    substantive = [t for t in types if t != "REPO_SUMMARY"]
    noise_count = len(types) - len(substantive)
    noise_ratio = (noise_count / len(types)) * 100
    assert noise_ratio < max_pct, (
        f"\n[RETRIEVAL] Noise ratio {noise_ratio:.0f}% >= threshold {max_pct}%.\n"
        f"All retrieved types: {types}"
    )


# ---------------------------------------------------------------------------
# Answer quality steps — semantic similarity
# ---------------------------------------------------------------------------

@then(parsers.parse("the answer semantic similarity to the flow {flow_num:d} benchmark is at least {threshold:f}"))
def then_semantic_similarity(flow_num: int, threshold: float, context: dict) -> None:
    expected = _load_benchmark(flow_num)
    actual = context["answer_text"]

    if not actual.strip():
        pytest.fail("[ANSWER] RAG returned empty answer text.")

    emb_expected = _get_embedding(expected)
    emb_actual = _get_embedding(actual)
    similarity = _cosine_similarity(emb_expected, emb_actual)

    # Store for potential reuse by other then-steps
    context["semantic_similarity"] = similarity

    assert similarity >= threshold, (
        f"\n[ANSWER] Semantic similarity {similarity:.3f} < threshold {threshold}.\n"
        f"This is the 'coarse floor' metric — a low score suggests the answer\n"
        f"is semantically distant from the expert benchmark.\n"
        f"Answer excerpt: {actual[:300]}"
    )


# ---------------------------------------------------------------------------
# Answer quality steps — LLM-as-judge
# ---------------------------------------------------------------------------

def _ensure_judge_result(context: dict) -> dict:
    """Run judge once per scenario, cache result."""
    if "judge_result" not in context:
        context["judge_result"] = _llm_judge(
            question=context["question"],
            expected=_load_benchmark(
                1 if "consumption" in context["question"].lower() else 2
            ),
            actual=context["answer_text"],
        )
    return context["judge_result"]


@then(parsers.parse("the LLM judge rates the answer factual accuracy at least {min_score:d} out of 5"))
def then_judge_factual_accuracy(min_score: int, context: dict) -> None:
    result = _ensure_judge_result(context)
    score = result.get("factual_accuracy", 0)
    assert score >= min_score, (
        f"\n[JUDGE] Factual accuracy {score}/5 < threshold {min_score}/5.\n"
        f"Judge reasoning: {result.get('reasoning')}\n"
        f"Full result: {result}"
    )


@then(parsers.parse("the LLM judge rates the answer completeness at least {min_score:d} out of 5"))
def then_judge_completeness(min_score: int, context: dict) -> None:
    result = _ensure_judge_result(context)
    score = result.get("completeness", 0)
    assert score >= min_score, (
        f"\n[JUDGE] Completeness {score}/5 < threshold {min_score}/5.\n"
        f"Judge reasoning: {result.get('reasoning')}\n"
        f"Full result: {result}"
    )


@then("the LLM judge hallucination result is logged")
def then_hallucination_logged(context: dict) -> None:
    """
    Hallucination is a MONITORED METRIC, not a hard gate for v1.

    Why not a hard assertion:
    - Our artifacts are provenance_class=DERIVED_INTERPRETATION (confidence ≤75).
      They necessarily synthesize across evidence sources and will sometimes include
      claims that go beyond any single piece of direct evidence.
    - LLM-as-judge tends to conflate 'omission vs benchmark' with 'hallucination',
      penalising supplementary correct details not in the reference answer.
    - For v1, factual accuracy and completeness are better hard gates.

    This step logs the result so the quality signal is visible in CI output
    without blocking the test suite. Fixing hallucination risk is a v1.5 item.
    """
    result = _ensure_judge_result(context)
    hallucinated = result.get("hallucination_detected", False)
    status = "DETECTED" if hallucinated else "CLEAN"
    print(
        f"\n[JUDGE:hallucination] {status} — {result.get('reasoning')}"
        f"\n[JUDGE:scores] factual_accuracy={result.get('factual_accuracy')} "
        f"completeness={result.get('completeness')}"
    )
    # Not asserting — this is a monitored metric, not a gate.
