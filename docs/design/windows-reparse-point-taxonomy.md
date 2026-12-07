# Design: Windows reparse-point taxonomy

**Status:** Design proposal; not implemented  
**Scope:** Phase 8.3 — distinguish symbolic links, Windows reparse points and mount points  
**Compatibility target:** Windows first; GNU/Linux and Termux behavior must remain unchanged  
**Related:** `docs/design/special-filesystem-entries.md`, `docs/design/mount-boundary-scan.md`

## 1. Problem

Windows uses the reparse-point mechanism for several filesystem behaviors. The `FILE_ATTRIBUTE_REPARSE_POINT` attribute identifies that an entry is a reparse point, but it does not identify the behavior represented by that entry.

The current scanner treats every reparse point as a generic "symbolic link or reparse point". This avoids following targets, but loses a meaningful distinction between:

- Symbolic links (`IO_REPARSE_TAG_SYMLINK`).
- Mount-point reparse points (`IO_REPARSE_TAG_MOUNT_POINT`), used by directory junctions and volume mount points.
- Other recognized reparse tags, whose semantics are not necessarily link-like.
- Unknown or third-party reparse tags.

A Windows junction must not be materialized as `SymbolicLink`, and a reparse point must never be treated as an ordinary `File` or `Directory` merely because its attributes or mode bits resemble one.

## 2. Goals and non-goals

Goals:

- Obtain the native reparse tag for a reparse-point entry without resolving or traversing its target.
- Distinguish symbolic-link tags, mount-point tags, and other/unknown tags.
- Preserve the existing `SymbolicLink` model only for actual symbolic links.
- Keep junctions, volume mount points, and unsupported reparse points non-traversable by default.
- Make unavailable tag information fail closed: do not downgrade a flagged reparse point to an ordinary file or directory.
- Keep Windows behavior explicit about the provider's existing path-based race limitations.

Non-goals:

- Following symbolic links, junctions, volume mount points, or any reparse target.
- Treating a junction and a volume mount point as distinct types based only on `IO_REPARSE_TAG_MOUNT_POINT`; both use the same tag.
- Adding a public resource subclass for junctions or mount points.
- Adding Windows hard-link identity or claiming handle-pinned, race-resistant Windows traversal.
- Changing POSIX scanning, mount-ID detection, polling, or filesystem mutation operations.

## 3. Native observation contract

### 3.1 Tag acquisition

When a no-follow metadata observation reports `FILE_ATTRIBUTE_REPARSE_POINT`, the Windows provider must query the tag from a handle opened for the reparse point itself, not its target.

The implementation must use the Win32 reparse-point handle semantics (including `FILE_FLAG_OPEN_REPARSE_POINT`; directory handles also require the appropriate backup-semantics flag) and `FSCTL_GET_REPARSE_POINT`. It must validate the returned buffer length and tag field before exposing the tag.

The tag is a native unsigned value. Preserve the raw numeric value in the provider observation; do not infer semantics from the tag's high bits or from the entry's name, extension, mode, or path.

The provider must close every native handle on success and failure. It must not issue an operation that opens the reparse target. This design does not claim that the current Windows path-based provider is race-free: a hostile concurrent rename/replacement can still occur between path-based observations. The implementation must document and test the exact identity checks it can provide, and must not advertise stronger guarantees than those checks support.

### 3.2 Provider transport

Extend the immutable `DirectoryEntryObservation` with an optional `reparse_tag: int | None` field.

- Non-Windows providers and ordinary entries report `None`.
- Windows reports the raw tag only after successful no-follow handle inspection.
- The value must be validated as a non-negative integer, excluding `bool`.
- A flagged reparse point whose tag cannot be obtained remains explicitly unresolved; it must not be returned as a normal file or directory observation.

The field is provider-to-scanner transport metadata. It is not a portable filesystem attribute, a resource UID, or a promise that every Windows filesystem supports every tag query.

## 4. Classification contract

The scanner classifies a flagged reparse point using the exact native tag:

| Native tag | Classification | Default scan behavior |
|---|---|---|
| `IO_REPARSE_TAG_SYMLINK` | Symbolic link | Existing `symlink_policy` applies; accept only when a no-follow target string is available |
| `IO_REPARSE_TAG_MOUNT_POINT` | Mount-point reparse point (junction or volume mount point) | Skip; never create a `Directory` or `SymbolicLink`, and never descend |
| Any other recognized tag | Other reparse point | Skip with an explicit classification; do not coerce |
| Unknown tag | Unknown reparse point | Skip with the raw tag retained in the observation/diagnostic |
| Tag unavailable or malformed | Unresolved reparse point | Skip or raise according to the scan error policy; never downgrade to ordinary entry |

The symbolic-link policy applies only to the symbolic-link tag. In particular, `symlink_policy="accept"` must not accept junctions, volume mount points, cloud placeholders, or arbitrary reparse tags.

A mount-point reparse tag does not by itself prove whether the entry is a volume mount point or a junction. The scanner must use the neutral term "mount-point reparse point" unless a separate, validated native observation establishes a narrower classification. This is distinct from Linux/Termux `MountBoundary`, which is based on descriptor-observed mount IDs.

The scanner must preserve the raw tag in a structured skip observation or a stable diagnostic representation. It must not silently discard the distinction by reporting every tag as a symbolic link.

## 5. Failure semantics

- If the initial no-follow metadata query fails, retain the existing provider `on_error` behavior.
- If the reparse attribute is present but the tag query fails, do not materialize the entry as `File` or `Directory`.
- If the returned reparse buffer is truncated, malformed, or internally inconsistent, treat the tag as unavailable.
- If the entry changes between the initial metadata query and native handle inspection, fail closed. Do not classify using a tag from a different object.
- If a symbolic-link target cannot be obtained safely, the entry is skipped or reported as an error; it is not accepted with an empty or fabricated target.
- Unknown tags are not fatal to an ordinary scan under the default skip behavior.
- All native handles must be released on every path, including exceptions.

The exact choice between a typed skipped-entry record and extending the existing `ScanResult.skipped` diagnostics must be settled before implementation. It must be additive and must not alter existing tuple semantics without a separately reviewed compatibility decision.

## 6. Security and compatibility

- Never resolve or traverse a reparse target.
- Never classify a junction or mount-point reparse tag as `SymbolicLink`.
- Never coerce unknown or unsupported reparse points into `File` or `Directory`.
- Do not use a path prefix, drive letter, extension, or `st_dev` as a substitute for the native tag.
- Preserve provider-root confinement and the documented Windows path-based race limitations.
- POSIX symbolic-link handling and descriptor-anchored mount-boundary observations remain unchanged.
- No content I/O, implicit mutation, polling changes, or new resource subclasses are introduced by this design.

## 7. Acceptance tests

1. A Windows symbolic-link tag is distinguished from other reparse tags.
2. Existing `symlink_policy="skip"`, `"accept"`, and `"raise"` behavior applies only to the symbolic-link tag.
3. A mount-point tag is skipped and is never traversed, including with `symlink_policy="accept"`.
4. A junction and a volume mount point are not distinguished without additional authoritative native evidence.
5. An unrelated known tag is reported as an unsupported reparse point, not a symbolic link.
6. An unknown tag is preserved diagnostically and skipped without aborting the scan under the default policy.
7. A flagged reparse point with unavailable/malformed tag information is never materialized as an ordinary entry.
8. A replacement between metadata and handle inspection is detected to the extent supported by the implemented handle identity checks; no race-free guarantee is claimed without a pinned traversal design.
9. Native handles are closed on success, API failure, malformed buffers, and exceptions.
10. No target is followed, and no entry outside the configured provider root is traversed.
11. POSIX tests and behavior remain unchanged.
12. Existing scan additive semantics, hierarchy invariants, serialization, and polling behavior remain unchanged.

## 8. Implementation gate

Implementation must not begin until the Windows handle-opening and identity-validation strategy is specified against the current `WindowsProvider` code, including share modes, access rights, directory handling, reparse buffer validation, and behavior on filesystems that do not support the query. The design must also decide whether tag details belong in `DirectoryEntryObservation`, a dedicated immutable reparse observation, or a typed scan diagnostic.

The first implementation increment should add provider-level native tag acquisition and contract tests. Scanner classification and user-visible diagnostics should follow in a separate, reviewable increment if they require a public `ScanResult` contract change.
