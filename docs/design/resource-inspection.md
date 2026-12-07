# Design: Compositional resource inspection

**Status:** Implemented in PR #42; CI and real Termux validation pending.  
**Scope:** Phase 8.5 — one structured, read-only inspection of a modeled filesystem resource  
**Dependencies:** PR #40 (read-only physical/model comparison)  
**Related:** `docs/design/physical-metadata.md`, `docs/design/filesystem-volume-profile.md`, `docs/design/read-only-tree-comparison.md`, `docs/architecture.md`

## 1. Problem

The package exposes physical observations through separate operations: `exists()`, `profile()`, `readable()`, `writable()` and `executable()`. A caller that needs a diagnostic view must orchestrate them, decide how to represent unsupported capabilities and partial failures, and retain the timestamp and meaning of each observation.

A compositional inspection operation should provide a single immutable report while preserving the fact that these values are separate point-in-time observations. It must not imply an atomic filesystem snapshot or turn advisory access checks into authorization decisions.

## 2. Goals

- Inspect one already-modeled filesystem resource without scanning or traversing its parent or descendants.
- Report the modeled resource type and its current physical existence.
- Include the physical metadata profile where the provider supports it.
- Include effective read, write and execute/search access observations where meaningful and supported.
- Give each independently obtained observation its own timestamp.
- Distinguish a negative observation (for example, exists=false or readable=false) from unavailable data, unsupported capability and an operational error.
- Preserve the original resource object and never update its metadata cache implicitly.
- Use the resource's bound provider by default, with explicit provider injection available only where consistent with existing operation conventions.
- Keep the API read-only and provider-confined.

## 3. Non-goals

- No directory scan, tree traversal, discovery, reconciliation or physical/model comparison.
- No content access, content hashing or file-content inspection.
- No cache update unless a later, separately reviewed API explicitly adds one; the initial operation always uses `update_cache=False`.
- No atomic snapshot or guarantee that observations describe the same filesystem instant.
- No permission mutation, authorization decision or prediction that a later operation will succeed.
- No target resolution or following of symbolic links/reparse points.
- No new native metadata acquisition solely to populate a richer report.
- No changes to polling strategy, monitor lifecycle, event semantics or public monitor API.

## 4. Initial resource scope

The first increment accepts modeled `Directory` and `File` resources only.

A `SymbolicLink` is intentionally excluded. The current profile and access contracts are defined for regular files and directories; applying them to a link risks silently following its target or conflating link metadata with target metadata. A later link-inspection design must define no-follow identity, link-target text handling, dangling-link existence and platform-specific reparse semantics before adding it.

The resource must be attached to a provider-bound tree and remain within that provider's configured root. An unbound resource raises the existing provider-configuration error. A resource outside the provider root or an unsupported provider operation fails explicitly; there is no path-based fallback.

## 5. Public API proposal

Add an operations-layer function and resource façade:

```python
inspect_resource(
    resource: Directory | File,
) -> ResourceInspection
```

Expose it as `resource.inspect()` on `Directory` and `File`. The public name `inspect_resource` avoids shadowing Python's built-in `inspect` module at module level; the resource method remains `inspect()`.

The operation resolves the provider from the resource's bound root. It does not accept an alternate provider in the initial public API: inspection should not allow a caller to accidentally inspect the same logical resource against a different root/provider context. If implementation conventions require explicit provider injection for standalone operations, it must validate that the resource is bound to that exact provider.

## 6. Result model

Return a frozen, slotted `ResourceInspection` containing:

- `resource`: the exact inspected `Directory` or `File` object;
- `resource_type`: stable model type discriminator (`"directory"` or `"file"`), not inferred from the path;
- `existence`: an `Observation[bool]`;
- `physical_profile`: an `Observation[PhysicalProfile]`;
- `readable`, `writable`, `executable`: each an `Observation[bool]`.

The generic immutable `Observation[T]` has:

- `status`: one of `"available"`, `"unsupported"`, `"unavailable"` or `"error"`;
- `value`: the observed value only when status is `"available"`, otherwise `None`;
- `observed_at`: UTC-aware ISO-8601 timestamp for an attempted observation; `None` only when the operation was not attempted because its capability was known to be unsupported before execution;
- `error_type` and `error_message`: populated only for status `"error"`.

Validation must reject contradictory states (for example, a non-None value with status other than available, a naive timestamp, or error details on a non-error status). An available value of `False` is a valid negative observation and must not be confused with unavailable data.

The result is immutable, but `resource` deliberately references the original mutable model object. The report is a snapshot of observations, not a deep-frozen copy of the resource tree.

## 7. Observation semantics

### 7.1 Existence

Use the provider's existing `exists` operation and record its boolean result. `False` is an available negative observation. Permission, I/O and confinement failures are errors, not absence.

### 7.2 Physical profile

Use the existing provider-backed `profile` operation with cache updates disabled. Preserve the existing `PhysicalProfile` fields and native/platform availability semantics. Do not synthesize values for unsupported metadata.

If the resource is absent, the profile observation may be an operational `error` (normally `FileNotFoundError`); it must not be rewritten as an empty profile or as `None` with status available.

### 7.3 Access observations

Use the existing effective access checks for the current process identity. A returned `False` is available data. These observations remain advisory and point-in-time, and they are not authorization guarantees.

For a regular file, executable means execute permission according to the provider's existing access semantics. For a directory, executable means search/traversal access. Do not reinterpret POSIX mode bits as Windows ACLs.

### 7.4 Unsupported and unavailable

- **unsupported:** the provider does not expose the required operation/capability on this platform or filesystem.
- **unavailable:** the observation was intentionally not attempted because a prerequisite observation established that it would be meaningless or unsafe. In the first increment, if existence is available and false, profile and access observations are `unavailable` with no timestamp.
- **error:** the operation was attempted and raised an operational exception. Preserve exception class name and message; do not convert permission or I/O failures into unsupported.

A provider that advertises an operation but lacks its callable implementation remains a provider-contract error and must not be silently downgraded to unsupported.

## 8. Execution and consistency

The implementation performs the existence observation first. If it returns false, it does not attempt profile or access checks. If it returns true, it performs profile and the three access checks independently.

Each attempted observation receives its own UTC timestamp. Use a monotonic clock only for optional aggregate duration; do not use one timestamp to imply that all values were sampled simultaneously.

The initial design is best-effort and component-isolated: an exception in one observation is recorded in that component while subsequent independent observations continue. Programming errors and invalid provider contracts (for example, malformed return types) must propagate rather than being disguised as filesystem errors.

No operation updates `resource._physical_profile`, resource metadata, tree indexes, parent/child relationships or physical filesystem state.

## 9. Error classification

Operational exceptions raised by provider calls are represented as `status="error"` with the original exception class name and message. The result therefore supports partial inspection without losing successful observations.

The following remain raised exceptions rather than observation values:

- invalid resource type or malformed arguments;
- an unbound resource/provider configuration failure;
- a resource/provider root-confinement violation;
- provider contract violations and unexpected return types;
- programmer errors unrelated to an individual filesystem observation.

The implementation must avoid broad `except Exception` handling. Catch only the documented operational exception family used by provider operations; preserve unexpected exceptions.

## 10. Security and platform contract

- All physical observations go through the resource's configured provider and existing confinement checks.
- No direct path fallback, descriptor escape, link following, directory enumeration or entry opening is introduced.
- The operation does not open special entries; its accepted model types are limited to regular files and directories.
- Windows access semantics remain those of the current provider and are not presented as POSIX permission equivalence.
- Unsupported provider features remain explicit in the result.
- Error messages are diagnostic only and must not be used as machine-readable policy identifiers; callers should use status and error type.
- No stronger race-resistance or atomicity guarantee is claimed than the provider's individual operations already provide.

## 11. Acceptance tests

Tests must cover:

1. Directory and File inspection with all observations available.
2. `False` existence and `False` access results represented as available values.
3. Missing resources: existence=false and dependent observations unavailable without extra provider calls.
4. Independent operational failures: one component reports error while other components still run.
5. Unsupported operations/capabilities represented as unsupported, distinct from operational errors.
6. Permission and I/O failures are not converted to absence or unsupported.
7. UTC-aware, per-observation timestamps and immutable result/observation records.
8. No implicit `PhysicalProfile` cache update.
9. No tree/index/metadata mutation and no physical filesystem mutation.
10. Resource/provider binding and root-confinement behavior.
11. Provider contract violations and malformed return values propagate.
12. GNU/Linux, Windows and real Termux behavior, including explicit skips only where the platform cannot provide a documented capability.

## 12. Deferred decisions

- Whether a later version should expose a caller-selected subset of observations to reduce system calls.
- Whether to add aggregate `elapsed_seconds` to the result; per-observation timestamps are mandatory regardless.
- Whether symbolic links receive a dedicated no-follow inspection result.
- Whether native ACL inspection or arbitrary-principal access evaluation warrants a separate capability and contract.

These decisions must not delay or weaken the first increment's explicit semantics.
