# Test Results — 2026-04-12 Full Rebuild Run

Full pipeline test: DB wiped, rebuilt from scratch via `.localdev/build_testbed.sh`,
followed by complete test suite execution across all three suites.

---

## Run conditions

| Item | Value |
|---|---|
| DB state | Wiped (`docker compose down -v`) and rebuilt from scratch |
| Build script | `bash .localdev/build_testbed.sh` |
| Server | Started manually (`uv run uvicorn main:app --host 0.0.0.0 --port 8000`) |
| Embedding model | `text-embedding-3-small` (1536 dims) |
| LLM model | `gpt-4o` (planner + query synthesis + LLM judge) |

### Build output

| Metric | Value |
|---|---|
| Doc chunks ingested | 361 (12 files) |
| Code chunks ingested | 334 (36 files) |
| Artifacts built | 15 (14 + REPO_SUMMARY) |
| Artifacts rejected | 0 |
| Repo summary | OK (confidence=70) |

> **Note:** This build includes the code evidence scanner fix. Previous build had `code_chunks: 1` (scanner bug — all Python files were skipped because the testbed path contained `tests/` as a segment). Code evidence is now correctly extracted.

---

## Results summary

Full suite run: `bash .localdev/run_tests.sh --all` on 2026-04-13.

| Suite | Command | Collected | Passed | Failed | Deselected | Result |
|---|---|---|---|---|---|---|
| Unit | `--unit` | 20 | 20 | 0 | — | PASSED ✓ |
| Integration | `--integration` | 53 | 53 | 0 | — | PASSED ✓ |
| E2E fast | *(default)* | 49 | 31 | 0 | 18 (`@llm_cost`) | PASSED ✓ |
| E2E full | `--full_e2e` | 49 | 48 | 1 | — | FAILED ✗ (expected — see below) |

Logs: `unit.log`, `integration.log`, `e2e_fast.log`, `e2e_full.log` (this folder).

---

## The one failure — document consumption pipeline answer quality

**Test:** `test_document_consumption_pipeline__answer_quality`
**File:** `tests/e2e/complex_flow_evaluation/test_offline_benchmark.py`

### LLM judge verdict

| Dimension | Score | Threshold | Result |
|---|---|---|---|
| Factual accuracy | 2 / 5 | ≥ 3 / 5 | **FAIL** |
| Completeness | 2 / 5 | ≥ 3 / 5 | FAIL (not a hard gate) |
| Hallucination detected | Yes | — | logged only |

**Judge reasoning:**
> The ACTUAL answer lacks specific details about the plugin chain and processing steps,
> and incorrectly generalizes the pipeline without mentioning key components like the
> `consume_file` task or specific plugins.

### Interpretation

The document consumption pipeline is the most architecturally complex flow in paperless-ngx — it involves a multi-stage plugin chain (`consume_file` Celery task → document parser plugins → OCR → barcode detection → ML classifier → workflow triggers → storage → search index update). The RAG system retrieved relevant artifacts but the synthesised answer generalised at too high a level, missing the internal plugin architecture.

This is a legitimate quality gap, not a test or infrastructure issue. It is the **exact signal the evaluation layer was designed to produce**.

### Root cause analysis

The pipeline's internal implementation detail (the plugin chain pattern, `consume_file` task name, specific plugin classes) lives primarily in Python source files that are present in the testbed but may not have been chunked at sufficient granularity to surface in vector retrieval. The high-level flow was captured; the low-level mechanics were not.

### What passed

The companion retrieval quality test (`test_document_consumption_pipeline__retrieval_quality`) **passed** — the correct artifact types were retrieved and the noise ratio was within bounds. The gap is in synthesis depth, not retrieval.

The email import flow benchmark (`test_email_import_flow__answer_quality`) **passed** — suggesting the pipeline is more effective for discrete, well-bounded flows than for highly modular, plugin-driven architectures.

---

## All @llm_cost tests

| Test | Result | Notes |
|---|---|---|
| `test_document_consumption_pipeline__retrieval_quality` | PASSED | Correct artifact types retrieved, noise ratio within bounds |
| `test_document_consumption_pipeline__answer_quality` | **FAILED** | Factual accuracy 2/5 — plugin chain and `consume_file` task not surfaced in synthesis. See failure analysis above. |
| `test_email_import_flow__retrieval_quality` | PASSED | |
| `test_email_import_flow__answer_quality` | PASSED | |
| `test_asking_about_document_ingestion_returns_a_grounded_answer` | PASSED | |
| `test_asking_about_email_import_returns_emailspecific_knowledge` | PASSED | |
| `test_asking_about_search_returns_searchfocused_knowledge` | PASSED | |
| `test_asking_about_access_control_returns_permissions_knowledge` | PASSED | |
| `test_asking_about_workflows_returns_workflowspecific_knowledge` | PASSED | |
| `test_query_response_always_includes_followup_suggestions` | PASSED | |
| `test_query_returns_ok_status` | PASSED | |
| `test_query_returns_answer_blocks` | PASSED | |
| `test_query_answer_blocks_have_confidence` | PASSED | |
| `test_query_includes_used_artifacts` | PASSED | |
| `test_query_includes_suggested_follow_ups` | PASSED | |
| `test_brief_depth_returns_fewer_artifacts_than_expanded` | PASSED | |
| `test_artifact_types_filter_constrains_retrieval` | PASSED | |
| `test_query_about_email_covers_email_concepts` | PASSED | |

> **Note:** The `test_flow_artifacts_trace_processing_endtoend[search, index, query]` scenario was removed from `quality.feature`. Search in paperless-ngx is an architecture/feature concern (captured by `full-text-search-auto-completion` FEATURE artifact), not a discrete FLOW. No FLOW artifact covering search, index, and query is expected from the planner.

---

## Artifacts in this build

```
ARCHITECTURE  database-support-architecture            confidence=90
ARCHITECTURE  document-consumer-architecture           confidence=100
ARCHITECTURE  rest-api-external-access                 confidence=100
ARCHITECTURE  task-processor-celery                    confidence=100
ARCHITECTURE  web-ui-document-management               confidence=90
FEATURE       customizable-workflows-and-triggers      confidence=100
FEATURE       email-processing-document-import         confidence=100
FEATURE       full-text-search-auto-completion         confidence=100
FEATURE       multi-user-permissions-system            confidence=100
FEATURE       rest-api-integration-feature             confidence=100
FLOW          document-consumption-processing-pipeline confidence=75
FLOW          email-import-processing-flow             confidence=85
FLOW          user-permission-management-flow          confidence=85
FLOW          workflow-execution-management            confidence=100
REPO_SUMMARY  paperless-ngx_repo_summary               confidence=70
```

---

## DB snapshot

| File | Description |
|---|---|
| `db_backup.sql.gz` | 5.3 MB — 15 artifacts, 695 evidence chunks (362 doc + 333 code), 1536-dim embeddings |

The snapshot matches this test run exactly. Restore it to reproduce all results
without an OpenAI API key — see `RESTORE.md` (note: `@llm_cost` tests will still require a key).

---

## v1.5 improvement candidates

| ID | Finding | Impact |
|---|---|---|
| **C1** | Document consumption pipeline synthesis too shallow — plugin chain not surfaced | LLM judge quality |
| **C2** | Chunk granularity for Python source files may be too coarse for deep plugin architecture | Retrieval depth |
| **C3** | Artifact IDs are LLM-generated (non-deterministic across builds) — integration tests require snapshot update after each rebuild | Test maintenance |
| **C4** | REST API artifact type ambiguous — produced as ARCHITECTURE in this build, was FEATURE in prior build | Classification stability |
| **C5** | Raw code evidence chunks retrieved at query time are not cited in `evidence_links` — the output schema requires `artifact_id`, which raw chunks do not have, so they ground the answer text but are never formally attributed. Code paths only appear when an artifact's own stored evidence links reference them. | Answer traceability |
