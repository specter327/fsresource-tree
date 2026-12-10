# Design: Windows reparse-point taxonomy

**Status:** Implemented and validated; scanner classification uses the existing Python no-follow stat contract (Windows CI and Termux)  
**Scope:** Phase 8.3 — distinguish symbolic links, Windows reparse points and mount points  
**Compatibility target:** Windows first; GNU/Linux and Termux behavior must remain unchanged  
**Related:** `docs/design/special-filesystem-entries.md`, `docs/design/mount-boundary-scan.md`

## 1. Problem

Windows uses the reparse-point mechanism for several filesystem behaviors. The `FILE_ATTRIBUTE_REPARSE_POINT` attribute identifies that an entry is a reparse point, but it does not identify the behavior represented by that entry.

The previous scanner treated every reparse point as a generic "symbolic link or reparse point". This avoids following targets, but loses a meaningful distinction between:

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

### 3.1 Python no-follow metadata

The package requires Python 3.11 or later. On Windows, Python exposes the native reparse tag as `stat_result.st_reparse_tag`; the well-known constants `stat.IO_REPARSE_TAG_SYMLINK` and `stat.IO_REPARSE_TAG_MOUNT_POINT` are available from Python 3.8. The Windows path-based provider already calls `Path.lstat()` for each enumerated entry, and its returned `stat_result` is carried unchanged in `DirectoryEntryObservation.info`.

Use that existing no-follow observation. Do not introduce a second native handle open, `CreateFileW`, `DeviceIoControl`, `FSCTL_GET_REPARSE_POINT`, a reparse-buffer parser, or an additional `DirectoryEntryObservation` field. Those operations would duplicate metadata already supplied by the supported Python runtime and would introduce a second path lookup and an unnecessary identity-reconciliation problem.

The Windows provider remains path-based. This use of `lstat()` does not strengthen its race guarantees or make ancestor-path replacement race-free.

### 3.2 Tag validation and availability

When `st_file_attributes` contains `FILE_ATTRIBUTE_REPARSE_POINT`, read `st_reparse_tag` from the same `stat_result`.

- Recognize the symbolic-link and mount-point tags using the `stat` module constants, with their documented numeric values as fallback constants only if necessary.
- Treat a tag as valid only when it is an integer in the unsigned 32-bit range and is not a `bool`.
- If the reparse attribute is set but `st_reparse_tag` is absent, malformed, or inconsistent with the reported entry type, classify the entry as unresolved and skip it.
- Do not query the target of a non-symbolic-link tag.
- The existing Windows `os.readlink()` observation remains limited to entries whose no-follow mode identifies them as symbolic links.

No new provider transport field is needed: `DirectoryEntryObservation.info` already carries the complete `stat_result` observation.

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

Preserve existing `ScanResult.skipped` tuple semantics. Preserve the existing `"symbolic link or reparse point"` reason for symbolic links because monitoring and existing callers rely on that exact diagnostic. Use distinct stable reasons for the new classifications: `"Windows mount-point reparse point (tag=0xA0000003)"`, `"Windows other reparse point (tag=0xXXXXXXXX)"`, and `"Windows reparse point tag unavailable"`. Do not change the `ScanResult.skipped` tuple shape. Do not add a new public diagnostic type or change the tuple shape in this increment.

## 5. Failure semantics

- If the initial no-follow metadata query fails, retain the existing provider scan error behavior.
- If the reparse attribute is present but `st_reparse_tag` is absent, malformed, or inconsistent with the no-follow mode, do not materialize the entry as `File` or `Directory`; report it as unresolved and skipped.
- If a symbolic-link target cannot be obtained safely, the entry is skipped; it is not accepted with an empty or fabricated target.
- An arbitrary other tag is not fatal to an ordinary scan under the default skip behavior.
- The existing `on_error` setting continues to govern directory enumeration errors; unresolved per-entry reparse tags are represented in `ScanResult.skipped`.

## 6. Security and compatibility

- Never resolve or traverse a reparse target.
- Never classify a junction or mount-point reparse tag as `SymbolicLink`.
- Never coerce unknown or unsupported reparse points into `File` or `Directory`.
- Do not use a path prefix, drive letter, extension, or `st_dev` as a substitute for the native reparse tag.
- Preserve provider-root checks and document that Windows remains path-based and subject to ancestor-path races.
- POSIX symbolic-link handling and descriptor-anchored mount-boundary observations remain unchanged.
- The polling monitor continues treating skipped reparse entries as recoverable omissions; only its recognition of the new diagnostic reasons is extended, without changing polling strategy, lifecycle, or event semantics.
- No content I/O, implicit mutation, polling redesign, or new resource subclasses are introduced by this design.

## 7. Acceptance tests

1. A Windows symbolic-link tag is distinguished from other reparse tags.
2. Existing `symlink_policy="skip"`, `"accept"`, and `"raise"` behavior applies only to the symbolic-link tag.
3. A mount-point tag is skipped and is never traversed, including with `symlink_policy="accept"`.
4. A junction and a volume mount point are not distinguished without additional authoritative native evidence.
5. An arbitrary other tag is reported as an opaque other reparse point, not a symbolic link.
6. An unknown raw tag is preserved diagnostically and skipped without aborting the scan under the default behavior.
7. A reparse flag with a missing, malformed, or inconsistent tag is reported as unresolved and is never materialized as an ordinary entry.
8. No target is followed, and no entry outside the configured provider root is traversed under the documented path-based threat model; no race-free confinement claim is made.
9. POSIX tests and behavior remain unchanged.
10. Existing scan additive semantics, hierarchy invariants, serialization, and polling behavior remain unchanged.

## 8. Implementation sequence and gate

1. Use the `st_reparse_tag` already present in the Windows `lstat()` result; do not add a duplicate native acquisition layer or extend the provider observation record.
2. Classify symbolic-link, mount-point, other, and unresolved reparse tags in `scan()`. Only the symbolic-link tag participates in the existing `symlink_policy`.
3. Add platform-independent scanner contract tests using synthetic no-follow stat observations, then add Windows integration tests for real symbolic links and junctions.
4. Validation completed: all six Ubuntu/Windows CI jobs passed on Python 3.11–3.13; Termux/Python 3.14 passed 239 tests with 26 skips and no failures. Termux emitted 27 pytest temporary-directory cleanup warnings associated with `test_readable_file_through_search_only_parent`; these are tracked separately for reproduction and diagnosis.

The implementation must not alter resource subclasses, provider capabilities, POSIX scanning, recursion, exclusions, symlink-following defaults, provider mutation operations, content I/O, or polling.
