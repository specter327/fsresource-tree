# Roadmap

This roadmap records the implementation that exists in the repository and separates it from remaining validation or extension work. A checked item means the capability is implemented; it does not imply that every platform has identical guarantees.

## Phase 1 — Stabilize the foundation

- [x] Keep model-only construction, hierarchy management, traversal, search and serialization independent of implicit filesystem mutations.
- [x] Keep physical file-content read/write/append/overwrite/stream/hash APIs outside the package boundary.
- [x] Keep opaque provider-level filesystem copy as an explicit management operation that does not expose transferred bytes.
- [x] Complete the security review of destructive operations, race-sensitive behavior and partial-failure cleanup (Issue #26 / PR #27; merged to `main`).
- [x] Validate GNU/Linux and Windows through the automated matrix, and validate Termux on a real Android/Termux runtime (CI matrix passed; Termux: 203 passed, 18 skipped).
- [x] Document any platform-specific guarantee that cannot be tested in CI (`docs/security-mutation.md` and provider/architecture documentation).

## Phase 2 — Provider contract and platform selection

- [x] Define the structural `FilesystemProviderProtocol` and immutable `ProviderCapabilities`.
- [x] Validate each requested operation against declared capabilities and the provider's callable method.
- [x] Implement guarded `LinuxProvider`, `TermuxProvider` and `WindowsProvider` specializations.
- [x] Implement `ProviderLoader` runtime detection and integrate it with `resource_from_path()`.
- [x] Keep operating-system identity separate from filesystem-format identification.
- [ ] Add an independent platform backend only when a concrete semantic or native-API difference justifies it.
- [ ] Soporte y compatibilidad para macOS: definir el contrato del proveedor, implementar las adaptaciones nativas necesarias y validar las operaciones y garantías en runners macOS de GitHub Actions antes de declarar soporte.

The Linux and Termux classes currently share POSIX descriptor-relative behavior. Windows uses the shared path-based implementation. These are guarded runtime specializations, not three independently implemented backends.

## Phase 3 — Physical metadata and access observations

- [x] Define immutable `PhysicalProfile` snapshots with UTC observation timestamps.
- [x] Implement provider-backed metadata profiling without reading file contents.
- [x] Make cache updates explicit through `update_cache=True`.
- [x] Distinguish an absent entry from permission and I/O failures.
- [x] Implement `readable()`, `writable()` and `executable()` plus resource methods and aliases.
- [ ] Extend common metadata only where the provider can report it accurately; preserve native details rather than fabricating values.

Access checks describe the current process identity and are advisory point-in-time observations. They are not authorization guarantees for later operations.

## Phase 4 — Explicit filesystem management

- [x] Implement provider-backed `create()`, `exists()` and `delete()`.
- [x] Implement `copy()`, `move()` and `rename()`.
- [x] Preserve resource UIDs for move/rename and allocate fresh identities for copies.
- [x] Keep modeled recursive deletion separate from explicit `purge()` of unmodeled physical descendants.
- [x] Expose instance-level operations on `File` and `Directory`, with provider resolution from the bound root.
- [x] Finish the cross-platform security and partial-failure audit; do not imply transactional behavior where it is not provided (Issue #26 / PR #27).

Directory copy reproduces the modeled subtree only. Call `scan()` first when all physical descendants must be represented in the model. Cross-volume moves are not emulated.

## Phase 5 — Discovery and model operations

- [x] Implement public physical directory discovery through `scan()` and `Directory.scan()`.
- [x] Support recursive or shallow scans, name/callback exclusions and configurable error handling.
- [x] Skip symbolic links, reparse points and unsupported special entries.
- [x] Reuse matching resources and add newly discovered entries without silently pruning stale model children.
- [x] Keep traversal, search and logical path operations in-memory.
- [x] Implement explicit preview-first model reconciliation that detaches stale model resources under caller-selected policies without deleting physical entries (design PR #69; implementation PR #70).

## Phase 6 — Monitoring

- [x] Implement opt-in directory-scoped metadata polling.
- [x] Implement listener registration/removal and immutable `CREATED`, `DELETED`, `MODIFIED` and `MOVED` events.
- [x] Make monitor lifecycle explicit and prevent provider closure while dependent monitors are active.
- [x] Reconcile modeled rename/move and physical file/directory type replacement cases.
- [x] Document polling cost, best-effort semantics and changes that cannot be detected from metadata.
- [ ] Add native OS notification backends only when provider capabilities and maintenance cost justify them.

## Phase 7 — Release engineering and completion

The release tooling and automated distribution gates are implemented. The current `main` commit passed the Ubuntu/Windows CI matrix, including wheel/sdist builds, isolated artifact installation against the pinned generic core, the complete test suite and the end-to-end demonstration. Real Termux validation on Python 3.14 also passed (411 passed, 94 skipped), including both public examples. No release has been prepared or published from the current `0.4.0` source version.

- [x] Keep the version source, dynamic package metadata, release script and distribution verifier in agreement; regression tests enforce the single source of truth.
- [x] Build and inspect both wheel and sdist before creating a Git release tag; CI runs `build` and `twine check` on both artifacts.
- [x] Verify each built artifact in an isolated environment against the pinned minimum supported generic-core dependency.
- [x] Confirm the full CI matrix and end-to-end demonstration pass on the current main commit; real Termux regression and both examples also pass.
- [ ] Prepare and publish a tagged release only after the remaining release-readiness decisions and exact release-candidate checks succeed. This item includes an explicit version bump, final artifact verification, tag, push and PyPI upload; none has been performed.

## Phase 8 — Functional expansion plan

This phase is a proposed expansion backlog, not a statement that these capabilities already exist. It must be approached incrementally, with a documented contract, platform-capability analysis and tests for each feature before implementation. Phase 1 security and platform validation remain prerequisites; this phase must not be used to defer or obscure stabilization work.

### 8.1 — Extended physical metadata

- [x] Implement the first extended `PhysicalProfile` increment: POSIX allocated size (`st_blocks * 512`), metadata-change time (`st_ctime`) and preferred I/O block size (`st_blksize`), with independent provider capability declarations, serialization and tests (`docs/design/extended-physical-metadata.md`).
- [x] Keep POSIX `ctime` distinct from creation/birth time; do not use it as `creation_time`.
- [x] Preserve raw native integer attributes (`st_flags` / `st_file_attributes`) without assigning portable meanings.
- [ ] Evaluate remaining per-entry attributes only under a platform-specific semantic contract: hidden, read-only, system/archive, sparse, compressed and encrypted (`docs/design/extended-physical-metadata-attributes.md`).
- [x] Define tests for first-increment field availability, timestamp semantics, serialization and platform differences; cache behavior remains covered by explicit-cache tests.

### 8.2 — Filesystem and volume profile

- [x] Define an immutable `FilesystemProfile` separate from per-entry `PhysicalProfile` (`docs/design/filesystem-volume-profile.md`).
- [x] Specify directory-scoped volume queries, descriptor confinement, nested mount behavior, Windows limitations, capability semantics and failure behavior.
- [x] Implement `Directory.filesystem_profile()` with provider-backed volume observations.
- [x] Implement Linux/Termux filesystem-type and mount-point discovery by correlating the queried directory descriptor's mount ID with procfs mountinfo; Windows discovery remains deferred.
- [x] Keep operating-system identity separate from filesystem-format identification.
- [x] Define behavior for mount boundaries, permissions, unavailable data and unsupported properties.
- [x] Complete Linux/Windows CI and real Termux validation (PR #31: six CI jobs passed; Termux: 215 passed, 20 skipped).

### 8.3 — Resource model extensions

- [x] Review and define the POSIX `SpecialEntry` model, no-follow classification, provider-scoped identity and independent scan policy (design PR #74; merged).
- [x] Implement one terminal POSIX `SpecialEntry` model with a closed `SpecialEntryKind` for FIFO, socket, character-device and block-device entries; materialization is opt-in through `special_entry_policy`, with skip as default (implementation PR #75).
- [x] Preserve filesystem JSON version-1 output for existing resource trees and emit schema version 2 only when a `SpecialEntry` is present; generic `resourcetree` serialization remains unchanged.
- [x] Include special-entry kinds in physical/model comparison and explicit reconciliation; exclude non-monitorable terminal resources from monitor snapshots without changing polling strategy or event semantics.
- [x] Add POSIX classification, policy, reuse, exclusion, model-round-trip, rendering, query, comparison, reconciliation, monitor-compatibility and JSON-v2 tests.
- [ ] Evaluate explicit representations for mount points and other platform-specific entry types; mount boundaries remain observations rather than resource classes.
- [x] Keep unsupported or unsafe entry types explicit; do not silently coerce them into `File` or `Directory`.

### 8.4 — Discovery results and explicit reconciliation

Design and implementation: `docs/design/discovery-result-accounting.md` (PR #38) and `ScanResult` accounting (PR #38), integrated into `main`.

- [x] Enrich `ScanResult` to distinguish newly discovered resources from reused resources and to report skipped entries and per-entry errors.
- [x] Add examined-entry counts, derive resource-type counts from immutable resource tuples, report elapsed duration and whether the scan completed.
- [x] Preserve the existing additive, non-pruning semantics of `scan()`.
- [x] Define and implement the shallow read-only physical/model comparison contract (`docs/design/read-only-tree-comparison.md`, PR #40).
Design and implementation: `docs/design/explicit-model-reconciliation.md` (PR #69) and `reconcile()` / `Directory.reconcile()` (PR #70), both merged into `main`.

- [x] Implement preview-first, policy-driven model detachment with no physical deletion, fresh comparison before apply, monitor safeguards, mounted-index consistency and structured partial-failure reporting.
- [x] Complete Linux/Windows CI and real Termux validation (PR #70: 7/7 CI jobs passed across Ubuntu/Windows and Python 3.11–3.13, including CAP_CHOWN; Termux/Python 3.14: 372 passed, 92 skipped; focused reconciliation tests: 15 passed).
- [x] Preserve additive, non-pruning scan semantics; ordinary traversal and comparison do not silently remove stale model resources or physical entries.

### 8.5 — Inspection and in-memory queries

Inspection design and implementation: `docs/design/resource-inspection.md` (PR #41) and `inspect_resource()` implementation (PR #42), both merged into `main`. GitHub Actions passed on Ubuntu/Windows with Python 3.11–3.13; maintainer-validated Termux/Python 3.14 suite: 255 passed, 24 skipped, 0 failed, 0 warnings.

- [x] Define the compositional `inspect()` contract for Directory and File resources, including existence, type, metadata and effective-access observations.
- [x] Specify per-observation UTC timestamps and distinct available, unsupported, unavailable and operational-error states.
- [x] Preserve the advisory, point-in-time semantics of access checks; they are not authorization guarantees.
- [x] Implement `Directory.inspect()` and `File.inspect()` with immutable structured results and no implicit cache update (PR #42).
- [x] Keep model-only queries separate from operations that inspect the live filesystem; query execution must not introduce hidden physical mutations.
- [x] Define composable in-memory predicates for resource type, names, extension/format, cached physical size, timestamps, permissions, ownership, native attributes and relative depth (`docs/design/in-memory-resource-queries.md`, PR #43).
- [ ] Expand the existing extension-based `format` classification into a documented, extensible high-level file taxonomy for search and filtering (for example `DOCUMENT`, `VIDEO`, `AUDIO`, `IMAGE`, `ARCHIVE`, `CODE` and `TEXT`). The design and implementation are under review in draft PRs #77 and #78 and are not part of `main` yet. Classification must use only the modeled filename/extension; it must never read file contents, inspect headers, sniff MIME types or claim to verify the actual format. Keep media categories distinct (for example, `.mp4` is video while `.wav` and `.ogg` are audio). Application-supplied registries remain a separate evaluation.
- [x] Define AND/OR composition, three-valued handling of unavailable cached data, validation and deterministic result ordering (PR #43).
- [x] Implement the immutable query API with provider-call isolation and regression tests (`feature/in-memory-resource-queries`). GitHub Actions: 6/6 Ubuntu/Windows jobs passed on Python 3.11–3.13; Termux/Python 3.14: 282 passed, 24 skipped, 0 failed.
- [x] Validate the inspection API on GNU/Linux, Windows and real Termux; complete provider-contract and regression test matrices (PR #42 CI 6/6; Termux: 255 passed, 24 skipped).

### 8.6 — Tree and resource representations

Design proposal: `docs/design/tree-resource-representations.md` (PR #45). Text/Mermaid rendering and bounded traversal are implemented; the video-search example is an additional consumer of the in-memory extension query.

- [x] Implement a configurable, dependency-free text-tree renderer with explicit depth, style, resource-label and filtering semantics (`text_tree()`, PR #46).
- [x] Extend Mermaid rendering with explicit resource-type styling, terminal symbolic-link representation, depth limits, filtering and safe label escaping (`mermaid()`, PR #46).
- [x] Define and implement a versioned filesystem-specific JSON representation without changing generic `resourcetree` serialization (design PR #47, implementation PR #48).
- [ ] Evaluate Graphviz/DOT and standalone HTML; implement only if they provide distinct value and pass their own escaping/security review.
- [x] Keep text, Mermaid and JSON export deterministic and model-only; cached observations are not read or represented as live state.
- [x] Validate the renderer, bounded traversal and query changes in Linux/Windows CI (6/6 jobs; Ubuntu/Python 3.11–3.13: 311 passed, 9 skipped; Windows/Python 3.11–3.13: 276 passed, 44 skipped).
- [x] Validate the renderer/query/example suite on real Termux/Python 3.14 (305 passed, 92 skipped, 27 pytest temporary-directory cleanup warnings; 0 failed).
- [x] Validate the JSON exporter after integration: GitHub Actions passed on Ubuntu/Windows and Python 3.11–3.13; subsequent full Termux/Python 3.14 regression suites passed, including the current 372-pass suite.
### 8.7 — Additional explicit filesystem-management operations

- [x] Implement the initial GNU/Linux-only `set_times()` operation (`docs/set-times.md`): descriptor-bound mutation, UTC integer-nanosecond conversion, mount-scoped filesystem rejection tracking, explicit unsupported behavior and cache invalidation. Android/Termux and Windows remain unsupported; no path-based fallback.
- [x] Define the POSIX-only `set_permissions()` contract (`docs/design/posix-permission-update.md`): one existing modeled File/Directory, replacement rwx bits `0o000..0o777`, no special bits, no symlink following, descriptor-bound exact-object mutation, ACL-mask side effects documented, and Windows ACLs explicitly out of scope.
- [x] Validate GNU/Linux x86_64 `fchmodat2(fd, "", mode, AT_EMPTY_PATH)` using descriptor-bound file/directory, mode-000, symlink and final-name replacement tests (`docs/experiments/fchmodat2-empty-path.md`). Ubuntu CI passed on Python 3.11–3.13; Android/Termux and Windows are excluded.
- [x] Implement GNU/Linux x86_64-only `set_permissions()` (`docs/set-permissions.md`): 64-bit process ABI, `O_PATH|O_NOFOLLOW|O_CLOEXEC` final descriptor, `fstat()` type validation, no path fallback, conservative capability/error caching, and PhysicalProfile cache invalidation. Android/Termux and Windows do not advertise this capability.
- [x] Design numeric POSIX ownership mutation for one existing File/Directory (`docs/design/posix-ownership-update.md`): descriptor-bound UID/GID update, explicit privilege requirements, mount-scoped capability behavior and documented kernel side effects.
- [x] Validate descriptor-bound GNU/Linux `fchownat(AT_EMPTY_PATH)` with file/directory, privilege, symlink and final-name replacement tests (`docs/experiments/fchownat-empty-path.md`); Ubuntu CI passed on Python 3.11–3.13, including effective `CAP_CHOWN` cases.
- [x] Implement GNU/Linux x86_64-only `set_ownership()` (`docs/set-ownership.md`): numeric UID/GID, descriptor-bound `fchownat(AT_EMPTY_PATH)`, per-mount rejection tracking, explicit privilege failures and `PhysicalProfile` invalidation.

### 8.8 — Provider capability evolution

Design contract: `docs/design/provider-capability-evolution.md`. Typed path-anchoring implementation was merged in PR #66. Operation-specific guarantee design: `docs/design/operation-guarantees-copy-move-delete.md` (PR #67) and typed implementation (PR #68, merged).

- [x] Replace the misleading provider-wide `race_resistant` boolean with the typed `PathAnchoring` mechanism (`DESCRIPTOR_RELATIVE` or `VALIDATED_PATH`).
- [x] Keep runtime platform, filesystem format and path-anchoring mechanism as distinct concepts.
- [x] Define the operation-specific guarantee contract for `copy`, `move` and `delete` (`docs/design/operation-guarantees-copy-move-delete.md`, PR #67) and implement typed provider guarantees (PR #68).
- [x] Add immutable typed operation guarantee records to `ProviderCapabilities` and declare local-provider guarantees per operation.
- [x] Complete Linux/Windows CI (7/7 jobs passed) and on-device Termux validation for the operation guarantee records (357 passed, 92 skipped, 27 pytest temporary-directory cleanup warnings, 0 failed).


### 8.9 — High-level, ergonomic public API

Design and initial implementation are integrated in PRs #79 and #80. The audit concluded that the existing provider-bound `Directory`, resource instance methods and typed operation results form the high-level API; a new facade class or universal result wrapper would duplicate existing ownership and semantics. The increment therefore delivered the canonical workflow documentation, runnable example, provider-resolution clarification and end-to-end regression test without changing runtime signatures. GitHub CI passed on the merged main commit; real Termux/Python 3.14 validation: 411 passed, 94 skipped; both public examples completed successfully.

- [x] Define a cohesive, discoverable high-level workflow using the existing filesystem-resource API rather than adding a redundant facade.
- [x] Identify and document the principal workflows and canonical entry points for binding, discovery, traversal, querying, inspection, comparison/reconciliation and explicit management.
- [x] Reuse enriched typed results that preserve resource context, skips, warnings, structured errors, partial failures and unsupported capabilities.
- [x] Keep advanced controls explicit and retain composable lower-level APIs; avoid redundant methods, ambiguous overloads and excessive configuration.
- [x] Define and document naming, typing, return-value, exception and lifecycle conventions, including model-only, physical-observation, model-mutation and physical-mutation boundaries.
- [x] Add a runnable end-to-end workflow example and regression tests for additive discovery, provider-free model operations, inspection cache isolation, read-only comparison and deterministic provider closure.
- [x] Verify that the high-level workflow introduces no hidden filesystem I/O, implicit physical mutation, content access, weakened security guarantees or false cross-platform uniformity.

### Expansion constraints

- The existing polling monitor is retained as implemented. Its behavior, lifecycle, polling strategy and public API are outside this expansion phase and are not to be redesigned as part of this plan.
- Native notification backends and polling enhancements are not included in this plan.
- Existing public APIs and their semantics remain unchanged unless a separately reviewed design explicitly approves a change.
- Each proposed feature must first have a design note defining its public contract, unsupported-platform behavior, failure semantics, security implications and acceptance tests.
- New functionality must preserve the package's separation between the in-memory resource model and physical filesystem state.
- No feature may weaken the security guarantees or non-negotiable constraints documented in this roadmap.

## Non-negotiable constraints

- Never expose direct file-content read/write/append/overwrite/stream/hash APIs.
- Never hide physical mutations behind construction, serialization, traversal or search.
- Never silently substitute an unsupported provider or capability.
- Never represent cached metadata as a guaranteed live filesystem view.
- Never claim a stronger security or race-resistance guarantee than the selected provider actually provides.
- Never force platform/filesystem-specific behavior into a false uniform abstraction.
