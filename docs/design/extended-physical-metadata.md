# Design: Extended physical metadata

**Status:** First increment implemented; remaining metadata attributes deferred  
**Scope:** Phase 8.1 of `docs/TODO.md`  
**Compatibility target:** GNU/Linux, Termux and Windows  
**Out of scope:** macOS support, polling changes, content I/O APIs, volume-level profiling

## 1. Current contract

`PhysicalProfile` is a frozen, slotted point-in-time observation. It currently reports existence, entry type, logical size, access/modification/creation timestamps, permission bits, owner/group IDs, device/inode identity, link count and a tuple of native integer attributes. Serialization converts timestamps to ISO-8601 strings and native attributes to a mapping.

The provider obtains this information from metadata/stat calls only. A missing entry is represented by `exists=False`; permission and I/O failures propagate. Cache mutation remains opt-in through `profile(update_cache=True)`.

Provider capabilities expose a set of metadata field names. This is the appropriate place to advertise whether an individual provider can report a field; a value of `None` in a profile must not be used to infer why a field is unavailable.

## 2. Design principles

1. A field must have one precise meaning, not merely a similar name across operating systems.
2. Do not derive physical allocation from logical file size.
3. Do not report POSIX `ctime` as creation/birth time. It is metadata-change time.
4. Optional metadata is `None` when it is not available in that observation. Provider capability metadata states whether the provider can report it on that runtime.
5. Preserve native attributes without pretending their bitmasks have portable meanings.
6. Keep profiling read-only and metadata-only. No file-content reads, hashes or content inspection.
7. Preserve existing fields, serialization keys and public method signatures. Additive fields are backward-compatible at the Python object level, but serialized output gains keys and must be documented.
8. Do not change monitor polling, monitor lifecycle or monitor event semantics.

## 3. Proposed first increment

Add only the following fields to `PhysicalProfile`:

| Field | Type | Meaning | Initial provider support |
|---|---|---|---|
| `allocated_size` | `int | None` | Bytes allocated to the entry by the filesystem, distinct from logical `size` | POSIX where `st_blocks` exists; otherwise unsupported |
| `metadata_change_time` | `datetime | None` | Time filesystem metadata/status was last changed; POSIX `st_ctime` | POSIX where `st_ctime` exists; Windows semantics require separate review and are not mapped in this increment |
| `preferred_io_block_size` | `int | None` | Preferred I/O block size reported by the OS (`st_blksize`); not the filesystem allocation unit | POSIX where `st_blksize` exists; otherwise unsupported |

### 3.1 Allocated size

On POSIX, derive bytes as `st_blocks * 512`, following the stat result's 512-byte block units. Do not use `st_blksize` as a multiplier. Sparse files may have `allocated_size < size`; compression, copy-on-write and filesystem-specific accounting may also affect the value.

Do not synthesize this value on Windows from logical size or cluster-size guesses. Windows support can be added later through a native query with a separately reviewed contract.

### 3.2 Metadata-change time

Expose the POSIX `st_ctime` timestamp as `metadata_change_time`, normalized to UTC in the same way as existing timestamps. It is not creation time and can change after permission, ownership, link-count or other metadata updates.

Keep `creation_time` behavior as it currently stands: use a true birth-time field when exposed; on Windows, the existing native creation-time mapping may remain. Do not add a fallback from POSIX `st_ctime` to `creation_time`.

### 3.3 Preferred I/O block size

Expose `st_blksize` as `preferred_io_block_size`. The name deliberately avoids calling it a filesystem block size or allocation unit. It is a provider/OS hint and may be absent. Do not infer volume allocation geometry from it.

## 4. Deferred attributes

The following are not part of the first increment:

- **Hidden:** On POSIX this is commonly a filename convention (leading dot), not an intrinsic stat attribute. Windows has a native hidden attribute. Do not add a misleading cross-platform boolean.
- **Read-only:** POSIX mode write bits and Windows read-only attributes have different semantics. Effective writability is already queried separately and is advisory. A portable `read_only` field needs a distinct native contract.
- **System/archive:** Preserve Windows values in `native_attributes`; do not expose portable booleans until provider-specific semantics and support are explicit.
- **Sparse/compressed/encrypted:** These require native filesystem queries on relevant platforms and cannot be inferred reliably from ordinary stat fields. Add them only with explicit capability reporting and platform tests.
- **Filesystem allocation unit / cluster size:** This belongs to a future `FilesystemProfile`, not per-entry `PhysicalProfile`.

## 5. Capability contract

Extend each provider's `metadata_fields` only for fields it can actually return on that runtime. Proposed names are exactly:

- `allocated_size`
- `metadata_change_time`
- `preferred_io_block_size`

Do not advertise a field solely because the operating system usually supports it; check the actual stat-result attribute/runtime support. Where the value can legitimately be zero, zero is a valid observation and must not be treated as missing.

The initial Windows provider must not advertise the three fields unless it has a reliable native implementation. A future Windows implementation may add one field independently without changing the meaning of the public field.

## 6. Serialization and cache behavior

- Keep the dataclass immutable and slotted.
- Add all new datetime fields to the existing ISO-8601 conversion path.
- Serialize integer fields as integers or `null`.
- Keep `native_attributes` serialization unchanged.
- Ensure `profile(update_cache=False)` does not mutate the resource.
- Ensure `profile(update_cache=True)` stores the exact returned immutable snapshot.
- A later profile replaces the cached snapshot; it does not merge old values into new observations.

## 7. Failure and unsupported behavior

- Missing entry: retain current `exists=False` result; metadata fields remain `None`.
- Supported field with a zero value: return zero.
- Runtime lacks the stat attribute: return `None` and do not advertise that field in capabilities.
- Permission or I/O failure: propagate the native/semantic error; do not convert it into missing metadata.
- Unexpected malformed native values: fail explicitly rather than silently coercing them.

There is no new public operation and no new exception type in this increment.

## 8. Acceptance tests

1. POSIX profile reports `allocated_size == st_blocks * 512` when `st_blocks` is available.
2. Logical `size` remains `st_size` and can differ from `allocated_size`.
3. POSIX `metadata_change_time` maps to `st_ctime`, is timezone-aware UTC, and is not copied into `creation_time`.
4. `preferred_io_block_size` maps exactly to `st_blksize` and is not used as an allocation multiplier.
5. Provider capabilities advertise only fields supported by the runtime.
6. Unsupported fields remain `None`; zero values remain zero.
7. Missing-entry and query-error behavior remains unchanged.
8. Cache update remains explicit and stores the returned snapshot by identity.
9. `to_dict()` serializes new fields deterministically and preserves all existing keys and formats.
10. Windows tests verify that unsupported POSIX-only fields are not fabricated or advertised.
11. Run the full Linux/Windows CI matrix and a real Termux suite; no polling tests or monitor behavior should change.

## 9. Security and compatibility review

This increment uses only metadata returned by the provider's existing confined stat path. It must not introduce path-based fallback queries on the descriptor-relative POSIX provider. It must not open file contents, follow symbolic links, or broaden root access.

The fields are point-in-time observations and do not establish authorization, allocation guarantees, future availability or filesystem immutability. The additive dataclass and serialization changes must be called out in release notes before release.

## 10. Implementation status and boundary

The three first-increment fields above are implemented in `PhysicalProfile` and the POSIX provider, with independent capability declarations, serialization support, documentation and acceptance tests. The Windows provider does not fabricate these POSIX-only fields. Deferred attributes remain out of scope and require a separate design review before implementation.
