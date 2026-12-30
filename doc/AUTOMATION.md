# CRADL automation work

Updated: 30 December 2026

## Branch and starting point

- Working branch: `automation`
- Base branch: `main`
- Starting commit: `ad91e571da774383cd6c80713e2676a5aaf06f78`
- The branch was created from the observed `main` head; no existing branch was moved or rewritten.
- Repository guidance check: no `AGENTS.md` exists at the root or anywhere in the recursive tree at the starting commit.
- Documentation reviewed: `README.md`, `doc/PLUGIN.md`, and `.github/workflows/ci.yml`.

## Verified CI baseline

The existing workflow is `.github/workflows/ci.yml`. It runs on every push, pull request, and manual dispatch.

1. **Hosted tests job** (`ubuntu-24.04`, Python 3.12):
   - Installs the Qt, gmsh, and Python dependencies.
   - Runs the ten listed unit/in-process test modules: KiCad parsing, rendering, suggestions, verdicts, strength, calibration, plugin, window, tabs, and packaging.
   - Runs every JSON mutant spec under `test/mutants/`.
   - Builds the KiCad Plugin and Content Manager archive and uploads it as `CRADL-pcm-package`.
2. **Live KiCad job**:
   - Runs against the official `kicad/kicad:9.0` and `kicad/kicad:10.0` images.
   - Builds and installs the package in the expected plugin directory.
   - Runs `test/test_cradl_live.py` against KiCad's real IPC API under an invisible display.
   - Uploads diagnostic screen artifacts only on failure.

The latest observed push run for the starting commit was run **#11** (`52728441238`): all three jobs passed, including both KiCad versions. This is a baseline observation, not a claim about future branch runs.

## Coverage gap to address

`README.md` documents `test/test_cradl_case_access.py` as a real-build test. It generates test models with FreeCAD, invokes `cradl build` through `kicad-cli`, and probes the resulting STEP parts. It is not currently in `.github/workflows/ci.yml`.

The test deliberately prints a skip and exits successfully when either `freecadcmd` or `kicad-cli` is missing. A dedicated CI job must therefore preflight both tools and fail when either prerequisite is absent before invoking the test. Otherwise a green workflow could silently omit this integration coverage.

## Automation workstreams

### 1. CI assurance — first priority

- [ ] Preserve the existing Python test, mutation, package, and KiCad 9/10 jobs.
- [ ] Add a dedicated, reproducible FreeCAD + `kicad-cli` integration job for `test/test_cradl_case_access.py`.
- [ ] Pin or otherwise explicitly record the FreeCAD version/source used by that job; do not rely on an unverified system package.
- [ ] Make missing integration prerequisites a hard failure in CI rather than accepting the test's local skip behavior.
- [ ] Keep the live KiCad 9/10 package-install test distinct from the FreeCAD geometry integration test, since they validate different boundaries.
- [ ] Verify the resulting GitHub Actions run and inspect job logs, not just the workflow file.

### 2. Repeatable package publication — second priority

The package builder already supports `--version`, `--status`, and `--url`. CI currently builds the default `0.1.0` / `testing` package as an artifact; the workflow does not yet publish a tagged release.

- [ ] Define and document the tag-to-package version convention before enabling publication.
- [ ] Add a tag-triggered workflow that builds the package with the tag-derived version and an accurate GitHub Release asset URL.
- [ ] Publish the matching `packages.json` repository feed alongside the archive.
- [ ] Keep release write permissions limited to the release-publishing job; ordinary test jobs should remain read-only.
- [ ] Verify the archive checksum, size, installed size, and package metadata against the generated artifact before publishing.

### 3. Platform expansion — later

The current workflow validates Linux runners and KiCad 9/10 containers. The plugin plan explicitly records macOS and Windows as not yet tried; the current PCM metadata advertises Linux. Do not add a nominal cross-platform matrix until dependencies, KiCad packaging, and supported platform metadata are validated for each target.

## Working rules

- Keep this branch based on `main`; do not rewrite or delete unrelated branches.
- Preserve existing CI coverage while adding integration or release automation.
- Prefer deterministic, pinned tools and explicit preflight checks over silent skips.
- Do not publish a release or change the package's stable/testing status without an explicit, validated tag/release workflow.
- Update this document with each completed step, exact commit, CI run, and remaining blocker.
