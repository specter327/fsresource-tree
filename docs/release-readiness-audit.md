# Release-readiness audit

**Audit target:** `main` at `eafa7135618e1b1cfbf3f5b32d5f30109f4896d0`  
**Audit date:** 2026-12-10  
**Scope:** roadmap accuracy, public API and documentation consistency, package metadata, platform/test claims, distribution tooling, GitHub workflow hygiene.

## Executive result

The functional implementation is mature and the current main commit is validated, but the repository is **not ready for a first stable publication** until the licensing decision and release-candidate preparation are completed. No runtime defect was identified by this documentation/package/release audit. This is not a substitute for a source-level security review of every provider operation.

## Verified baseline

- Termux / Python 3.14: `411 passed, 94 skipped`; 27 non-failing pytest temporary-directory cleanup warnings (`Errno 39`).
- `examples/high_level_workflow.py ./examples/`: completed; discovery, model query and read-only comparison succeeded.
- `examples/complete_demo.py`: all 10 public API steps completed.
- Git working tree reported clean on `main...origin/main`.
- GitHub Actions push run #719 for the audited main commit completed successfully. The workflow tests Ubuntu and Windows with Python 3.11–3.13, includes the privileged `CAP_CHOWN` job, builds wheel and sdist, checks distributions, installs each artifact in isolation with the pinned generic core, runs the full suite and runs the complete demo.
- Package version source is `fsresourcetree.__version__ == "0.4.0"`; `pyproject.toml` uses setuptools dynamic versioning from that declaration.
- Runtime compatibility targets documented by the project are GNU/Linux, Termux and Windows. Linux/Windows are in CI; Termux is manually validated. Python 3.14 is validated on Termux but is not in the current CI matrix. macOS is explicitly not a compatibility commitment.
- The package declares `requires-python = ">=3.11"` and `resourcetree>=0.5.0`. CI and release tooling test against the pinned generic-core commit `d892a6c6d3f474e0dcf338211edfae65bd5f57a0`.
- Public exports and key subpackage imports have dedicated packaging tests. The distribution verifier checks the version source, wheel/sdist cardinality, isolated imports and a model serialization smoke test.
- No GitHub Release exists for the current source version. The repository has historical tags through `v0.1.12`; current `0.4.0` has not been tagged or published by the release procedure.

## Findings and dispositions

### 1. Blocking: license is not declared

The repository root has no `LICENSE` file, and `pyproject.toml` does not declare license metadata. A public repository is not itself a license grant. The maintainer must select the intended license and confirm the rights/conditions before adding a license file and SPDX metadata. **Do not infer or generate a license without that decision.**

### 2. Package metadata should be completed before publication

`pyproject.toml` currently contains the package name, description, README, Python requirement, runtime dependency, dynamic version source, package discovery and build backend. It does not declare project URLs, maintainer/author metadata, classifiers or a license expression. License is blocking; URLs and classifiers are publication-quality improvements and should be added with verified values.

### 3. Distribution verification tooling is implemented, but release execution remains pending

The release script and verifier are present, and the current CI workflow builds/checks both artifacts and installs them in isolated environments. The script itself has not been executed as a release: no version bump, release commit, annotated tag, push of a release tag or PyPI upload was performed. A release candidate must additionally pass the exact Termux validation and artifact checks before publication. The script performs irreversible Git/PyPI actions after its gates; do not invoke it until the release version, license and publication intent are explicitly approved.

### 4. Documentation inconsistencies corrected in this audit branch

- Marked additive, non-pruning scan semantics as implemented.
- Replaced the obsolete Phase 8.4 statement that discovery accounting was documentation-only.
- Updated Phase 8.9 to record the completed high-level workflow design/implementation increment in PRs #79/#80.
- Clarified that the extension taxonomy in PRs #77/#78 is still draft and is not part of `main`; the roadmap item remains pending.
- Updated the high-level API design status from proposed to accepted/implemented.
- Updated the release-process design status to distinguish implemented tooling from an unpublished release.
- Corrected the README's filesystem JSON description: schema v1 remains for trees without `SpecialEntry`; schema v2 is emitted when a `SpecialEntry` is present.

### 5. Platform and compatibility claims

The README and provider documentation correctly identify GNU/Linux, Termux and Windows as compatibility targets and state that macOS is not currently supported. The CI matrix covers Ubuntu/Windows and Python 3.11–3.13; real Termux/Python 3.14 validation is separate. Unsupported capabilities and platform-specific skips must remain explicit; the 94 Termux skips are not evidence of those skipped contracts passing on Android.

### 6. GitHub pull-request hygiene

The following PRs were still open at audit time. No PR was closed or retargeted as part of this audit.

| PR | Topic | Audit disposition |
|---|---|---|
| #77 / #78 | Extension taxonomy design and implementation | Active draft work; keep open until reviewed and intentionally integrated or abandoned. Not in current `main`. |
| #65 | Provider capability evolution design | Review against merged PRs #66–#68; likely superseded, but do not close without checking its remaining unique content. |
| #63 | Descriptor-bound ownership implementation | Review against merged implementation PR #64 and current main; likely superseded. |
| #52 / #51 | `utimensat(AT_EMPTY_PATH)` experiment and `set_times` design | Review against merged implementation PR #53; likely historical/superseded. |
| #50 | Explicit filesystem metadata and link operations documentation | Inspect for unique unresolved design decisions before disposition. |
| #49 | Graphviz and standalone HTML evaluation | Optional renderer evaluation; retain only if still an intended near-term decision. |
| #43 | In-memory query design | Compare with merged implementation PR #44 and current documentation; likely superseded. |
| #37 | Earlier Windows reparse-point implementation | Superseded by merged PR #73; verify branch-only content before closing. |
| #34 | Mount-boundary scan implementation | Compare with merged PRs #35/#36 and current main; likely superseded. |

These are repository hygiene candidates, not blockers to the runtime package. Close/retarget actions require an explicit disposition; this audit intentionally does not perform them.

## Release checklist still requiring maintainer decisions

- [ ] Select and approve the project license; add the corresponding `LICENSE` file and SPDX metadata.
- [ ] Add verified project URLs and appropriate PyPI classifiers/maintainer metadata.
- [ ] Decide whether the draft taxonomy PRs #77/#78 belong in the first release; if yes, review, validate and integrate them before freezing the release candidate.
- [ ] Decide which historical open PRs to close, retarget or preserve after inspecting unique branch content.
- [ ] Choose the release version and confirm PyPI credentials/account readiness.
- [ ] On the exact release-candidate commit, rerun Termux tests and both examples; build/check wheel and sdist and verify both in isolated environments against the pinned core.
- [ ] Only after approval, execute the release script, verify the pushed tag and published artifacts, and create GitHub release notes.

## Explicit non-goals for this closeout

- Do not add content-reading/writing APIs.
- Do not redesign polling or alter its lifecycle/event semantics.
- Do not claim macOS support without an explicit design and test matrix.
- Do not add Graphviz/HTML renderers or broader metadata attributes merely to empty the optional expansion backlog.
- Do not close historical PRs automatically.
- Do not publish or tag a release as part of this audit.
