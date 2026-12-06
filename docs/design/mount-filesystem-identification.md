# Design: Descriptor-anchored mount and filesystem identification

**Status:** Linux/Termux implementation added; platform validation pending  
**Scope:** Phase 8.2 follow-up  
**Initial compatibility target:** GNU/Linux and Termux  
**Deferred:** Windows volume identification, macOS, filesystem-specific feature flags, content I/O, polling changes

## 1. Problem and boundary

`FilesystemProfile` already reports directory-scoped volume statistics through `fstatvfs()`. Its `filesystem_type` and `mount_point` fields remain `None`.

The next increment may populate those two fields only when the provider can identify the mount that contains the exact directory descriptor used for the volume query. It must not infer the mount from the provider root, `st_dev`, a reconstructed path, `/etc/mtab`, or an operating-system name.

The operation remains an observation. It must not mutate the filesystem, enumerate user files, invoke external commands, or read physical file contents. Existing polling behavior and public APIs remain unchanged.

## 2. Native source and identity model

On Linux, use the process mount namespace interfaces:

1. Read `mnt_id` from `/proc/self/fdinfo/<directory-fd>` for the already-open directory descriptor.
2. Read the corresponding record from `/proc/self/mountinfo`, matching the mount ID exactly.
3. Read the mount point from field 5 (one-based) of the matching record and the filesystem type from the field immediately after the `-` separator.

The descriptor is opened by the existing root-confined, no-follow traversal. The descriptor's mount ID, rather than a path-prefix heuristic or device number, selects the mount record. This distinguishes bind mounts and multiple mounts backed by the same device.

The mount point is the path as represented in the process's current mount namespace. It is not promised to be a canonical host-global path. Filesystem type is the kernel mountinfo filesystem-type token; it is not a distribution label or a guessed format.

Decode the mountinfo octal escapes for space (\\040), tab (\\011), newline (\\012) and backslash (\\134) in path fields. Do not split records on whitespace before accounting for escaped spaces. Parse the separator structurally and reject malformed records.

## 3. Consistency and failure semantics

- Keep the directory descriptor open while reading its `fdinfo` entry and resolving the mount ID.
- Do not reopen the directory by path and do not call `statvfs()` or another path-based volume query.
- Mount topology can change while the observation is being assembled. If the descriptor's mount ID has no matching record in the sampled mount table, leave both discovery fields unavailable; do not select a nearby or same-device record.
- If `/proc/self/fdinfo` or `/proc/self/mountinfo` is absent, inaccessible, restricted, or not mounted, leave the two fields `None`. The existing `fstatvfs()` result must still be returned.
- If the relevant proc data is malformed or ambiguous, leave the discovery fields unavailable and do not fail an otherwise valid volume-statistics query.
- Permission and I/O failures from the primary descriptor-relative `fstatvfs()` operation continue to propagate under the existing contract.
- No fallback to `/proc/mounts`, `/etc/mtab`, path-prefix matching, shell commands, or parsing `df` output.
- A detached mount or a mount-table race is an unavailable observation, not proof that the directory is not mounted.

The optional discovery step must not weaken the existing descriptor confinement. Procfs is a kernel-provided metadata interface; it is not used to access the directory's contents.

## 4. Capability semantics

Keep `filesystem_fields` independent from `metadata_fields`.

Advertise `filesystem_type` and `mount_point` independently only when the current runtime exposes readable `fdinfo` mount IDs and a parseable `mountinfo` source. Capability detection must be non-destructive and must not make provider construction fail merely because procfs discovery is unavailable.

A capability means that the provider can attempt the observation on this runtime. A particular query may still return `None` because of permissions, namespace changes, detached mounts or missing records.

Do not set `ProviderCapabilities.filesystem` from this observation: that field describes a provider-known configured format and must not be conflated with a directory-scoped mount observation.

## 5. Platform boundary

### GNU/Linux and Termux

Use the descriptor-to-mount-ID mapping above. Termux is an Android userspace and may expose restricted procfs behavior; inability to read or correlate the proc metadata must degrade only these optional fields to `None`. Volume statistics continue to use the already implemented descriptor-relative `fstatvfs()` path.

### Windows

Do not add Windows support in this increment. A future design must separately specify handle-based or validated-path semantics for volume mount-point and filesystem-name APIs, their reparse-point behavior, and the existing path-based provider limitations. Do not advertise these fields on Windows until that contract and tests exist.

## 6. Acceptance tests

1. Parse a valid mountinfo record and correlate it only by exact `mnt_id`.
2. Decode all four documented octal escapes in mount-point paths.
3. Parse the filesystem-type token after the structural `-` separator.
4. Reject malformed records, duplicate matching IDs and malformed `fdinfo` data without failing the primary volume query.
5. Verify the queried directory descriptor, not the provider root descriptor, determines the mount ID.
6. Verify a nested mount and bind mount are resolved by mount ID rather than `st_dev` or path-prefix matching.
7. Verify no matching mount ID returns `None` for both fields.
8. Verify inaccessible or unavailable procfs leaves volume statistics intact and the discovery fields unavailable.
9. Verify `filesystem_fields` advertises only the discovery interfaces actually available on the runtime.
10. Verify the provider never uses reconstructed absolute paths, `statvfs()`, external commands, or fallback mount tables for discovery.
11. Run the full Linux/Windows CI matrix and a real Termux suite; Windows must continue to report these fields as unsupported.
12. Confirm no changes to `PhysicalProfile`, generic serialization, public method signatures, content-I/O boundaries or monitor/polling behavior.

## 7. Security and compatibility review

Mount metadata is namespace-relative and time-sensitive. It can become stale immediately after observation. The API must not present it as a permanent mapping or a security boundary.

The descriptor-to-mount-ID association avoids path substitution and same-device ambiguity. Reading a process mount table does not grant access to mounted content and must not be used to expand the provider's configured root.

The implementation is additive: it may populate two existing optional `FilesystemProfile` fields and add their names to `filesystem_fields`. It must not change the behavior or availability of existing volume statistics when procfs discovery is unavailable.
