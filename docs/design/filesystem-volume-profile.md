# Design: Filesystem and volume profile

**Status:** Initial volume statistics implemented and validated; Linux/Termux mount identification implemented in follow-up  
**Scope:** Phase 8.2 of `docs/TODO.md`  
**Compatibility target:** GNU/Linux, Termux and Windows  
**Out of scope:** macOS support, filesystem-specific feature flags, content I/O, polling changes

## 1. Purpose and separation

`PhysicalProfile` describes one physical filesystem entry. `FilesystemProfile` describes the filesystem volume containing a directory. They are different observation scopes and must remain separate types.

The first increment is directory-scoped. A caller asks a bound `Directory` for the profile of the filesystem containing that directory. This permits querying a nested mount point without silently assuming that every descendant belongs to the provider root's filesystem.

No profile operation reads file contents or mutates the filesystem.

## 2. Public contract

Introduce an immutable, slotted `FilesystemProfile` snapshot with these fields:

| Field | Type | Meaning |
|---|---|---|
| `observed_at` | `datetime` | UTC time at which the volume information was observed |
| `capacity_bytes` | `int | None` | Total filesystem capacity in bytes |
| `free_bytes` | `int | None` | Bytes reported free by the provider; not necessarily available to an unprivileged process |
| `available_bytes` | `int | None` | Bytes available to an unprivileged process, when the OS exposes this separately |
| `total_blocks` | `int | None` | Total filesystem blocks |
| `free_blocks` | `int | None` | Free filesystem blocks |
| `available_blocks` | `int | None` | Blocks available to an unprivileged process |
| `fragment_size_bytes` | `int | None` | Fundamental filesystem fragment size used to convert block counts to bytes |
| `preferred_io_block_size_bytes` | `int | None` | Preferred transfer/I/O block size; not an allocation-unit claim |
| `device_id` | `int | None` | Device identity from the directory's metadata where available |
| `filesystem_type` | `str | None` | Filesystem format only when a reliable native source is available |
| `mount_point` | `str | None` | Mount point only when a reliable native source is available |
| `mount_id` | `int | None` | Linux mount-namespace identifier observed from the directory descriptor; scoped to the originating namespace and observation time, never a resource UID |

All optional fields remain `None` when unavailable. Zero is a valid observation. The snapshot is point-in-time and advisory.

## 3. API and provider boundary

Add `Directory.filesystem_profile()`, with no parameters, returning `FilesystemProfile`.

- The directory must be bound to a configured provider, consistent with the existing `Directory.profile()` behavior.
- The query describes the filesystem containing that exact directory, not necessarily the provider's configured root.
- The provider performs the native query and enforces its existing root-confinement and no-follow rules.
- Add the provider operation name `filesystem_profile` to the operation capability set only when implemented.
- Add an immutable `filesystem_fields` set to `ProviderCapabilities`, appended with a default empty value to preserve existing positional construction. It lists only fields the provider can actually report on the current runtime.
- Keep `ProviderCapabilities.filesystem` as a provider-known filesystem-format identifier. Do not populate it from the operating-system name or from guesses.

The first API is directory-only. A file-level convenience method is not included: querying a file's containing filesystem would require platform-specific handle semantics and adds no essential capability because its parent directory provides the same volume context.

## 4. Initial platform mapping

### 4.1 GNU/Linux and Termux

Use `fstatvfs()` on a directory descriptor opened through the provider's confined directory traversal. Do not call `statvfs()` on a reconstructed absolute path in the race-resistant POSIX backend.

Map:

- `capacity_bytes = f_blocks * f_frsize`
- `free_bytes = f_bfree * f_frsize`
- `available_bytes = f_bavail * f_frsize`
- `total_blocks = f_blocks`
- `free_blocks = f_bfree`
- `available_blocks = f_bavail`
- `fragment_size_bytes = f_frsize`
- `preferred_io_block_size_bytes = f_bsize`

Check each native attribute independently. Do not substitute `f_bsize` for `f_frsize` when converting block counts. Preserve valid zero values.

Obtain `device_id` from the same directory's no-follow metadata observation where available. The query must remain anchored to the opened directory descriptor so a concurrent path replacement cannot redirect the observation.

The initial volume-statistics implementation did not identify mounts. A follow-up now correlates the queried directory descriptor's `mnt_id` from `/proc/self/fdinfo/` with the exact record in `/proc/self/mountinfo` on Linux and Termux when procfs permits it. Windows continues to leave these fields unavailable.

### 4.2 Windows

Use `shutil.disk_usage()` on the provider-validated directory path, matching the existing Windows backend's documented path-based limitations.

Map total capacity and free bytes from the returned result. Do not synthesize POSIX block counts, fragment size, preferred I/O block size or a distinct unprivileged-available value. Obtain `device_id` only if the provider's validated directory metadata exposes it reliably.

The initial implementation does not query volume GUIDs, drive labels, filesystem format, mount points, allocation-unit size or NTFS-specific attributes. Those remain unavailable and are not advertised.

## 5. Capability semantics

`filesystem_fields` is independent of `metadata_fields`: the former describes volume-level observations, while the latter describes per-entry metadata.

Capabilities are determined by the actual runtime/native result support, not merely by the operating-system family. Each field is advertised independently. A field can be supported while a particular observation returns `None`, for example if the OS query omits it for that volume.

Advertise `mount_id` when the provider can read it from the opened directory descriptor's procfs fdinfo. This capability is independent of mountinfo. Advertise `filesystem_type` and `mount_point` only when the mount ID can also be correlated with one unique mountinfo record. A mountinfo failure suppresses those two fields, not an already observed `mount_id`.

## 6. Failure behavior

- Missing/unbound provider: preserve the existing provider-configuration error behavior.
- Wrong resource type: not applicable; the public method exists only on `Directory`.
- Directory missing: preserve the provider's existing missing-entry error behavior; do not return a fabricated empty volume.
- Permission or I/O error: propagate the native/semantic error.
- Unsupported volume query on a runtime: raise `UnsupportedOperationError`; do not silently fall back to a weaker path query on the POSIX descriptor backend.
- Malformed or negative native values where the platform contract forbids them: fail explicitly.
- Unsupported individual fields: `None`, omitted from `filesystem_fields`.

## 7. Serialization

Provide `FilesystemProfile.to_dict()` with deterministic keys. Serialize `observed_at` as an ISO-8601 UTC string and preserve integer/string/None values for all other fields. Do not alter `PhysicalProfile.to_dict()` or generic `resourcetree` serialization.

## 8. Acceptance tests

1. POSIX values map exactly from `os.fstatvfs()`, including separate free and unprivileged-available block counts.
2. Byte values use `f_frsize`; preferred I/O block size maps separately from `f_bsize`.
3. The query uses the opened directory descriptor in the race-resistant POSIX backend; it does not issue a path-based `statvfs()` fallback.
4. A nested mount-point directory is profiled according to its own filesystem descriptor, not the provider root's filesystem.
5. Windows capacity/free-space mapping uses the validated directory and does not fabricate POSIX-only fields.
6. Capability declarations match independently supported fields on each runtime.
7. Unsupported fields remain `None`; valid zero values remain zero.
8. Missing directories and permission/I/O failures retain explicit error semantics.
9. The snapshot is immutable, UTC-stamped and deterministically serializable.
10. Existing `PhysicalProfile`, provider operations, monitor behavior and generic resource serialization remain unchanged.
11. Run the full Linux/Windows CI matrix and a real Termux suite.

## 9. Implementation status

The first implementation adds the immutable model, directory-scoped operation, provider capability group, descriptor-anchored POSIX query and Windows disk-usage query. It deliberately does not identify filesystem formats or mount points. Acceptance tests cover POSIX field mapping, descriptor-based querying, serialization, missing paths and Windows field boundaries. The full platform matrix and a real Termux run remain required before this increment is complete.

## 10. Security and compatibility review

The POSIX implementation must obtain volume statistics from a descriptor opened through the provider's existing no-follow, root-confined traversal. No absolute-path fallback is permitted for the race-resistant backend. Windows retains its explicitly documented path-based limitations.

Volume statistics are observations, not reservations or guarantees. Free space can change immediately after observation and does not guarantee that a subsequent create/copy operation will succeed. The API must not be presented as an authorization or capacity-reservation mechanism.

This increment adds a new immutable public type, a directory method and a provider capability group. It does not change existing method signatures or meanings, alter polling, or introduce file-content access.


## 10. Implementation status

The initial implementation now includes:

- Immutable `FilesystemProfile` and deterministic serialization.
- `Directory.filesystem_profile()` routed through the filesystem operation service.
- Independent `ProviderCapabilities.filesystem_fields` declarations.
- Descriptor-relative POSIX `fstatvfs()` and Windows `shutil.disk_usage()` mappings.
- Provider, model, documentation and acceptance tests.

Filesystem-format and mount-point discovery remain deferred. The full Linux/Windows CI matrix and real Termux validation are still required before this increment is considered complete.


## 11. Mount identification follow-up

Linux and Termux read `mount_id` directly from `/proc/self/fdinfo/<fd>` for the already-open directory descriptor. This field is independent of `/proc/self/mountinfo`: when that file is readable, the provider correlates the ID with exactly one mountinfo record to populate `filesystem_type` and `mount_point`, using exact ID matching and decoding the four mountinfo path escapes. Missing or malformed fdinfo suppresses `mount_id`; mountinfo lookup or topology failures suppress only filesystem type and mount point. The `mount_id` value is namespace-scoped and point-in-time, with `observed_at` recording the snapshot time; it is not a durable identifier. The primary `fstatvfs()` observation continues to succeed when optional procfs metadata is unavailable. Windows leaves all three fields unavailable.
