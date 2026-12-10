# Design: provider capability evolution

**Status:** Approved direction; implementation in progress in `feature/provider-path-anchoring-contract`  
**Scope:** Phase 8.8 — evolve provider capability reporting  
**Base:** current `main` after the versioned filesystem JSON exporter  
**Related:** `docs/providers.md`, `docs/architecture.md`, `fsresourcetree/providers/contract.py`, `fsresourcetree/providers/local.py`

## 1. Problem statement

The provider contract has grown from a small operation set into several independent capability dimensions:

- runtime platform identity and a provider-known filesystem format;
- supported operation names;
- per-entry metadata fields;
- volume/filesystem profile fields;
- a provider-wide `race_resistant` flag.

The existing separation between `metadata_fields` and `filesystem_fields` is useful and must remain conceptually explicit. However, the current snapshot does not fully express the guarantees behind each operation. In particular, `race_resistant` is too coarse to describe differences between descriptor-bound POSIX operations and Windows path-based operations, and a set of operation names does not communicate atomicity, no-follow behavior, identity binding, or partial-failure semantics.

The goal is not to add more flags indiscriminately. It is to define a stable vocabulary for the capability information that callers need, without turning scanner policy or model-layer behavior into provider capabilities.

## 1.1 Initial design review findings

Review against the current provider implementation and architecture documentation identified three scope corrections:

1. `race_resistant` currently means that the configured provider uses descriptor-relative POSIX operations. It does **not** mean that all operations are race-free or that hostile concurrent renames of traversed directories are prevented. The current documentation explicitly limits that security claim. A replacement must describe the actual mechanism and threat boundary, not preserve the stronger-sounding name as a guarantee.
2. Resource-entry classification is primarily scanner policy and native-entry handling, not a provider capability group in the current architecture. Symbolic-link policy, reparse-point rejection and special-entry skipping are scanner semantics. They should remain documented and tested there unless a concrete provider-dependent classification difference requires an explicit capability.
3. Cache effects are owned across provider and model/service layers. They should not be part of the first operation-guarantee vocabulary unless a specific provider operation demonstrably owns and exposes a cache contract.

The first implementation increment should therefore focus on runtime identity, supported operations with narrowly scoped guarantees, per-entry metadata fields and volume-observation fields. It must not add a speculative entry-classification registry.

## 2. Design goals

1. Describe the configured provider instance, not merely the operating system.
2. Keep runtime platform, filesystem format, and observed mount/filesystem identity distinct.
3. Group capabilities by the kind of claim they make.
4. Express operation-specific guarantees without inferring them from platform names.
5. Distinguish an unsupported feature from an available operation whose individual observation may be unavailable.
6. Keep capability data immutable, deterministic and safe to inspect without causing filesystem mutations.
7. Preserve structural provider implementations: a provider need only implement operations it advertises.
8. Make unsupported behavior explicit; never silently substitute a weaker implementation.
9. Provide a migration path that does not silently change existing public semantics.

## 3. Current contract inventory

The current public `ProviderCapabilities` contains:

| Current field | Existing meaning | Design concern |
|---|---|---|
| `platform` | Runtime identifier such as `linux`, `termux` or `win32` | Must not be interpreted as filesystem format or feature support |
| `filesystem` | Provider-known filesystem format, otherwise `None` | Root-level knowledge must not be confused with per-directory mount observations |
| `race_resistant` | Whether the configured provider uses its descriptor-relative safety mode | Too coarse to characterize individual operations or Windows path-based limitations |
| `operations` | Names of supported provider operations | Does not encode operation-specific guarantees |
| `metadata_fields` | Per-entry metadata fields actually exposed | Must remain separate from volume fields |
| `filesystem_fields` | Volume profile fields actually exposed | Must not imply that every query will return a value |

The existing `operations`, `metadata_fields` and `filesystem_fields` sets are not inherently problematic. They already form useful capability groups. The primary gap is the absence of structured operation guarantees. Resource-entry classification is intentionally excluded from the first capability-model increment because the current scanner already owns that policy.

## 4. Proposed capability groups

The capability model should be organized into the following conceptual groups. This section defines semantics, not a required final Python class layout.

### 4.1 Runtime identity

- Runtime platform identifies the execution environment selected by the provider loader.
- Filesystem format is populated only when the provider can identify the configured root's format reliably.
- Neither field may be inferred from the other.
- Directory-scoped mount identity and filesystem type remain observations on `FilesystemProfile`, not provider-wide identity claims.

### 4.2 Operations

The operation group answers: **which provider operations may be invoked?**

An operation is advertised only if the provider has both declared support and a callable implementation. The existing explicit check in `require_provider_operation()` remains mandatory.

Operation names alone are not a complete safety contract. Each advertised operation should optionally have a typed guarantee record describing only properties that are meaningful for that operation.

The initial guarantee vocabulary should be deliberately narrow:

- **Path anchoring/confinement mechanism:** descriptor-relative operations anchored to the configured root, validated path-based operations, or unsupported. This must describe the actual mechanism, not imply complete protection against hostile concurrent mutation.
- **Final-entry handling:** no-follow, explicit follow, or not applicable.
- **Object identity:** operation uses a pinned object identity, revalidates the path/object before mutation, or has no stable identity guarantee.
- **Atomicity:** atomic operation, non-atomic operation, or not applicable. Do not use the word atomic for a multi-step sequence unless the provider actually guarantees it.
- **Partial effects:** whether an operation can make partial progress before failing.

Do not add generic cache-effect claims in this increment. Cache invalidation and refresh semantics belong to the layer that owns the relevant cache.

A provider must not receive a stronger guarantee merely because its runtime platform is Linux, Termux or Windows. Guarantees are attached to the actual configured implementation and operation. Omit dimensions that do not apply to a particular operation.

Do not require every operation to define every guarantee dimension. Omit dimensions that do not apply rather than inventing a default.

### 4.3 Entry metadata

The entry-metadata group answers: **which physical fields can this provider attempt to observe for one entry?**

It retains the semantics of `metadata_fields`. Field availability means the provider has a supported source for attempting the observation. It does not guarantee that a particular query succeeds or returns a non-`None` value.

Permission errors, missing entries, unsupported native attributes and runtime races retain their existing explicit behavior. Cached `PhysicalProfile` values remain point-in-time observations and are never upgraded into live guarantees.

### 4.4 Filesystem and volume observations

The volume group answers: **which fields can this provider attempt to observe for a queried directory's containing filesystem?**

It retains the semantics of `filesystem_fields`. A supported field may be unavailable for one query because of permissions, namespace changes, procfs restrictions, detached mounts or missing native records.

Volume observations remain directory-scoped. They must not be collapsed into the provider's configured-root filesystem identifier.

### 4.5 Scanner classification is not a provider capability group

The current architecture assigns physical-entry classification and materialization policy to the scanner. Keep those semantics there:

- symbolic links remain terminal and are not followed;
- Windows reparse points are rejected or skipped according to the existing explicit scan policy;
- mount boundaries remain observations on directory entries and do not become symbolic links;
- FIFOs, sockets and device nodes must not be opened during discovery;
- unsupported special entries remain explicitly skipped.

Do not add a resource-entry capability group unless a concrete provider-dependent difference is identified that cannot be represented by the existing operation contract. New resource subclasses still require their own design, safety contract and tests.

## 5. Proposed Python shape

The preferred direction is a small number of immutable, typed capability records rather than a growing collection of unrelated boolean fields.

A candidate conceptual shape is:

- `ProviderCapabilities`: runtime identity plus grouped operation, entry-metadata and volume-observation capabilities.
- `OperationGuarantees`: optional per-operation guarantee dimensions from section 4.2.
- A closed set of string enums or equivalent validated literals for guarantee values; no arbitrary free-form strings for security claims.
- Immutable mappings/sets, defensively copied during construction.

This design does **not** authorize replacing the current public constructor or changing the types of its existing fields. The implementation proposal must separately decide whether the typed groups are introduced additively or through an explicitly versioned public API change. It must not add a compatibility shim without a demonstrated need, and it must not silently break existing structural providers.

Avoid a generic nested dictionary: it would merely move unvalidated strings and booleans into another container. Avoid a capability registry, plugin framework, negotiation protocol or runtime schema engine; the current library does not need those abstractions.

## 6. Capability truth and observation timing

Capability reporting must follow these rules:

1. A capability describes what the configured provider can attempt on the current runtime and configured root.
2. A capability is not a guarantee that a particular observation will succeed.
3. Runtime probing may be used only when it is safe, bounded, read-only and does not mutate the filesystem.
4. Do not make repeated expensive probes merely because a caller reads the immutable capability snapshot.
5. If support is mount-scoped or entry-scoped, the capability may advertise the operation while the operation itself reports a precise unsupported result for the selected mount or entry.
6. Unsupported-property values remain absent/unsupported; never infer them from the platform, filename, path prefix or unrelated metadata.
7. Capability declarations must not be based on tests being skipped. A skipped native test is not evidence of support.

The current provider computes some volume capabilities by probing the configured root descriptor. Any redesign must preserve the distinction between root-level capability availability and per-directory observation results, and must explicitly document the timing and cost of any probe. The current descriptor-relative mode is not equivalent to an unconditional race-resistance guarantee: hostile concurrent renames of traversed directories remain outside the documented threat model.

## 7. Compatibility and migration constraints

- Keep `FilesystemProviderProtocol` structural and minimal.
- Do not require a provider to implement unrelated operations.
- Keep `require_provider_operation()` validating both declaration and callable implementation.
- Do not infer capabilities from `platform` alone.
- Do not change the behavior of existing operations as part of capability-model refactoring.
- Do not weaken provider-root confinement or no-follow handling. Document the actual path-anchoring mechanism and its threat boundary without overclaiming race resistance.
- Do not change `PhysicalProfile` or `FilesystemProfile` serialization as a side effect.
- Do not change scan additive semantics, resource hierarchy behavior or polling.
- Do not add direct file-content read/write/append/overwrite/stream/hash APIs.
- Do not add filesystem mutations, provider calls or metadata refresh to capability inspection unless a separate reviewed design explicitly permits a safe probe.

The first implementation increment is limited to the capability contract and provider declarations. It does not implement new filesystem features.

The current `race_resistant` name is a compatibility concern: its implementation reports descriptor-relative mode, while the documented threat model explicitly excludes hostile concurrent renames of traversed directories. The design must decide whether to retain it as a deprecated compatibility field, replace it through an explicit public API version change, or introduce a more accurate mechanism field while preserving its current meaning. It must not silently redefine the boolean.

## 8. Acceptance criteria

A future implementation PR must include tests proving:

1. Capability records and all nested collections are immutable and defensively copied.
2. Unknown guarantee values and malformed capability declarations are rejected explicitly.
3. A structural provider can advertise one operation without implementing unrelated operations.
4. An advertised operation without a callable method fails explicitly.
5. An unadvertised operation is rejected before invocation.
6. Operation guarantees are scoped to the exact operation and do not leak to other operations.
7. Runtime platform, configured filesystem format and directory-scoped mount observations remain distinct.
8. Entry metadata and volume fields remain independent groups.
9. A supported observation field may still be unavailable for an individual query without falsifying the provider capability.
10. Existing scanner tests continue to prove that symbolic links/reparse points are not followed and unsupported special entries are not coerced into File or Directory.
11. Capability inspection does not mutate the filesystem, scan descendants, read file contents or refresh resource caches.
12. Existing Linux, Windows and Termux provider behavior and all existing public operation semantics remain unchanged.
13. The complete CI matrix and real Termux suite pass.

## 9. Implementation sequence

1. Review this contract against every current provider capability declaration and every consumer of `ProviderCapabilities`.
2. [x] Replace `race_resistant` with the typed `PathAnchoring` field; do not retain a misleading compatibility alias.
3. [x] Add isolated contract tests for typed values and provider reporting before changing declarations.
4. [ ] Design and add operation-specific guarantees as a separate increment; preserve the existing entry-metadata and volume-observation groups.
5. Update provider and architecture documentation with precise guarantees and unsupported cases.
6. Run the full Ubuntu/Windows Python matrix and the real Termux suite.
7. Only after review and validation, mark Phase 8.8 complete.

## 10. Explicit non-goals

- No new provider backend or platform support.
- No macOS support decision.
- No new filesystem operation, metadata field or resource subclass.
- No filesystem-format detection beyond existing reliable observations.
- No native notification backend or polling change.
- No reconciliation/pruning behavior.
- No weakening of the current security model.
- No change to generic `resourcetree` serialization.
