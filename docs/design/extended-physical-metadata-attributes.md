# Design: Remaining per-entry physical metadata

**Status:** Proposal; no implementation changes authorized by this design alone  
**Scope:** Follow-up to Phase 8.1 of `docs/TODO.md`  
**Compatibility target:** GNU/Linux, Termux and Windows  
**Out of scope:** macOS support, volume-level allocation geometry, content inspection, polling changes, filesystem mutation

## 1. Existing contract and implemented baseline

`PhysicalProfile` is an immutable, slotted, point-in-time metadata observation. The first increment is already implemented and documented in `docs/design/extended-physical-metadata.md`:

- `allocated_size`: POSIX `st_blocks * 512`, when exposed by the runtime.
- `metadata_change_time`: POSIX `st_ctime`, distinct from creation/birth time.
- `preferred_io_block_size`: POSIX `st_blksize`, an I/O hint rather than an allocation unit.

These fields have serialization and provider-capability coverage. The existing `native_attributes` tuple preserves raw integer values exposed through `st_flags` and/or `st_file_attributes`. The first-increment contract must not be redefined by this proposal.

The provider obtains observations through its existing confined metadata path. It must not follow symbolic links, introduce path-based fallbacks, read file contents, or refresh a cache unless the caller explicitly requests it.

## 2. Design goals

1. Give every normalized field one precise meaning and document platform-specific semantics.
2. Preserve raw native attributes; never reinterpret an unknown bitmask as portable flags.
3. Separate intrinsic filesystem attributes from filename conventions, permission modes and effective-access observations.
4. Advertise each field only when the configured provider/runtime can actually report it.
5. Distinguish unsupported, unavailable-for-this-entry and observed false/zero values. Do not use a boolean default to erase uncertainty.
6. Keep the profile immutable and point-in-time. These values are not authorization decisions.
7. Keep this work additive; do not silently change existing field meanings or serialized keys.
8. Do not modify polling, monitor lifecycle, event semantics or scan behavior.

## 3. Candidate field assessment

### 3.1 Hidden

**Decision: do not add a portable `hidden: bool` field.**

On POSIX, a leading dot is a naming convention, not an intrinsic stat attribute. Treating it as a physical attribute would mix the resource's modeled name with provider metadata. On Windows, the hidden bit is part of the native file-attribute mask.

If a later consumer needs this information, expose a Windows-specific normalized field only when the provider can read the native attribute reliably, or expose a separately named name-derived predicate outside `PhysicalProfile`. Do not make the two meanings share one field.

### 3.2 Read-only

**Decision: do not add a portable `read_only: bool` field.**

POSIX write mode bits, ACLs, mount-level read-only state, immutable flags and effective writability are distinct mechanisms. Windows' read-only file attribute is also not equivalent to an ACL authorization decision. The existing `writable()` observation is process-identity-specific and advisory.

Retain permission bits, effective-access checks and raw native attributes as separate observations. A future Windows-specific native read-only attribute may be considered independently, with an explicit name and contract; it must not be inferred from `writable() == False`.

### 3.3 System and archive

**Decision: preserve raw Windows bits; do not add cross-platform booleans in this increment.**

These are Windows file-attribute semantics, not portable filesystem properties. Their presence in `st_file_attributes` may be exposed through the existing `native_attributes` representation. A future normalized field would need to be explicitly Windows-scoped, capability-advertised, and tested against directories, files and unsupported entry types.

### 3.4 Sparse

**Decision: defer a normalized sparse flag pending provider-specific query design.**

Logical size and allocated size are not sufficient to classify sparsity. A file may have unallocated ranges for reasons that do not map uniformly to a single portable flag; allocation can also change while the observation is being collected.

Windows exposes a sparse-file attribute. Linux filesystems may expose filesystem-specific flags or extent information, but ordinary `stat` data does not provide a universal sparse classification. Do not infer sparse status from `allocated_size < size`. Any future field must specify whether it means a native sparse attribute, the presence of holes, or a filesystem-reported property; those meanings must not be conflated.

### 3.5 Compressed

**Decision: defer a normalized compressed flag pending provider-specific query design.**

Compression can be transparent, per-file, per-directory inherited, or filesystem-managed. Logical size and allocated size do not prove compression. Windows has a native compressed attribute; Linux support depends on filesystem and query interface. Do not infer compression from allocation ratios or filesystem type alone.

A future implementation must state whether it reports a native per-entry flag or a stronger filesystem-specific fact. It must not claim that all bytes are compressed or quantify compression ratio unless a native API actually provides that information.

### 3.6 Encrypted

**Decision: defer a normalized encrypted flag pending provider-specific query design.**

Encryption may be per-file, directory-policy inherited, filesystem-wide, volume-wide or implemented below the filesystem. A generic boolean cannot safely describe all of these. Windows has a native encrypted attribute; Linux filesystems may expose per-file encryption policy or filesystem-specific state, but the semantics differ.

Do not infer encryption from filesystem type, mount options, filename, permissions or successful metadata access. A future design must define the exact scope and meaning (entry, inherited directory policy, filesystem or volume) and report only what the native query establishes.

### 3.7 Birth/creation time

**Decision: retain the existing `creation_time` field and tighten its documented source semantics; do not add another timestamp field in this increment.**

The provider currently maps a true `st_birthtime` where exposed and retains the existing Windows `st_ctime` fallback. POSIX `st_ctime` is metadata-change time and must never be used as creation time. The existing Windows fallback must be covered by platform/runtime-specific tests and must not be generalized to POSIX.

Timestamp presence must be tested with an explicit `None` check, not truthiness: Unix timestamp zero is a valid birth-time observation and must not be discarded as though the field were absent. A regression fix for this case is tracked independently in PR #72.

A future change to the Windows source mapping is a separate compatibility decision because it can alter serialized observations. No fallback to file modification time or inode-generation guesses is permitted.

## 4. Raw native attributes contract

Keep `native_attributes` as a tuple of name/integer pairs in `PhysicalProfile` and as a mapping in serialization.

- Preserve the raw integer exactly as returned by the runtime.
- Include only native fields actually present and non-`None` in the stat result.
- Do not decode bitmasks into a generic cross-platform namespace.
- Do not assume `st_flags` and `st_file_attributes` use interchangeable bit definitions.
- Do not promise stable bit assignments across operating systems, filesystems or runtime versions.
- Provider capabilities may advertise `native_attributes` only when at least one supported native source is actually available.
- If richer decoding is later justified, add a separate typed representation with an explicit namespace/source identifier; do not change the existing tuple's meaning.

The current mapping key identifies the native source field, not a portable attribute name. Documentation and tests must preserve that distinction.

## 5. Capability and observation semantics

Provider `metadata_fields` advertises normalized fields the provider can report on the current runtime. It must not advertise a field merely because the operating system family commonly supports it.

For any future optional field:

- A missing entry retains the existing `exists=False` result and has no per-entry metadata values.
- A supported query that observes false returns `False`; it must not be converted to `None`.
- A field that is not supported by the provider is omitted from capabilities.
- A field supported in principle but unavailable for this entry may be `None`, with that distinction documented.
- Permission and I/O errors propagate; they are not converted to false or unavailable.
- Malformed native values fail explicitly rather than being silently coerced.

If these states cannot be represented unambiguously by the current profile/capability contract, the field must not be added until a separate result-state design is approved.

## 6. Platform query constraints

### GNU/Linux

- Ordinary `stat` metadata remains the baseline.
- Filesystem-specific ioctls or other native queries require a separate, explicit provider capability and documented error behavior.
- Queries must operate on the provider's already-confined descriptor or a verified descriptor-relative entry. No absolute-path or unchecked path fallback is permitted.
- Do not assume that a Linux-specific flag is supported by every filesystem.
- Do not make Linux-specific native queries available on Android/Termux without independent runtime and device validation.

### Termux / Android

- Android is not treated as GNU/Linux for syscall or filesystem-feature support merely because it uses a Linux kernel.
- Native queries must be tested on the actual Termux Python/runtime and Android filesystem environment.
- Unsupported APIs remain unadvertised and raise the established unsupported-operation error if explicitly requested.
- No native metadata query may weaken the current provider root confinement.

### Windows

- `st_file_attributes` remains raw native metadata.
- Any normalized Windows-only attribute must use documented native constants and be independently capability-advertised.
- Do not claim full NTFS ACL evaluation or infer effective writability from the read-only bit.
- Path-based provider limitations and concurrent-replacement constraints remain unchanged.

## 7. Serialization and cache

- Existing `PhysicalProfile.to_dict()` keys and value formats remain unchanged.
- New normalized fields, if approved in a later implementation PR, must be additive and deterministic.
- Native bitmasks remain integers; no platform-dependent string decoding is introduced into the existing mapping.
- `profile(update_cache=False)` must not mutate the resource.
- `profile(update_cache=True)` stores the exact returned immutable snapshot.
- A fresh profile replaces the cached snapshot; it does not merge older observations.
- No profile or serializer may trigger native queries or cache refresh implicitly.

## 8. Acceptance criteria for a future implementation

Before implementing any candidate attribute:

1. Name the exact native source and define its scope (entry, inherited directory, filesystem or volume).
2. Specify GNU/Linux, Termux and Windows support independently.
3. Define supported, unsupported, per-entry-unavailable, false and error behavior.
4. Prove that the query remains within provider root confinement and does not follow links.
5. Add tests for positive, negative, unavailable, unsupported and error outcomes where applicable.
6. Verify native bitmask preservation and serialization stability.
7. Verify cache behavior and no implicit provider calls from model-only operations.
8. Run the complete Linux/Windows CI matrix and the real Termux suite.
9. Confirm no polling or monitor tests/semantics were changed.

## 9. Explicit non-goals

- No file-content reads, hashes, streams or content inspection.
- No inference of sparse/compressed/encrypted state from size ratios or filesystem names.
- No generic `hidden`, `read_only`, `system`, `archive`, `sparse`, `compressed` or `encrypted` booleans without a separately reviewed semantic contract.
- No filesystem allocation-unit fields in `PhysicalProfile`; volume geometry belongs to `FilesystemProfile`.
- No changes to scan, reconciliation, polling or monitor behavior.
- No implementation or public API changes are authorized merely by merging this design.
