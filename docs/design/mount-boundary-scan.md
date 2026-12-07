# Design: Mount-boundary classification during directory scans

**Status:** Implemented; CI passed on Ubuntu and Windows with Python 3.11–3.13; Termux validation passed (228 passed, 24 skipped).  
**Scope:** Phase 8.3, mount-point scan classification  
**Target:** Linux and Termux first; Windows remains unsupported  
**Related:** `docs/design/special-filesystem-entries.md`, `docs/design/filesystem-volume-profile.md`

## 1. Problem

The provider can identify the filesystem type and mount point for an already-open directory descriptor through Linux procfs. The scanner, however, currently materializes every ordinary directory as a `Directory` and does not report when that entry crosses a mount boundary.

A path-prefix comparison or `st_dev` comparison is insufficient. Bind mounts can expose another mount at a directory while retaining the same device identity. Classification must use the mount ID associated with the actual opened descriptors.

## 2. Goals and non-goals

Goals:

- Identify a child directory as a mount boundary when its descriptor mount ID differs from its parent's descriptor mount ID.
- Keep the child as an ordinary `Directory`; a mount point is a directory entry plus a mount relationship, not a new filesystem object type.
- Report the observed relationship explicitly in the scan result.
- Preserve current traversal behavior: recursive scans continue across mount boundaries exactly as they do today.
- Treat unavailable mount identity as unavailable metadata, not as a scan failure.

Non-goals:

- Changing the default traversal policy or adding a stay-on-filesystem option.
- Following symbolic links, Windows junctions, or other reparse points.
- Identifying Windows volume mount points or classifying Windows reparse tags.
- Providing a durable or globally unique mount identity.
- Changing polling, physical content access, or filesystem mutation APIs.

## 3. Data model and provider contract

### 3.1 Provider-owned scan observation

Replace the undocumented tuple-only result of `scan_entries` with immutable provider observation records:

- `DirectoryScanObservation`: the parent directory's optional mount ID and an ordered tuple of entries.
- `DirectoryEntryObservation`: entry name, no-follow `stat_result`, optional symbolic-link target, and optional child mount ID for actual directories.

These are provider/scan transport records, not serialized resources. The POSIX provider obtains the parent mount ID from the directory descriptor already used for enumeration. For each ordinary directory entry, it obtains the child mount ID from the same no-follow child descriptor already opened to verify the entry's `(st_dev, st_ino)`. It must not reopen the path later to infer the mount identity.

The mount-ID parser is shared with the existing filesystem-profile implementation. Procfs fdinfo lookup failures, malformed fdinfo, or missing mount IDs yield `None` for the optional mount identity; mountinfo lookup or parsing failures suppress only filesystem type and mount-point correlation and do not erase a successfully observed mount ID. These optional metadata failures do not invalidate the entry's successful no-follow stat observation.

Windows returns the same observation shape with mount IDs set to `None`. It must not infer mount identity from drive letters, `st_dev`, path prefixes, or reparse attributes.

### 3.2 Public relationship result

Add an optional `mount_id` field to `FilesystemProfile`, populated from the same descriptor-anchored fdinfo observation and included in deterministic serialization. Add `mount_id` to `ProviderCapabilities.filesystem_fields` only where the provider can obtain it. The scan path reuses the same parser but reads IDs from the descriptors already held open during enumeration; it must not call `filesystem_profile()` later and reopen entries. This makes direct volume inspection and scan classification use one consistent mount-identity definition.

Add an immutable `MountBoundary` record with:

- `directory`: the discovered or reused child `Directory` resource at the boundary;
- `parent_mount_id`: the observed parent mount ID;
- `child_mount_id`: the observed child mount ID.

Extend `ScanResult` with `mount_boundaries`, defaulting to an empty tuple. A boundary is reported only when both IDs are available and differ. The record is a point-in-time observation; it is not attached to a resource, cached, or treated as a durable identity. Its mount IDs are namespace-scoped kernel observations, not resource UIDs. If serialized as part of a `FilesystemProfile`, the snapshot must retain its observation timestamp and document that the ID is meaningful only in the originating mount namespace and observation interval.

The `Directory` model remains unchanged. A mount boundary does not create a new resource subclass and does not change parent/child hierarchy semantics.

## 4. Detection and traversal semantics

For each directory being enumerated:

1. The provider opens the directory through its existing root-confined, no-follow descriptor traversal.
2. It reads the parent mount ID from that exact descriptor.
3. For each no-follow entry whose mode is directory, it opens the child using the existing identity-verification path and reads the child mount ID from that descriptor before closing it.
4. The scanner applies its existing exclusions and type-conflict rules.
5. If the entry is accepted as a `Directory`, and both mount IDs exist and differ, append one `MountBoundary` referring to that exact model resource.
6. Recursive traversal proceeds under the existing `recursive` setting, regardless of whether a boundary was reported.

The scanner must not classify a boundary based on filesystem type changes: two mounts can use the same filesystem type. It must not use `st_dev`: bind mounts may share a device. It must not compare path prefixes.

If the same resource is encountered as an already-modeled child, the boundary record refers to that existing object. The scan remains additive and does not detach, replace, or prune resources.

## 5. Identity scope and race semantics

Linux mount IDs are kernel mount-namespace identifiers. They are meaningful only within the current mount namespace and observation interval; they are not persistent IDs and must not be serialized as resource identity.

Parent and child IDs are sampled during one provider enumeration, but mount topology can still change concurrently. The result is therefore an observation, not an atomic filesystem snapshot. A topology race or procfs unavailability may cause a boundary to be omitted. The implementation must not claim complete mount-boundary detection under concurrent mount changes.

The provider must retain its existing descriptor pinning, no-follow behavior, root confinement and child inode verification. No path-based fallback is permitted on the race-resistant POSIX backend.

## 6. Failure behavior

- Failure to open/stat a directory entry retains current `scan_entries` and `on_error` semantics.
- Failure to obtain optional mount identity produces `None`; it does not skip an otherwise valid directory.
- A boundary is never emitted if either side's mount ID is unavailable.
- Windows reports no mount boundaries until a separate native volume-mount/reparse-tag design is approved.
- Existing symbolic-link and reparse-point policies remain unchanged.
- Existing unsupported special entries remain skipped and are never opened.

## 7. Capability semantics

`mount_id` belongs to `FilesystemProfile` and is advertised through `ProviderCapabilities.filesystem_fields` only when the provider can obtain it from an opened directory descriptor at runtime. On Linux/Termux, this requires the descriptor backend and readable, parseable `/proc/self/fdinfo/<fd>`. This capability is independent of `filesystem_type` and `mount_point`: those two fields additionally require a unique matching mountinfo record, while `mount_id` does not. Capability discovery must follow the existing provider contract: either perform a safe probe against the pinned root descriptor or document why runtime availability is an accepted per-observation limitation. Do not gate `mount_id` on successful mountinfo parsing.

Windows does not advertise `mount_id`. Do not add a generic boolean such as `supports_mount_points`; the field-level capability and the scan relationship result are sufficient for this increment.

## 8. Security and compatibility

- No descendant symbolic link or reparse point is followed.
- No directory outside the configured provider root is opened.
- No content is read and no filesystem mutation occurs.
- No polling behavior or lifecycle changes.
- No changes to `Directory`, `File`, `SymbolicLink` hierarchy semantics.
- `scan()` keeps its current arguments and traversal defaults.
- The `ScanResult` addition is additive; existing `directory`, `discovered`, `skipped` and `count` semantics remain unchanged.
- Provider implementations and tests must migrate together to the explicit scan-observation return type; the provider operation is capability-checked and its result shape is validated by the scanner.

## 9. Acceptance tests

1. A normal child directory on the same mount produces no boundary.
2. A nested mount with a different mount ID produces exactly one boundary referencing the child `Directory`.
3. A bind mount with the same `st_dev` but a different mount ID is detected.
4. Equal filesystem types do not suppress a boundary when mount IDs differ.
5. A different filesystem type does not create a boundary when IDs are equal.
6. Missing parent or child mount ID produces no boundary and does not fail scanning.
7. Procfs permission, parse and topology failures leave ordinary discovery successful.
8. The parent ID is read from the descriptor used for enumeration; the child ID is read from the descriptor used for child identity verification.
9. No path-prefix or `st_dev` fallback is used.
10. Recursive scans continue across boundaries; shallow scans still report immediate boundaries.
11. Excluded entries do not produce boundary records.
12. Existing modeled directories are reused and referenced by boundary records without duplicate resources.
13. Windows emits no boundary and does not misclassify reparse points.
14. Existing scan, symlink, special-entry, provider-confinement, serialization and polling tests remain unchanged in behavior.
15. Run Linux/Windows CI and a real Termux test suite.

## 10. Implementation status

- [x] Immutable provider-owned scan observation records.
- [x] Descriptor-anchored parent and child mount-ID collection on POSIX.
- [x] `FilesystemProfile.mount_id` and independent capability reporting.
- [x] Immutable `MountBoundary` records and additive `ScanResult.mount_boundaries`.
- [x] Synthetic descriptor-identity, missing-ID, equal-ID, exclusion, and path-based-platform tests.
- [x] Linux/Windows CI (six jobs passed; Linux: 243 passed, 9 skipped; Windows: 210 passed, 42 skipped per Python version).
- [x] Real Termux validation (Termux/Android: 228 passed, 24 skipped).
- [ ] Privileged mount-namespace integration coverage where the runtime permits it.

## 11. Original implementation sequence

1. Implement immutable provider scan-observation records and migrate `scan_entries` without changing its security behavior.
2. Reuse the fdinfo mount-ID parser and collect parent/child IDs from the exact descriptors already opened.
3. Add `MountBoundary` and the additive `ScanResult.mount_boundaries` field.
4. Add provider capability reporting for descriptor-based mount IDs.
5. Add synthetic parser/provider tests and Linux integration tests using a mount namespace where privileges permit; tests requiring mount privileges must skip explicitly when unavailable.
6. Validate the full CI matrix and real Termux suite. Document that Termux may not permit mounting in the test environment, so mount-boundary integration tests can be capability-skipped while parser and descriptor tests remain mandatory.

No implementation may weaken provider confinement, follow links, change scan defaults, or redesign polling.
