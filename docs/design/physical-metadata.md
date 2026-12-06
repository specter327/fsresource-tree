# Design — Extended physical metadata

**Status:** Contract reviewed; implementation in progress  
**Roadmap:** Phase 8.1  
**Supported runtimes in scope:** GNU/Linux, Android/Termux and Windows

## 1. Objective

Extend the immutable `PhysicalProfile` snapshot with useful physical metadata while preserving precise field semantics across supported runtimes. A field is exposed only when the provider can obtain it from a documented native source with a defensible meaning.

This work does not add file-content APIs, filesystem mutations, implicit refreshes, or changes to the existing polling monitor.

## 2. Existing contract

`PhysicalProfile` is a frozen point-in-time observation. It currently reports existence, entry type, logical size, access/modification timestamps, creation time when available, permissions, owner/group identifiers, device/inode identity, link count and raw native attributes.

- `observed_at` is the UTC time at which the provider assembled the snapshot.
- A missing entry is represented by `exists=False`; permission and I/O errors propagate.
- Unsupported metadata is represented as `None`, not guessed.
- Cache mutation remains opt-in through `profile(update_cache=True)`.
- A cached profile is not a live view.

## 3. Timestamp semantics — mandatory correction

Timestamp names must describe the native meaning, not merely reuse a similarly named OS field.

| Public field | POSIX (Linux/Termux) | Windows |
|---|---|---|
| `last_access_time` | `st_atime` | last-access timestamp from the stat result |
| `last_modified_time` | `st_mtime` | last-write timestamp from the stat result |
| `creation_time` | `st_birthtime` only when genuinely exposed; otherwise `None` | `st_birthtime` when exposed (Python 3.12+); fall back to `st_ctime` on older Python runtimes |
| `metadata_changed_time` | `st_ctime` | `None` unless a distinct native metadata-change timestamp is available |

**Never** use POSIX `st_ctime` as creation/birth time. It records inode status/metadata change time. On Windows, prefer `st_birthtime` when Python exposes it (available since Python 3.12); use `st_ctime` only as the compatibility source on older Python runtimes. Do not label the currently exposed Windows `st_ctime` as metadata-change time.

Keep the existing `creation_time` field to avoid an unnecessary public rename. Add `metadata_changed_time` as an optional field. Do not add a duplicate `birth_time` alias unless a concrete consumer requirement justifies it.

All exposed timestamps remain timezone-aware UTC `datetime` values. If the native source is absent, the field is `None`.

## 4. Allocation and storage metadata

Evaluate these optional fields:

- `allocated_size: int | None`: allocated storage in bytes. On POSIX, derive from `st_blocks * 512` only when `st_blocks` is available and document the native unit. Do not substitute logical `st_size`.
- `block_size: int | None`: preferred filesystem I/O block size from `st_blksize`, when available on POSIX. This is a hint, not a guarantee about physical device sectors.
- `block_count: int | None`: native allocated block count from `st_blocks`, with its unit explicitly documented (POSIX reports 512-byte units).

Do not infer allocation from logical size. Do not expose a generic physical-sector size under the name `block_size`. The initial implementation exposes these three allocation fields only on POSIX when the corresponding stat attributes exist; Windows returns `None` unless a separately verified native source is added.

Sparse/compressed/deduplicated storage can make allocated size differ from logical size. That difference alone is not a portable proof that a file is sparse or compressed.

## 5. Attributes and native metadata

The existing `native_attributes` representation remains the loss-preserving escape hatch for platform-specific integer attributes. Do not replace or reinterpret native values.

Normalized optional boolean fields (each independently capability-gated):

- `hidden`
- `read_only`
- `system`
- `archive`
- `sparse`
- `compressed`
- `encrypted`

Initial platform policy:

- **Windows:** the corresponding `FILE_ATTRIBUTE_*` bits in `st_file_attributes` may support hidden, read-only, system, archive, sparse, compressed and encrypted observations. Expose a normalized field only when the runtime provides the native attribute value and the bit definition is stable. Preserve the raw integer in `native_attributes`.
- **POSIX:** a leading dot is a naming convention, not a filesystem hidden attribute. Do not report it as a physical hidden flag. Read-only must not be inferred from mode bits because effective access also depends on ownership, ACLs, mount options and process identity. Do not claim generic system/archive/compressed/encrypted flags without a specific filesystem API.
- **Sparse:** do not infer a boolean from `allocated_size < size`; compression, deduplication, metadata accounting and filesystem behavior can produce the same observation. Add a normalized sparse flag only when a native source explicitly reports it.

Where a normalized value is not available or not meaningful on a runtime, return `None`, and omit the corresponding capability from `ProviderCapabilities.metadata_fields`.

## 6. Provider capability contract

- Add each field name to `metadata_fields` only when the provider can actually report that field on the current runtime.
- Capability declarations describe availability, not guaranteed non-null values for every entry (for example, a filesystem may omit birth time for a particular object).
- Keep OS identity, filesystem format and metadata-field availability separate.
- Do not add broad capability flags for individual fields if the existing field-name capability set expresses the contract clearly. Revisit grouped capabilities only if the number or semantics of capabilities make the current set inadequate.

## 7. Failure and security semantics

- The metadata operation must remain no-follow and confined to the provider root.
- It must not open or read file contents.
- Unsupported fields yield `None`; they must not cause fabricated fallback values.
- A failure to obtain the entry's underlying stat observation (permission denied, I/O error, stale path, etc.) continues to propagate as an operational error. Do not convert it to `exists=False`.
- Metadata extraction must not weaken descriptor-relative POSIX behavior or the documented path-based Windows limitations.
- The snapshot is point-in-time and advisory; it is not an authorization decision or a promise that the entry remains unchanged.

## 8. Serialization and compatibility

- New fields are optional and serialize explicitly as `null` when unavailable.
- Preserve existing field names and meanings. In particular, retain `creation_time` with the corrected platform semantics above.
- Preserve UTC ISO-8601 serialization in `to_dict()`.
- Add regression tests for existing serialized keys and new optional fields.
- Do not introduce a compatibility shim for a field whose meaning is corrected; document the exact semantics and avoid returning a known-wrong value.

## 9. Acceptance tests

### Shared contract
- Frozen snapshot behavior and UTC timestamps.
- POSIX `st_ctime` versus `st_birthtime` semantics, and Windows creation-time semantics.
- Each Windows normalized attribute is checked against its individual native bit.
- POSIX allocation fields are gated by the corresponding `stat_result` attributes.
- Unsupported fields are `None` and are absent from provider capability declarations.
- `to_dict()` serializes every timestamp consistently and preserves raw native attributes.
- `profile(update_cache=False)` does not mutate the resource; `True` stores the exact returned snapshot.
- Missing entries remain distinct from permission and I/O failures.
- Metadata collection never reads file contents.

### POSIX: GNU/Linux and Termux
- When exposed, `st_blocks` maps to block count and allocated bytes using the documented 512-byte unit.
- `st_blksize` is exposed only when present.
- `st_ctime` maps to `metadata_changed_time`, never `creation_time`.
- `creation_time` is populated only from `st_birthtime` when available.
- Dot-prefixed names do not create a physical hidden attribute.
- Mode bits are not misrepresented as a normalized read-only attribute.

### Windows
- Native `st_file_attributes` are retained without loss.
- Each normalized Windows attribute is tested against its exact `FILE_ATTRIBUTE_*` bit.
- `creation_time` uses the Windows creation timestamp.
- `metadata_changed_time` remains unavailable unless a distinct native source is implemented and tested.
- Missing native attributes produce `None`, not guessed defaults.

### Runtime validation
- CI: GNU/Linux and Windows matrix.
- Manual: real Android/Termux runtime.
- Tests must assert semantics conditionally when the underlying runtime does not expose a native field; absence is a supported outcome.

## 10. Implementation sequence

1. [x] Add semantic regression tests first, especially the POSIX `ctime` versus birth-time distinction.
2. [x] Add optional fields to `PhysicalProfile` and serialization.
3. [x] Populate fields in the local provider only from verified native stat attributes.
4. [x] Update provider metadata capabilities.
5. [x] Update README and architecture documentation with field meanings and platform availability.
6. [ ] Run the full CI matrix and validate on Termux before considering the phase complete.

## 11. Explicitly out of scope

- Changing or extending polling, monitor lifecycle, event detection or polling intervals.
- Native OS notification backends.
- Filesystem/volume-level statistics (Phase 8.2).
- New resource types or link-following behavior.
- File-content read/write/append/overwrite/stream/hash APIs.
- Permission, ownership or native-attribute mutation operations.
- Claims of uniform metadata availability across filesystems or operating systems.
