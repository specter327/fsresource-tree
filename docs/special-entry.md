# POSIX special filesystem entries

`SpecialEntry` is a terminal filesystem model resource for one POSIX directory entry that is neither a directory, regular file nor symbolic link.

## Supported kinds

`SpecialEntryKind` is a closed enum:

| Value | POSIX classification |
|---|---|
| `fifo` | `stat.S_ISFIFO(st_mode)` |
| `socket` | `stat.S_ISSOCK(st_mode)` |
| `character_device` | `stat.S_ISCHR(st_mode)` |
| `block_device` | `stat.S_ISBLK(st_mode)` |

The scanner uses the no-follow `stat_result` already supplied by `DirectoryScanObservation`. It does not open entries, connect to sockets, read from FIFOs, follow symbolic links, or resolve entries outside the provider's established scan boundary. Windows-native objects are not mapped to these POSIX kinds.

A resource represents one directory-entry name. Its UID is model identity, not physical identity. Character and block devices expose `device_major` and `device_minor` from `st_rdev`; these numbers describe the device node and are never used to access a device.

## Scanning

Both `scan()` and `Directory.scan()` accept the keyword-only `special_entry_policy`:

- `"skip"` (default): preserve the existing skip reason (`unsupported filesystem entry type`) so existing monitor recovery behavior remains unchanged.
- `"accept"`: materialize or reuse a `SpecialEntry`.
- `"raise"`: raise a `ValueError` identifying the path and classified kind (or unsupported POSIX mode).

This policy is independent of `symlink_policy`. Exclusions still apply; the exclusion callback receives `is_directory=False` for special entries. Scanning remains additive and never removes stale model children. Repeated scans reuse an existing entry only when its kind and device numbers match.

## Model and operations

`SpecialEntry` is terminal and has no filesystem operation mixins. It does not expose open/read/write, copy, move, rename, delete, permission, ownership or timestamp operations. The initial implementation does not add physical profiling, inspection, hard-link grouping, or provider capabilities for these entries.

`SpecialEntry` participates in filesystem model traversal, text/Mermaid rendering, and the existing model-only query fields such as `name`, `depth` and `resource_type`. File-specific fields are inapplicable. `compare()` recognizes each POSIX kind and reports a kind mismatch as a type conflict; `reconcile()` can preview or explicitly detach that model-side conflict.

## Filesystem JSON

The filesystem JSON exporter remains model-only and export-only:

- Trees containing only the pre-existing resource types retain schema version 1.
- A serialized tree containing a `SpecialEntry` uses schema version 2.
- Version 2 preserves all existing v1 records and adds `special_entry` records with `kind`; device major/minor are present only for character/block devices.
- The generic `resourcetree` serializer is not changed. Filesystem model dictionary reconstruction is extended for `SpecialEntry`; this is separate from adding an importer for the versioned filesystem JSON envelope, which remains out of scope.

Polling schedule, lifecycle, event types, and snapshots of monitorable `Directory` and `File` resources are unchanged. Like `SymbolicLink`, `SpecialEntry` is excluded from monitor snapshots because it has no `profile()` operation and is not a monitorable resource.
