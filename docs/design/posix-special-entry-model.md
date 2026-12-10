# Design: POSIX special-entry resources

**Status:** Proposed contract; design only. No implementation or public API change is included in this branch.  
**Scope:** Phase 8.3 of `docs/TODO.md`  
**Target:** POSIX providers on GNU/Linux and Termux first; Windows behavior remains explicitly unsupported unless a native entry type is separately specified.  
**Out of scope:** Content I/O, opening special entries, creation/deletion/copy/move, link following, mount traversal changes, polling changes, and generic resource-tree changes.

## 1. Problem

The filesystem model currently has three concrete entry representations: `Directory`, `File` and `SymbolicLink`. The scanner intentionally materializes only regular files and directories (plus accepted symbolic links); other entry types are reported as skipped.

POSIX exposes additional entry kinds through a no-follow metadata observation:

- FIFO / named pipe;
- Unix-domain socket;
- character device;
- block device.

These are not regular files. Treating them as `File` would accidentally expose assumptions about content, copy, mutation and profiling that do not hold. Treating them as `Directory` would violate hierarchy semantics. Opening them during discovery is prohibited: FIFO opens can block, sockets have connection semantics, and device opens can trigger external behavior.

This design selects one explicit terminal resource representation for these four kinds. It does not authorize implementation in this change.

## 2. Model contract

### 2.1 Dedicated terminal resource

Introduce a filesystem-specific `SpecialEntry` terminal resource, backed by the generic `Asset` base rather than `File` or `Directory`.

Its required public discriminator is a closed `SpecialEntryKind` enum:

- `FIFO`
- `SOCKET`
- `CHARACTER_DEVICE`
- `BLOCK_DEVICE`

The resource represents one directory entry (one name under one parent), not a canonical physical object. Different names always produce different resource instances and UIDs, even if their physical identity observations happen to match. The model resource name is the exact entry name; no extension or filename decomposition is performed.

Required constructor data:

- `name`: non-empty directory-entry name;
- `kind`: exact `SpecialEntryKind` member;
- `parent`: `Directory | None`;
- ordinary resource `uid` and generic model metadata.

Device numbers are type-specific optional fields, but mandatory for device kinds:

- `device_major`
- `device_minor`

Both must be non-negative integers excluding bool. They must be absent for FIFO and socket entries. Values are decoded from the observed `st_rdev` using the platform's `os.major()` and `os.minor()`; do not expose a guessed portable device identifier. The pair identifies a device number, not a unique device object or hardware instance.

The class has no children, target, content, stream, descriptor, connection, or implicit provider state. It must not inherit `FilesystemResourceOperations`.

### 2.2 Parent and hierarchy rules

A `Directory` may contain `Directory`, `File`, `SymbolicLink` and `SpecialEntry` children. A `SpecialEntry` parent, when present, must be a `Directory`.

A `SpecialEntry` is always terminal. It cannot be a scan root, parent, or traversal container. It is a child of a Directory in the modeled tree; a detached instance may be constructed with parent=None for model assembly, but scan accepts only Directory roots. Existing tree UID uniqueness and parent/child consistency rules continue to apply.

No special entry is promoted to a `File` subclass. No separate classes are introduced for FIFO, socket, character device and block device in this increment; the enum is the exact type discriminator and avoids four classes with identical hierarchy behavior.

## 3. Classification and observation

Classification is based only on one no-follow metadata observation of the directory entry:

| POSIX mode predicate | `SpecialEntryKind` |
|---|---|
| `stat.S_ISFIFO(st_mode)` | `FIFO` |
| `stat.S_ISSOCK(st_mode)` | `SOCKET` |
| `stat.S_ISCHR(st_mode)` | `CHARACTER_DEVICE` |
| `stat.S_ISBLK(st_mode)` | `BLOCK_DEVICE` |

The scanner must use the already supplied no-follow `stat_result` from `DirectoryScanObservation`. It must not call `stat()` following the entry, open it, connect to it, read from it, or re-resolve it by an unconfined absolute path.

A mode that does not match regular file, directory, symbolic link, or one of the four supported special kinds remains unsupported. Unknown mode combinations are skipped or rejected by the selected policy; they are never coerced into a known kind.

On Windows, this enum does not classify named pipes, devices, reparse points or other native objects. Windows named pipes are not filesystem directory entries in the POSIX sense. Do not map Windows device namespaces or reparse tags into these POSIX kinds. A future Windows representation requires a separate native contract.

## 4. Scan policy

Add an independent keyword-only `special_entry_policy` to `scan()` and `Directory.scan()`:

- `"skip"` (default): preserve current behavior; add the path and stable reason to `ScanResult.skipped`;
- `"accept"`: materialize a `SpecialEntry` and include it in `ScanResult.discovered` or `reused` under the existing additive semantics;
- `"raise"`: raise a documented policy exception identifying the entry path and classified kind.

This policy is independent of `symlink_policy`. A symlink is never a `SpecialEntry`, and the special-entry policy never changes symlink or reparse-point handling.

Name exclusions and the existing exclusion callback still apply to classified special entries. Because the existing callback accepts `(name, is_directory)`, special entries are passed with `is_directory=False`; this is classification metadata only and must not cause them to be treated as `File` resources.

Default skip behavior and existing `ScanResult` accounting semantics remain unchanged; the tuple element type annotations must be widened to include SpecialEntry without changing field names or count semantics. Accepted entries are additive; scanning never prunes stale model children. Existing model/physical type conflicts remain errors.

## 5. Physical identity

A resource UID identifies the model entry and is not a physical identity.

For POSIX providers, `(st_dev, st_ino)` may be retained as a point-in-time, provider-scoped observation when the provider can obtain it through its established no-follow, confined metadata path. It must not be treated as durable, globally unique, serialized identity or a security authorization token.

Do not add grouping or persistent indexes for special entries in this increment. In particular:

- FIFO and socket inode identity can be transient and namespace-scoped;
- device-node `st_rdev` major/minor identifies the device number encoded in the node, not the inode or hardware instance;
- two device nodes with equal major/minor remain two directory-entry resources;
- `st_nlink` is a native count, not a count of entries discovered in the model.

The existing `PhysicalProfile` remains an observation and is not expanded solely to support this resource type. Whether `profile()`, `inspect()`, query predicates or hard-link grouping should accept `SpecialEntry` is deferred to a separate contract. No unsupported provider capability may be inferred from the presence of the class.

## 6. Operations and safety

The initial `SpecialEntry` contract is intentionally descriptive and terminal:

- no open/read/write/append/overwrite/stream/hash operation;
- no copy, move, rename, delete, create, purge or permission/ownership/time mutation method;
- no implicit provider lookup or descriptor acquisition;
- no content or target access;
- no recursive traversal through the entry.

Do not inherit operation mixins that make unsupported operations appear available. If a future operation is safe and useful for one specific kind, define and test its provider capability, race semantics, privilege behavior and failure contract separately.

The scanner and serializer must not open special entries. Device major/minor values are descriptive metadata only and must never be used to access a device.

## 7. Serialization and compatibility

The generic `resourcetree` serializer remains unchanged. The filesystem-specific resource model already exposes dictionary reconstruction through resource `from_dict()` methods; this increment extends that existing model round-trip contract to `SpecialEntry` so directory and tree model round trips do not discard or reject the new resource type. This model dictionary format is distinct from the versioned filesystem JSON export envelope. The filesystem JSON API remains export-only: this increment does not introduce an importer/deserializer for `filesystem_to_dict()` or `filesystem_to_json()` documents.

The versioning rule is content-sensitive and preserves existing output:

- A modeled tree containing only Directory, File and SymbolicLink continues to emit the exact version-1 envelope and record structure.
- A modeled tree containing one or more SpecialEntry resources emits schema version 2.
- Version 2 accepts all version-1 resource records unchanged and adds the `"special_entry"` record with UID, name, lowercase kind, and device major/minor only for character/block devices.
- A version-1 document is never emitted with a `"special_entry"` record.
- The schema identifier remains `fsresourcetree.filesystem-resource-tree`; `schema_version` is the major structural version.

This is an exporter-only compatibility policy. No importer or deserializer for the versioned filesystem JSON envelope is included. Existing filesystem model `from_dict()` reconstruction is not that importer; it continues to reconstruct the package's model dictionary representation and is extended to accept `SpecialEntry`. Any future versioned-JSON importer must explicitly define v1/v2 validation and must reject unknown special-entry kinds and malformed device fields. Version-1 output for trees without SpecialEntry must remain byte-for-byte structurally equivalent to the current API contract.

## 8. Failure semantics

- Missing or inaccessible parent directory: preserve existing scan `on_error` behavior.
- Malformed or unsupported mode information: skip with an explicit stable reason under `"skip"`; raise a documented classification/policy error under `"raise"`.
- Invalid device number conversion or invalid model payload: fail explicitly; do not substitute zero or omit a required field.
- Existing child with a different resource type or different `SpecialEntryKind`: report a model/physical type conflict; do not mutate or replace it implicitly.
- Provider lacks a supported no-follow scan observation: retain unsupported-entry behavior; do not fall back to opening or path-following.
- Partial scan failures preserve the current `ScanResult.completed`, `errors` and additive semantics.

## 9. Required tests before implementation

### Classification
- Each of FIFO, socket, character device and block device maps to exactly one enum member from synthetic no-follow stat observations.
- Regular files, directories and symlinks retain their current classification and policy behavior.
- Unknown mode values are not coerced.
- Windows tests prove that POSIX special kinds are not fabricated from Windows-only entries.

### Model
- Constructor validation for enum, name, parent, device fields, bool-as-int rejection and forbidden device fields.
- Terminal behavior: cannot contain children or serve as a scan root.
- Directory attachment accepts SpecialEntry and rejects unrelated resource types.
- Distinct directory-entry names produce distinct resources and UIDs; no shared mutable instance.

### Scan
- Default `"skip"` preserves current behavior and exact existing counts.
- `"accept"` creates/reuses typed resources; `"raise"` fails with path and kind.
- Exclusion by name and callback works without treating the entry as a File.
- Repeated scans reuse matching SpecialEntry instances; kind changes produce explicit type conflict.
- No open/connect/read operation is called; no symlink following or provider-boundary escape occurs.
- Partial errors preserve ScanResult accounting and no-pruning behavior.

### Serialization and compatibility
- Generic `resourcetree` serialization remains unchanged.
- Filesystem resource model dictionary round trips preserve every special-entry kind and applicable device-number combination.
- Filesystem JSON v2 export represents every kind and device-number combination deterministically; no versioned-JSON importer is added.
- Version-1 payloads retain their exact current behavior; v1 rejects the new discriminator.
- Malformed enum/device fields fail explicitly.
- Text/Mermaid rendering and in-memory query behavior are either explicitly supported or explicitly reject SpecialEntry; no accidental File assumptions.

### Platform validation
- GNU/Linux CI covers all four native entry types, including permission-restricted and cleanup-safe fixtures.
- Termux validates FIFO/socket classification and device metadata where the runtime permits creation/inspection; unavailable operations are skipped by capability, not silently passed.
- Windows CI validates unchanged behavior and explicit unsupported semantics.
- Full Linux/Windows CI and real Termux suite pass before implementation merge.

## 10. Non-goals and invariants

- No polling, monitor lifecycle, event semantics or polling-strategy changes.
- No mount-boundary traversal changes.
- No changes to existing symlink or Windows reparse-point policy.
- No content I/O APIs and no opening special entries.
- No implicit physical mutation.
- No generic serializer changes.
- No provider-wide capability flag for all special entries.
- No fabricated cross-platform identity or metadata.
- No change to existing scan additive/non-pruning semantics.
