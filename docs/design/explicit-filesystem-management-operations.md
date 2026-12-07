# Design: Explicit filesystem metadata and link-management operations

**Status:** Proposal; no new mutation API is implemented by this document.  
**Scope:** Phase 8.7 — additional explicit filesystem-management operations  
**Related:** `docs/providers.md`, `docs/design/special-filesystem-entries.md`, `docs/design/filesystem-volume-profile.md`, Phase 4 and Phase 8.7 in `docs/TODO.md`

## 1. Current implementation inventory

The existing library already provides:

- Explicit provider-backed `create()`, `delete()`, `move()`, `rename()` and `copy()` for modeled regular files and directories.
- Explicit `purge()` for unmodeled physical descendants.
- Read-only access observations through `readable()`, `writable()` and `executable()`.
- Read-only per-entry metadata through `PhysicalProfile` and `profile()`.
- Read-only volume statistics through `FilesystemProfile` and `filesystem_profile()`.
- POSIX regular-file identity through provider operation `file_identity` and `hard_link_groups()`, which groups only the supplied modeled File resources.

The following mutation capabilities are not currently implemented:

- Set access/modification timestamps on existing entries.
- Change POSIX permission bits or ownership.
- Change Windows security descriptors or native file attributes.
- Create symbolic links.
- Create hard links.

The existing hard-link grouping and filesystem-profile APIs are observations, not link-creation or volume-mutation operations.

## 2. Goals and constraints

Future operations must be explicitly invoked, provider-backed, capability-checked and constrained to the configured provider root for destination paths.

They must:

- Keep model construction, traversal, search, rendering and serialization free of physical side effects.
- Never follow symbolic links implicitly.
- Never open or read file contents.
- Preserve the distinction between directory entries and physical objects.
- Report unsupported operations explicitly; no weaker fallback or cross-platform emulation.
- Define no-overwrite behavior, identity checks, race-resistance, partial failure and cache behavior before implementation.
- Preserve the existing polling monitor's strategy, lifecycle, events and public API.
- Avoid claiming transactional behavior where the provider cannot guarantee it.

No recursive or bulk metadata mutation is proposed in this phase.

## 3. Metadata mutation candidates

### 3.1 Timestamp updates

Prefer a precise `set_times()` contract over an overloaded `touch()` API.

Proposed semantics:

- Operate only on an existing modeled File or Directory.
- Follow the dedicated `set_times()` design in `docs/design/set-times-operation.md` (PR #51): the initial API requires both access and modification timestamps. `None` is not an unchanged sentinel because `os.utime()` interprets it as the current time; partial updates are excluded to avoid read-modify-write races.
- Accept timezone-aware datetimes and normalize to UTC at the API boundary; convert to integer nanoseconds without floating-point timestamp arithmetic.
- Do not expose a creation-time setter: birth/creation time is not generally writable or portable.
- Do not create missing files as a side effect. Physical creation remains the responsibility of `create()`.
- Define nanosecond/precision loss as provider-specific observation, not as a guarantee that the exact input instant is preserved.
- Do not follow symbolic links. Symbolic-link timestamp mutation, if ever required, needs a distinct contract.

A future implementation must choose descriptor-relative native primitives where available and document any platform that cannot provide the required no-follow guarantee. If that guarantee is unavailable, reject the operation rather than silently following the target.

### 3.2 POSIX permission changes

A POSIX `chmod`-style operation may set permission bits on an existing File or Directory. Its contract must specify:

- Accepted mode range and rejection of booleans/invalid integer values.
- Whether special mode bits are accepted and how umask is irrelevant to changes on existing entries.
- No-follow behavior and descriptor-relative confinement.
- Whether symlink mode changes are rejected (recommended).
- How ACLs and platform-specific flags remain outside the POSIX mode abstraction.

Do not present POSIX mode bits as equivalent to Windows ACLs. Windows permissions require a separate future API based on security descriptors/ACLs, if a supported use case justifies it. A Windows provider must not claim POSIX `chmod` semantics merely because Python exposes `os.chmod()`.

### 3.3 Ownership changes

A POSIX `chown`-style operation may accept numeric owner/group identifiers, with an explicit sentinel for unchanged values. It must define:

- Non-negative integer validation and the unchanged sentinel.
- Privilege failures and platform restrictions as explicit errors.
- No-follow behavior for symbolic links.
- Whether group-only changes are supported.
- No username lookup or identity mapping hidden inside the provider.

Windows owner/SID changes are not equivalent to POSIX UID/GID changes and remain a separate design problem. No cross-platform owner abstraction is proposed.

### 3.4 Native attributes

Do not add an untyped `set_attributes(dict)` or generic flags API.

Read-only `PhysicalProfile.native_attributes` preserves provider observations, but does not define mutation semantics. Each future native attribute mutation must identify the platform, native field, allowed values, privilege requirements, interactions with ACLs and failure behavior. Examples include Windows hidden/system/archive/read-only attributes and platform-specific flags.

Native-attribute mutation is deferred until a concrete platform-specific use case exists.

## 4. Link creation candidates

### 4.1 Symbolic-link creation

A future `create_symbolic_link()` operation must create a link entry without resolving its target.

The design must settle:

- Whether the target is an opaque string (recommended) and whether relative and absolute targets are both accepted.
- Whether the destination parent must be a modeled Directory within the configured provider root.
- How the destination name is validated and how existing destinations are handled (no overwrite by default).
- Whether directory-link hints are needed on Windows and how privileges/developer mode affect support.
- How dangling targets are represented; target existence must not be required for creation.
- Whether the provider can create the link using a no-follow, descriptor-relative destination operation.
- How the resulting `SymbolicLink` resource is attached to the model only after physical creation succeeds.

Creating a link whose target points outside the provider root does not itself traverse that target. The operation must nevertheless document this explicitly, because later consumers that follow links could cross the root boundary. The library's own discovery, traversal, inspection and rendering continue treating the link as terminal.

No method that resolves a symbolic-link target is part of this proposal.

### 4.2 Hard-link creation

A future `create_hard_link()` operation must create a new directory entry referring to an existing regular-file object.

Required semantics:

- Source must be a modeled regular `File`, not a Directory, SymbolicLink or special entry.
- Destination parent must be a modeled Directory bound to the same provider.
- Source and destination must be on the same filesystem; cross-volume emulation is forbidden.
- Destination must not be overwritten by default.
- The operation must preserve two distinct File resources with distinct UIDs and parent/name relationships.
- The provider must validate the source as a regular file without following a symbolic link and create the destination through a race-resistant native primitive where available.
- Unsupported providers must raise `UnsupportedOperationError`; no copy fallback is allowed.
- The operation must not copy file contents, inspect content, or imply that all hard-link names have been discovered.

The existing `hard_link_groups()` query can later verify observed identity, but its result is point-in-time and not a transaction guarantee for link creation.

## 5. Provider capability and result contract

The provider's `operations` set remains the authoritative declaration of callable physical operations. Every new service must use `require_provider_operation()` and verify that the declared method exists.

Do not add a capability flag until the operation contract is settled. If platform variants need different guarantees, use distinct operation names or an explicit immutable capability detail with a documented schema; do not infer semantics from the platform name alone.

Each operation must define:

- Inputs and validation.
- Resource classes accepted.
- Provider/root requirements.
- No-follow and race-resistance guarantees.
- Existing-destination and overwrite policy.
- Native error propagation and unsupported behavior.
- Return value and model attachment/update behavior.
- Cache invalidation behavior.
- Partial failure semantics.

A successful metadata mutation should invalidate the affected resource's cached `PhysicalProfile` rather than silently refresh it. A failed operation must not update the cache or model unless the provider reports that the physical mutation may already have occurred; in that case the error contract must expose the uncertain/partial outcome explicitly.

For link creation, attach the new model resource only after the provider confirms creation. If physical creation succeeds but model attachment fails, attempt a narrowly scoped rollback of the newly created link and report rollback failure distinctly. Never delete or overwrite a pre-existing destination as compensation.

## 6. Recommended implementation sequence

Keep increments independent:

1. **Timestamp update design and implementation:** `set_times()` for existing File/Directory resources, if the selected providers can guarantee no-follow behavior.
2. **POSIX permission update:** a clearly POSIX-scoped mode operation; Windows ACL support remains separate.
3. **POSIX ownership update:** only after privilege, no-follow and platform tests are defined.
4. **Symbolic-link creation:** after destination confinement, opaque-target and Windows privilege semantics are settled.
5. **Hard-link creation:** after same-filesystem validation and no-overwrite guarantees are specified.
6. **Native attribute updates:** only for a concrete platform-specific requirement.

This ordering is provisional. Each increment requires a separate design review and acceptance tests before code is added. The design does not authorize implementation of every candidate.

## 7. Acceptance criteria

- No candidate operation occurs implicitly during construction, scanning, traversal, search, rendering or serialization.
- Every operation is capability-checked and fails explicitly when unsupported.
- No operation follows a symbolic link or crosses the configured root through destination resolution.
- No content read/write/hash/stream API is introduced.
- Existing destinations are not overwritten unless a separately reviewed API explicitly defines that behavior.
- Cross-volume hard-link creation is rejected; it is never emulated with a copy.
- Hard-link aliases remain separate model resources with distinct UIDs.
- Symlink targets remain opaque and terminal to library traversal.
- Cached observations are invalidated or otherwise handled by a precise, tested rule after mutation; they are never silently refreshed.
- Provider failure, permission denial, race conditions and partial physical success are distinguishable.
- Existing scan semantics and polling monitor behavior remain unchanged.

## 8. Explicit non-goals

- No generic cross-platform ACL/permission abstraction.
- No generic native-attribute dictionary setter.
- No recursive permission/ownership/timestamp mutation.
- No automatic creation of missing files through timestamp updates.
- No content operations.
- No implicit link following, target validation by traversal, or link resolution.
- No copy fallback for hard links.
- No polling monitor redesign.
