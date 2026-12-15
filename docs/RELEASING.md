# Releasing Raypage

## Release milestones

The 0.1.x series is for early use and validation; 0.1.1 was published on 2026-12-08. Version 0.2.4 adds workspace chat-token budgets and migrates PostgreSQL to schema 9. Version 0.2.5 extends operator role administration to all workspaces without a schema change. Moving documents between workspaces migrates PostgreSQL to schema 10. Version 0.3.0 shows a verification status for every answer paragraph and migrates PostgreSQL to schema 12. During this phase, a patch number does not promise a migration-free upgrade. Every release must document required configuration, data migration and recovery steps in the changelog.

Version 0.2.0 prepares the documented single-instance deployment for personal archives and small, trusted teams. Its operational scope and measured workload are defined in [capacity](CAPACITY.md). The release criteria are:

- Reviewed workspace and account isolation, permission revocation and concurrent access, with documented security review findings and resolved blockers.
- Verified upgrades, scheduled backup operations, restore rehearsals and a documented recovery procedure for supported deployments.
- Defined workload limits and measured behavior with larger archives, concurrent users and interrupted background jobs.
- Usable administration, account recovery and invitations, with clear error handling and an agreed authentication policy.
- Documented deployment, monitoring, data retention and provider data flows, plus release notes and passing CI for the exact release revision.

Track evidence and remaining limits in [release verification](RELEASE_CHECKLIST.md). These criteria are not a compliance certification or a claim of unlimited capacity. Optional SMTP delivery into an external mailbox remains a check for the configured mail service; the release tests use actual loopback SMTP/TLS and fictional recipients.

## Repair provenance

Protect release tags and review the publication workflow before publishing. The candidate job has no signing permission. After its Docker rehearsals succeed, an isolated job runs [actions/attest](https://github.com/actions/attest) on the bootstrap and release manifest with the Raypage repair predicate. The manifest binds the tested multi-platform digest to the SHA-256 hashes of the launcher and host Python modules. Keep the allowlist in `scripts/repair.py` and the image's `/app/host` contents aligned.

The job verifies both subjects using the host policy. Publication takes the signed files from that job, checks the registry digest, uploads `repair.py` and `raypage-repair.sigstore.json`, then uploads `raypage-release.json` last. If uploads fail, rerun the failed publication job with the same tested digest and signed artifact. Existing assets must match byte for byte. Never overwrite an existing version. After publication test the [verified bootstrap](UPDATES.md#verified-bootstrap) on a disposable installation.

## Prepare a candidate

Public documentation and PR descriptions should describe product behavior, reproducible verification and known limits. Keep internal working notes, review conversations, tool attribution and iteration history outside published project material.

1. Keep `backend/__init__.py`, `pyproject.toml`, `frontend/package.json` and both root version entries in its lockfile aligned. Refresh the project version in `uv.lock` with `uv lock` when project metadata changes. Update the changelog and Docker version label. `python3 scripts/check_release.py --versions-only` checks all of these without installing application dependencies. PRs may retain the existing version and add an `Unreleased` changelog section; the first numbered changelog entry must match the application version. Before publishing, also pass `--tag vX.Y.Z` with the intended tag.
2. Review every added file; add only public source/build/documentation files to `release-files.txt`. Never add `.token`, `.env`, private documents, databases, backups or local test outputs. The original separator fixture and fictional README screenshot are intentional public assets.
3. Run backend tests with PostgreSQL as described in [database testing](DATABASE.md#development-and-ci), frontend build and offline browser tests. Run `scripts/check_release.py`, the dependency audits and the standard PostgreSQL Compose smoke test. Audit installed/locked dependencies, not an empty tool environment.
4. Check a clean checkout of the candidate revision with frozen lockfiles and build Docker from there. Rehearse backup and restore with fictional data, never overwrite the live archive.
5. Inspect screenshots, license/model provenance, documentation links and the release checklist. Builds keep dependency notices and Python distribution metadata. If you distribute additional binaries from other projects, fulfill their source/notices obligations as applicable.

## Upgrade rehearsals

CI runs on pull requests, weekly and during publication. It resolves the latest stable release with ready metadata, excluding the tag being published. The Docker jobs use that image by digest. Each isolated installation runs its own host updater against the candidate and then runs the newly installed updater against a synthetic successor. For PRs that keep the baseline version, a temporary image also advances the candidate patch number. This leaves source versions and published tags untouched.

To run selected profiles locally with Docker Compose on a disposable development machine, use Python 3.11+ and a clean checkout. Use `sudo` for the Python command on Linux if the container user owns the backup files. The default local baseline is the corrected 0.2.14. Pass `--baseline` with the image digest printed by `python3 tests/upgrade/baseline.py ''` to match CI (requires authenticated GitHub CLI).

```sh
docker build --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" -t raypage-ci-local:test .
python3 tests/upgrade/run.py raypage-ci-local:test standard combined
```

- `standard`, `lan`, `inbox`, `tunnel`, `combined` and `external` cover the default deployment, direct LAN access alongside HTTPS, an assigned inbox, the tunnel, all three together and a separate PostgreSQL container. No host ports are published. A local client uses the connector's Docker networks without contacting Cloudflare.
- `regression` requires the original 0.2.13 tunnel update to fail before backup and then tests the one-file recovery. `minimum` starts with the 0.1.1 image and its original update script, using the documented manual host bootstrap after the first upgrade.
- Each profile exercises Doctor, account listing, interactive password reset, scheduled backups and restoration into separate empty databases and archives. Both accounts, membership roles and the original PDF bytes are checked. Local test images replace the registry pull with a local lookup. The release rehearsal repeats the combined profile with the multi-platform digest on the Linux runner before tagging it. An ARM64 import smoke check runs under emulation. Retain the pinned 0.1.1, 0.2.13 and corrected 0.2.14 images in GHCR.

If publishing fails after tagging the image, the workflow refuses to replace that tag. Verify the existing image digest, revision, labels and completed test run before manually resuming the metadata upload. Never repoint the tag to a rebuild.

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
- Require `CI / verify`, which combines the initial version-alignment check and the parallel backend, frontend, Docker and upgrade jobs. Inconsistent versions stop CI before dependency installation and builds. Publication also supplies the intended tag to this initial check. CI runs automatically for PRs targeting `main`; manual runs remain available. Direct pushes and merges do not trigger another CI run. Protect `main` from direct pushes and require PR branches to be up to date before merging.
- If a merge queue is introduced later, add its `merge_group` trigger before enabling the queue so it can obtain the required check. The current workflow targets ordinary PR merges.
- Once CI passes for the selected candidate, create the matching tag (for example `v0.2.5`) and release using `CHANGELOG.md`. Never move an already published version tag. Publish container images together with the corresponding public source and retained notices.
- The [release publication workflow](UPDATES.md#publishing-releases) publishes versioned GHCR images and ready metadata after CI passes. The first publication requires making the package public. Merging changes does not publish a release or deploy it; installing an update remains an explicit host command with a mandatory backup.

## Modified deployments

Publish the source corresponding to your changes, update the repository link in `frontend/src/ui.tsx`, and rebuild the image. Update the manifest for added or removed files. Keep local secrets outside distributable source files.

AGPL licensing is documented in [LICENSE](../LICENSE) and [dependency notices](../THIRD_PARTY_NOTICES.md). This procedure is not a certification of every possible redistribution or hosting arrangement.
