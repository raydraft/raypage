# Releasing Raypage

## Prepare a candidate

1. Keep `backend/__init__.py`, `pyproject.toml`, `frontend/package.json` and its lockfile version aligned. Refresh `uv.lock` with `uv lock` when project metadata changes. Update the changelog and Docker version label.
2. Review every added file; add only public source/build/documentation files to `release-files.txt`. Never add `.token`, `.env`, private documents, databases, backups or local test outputs. The original separator fixture and fictional README screenshot are intentional public assets.
3. Run backend tests, frontend build and offline browser tests. Run `scripts/check_release.py`, the dependency audits and a Docker smoke test. Audit installed/locked dependencies, not an empty tool environment.
4. Check a clean checkout of the candidate revision with frozen lockfiles and build Docker from there. Rehearse backup and restore with fictional data, never overwrite the live archive.
5. Inspect screenshots, license/model provenance, documentation links and the release checklist. Builds keep dependency notices and Python distribution metadata. If you distribute additional binaries from other projects, fulfill their source/notices obligations as applicable.

## Build inputs

After changing `release-files.txt`, regenerate the exact Docker build rules:

```sh
uv run --frozen python -c 'from pathlib import Path; from scripts.release_manifest import dockerignore_text; Path(".dockerignore").write_text(dockerignore_text(Path(".")))'
```

The release check rejects outdated build rules. Directory exceptions are followed by explicit exclusions so unrelated files inside those directories stay out of the build context. The Docker validation stage checks these inputs before the runtime image receives its license notices. Raypage does not generate, bundle or serve a source archive.

When removing or renaming files, stage those deletions before the Git-aware release check; it rejects tracked files outside the manifest until the index reflects the removal.

## GitHub publication

The public repository is [raydraft/raypage](https://github.com/raydraft/raypage). Committing, pushing and releasing are separate operator actions; none happen automatically.

- Inspect the staged file list and publish only reviewed source files. Keep the source for every deployed version available through the repository and its release tags.
- Enable private vulnerability reporting in GitHub settings. Enable dependency alerts/secret scanning where available. Protect `main` and require the CI check; these are repository settings, not enabled by merely adding workflows.
- Let GitHub Actions run on the actual repository; local verification is not a substitute for a successful hosted workflow run.
- Once CI passes, create the `v0.1.0` tag and release using `CHANGELOG.md`. Publish container images together with the corresponding public source and retained notices.
- Version 0.1 has no public image registry or automatic deployment configured.

## Modified deployments

Publish the source corresponding to your changes, update the repository link in `frontend/src/ui.tsx`, and rebuild the image. Update the manifest for added or removed files. Keep local secrets outside distributable source files.

AGPL licensing is documented in [LICENSE](../LICENSE) and [dependency notices](../THIRD_PARTY_NOTICES.md). This procedure is not a certification of every possible redistribution or hosting arrangement.
