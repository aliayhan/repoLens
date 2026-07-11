# Bug & Design Findings

## (done) BUG-1: Representative files never populated for `src/`-rooted repos

**File:** ~~`app/code_evidence/scanner.py:96-98`~~

The depth check `len(rel.parts) <= 3` is too shallow for repos where all code lives under `src/`. The shallowest possible file (`src/module/file.py`) is already depth 3, meaning anything one level deeper is silently dropped. For paperless-ngx, `representative_files` is always empty.

**Secondary issue:** `summary_text()` does not print `representative_files` at all, which masked the problem.

**Resolution:** the depth-heuristic scanner (Phase A2) was replaced entirely by Phase A3 (`app/build/source_evidence/`), which indexes every source file with no depth cutoff. The heuristic is now architecturally irrelevant.

---

## (done) BUG-2: `__repo_structure__` not guaranteed to surface in B1 evidence retrieval

**File:** ~~`app/build/repo_summary.py:71-79`~~

The structure snapshot competes for one of the top 20 code chunk slots via cosine search. Against a query like `"repository overview architecture capabilities features flows"`, documentation chunks score higher and may crowd it out entirely. It should be fetched explicitly by path rather than relying on ranking.

**Resolution:** `__repo_structure__` is no longer stored in the DB at all. `app/build/repo_summary.py` now calls `scan_repo()` directly and generates the structure section on-the-fly, guaranteeing it is always present in the B1 prompt.

---

## (done) BUG-3: Stale phase label in `repo_summary.py`

**File:** `app/build/repo_summary.py:2`

Module docstring says `Phase B2` but the pipeline (`pipeline.py:100`) correctly calls it Phase B1.

**Resolution:** docstring corrected to `Phase B1 — Repo Summary LLM pass.`

---

## DESIGN-1: Missing mixed provenance class allows inflated confidence

**Files:** `app/validation/validator.py`, `instructions/builder.txt`

When an artifact is grounded in both code and documentation, the LLM can cite one code file, self-classify as `PRIMARY_EVIDENCE`, and receive confidence 100 — even if the summary narrative was entirely driven by docs. A new provenance class is needed to represent mixed evidence.

**Proposed hierarchy:**

| provenance_class | ceiling | meaning |
|---|---|---|
| `PRIMARY_EVIDENCE` | 100 | code only |
| `PRIMARY_EVIDENCE_WITH_DOC` | 90 | code + docs corroborated |
| `HUMAN_AUTHORED_DOC` | 80 | docs only |
| `DERIVED_FACT` | 70 | inferred but traceable |
| `DERIVED_INTERPRETATION` | 60 | inferred, less traceable |
| `HYPOTHESIS` | 40 | speculative |

Requires updating `PROVENANCE_CEILINGS` in `validator.py` and the decision rule in `instructions/builder.txt`.

---

## DESIGN-2: Planner blind spot for code-only subsystems

**File:** `app/build/planner.py`

B2 (planner) receives only the repo summary — no DB queries. Concepts that exist solely in code and never appear in documentation will never get a plan entry, and Phase C cannot rescue what was never planned.

**Proposed fix:** Pass `RepoStructureSnapshot.summary_text()` alongside the repo summary into `plan_artifacts()`, giving the planner deterministic ground-truth knowledge of categorised files (entry points, persistence, integration) regardless of what the LLM included in the repo summary.