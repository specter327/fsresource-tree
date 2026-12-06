# Roadmap

This roadmap records the implementation that exists in the repository and separates it from remaining validation or extension work. A checked item means the capability is implemented; it does not imply that every platform has identical guarantees.

## Phase 1 — Stabilize the foundation

- [x] Keep model-only construction, hierarchy management, traversal, search and serialization independent of implicit filesystem mutations.
- [x] Keep physical file-content read/write/append/overwrite/stream/hash APIs outside the package boundary.
- [x] Keep opaque provider-level filesystem copy as an explicit management operation that does not expose transferred bytes.
- [x] Complete the security review of destructive operations, race-sensitive behavior and partial-failure cleanup (Issue [#26](https://github.com/specter327/fsresource-tree/issues/26), resolved by [PR #27](https://github.com/specter327/fsresource-tree/pull/27)).
- [x] Validate GNU/Linux and Windows through the automated matrix, and validate Termux on a real Android/Termux runtime (Actions [run #340](https://github.com/specter327/fsresource-tree/actions/runs/47694040840); Termux: 203 passed, 18 skipped).
- [x] Document platform-specific guarantees that cannot be tested in CI in `docs/security-mutation.md` and `docs/architecture.md`.

## Phase 2 — Provider contract and platform selection

- [x] Define the structural `FilesystemProviderProtocol` and immutable `ProviderCapabilities`.
- [x] Validate each requested operation against declared capabilities and the provider's callable method.
- [x] Implement guarded `LinuxProvider`, `TermuxProvider` and `WindowsProvider` specializations.
- [x] Implement `ProviderLoader` runtime detection and integrate it with `resource_from_path()`.
- [x] Keep operating-system identity separate from filesystem-format identification.
- [ ] Add an independent platform backend only when a concrete semantic or native-API difference justifies it.
- [ ] Add macOS only after an explicit support decision and platform test coverage.

The Linux and Termux classes currently share POSIX descriptor-relative behavior. Windows uses the shared path-based implementation. These are guarded runtime specializations, not three independently implemented backends.

## Phase 3 — Physical metadata and access observations

- [x] Define immutable `PhysicalProfile` snapshots with UTC observation timestamps.
- [x] Implement provider-backed metadata profiling without reading file contents.
- [x] Make cache updates explicit through `update_cache=True`.
- [x] Distinguish an absent entry from permission and I/O failures.
- [x] Implement `readable()`, `writable()` and `executable()` plus resource methods and aliases.
- [x] Extend common metadata only where the provider can report it accurately; preserve native details rather than fabricating portability (Phase 8.1).

Access checks describe the current process identity and are advisory point-in-time observations. They are not authorization guarantees for later operations.

## Phase 4 — Explicit filesystem management

- [x] Implement provider-backed `create()`, `exists()` and `delete()`.
- [x] Implement `copy()`, `move()` and `rename()`.
- [x] Preserve resource UIDs for move/rename and allocate fresh identities for copies.
- [x] Keep modeled recursive deletion separate from explicit `purge()` of unmodeled physical descendants.
- [x] Expose instance-level operations on `File` and `Directory`, with provider resolution from the bound root.
- [x] Finish the cross-platform security and partial-failure audit; document non-transactional behavior and platform-specific limitations (Issue [#26](https://github.com/specter327/fsresource-tree/issues/26)).

Directory copy reproduces the modeled subtree only. Call `scan()` first when all physical descendants must be represented in the model. Cross-volume moves are not emulated.

## Phase 5 — Discovery and model operations

- [x] Implement public physical directory discovery through `scan()` and `Directory.scan()`.
- [x] Support recursive or shallow scans, name/callback exclusions and configurable error handling.
- [x] Skip symbolic links, reparse points and unsupported special entries.
- [x] Reuse matching resources and add newly discovered entries without silently pruning stale model children.
- [x] Keep traversal, search and logical path operations in-memory.
- [ ] Consider an explicit reconciliation/pruning operation only with separately documented destructive semantics.

## Phase 6 — Monitoring

- [x] Implement opt-in directory-scoped metadata polling.
- [x] Implement listener registration/removal and immutable `CREATED`, `DELETED`, `MODIFIED` and `MOVED` events.
- [x] Make monitor lifecycle explicit and prevent provider closure while dependent monitors are active.
- [x] Reconcile modeled rename/move and physical file/directory type replacement cases.
- [x] Document polling cost, best-effort semantics and changes that cannot be detected from metadata.
- [ ] Add native OS notification backends only when provider capabilities and maintenance cost justify them.

## Phase 7 — Release engineering and completion

- [ ] Keep the version source, package metadata, release script and distribution verification in agreement.
- [ ] Build and inspect both wheel and sdist before creating a Git release tag.
- [ ] Verify each built artifact in an isolated environment against the supported generic-core dependency.
- [ ] Confirm the full CI matrix and end-to-end demonstration pass for the release candidate.
- [ ] Publish a tagged release only after the checks above succeed.


## Phase 8 — Functional expansion plan

This phase is a proposed expansion backlog, not a statement that these capabilities already exist. It must be approached incrementally, with a documented contract, platform-capability analysis and tests for each feature before implementation. Phase 1 security and platform validation remain prerequisites; this phase must not be used to defer or obscure stabilization work.

### 8.1 — Extended physical metadata

- [x] Define the initial contract, platform semantics, failure behavior and acceptance tests in [`docs/design/physical-metadata.md`](design/physical-metadata.md).
- [x] Review and extend `PhysicalProfile` with additional metadata only when it has a precise, platform-correct meaning.
- [x] Evaluate allocated size, block size/count, metadata-change time, birth/creation time, hidden/read-only/system/archive attributes, sparse/compressed/encrypted flags and native attributes.
- [x] Distinguish POSIX metadata-change time (`ctime`) from birth/creation time; never expose `ctime` as creation time.
- [x] Preserve native metadata where a portable interpretation is not reliable; represent unsupported or unavailable fields explicitly rather than fabricating values.
- [x] Define tests for field availability, timestamp semantics, cache behavior and platform differences.
- [ ] Complete the automated GNU/Linux/Windows matrix and real-device Termux validation for the extended metadata fields.

### 8.2 — Filesystem and volume profile

- [ ] Design an immutable `FilesystemProfile` separate from per-entry `PhysicalProfile`.
- [ ] Evaluate filesystem type/format, mount point, total capacity, available/free space, block size and relevant volume attributes.
- [ ] Keep operating-system identity separate from filesystem-format identity.
- [ ] Define behavior for mount boundaries, removable volumes, permissions, unavailable data and filesystems that do not expose a requested property.
- [ ] Expose volume-level information only through explicit provider capabilities and test it on each supported runtime.

### 8.3 — Resource model extensions

- [ ] Evaluate explicit representations for hard links, named pipes, device entries, mount points and other relevant filesystem entry types.
- [ ] Define hard-link identity and shared physical-object semantics before introducing a resource class; do not model multiple names for one inode as independent physical objects without representing that relationship.
- [ ] Distinguish symbolic links, Windows reparse points and mount points without silently following targets.
- [ ] Keep unsupported or unsafe entry types explicit; do not silently coerce them into `File` or `Directory`.
- [ ] Add platform-specific contract and identity tests before enabling each type.

### 8.4 — Discovery results and explicit reconciliation

- [ ] Enrich `ScanResult` to distinguish newly discovered resources from reused resources and to report skipped entries and per-entry errors.
- [ ] Evaluate examined-entry counts, counts by resource type, elapsed duration and whether the scan completed.
- [ ] Preserve the existing additive, non-pruning semantics of `scan()`.
- [ ] Design a separate comparison operation that reports differences between the physical tree and the in-memory model without applying them.
- [ ] Design any reconciliation/pruning operation as an explicit policy-driven mutation, with a preview/report mode, clearly documented deletion and detachment semantics, and tests for partial failure.
- [ ] Never make scanning, comparison or ordinary traversal silently remove stale model resources or physical entries.

### 8.5 — Inspection and in-memory queries

- [ ] Evaluate a compositional `inspect()` API for obtaining a resource's current existence, type, metadata profile and access observations in one structured result.
- [ ] Preserve explicit observation timestamps and distinguish unavailable data, unsupported capabilities and operational errors.
- [ ] Keep access checks advisory and point-in-time; they must not be presented as authorization guarantees.
- [ ] Extend in-memory search/filtering with explicit predicates for extension/format, size ranges, timestamps, permissions, ownership, native attributes, depth and name patterns.
- [ ] Define AND/OR composition and validation for query predicates.
- [ ] Keep model-only queries separate from operations that inspect the live filesystem; query execution must not introduce hidden physical mutations.

### 8.6 — Tree and resource representations

- [ ] Evaluate a configurable text-tree renderer.
- [ ] Extend Mermaid rendering with explicit resource-type styling, symbolic-link representation, depth limits, filtering and safe label escaping.
- [ ] Evaluate Graphviz/DOT and standalone HTML representations where they provide distinct value.
- [ ] Define an enriched filesystem-specific JSON representation for filesystem metadata and relationships while preserving the generic `resourcetree` serialization contract.
- [ ] Make rendering options explicit and deterministic; renderers must not trigger filesystem operations or imply cached observations are live state.

### 8.7 — Additional explicit filesystem-management operations

- [ ] Evaluate metadata operations such as `touch()`, permission changes, ownership changes and native-attribute updates.
- [ ] Evaluate explicit symbolic-link and hard-link creation, with target validation and no-follow defaults.
- [ ] Evaluate filesystem/volume queries such as same-file identity and filesystem statistics.
- [ ] Keep operations provider-backed, capability-checked and explicit about side effects, partial failure and platform-specific semantics.
- [ ] Do not equate POSIX mode bits with Windows ACLs; introduce separate contracts where semantics differ.
- [ ] Do not add physical file-content read/write/append/overwrite/stream/hash APIs. Opaque provider-level copy remains the only permitted content-transfer operation.

### 8.8 — Provider capability evolution

- [ ] Revisit `ProviderCapabilities` as new metadata, volume, resource-type and management features are proposed.
- [ ] Prefer coherent, extensible capability groups over an unstructured collection of boolean flags.
- [ ] Describe guarantees and limitations at the operation/feature level, including atomicity, identity guarantees and native metadata availability.
- [ ] Keep runtime platform, filesystem format and individual capability support as distinct concepts.
- [ ] Require every new capability to have provider contract tests and platform-specific validation.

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
