# repoLens Roadmap

Three phases, each with a clear purpose:

- **v1** — running MVP ✓ complete
- **v1.5** — quality and trust improvements
- **v2** — platform evolution

The principle throughout: *prove the vertical slice before expanding the surface.*

---

## v1 — Running MVP ✓

The core concept is working end-to-end. A repository is ingested at build time, distilled into typed knowledge artifacts, and served via MCP and REST.

### What was delivered

**Build pipeline**
- Docs ingested from a configured folder (PDF, Markdown, plain text)
- Code evidence selected from repo root using entry/persistence/integration point heuristics
- Internal `REPO_SUMMARY` artifact generated as shared build context
- Focused `FEATURE`, `ARCHITECTURE`, and `FLOW` artifacts generated per concept
- Deterministic JSON schema validation with provenance ceiling enforcement
- Up to 3 retries on invalid builder output; failures persisted to `REJECTED/`

**Serve layer**
- Three MCP tools: `query_repository_context`, `list_repository_artifacts`, `get_repository_artifact`
- REST API mirroring the MCP surface (`/query`, `/artifacts`, `/artifacts/{id}`)
- Answer blocks carry `provenance_class`, `confidence`, and `evidence_links` individually

**Trust model**
- Five provenance classes with hard confidence ceilings
- Validation rejects any artifact that exceeds its ceiling
- Hallucination detected, monitored, and documented — not silently suppressed

**Evaluation**
- 4-tier test suite: unit → integration snapshot → E2E structural → LLM-as-judge
- Retrieval quality and answer quality measured separately
- Benchmark ground truth committed to `tests/e2e/expected/EXPECTED-ANSWER.md`
- Full test run logs committed to `tests/testruns/`

---

## v1.5 — Quality and Trust Upgrade

Goal: make the existing system more credible and more useful without adding new major capabilities.

### Structural verification

Schema-valid JSON is not enough. An artifact may cite files or symbols that were hallucinated or are stale. v1.5 should add a deterministic post-validation pass:

- Verify referenced file paths exist in the current repository tree
- Verify referenced symbols where feasibly parsable (heuristic or regex first, optional tree-sitter later)
- Verify referenced line ranges are plausible within the file
- Flag artifacts with unverifiable evidence — downgrade confidence automatically rather than reject outright

This is the single highest-leverage trust improvement available without introducing a second LLM reviewer.

### Confidence refinement

v1 confidence is builder-declared and provenance-capped. v1.5 should constrain it further with deterministic signals:

- **Evidence count** — fewer than N supporting links → lower ceiling
- **Evidence diversity** — all links from one file → lower ceiling
- **Structural verification result** — unverified paths → penalty
- **Conflict signals** — doc and code say opposite things → lower confidence + emit `notes`

The goal is bounded, credibility-improved confidence — not probabilistic calibration.

### Conflict detection

When human-authored docs and code evidence appear to disagree, the system should surface this explicitly rather than silently blend them. Proposed behaviour:

- Emit a `notes` entry on the artifact or answer block: *"documentation and code evidence appear inconsistent on this point"*
- Lower confidence to reflect genuine ambiguity
- Do not suppress either source — let the downstream LLM decide

### Better evidence selection

The current heuristics are root-based and coarse. Improvements:

- Better entry point detection (framework-aware: FastAPI routes, Celery tasks, Django views, etc.)
- Better persistence boundary detection (ORM models, repository classes, migration files)
- Better integration point detection (HTTP clients, message producers/consumers)
- Representative chunk scoring — prefer code paths that are both referenced and meaningful, not just large

### Artifact catalog refinement

- Duplicate / near-duplicate artifact detection — avoid generating two artifacts that cover the same concept with different titles
- Better title and tag generation for retrieval precision
- Configurable artifact count targets per type (e.g. max 5 FLOWs)

### Better query-time retrieval

- Artifact-type weighting by question signal — flow-shaped questions should prefer `FLOW` artifacts
- Evidence link retrieval alongside artifacts in synthesis context
- Smarter depth mode behaviour — `EXPANDED` should pull more evidence, not just more text
- Raw code chunk attribution in `evidence_links` — currently the output schema requires `artifact_id`, which raw evidence chunks do not have. Code chunks retrieved at query time ground the answer text but are never formally cited. Fix: extend the schema to allow chunk-level citations (e.g. `{"chunk_id": "...", "path": "..."}`) or resolve chunks to their parent artifact at attribution time

### Hallucination gate (v1.5 candidate)

Once the judge prompt is refined to correctly distinguish incompleteness from fabrication, promote hallucination from monitored metric to a soft gate: flag answers that trigger it and include a `notes` warning in the response rather than a hard failure.

### Additional doc formats

Add `DOCX` support if it materially improves the use case. `CSV`/`XLSX` are useful for domain mapping documents (e.g. entity-to-service ownership tables) — add only if a concrete use case exists.

---

## v2 — Platform Evolution

Goal: evolve from a demo-grade system into something durable. Only pursue after v1.5 proves the quality story.

### Incremental rebuild

v1 always does a full rebuild. For large repositories this becomes expensive. v2 should introduce:

- File-level change detection (content hash or git diff)
- Artifact dependency tracking — which artifacts were built from which evidence files
- Selective invalidation — only regenerate artifacts whose evidence changed
- Build run metadata persisted for diffing and audit

This is architecturally significant. The dependency graph between evidence and artifacts is the hard part.

### Artifact versioning

Track artifact lifecycle:

- `build_run_id`, `generated_at`, `instruction_version`, `model_version` on every artifact
- Superseded artifacts retained (not deleted) with a `superseded_by` pointer
- Artifact diff view: what changed between two build runs

### Adversarial / poisoned input defenses

Human-authored documents can be stale, misleading, or — in adversarial scenarios — prompt-injection-like. v2 mitigations:

- **Trusted document allowlist** — only ingest docs from explicitly approved paths or sources
- **Prompt injection scanning** — detect instruction-like content in doc chunks before injection into builder context
- **Contradiction analysis** — flag artifacts where doc-derived claims conflict with code-derived claims
- **Document approval workflow** — optional human sign-off on new doc ingestion before it influences build

### Semantic review pass

v1 deliberately skips a second LLM reviewer. v2 can introduce one as an optional quality gate:

- A separate LLM pass evaluates the generated artifact for factual plausibility against the evidence bundle
- Does not replace deterministic validation — sits after it
- Output: `APPROVED`, `FLAGGED`, or `REJECTED` with a reason
- `FLAGGED` artifacts can still be served, but carry a `review_status` field downstream consumers can inspect

### Multi-repo support

Cross-service reasoning is currently out of scope. v2 directions:

- Shared knowledge store across multiple indexed repositories
- Cross-repo flow artifacts (e.g. "how does service A hand off to service B")
- Organization-level `REPO_SUMMARY` artifacts
- Per-repository scoping on MCP tools

This is the largest architectural change on the roadmap. The MCP surface, retrieval layer, and artifact schema all need extension.

### Richer artifact types

New artifact families to consider:

- **`BOUNDARY`** — inferred bounded-context or service ownership boundaries (currently `HYPOTHESIS`-class only)
- **`RISK`** — security-sensitive flows, high-blast-radius paths, unvalidated input surfaces
- **`DEPENDENCY`** — external service or library dependency map with version and usage context
- **`DECISION`** — ADR-backed architectural decisions and their current code manifestation

All new types should go through the same provenance + validation pipeline as existing types.

### Runtime ergonomics

- Artifact freshness markers — flag artifacts built from a commit more than N days old
- Query-time caching for repeated questions
- Smarter query planning — decompose multi-part questions before retrieval
- Deeper drill-down tools: `get_evidence_chunk`, `search_by_tag`

---

## Decision rule

When a feature is proposed, ask:

> **Does this make the first convincing end-to-end demo stronger?**

Yes → **v1** (or already done).  
Mostly polish or quality → **v1.5**.  
Mostly scale, lifecycle, or governance → **v2**.
