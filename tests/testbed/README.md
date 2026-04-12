# Test Testbed

This directory contains snapshotted reference repositories used as build and
test input for repoLens.

repoLens has no runtime dependency on any of these projects. They are included
as real-world, publicly available codebases that serve as reproducible input for
the build pipeline and test suite — allowing anyone to clone this repository and
run the full pipeline without needing to source the testbed separately.

---

## paperless-ngx

| | |
|---|---|
| **Source** | https://github.com/paperless-ngx/paperless-ngx |
| **License** | GNU General Public License v3.0 (GPL-3.0) |
| **License file** | `paperless-ngx/LICENSE` |
| **Snapshot type** | Partial — Python source and documentation only (see below) |
| **Purpose** | Build pipeline testbed and E2E/integration test fixture |

paperless-ngx is a document management system that transforms physical documents
into a searchable online archive. It is a well-structured, real-world open source
project (~40k lines of Python, extensive documentation) that exercises the full
range of repoLens artifact types: FEATURE, ARCHITECTURE, FLOW, and REPO_SUMMARY.

### What is included

Only the files that repoLens actually ingests are present in this snapshot:
`src/` (Python source) and `docs/` (Markdown documentation). Files that are
never ingested — the Angular frontend (`src-ui/`), screenshots (`docs/assets/`),
locale resources, and the paperless-ngx git history — have been removed to keep
the snapshot a practical size for version control.

The included files are unmodified. The original `LICENSE` is preserved.
For the full rationale and a complete list of what was removed and why, see
`paperless-ngx/SNAPSHOT.md`.

### License compliance

The paperless-ngx source files are redistributed here in compliance with the
GPL-3.0: source included, `LICENSE` preserved, partial nature documented.
repoLens itself is licensed under the Apache License 2.0 — that license applies
only to the repoLens source code. The two codebases are entirely independent.
See `NOTICE` at the repository root for the top-level attribution notice.
