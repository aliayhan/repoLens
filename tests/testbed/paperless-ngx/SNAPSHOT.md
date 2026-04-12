# paperless-ngx — Snapshot Notice

This directory contains a **partial, unmodified snapshot** of the
[paperless-ngx](https://github.com/paperless-ngx/paperless-ngx) project,
included solely as a build and test fixture for repoLens.

---

## What is included and why

repoLens uses this snapshot as input to its build pipeline. Only the files the
pipeline actually ingests are present:

| Directory | Contents | Included |
|---|---|---|
| `src/` | Python application source | Yes — ingested as code chunks |
| `docs/` | Project documentation (Markdown) | Yes — ingested as doc chunks |
| `docker/` | Docker configuration | Yes — part of source snapshot |
| `scripts/` | Utility scripts | Yes — part of source snapshot |

The following were **deliberately excluded** to keep the snapshot a practical size
for version control. They are not ingested by repoLens and carry no relevance to
the build pipeline or test suite:

| Removed | Reason |
|---|---|
| `src-ui/` | Angular frontend (~58MB) — no Python/Markdown, never ingested |
| `docs/assets/` | Screenshots and images (~23MB) — binary files, never ingested |
| `resources/` | Locale and static assets (~13MB) — never ingested |
| `.git/` | paperless-ngx git history (~185MB) — not needed in a snapshot |
| `.github/` | CI/CD workflows — not relevant outside paperless-ngx CI |

The full, unmodified project is available at:
https://github.com/paperless-ngx/paperless-ngx

---

## License

paperless-ngx is licensed under the **GNU General Public License v3.0 (GPL-3.0)**.

The full license text is preserved at `LICENSE` in this directory, as required
by the GPL-3.0.

This snapshot is redistributed in compliance with the GPL-3.0:
- The source files are included unmodified
- The original `LICENSE` file is preserved
- The partial nature of the snapshot (files removed, none changed) is documented here

repoLens — the project that contains this snapshot — is licensed separately under
the **Apache License 2.0**, which applies exclusively to the repoLens source code.
The two licenses govern entirely separate codebases. repoLens has **no runtime
dependency** on paperless-ngx. The snapshot is input data for a build pipeline,
not a library, not a linked dependency, and not a derived work.

See also: `NOTICE` at the repoLens repository root for the top-level third-party
attribution notice required by the Apache License 2.0.
