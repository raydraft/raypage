# Releasing Raypage

## Prepare a candidate

1. Keep `backend/__init__.py`, `pyproject.toml`, `frontend/package.json` and its lockfile version aligned. Refresh `uv.lock` with `uv lock` when project metadata changes. Update the changelog and Docker version label.
2. Review every added file; add only public source/build/documentation files to `release-files.txt`. Never add `.token`, `.env`, private documents, databases, backups or local test outputs. The original separator fixture and fictional README screenshot are intentional public assets.
3. Run backend tests, frontend build and offline browser tests. Run `scripts/check_release.py`, the dependency audits and a Docker smoke test. Audit installed/locked dependencies, not an empty tool environment.
4. Build `uv run --frozen python scripts/build_release.py`. It creates a deterministic `.work/release/raypage-VERSION-source.zip` and SHA-256 file from the manifest. The same source ZIP is built into Docker and downloadable from the app. No GitHub URL is required for this source offer.
5. Extract the ZIP into a fresh directory, install with frozen lockfiles, run the checks again and build Docker from there. Rehearse backup and restore with fictional data, never overwrite the live archive.
6. Inspect screenshots, license/model provenance, documentation links and the release checklist. Builds keep dependency notices and Python distribution metadata. If you distribute additional binaries from other projects, fulfill their source/notices obligations as applicable.

## First GitHub publication

After changing `release-files.txt`, regenerate the exact Docker build rules:

```sh
uv run --frozen python -c 'from pathlib import Path; from backend.source_release import dockerignore_text; Path(".dockerignore").write_text(dockerignore_text(Path(".")))'
```

The release check rejects outdated build rules. Directory exceptions are followed by explicit exclusions so unrelated files inside those directories stay out of the build context.

Repository creation, pushing and releasing are separate operator actions. This project intentionally does not invent an owner/repository URL or publish automatically.

- Create/select the canonical repository and push only the reviewed source files (or start from the clean source ZIP). Check the staged file list before committing. To initialize a clean extracted source directory locally, run `git init -b main`, `git add .`, inspect `git diff --cached --stat`, then create the initial commit. Configure the remote only after choosing the repository.
- Enable private vulnerability reporting in GitHub settings. Enable dependency alerts/secret scanning where available. Protect `main` and require the CI check; these are repository settings, not enabled by merely adding workflows.
- Let GitHub Actions run on the actual repository; local verification is not a substitute for a successful hosted workflow run.
- Once CI passes, create the `v0.1.0` tag and release using `CHANGELOG.md`. Attach the source ZIP and checksum. Publish container images only together with the corresponding source offer and retained notices.
- Add the real repository link to the README after it exists. Version 0.1 has no public image registry or automatic deployment configured.

## Modified deployments

Rebuild the image from the modified source and update the manifest for added files. Do not copy patched backend files into a running image while retaining an old source ZIP. The app's “Quellcode” link must offer the source that corresponds to that deployed version. Keep local secrets outside distributable source files.

AGPL licensing is documented in [LICENSE](../LICENSE) and [dependency notices](../THIRD_PARTY_NOTICES.md). This procedure supports reproducible source delivery; it is not a certification of every possible redistribution or hosting arrangement.
