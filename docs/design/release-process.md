# Design: Release preparation and distribution verification

**Status:** Tooling implemented; CI distribution gates passed on current `main`; real Termux test/demo validation passed. No release has been prepared or published.  
**Scope:** Phase 7 — release engineering and completion  
**Runtime scope:** Release tooling only; no runtime API changes

## 1. Objective

A release must not create a Git commit or tag until the exact source version, wheel, source distribution, isolated installations and public demonstration have passed validation.

The version has one source of truth: `fsresourcetree.__version__`. `pyproject.toml` must keep its dynamic setuptools version attribute pointed at that declaration. CI and the release script derive the expected version from the source rather than duplicating a literal version.

## 2. Release gates

The release procedure runs these gates in order:

1. Require a clean `main` checkout that is exactly synchronized with `origin/main`; reject an existing local or remote version tag.
2. Update the single package version declaration.
3. Reinstall the local package metadata without resolving or upgrading dependencies, then run the complete test suite.
4. Run the public end-to-end demonstration.
5. Build exactly one wheel and one sdist; run `twine check` on both.
6. Build the minimum supported generic `resourcetree` dependency from the same pinned commit used by CI.
7. Install the generic-core wheel and each filesystem artifact into separate temporary virtual environments; verify installed distribution version, import location and a model serialization smoke test.
8. Only after every gate succeeds, commit the version bump, create the annotated tag, push `main` and the tag, and upload the artifacts to PyPI.

Any failure before the release commit restores the source version file and removes temporary verification environments. A failure after the release commit does not rewrite history or silently remove the commit/tag; the maintainer must inspect and resume the interrupted publication explicitly.

## 3. CI parity

The CI matrix and release script use the same pinned generic-core commit. CI runs the distribution verifier against both artifacts, then installs the wheel, runs the complete test suite and executes the end-to-end demonstration on Ubuntu and Windows with Python 3.11–3.13. The verifier reads the expected version from the repository source, so a future release version bump does not require a parallel workflow edit.

## 4. Constraints

- No release tag or PyPI upload before all validation gates pass.
- No unpinned generic-core source in the release smoke test.
- No dependency upgrade as a side effect of refreshing the local package metadata.
- No runtime dependency or public API changes for release tooling.
- No weakening of the project’s file-content I/O boundary.
- The temporary virtual environments are limited to artifact verification and are removed automatically.
- The release process does not claim that CI alone substitutes for a real Termux regression run; Termux validation remains a separate release-candidate gate.

## 5. Acceptance criteria

- The verifier derives and validates the expected package version from `fsresourcetree/__version__` and checks the `pyproject.toml` dynamic-version mapping.
- The verifier rejects missing, duplicate or unexpected wheel/sdist artifacts.
- Both artifacts install independently with the pinned generic core and import from the isolated environment.
- CI passes on Ubuntu/Windows and Python 3.11–3.13, including the privileged ownership job.
- The release script performs every verification step before committing or tagging.
- The full Termux suite and end-to-end demonstration pass for the release candidate before a maintainer publishes it.
