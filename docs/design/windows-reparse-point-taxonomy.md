# Design: Windows reparse-point taxonomy

**Status:** Design proposal; native acquisition contract specified; implementation pending  
**Scope:** Phase 8.3 — distinguish symbolic links, Windows reparse points and mount points  
**Compatibility target:** Windows first; GNU/Linux and Termux behavior must remain unchanged  
**Related:** `docs/design/special-filesystem-entries.md`, `docs/design/mount-boundary-scan.md`

## 1. Problem

Windows uses the reparse-point mechanism for several filesystem behaviors. The `FILE_ATTRIBUTE_REPARSE_POINT` attribute identifies that an entry is a reparse point, but it does not identify the behavior represented by that entry.

The current scanner treats every reparse point as a generic "symbolic link or reparse point". This avoids following targets, but loses a meaningful distinction between:

- Symbolic links (`IO_REPARSE_TAG_SYMLINK`).
- Mount-point reparse points (`IO_REPARSE_TAG_MOUNT_POINT`), used by directory junctions and volume mount points.
- Other reparse tags, including third-party tags.

A Windows junction must not be materialized as `SymbolicLink`, and a reparse point must never be treated as an ordinary `File` or `Directory` merely because its attributes or mode bits resemble one.

## 2. Goals and non-goals

Goals:

- Obtain the native reparse tag for a reparse-point entry without resolving or traversing its target.
- Distinguish symbolic-link tags, mount-point tags, and all other tags by their raw numeric value.
- Preserve the existing `SymbolicLink` model only for actual symbolic links.
- Keep junctions, volume mount points, and unsupported reparse points non-traversable by default.
- Make unavailable tag information fail closed: do not downgrade a flagged reparse point to an ordinary file or directory.
- Keep Windows behavior explicit about the provider's existing path-based race limitations.

Non-goals:

- Following symbolic links, junctions, volume mount points, or any reparse target.
- Treating a junction and a volume mount point as distinct types based only on `IO_REPARSE_TAG_MOUNT_POINT`; both use the same tag.
- Maintaining a complete registry of Microsoft and third-party reparse tags. Tags other than the two explicitly recognized tags remain an opaque "other reparse point".
- Adding a public resource subclass for junctions or mount points.
- Adding Windows hard-link identity or claiming handle-pinned, race-resistant Windows traversal.
- Changing POSIX scanning, mount-ID detection, polling, or filesystem mutation operations.

## 3. Native observation contract

### 3.1 Windows handle acquisition

The current implementation is one `FilesystemProvider`, not a separate `WindowsProvider`. Its Windows scan path enumerates names and calls `Path.lstat()`; it does not have POSIX directory descriptors or descriptor-relative operations. The implementation must therefore remain explicitly path-based.

For each entry whose no-follow metadata contains `FILE_ATTRIBUTE_REPARSE_POINT`, open the entry itself with `CreateFileW` using:

- `dwDesiredAccess = FILE_READ_ATTRIBUTES`. Do not request file-content access.
- `dwShareMode = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE`, so inspection does not unnecessarily block ordinary concurrent opens, writes, renames, or deletion.
- `dwCreationDisposition = OPEN_EXISTING`.
- `dwFlagsAndAttributes = FILE_FLAG_OPEN_REPARSE_POINT`.
- Add `FILE_FLAG_BACKUP_SEMANTICS` when the no-follow metadata identifies a directory.

The `FILE_FLAG_OPEN_REPARSE_POINT` flag is mandatory: without it, normal reparse processing can open the target. `FILE_FLAG_BACKUP_SEMANTICS` is required to obtain a directory handle. The handle is opened only for inspection and must be closed with `CloseHandle` in a `finally`-equivalent cleanup path.

Issue `DeviceIoControl(handle, FSCTL_GET_REPARSE_POINT, NULL, 0, output_buffer, buffer_size, &bytes_returned, NULL)` on that handle. Do not use a second path-based operation to obtain the tag after opening the handle.

The FSCTL output starts with the common 8-byte header shared by `REPARSE_DATA_BUFFER` and `REPARSE_GUID_DATA_BUFFER`: a 32-bit unsigned tag, a 16-bit data length, and a 16-bit reserved field. The parser must:

1. Allocate no more than `MAXIMUM_REPARSE_DATA_BUFFER_SIZE` (16 KiB).
2. Require a successful control call and `8 <= bytes_returned <= buffer_capacity`.
3. Decode the first eight bytes using little-endian native Windows layout (`ULONG`, `USHORT`, `USHORT`).
4. Require `8 + ReparseDataLength <= bytes_returned`.
5. Preserve `ReparseTag` as an unsigned 32-bit integer; do not parse tag-specific payloads in this increment.

A truncated, oversized, internally inconsistent, or unsuccessful response does not produce a tag. It produces an unresolved reparse observation. The parser must not assume every tag uses the Microsoft-specific payload structure: third-party tags may use `REPARSE_GUID_DATA_BUFFER`, whose initial header still exposes the tag.

### 3.2 Handle identity and race limits

The no-follow `lstat()` result and the opened handle must refer to the same physical entry before the tag is accepted. Obtain handle identity with `GetFileInformationByHandle` and compare its volume serial number and 64-bit file index with the corresponding `st_dev` and `st_ino` values from the initial Python stat result.

This comparison is an implementation precondition, not an assumed Windows guarantee: Windows CI must verify the mapping on supported filesystems. If either identity is unavailable/zero, cannot be mapped, or differs, do not publish the tag; retain an unresolved reparse observation. Do not fall back to path strings, timestamps, sizes, or names as identity.

This check detects ordinary replacement between `lstat()` and handle acquisition when the filesystem supplies stable matching identity. It does not make the Windows provider race-resistant: a concurrent process may still replace an ancestor path component, mutate reparse data, or change the namespace around path-based enumeration. Do not advertise descriptor pinning, race-free confinement, or equivalent POSIX guarantees.

### 3.3 Provider transport

Extend immutable `DirectoryEntryObservation` with optional `reparse_tag: int | None`.

- Non-Windows providers and ordinary entries report `None`.
- Windows reports the raw tag only after successful no-follow handle inspection and identity comparison.
- Validate the value as an integer in the unsigned 32-bit range, excluding `bool`.
- If a flagged reparse point cannot be inspected, keep `reparse_tag=None`; the scanner recognizes the reparse attribute in `info` and must classify it as unresolved, never as an ordinary entry.

The field is provider-to-scanner transport metadata. It is not a portable filesystem attribute, a resource UID, or a promise that every Windows filesystem supports every tag query.

### 3.4 Native handle failures

A failure to open or query a reparse point (including access denied, sharing violations, unsupported filesystem behavior, and `ERROR_NOT_A_REPARSE_POINT` after a race) must not result in a normal File/Directory observation. Keep the entry flagged as a reparse point with no tag so the scanner can report it as unresolved. Directory enumeration failures continue to use the existing `on_error` behavior; a per-entry unresolved reparse point is a skipped entry, not a reason to discard the entire directory scan.

## 4. Classification contract

The scanner classifies a flagged reparse point using the exact native tag:

| Native tag | Classification | Default scan behavior |
|---|---|---|
| `IO_REPARSE_TAG_SYMLINK` | Symbolic link | Existing `symlink_policy` applies; accept only when a no-follow target string is available |
| `IO_REPARSE_TAG_MOUNT_POINT` | Mount-point reparse point (junction or volume mount point) | Skip; never create a `Directory` or `SymbolicLink`, and never descend |
| Any other raw tag | Other reparse point | Skip; retain the raw tag in a stable diagnostic; do not infer semantics |
| Tag unavailable or malformed | Unresolved reparse point | Skip with an explicit unresolved diagnostic; never downgrade to ordinary entry |

The symbolic-link policy applies only to the symbolic-link tag. In particular, `symlink_policy="accept"` must not accept junctions, volume mount points, cloud placeholders, or arbitrary reparse tags.

A mount-point reparse tag does not by itself prove whether the entry is a volume mount point or a junction. The scanner must use the neutral term "mount-point reparse point" unless a separate, validated native observation establishes a narrower classification. This is distinct from Linux/Termux `MountBoundary`, which is based on descriptor-observed mount IDs.

Do not add a registry of "recognized" tags in this increment. Only the symbolic-link and mount-point tags receive named classifications; every other successfully retrieved tag is reported as an opaque other reparse point, including tags that may be known to Windows or a third-party filter.

Preserve existing `ScanResult.skipped` tuple semantics. Use stable reason strings such as `"Windows symbolic-link reparse point (tag=0xA000000C)"`, `"Windows mount-point reparse point (tag=0xA0000003)"`, `"Windows other reparse point (tag=0xXXXXXXXX)"`, and `"Windows reparse point tag unavailable"`. Do not add a new public diagnostic type or change the tuple shape in this increment.

## 5. Failure semantics

- If the initial no-follow metadata query fails, retain the existing provider scan error behavior.
- If the reparse attribute is present but the tag query fails, do not materialize the entry as `File` or `Directory`; report it as unresolved and skipped.
- If the returned reparse buffer is truncated, malformed, or internally inconsistent, treat the tag as unavailable.
- If handle identity does not match the initial no-follow stat identity, treat the tag as unavailable and fail closed.
- If a symbolic-link target cannot be obtained safely, the entry is skipped; it is not accepted with an empty or fabricated target.
- An arbitrary other tag is not fatal to an ordinary scan under the default skip behavior.
- All native handles are released on success, API failure, malformed buffers, and exceptions.
- The existing `on_error` setting continues to govern directory enumeration errors; unresolved per-entry reparse tags are represented in `ScanResult.skipped`.

## 6. Security and compatibility

- Never resolve or traverse a reparse target.
- Never classify a junction or mount-point reparse tag as `SymbolicLink`.
- Never coerce unknown or unsupported reparse points into `File` or `Directory`.
- Do not use a path prefix, drive letter, extension, or `st_dev` alone as a substitute for the native tag or physical identity.
- Preserve provider-root checks and document that Windows remains path-based and subject to ancestor-path races.
- POSIX symbolic-link handling and descriptor-anchored mount-boundary observations remain unchanged.
- No content I/O, implicit mutation, polling changes, or new resource subclasses are introduced by this design.

## 7. Acceptance tests

1. A Windows symbolic-link tag is distinguished from other reparse tags.
2. Existing `symlink_policy="skip"`, `"accept"`, and `"raise"` behavior applies only to the symbolic-link tag.
3. A mount-point tag is skipped and is never traversed, including with `symlink_policy="accept"`.
4. A junction and a volume mount point are not distinguished without additional authoritative native evidence.
5. An arbitrary other tag is reported as an opaque other reparse point, not a symbolic link.
6. An unknown raw tag is preserved diagnostically and skipped without aborting the scan under the default behavior.
7. A flagged reparse point with unavailable/malformed tag information is never materialized as an ordinary entry.
8. A replacement between metadata and handle inspection is detected when stable handle identity is available; identity-unavailable filesystems fail closed.
9. Native handles are closed on success, API failure, malformed buffers, and exceptions.
10. No target is followed, and no entry outside the configured provider root is traversed under the documented path-based threat model; no race-free confinement claim is made.
11. POSIX tests and behavior remain unchanged.
12. Existing scan additive semantics, hierarchy invariants, serialization, and polling behavior remain unchanged.

## 8. Implementation sequence and gate

The implementation is split to keep native acquisition independently reviewable:

1. Add and unit-test the pure reparse-buffer parser, including Microsoft and GUID headers, truncated buffers, inconsistent lengths, and unsigned tag validation.
2. Add a Windows-only native helper for no-follow handle acquisition, identity comparison, `FSCTL_GET_REPARSE_POINT`, and guaranteed handle cleanup. Test mocked Win32 failures plus real Windows symbolic-link and junction cases.
3. Extend `DirectoryEntryObservation` with `reparse_tag` and populate it only after successful acquisition. A failed query remains `None` while the original reparse attribute remains present.
4. Update scanner classification and stable `ScanResult.skipped` reason strings without changing tuple semantics.
5. Run the full Windows CI matrix and the existing Linux/Termux suite. Do not mark the TODO complete until Windows behavior and unchanged POSIX behavior are verified.

Before implementing the native helper, Windows CI must verify that `GetFileInformationByHandle` volume serial/file-index values map to Python `st_dev`/`st_ino` on each supported filesystem. If this mapping is not reliable, stop and revise the identity contract rather than weakening the check.

The first implementation increment must not alter resource subclasses, provider capabilities, POSIX scanning, recursion, exclusions, symlink-following defaults, provider mutation operations, content I/O, or polling.
