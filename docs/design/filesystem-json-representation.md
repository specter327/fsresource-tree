# Design: Versioned filesystem-specific JSON representation

**Status:** Proposed contract; design review required before implementation.
**Scope:** Phase 8.6 — structured export of an already-modeled filesystem hierarchy
**Dependencies:** Filesystem Directory, File, SymbolicLink, deterministic walker and cached PhysicalProfile
**Related:** docs/design/tree-resource-representations.md, docs/design/resource-inspection.md, docs/design/in-memory-resource-queries.md

## 1. Problem

The generic resourcetree serializer represents the generic resource/container model. It must not become the implicit home for filesystem-specific fields such as file extensions, symbolic-link targets or physical metadata.

Callers need a stable, machine-readable representation of a filesystem resource subtree that can be persisted or passed to another system without conflating modeled state with live filesystem state.

## 2. Goals

- Define a versioned, filesystem-specific JSON document independent of generic serialization.
- Preserve resource type, UID, modeled name, File extension, SymbolicLink target, hierarchy and sibling order.
- Optionally include only already-cached PhysicalProfile observations, with their timestamps and null values.
- Make depth truncation explicit and deterministic.
- Provide both a JSON-compatible Python mapping and serialized JSON text without writing files.
- Reject unsupported values and malformed hierarchies rather than silently producing lossy output.
- Keep export model-only: no provider resolution, physical enumeration, metadata refresh or filesystem mutation.

## 3. Non-goals

- No deserializer/importer in version 1.
- No changes to Resource.to_dict(), to_json(), XML serialization or generic resourcetree classes.
- No automatic scan(), profile(), inspect(), access checks, filesystem statistics or FilesystemProfile queries.
- No file-content reads, MIME detection, hashing or content metadata.
- No resource metadata export in version 1. Generic metadata has no constrained JSON domain and is not required to represent filesystem identity or hierarchy.
- No parent pointers, provider references, absolute paths, runtime platform objects or open handles.
- No symbolic-link target resolution or traversal.
- No JSON file output; callers own filesystem writes.
- No change to polling or monitor behavior, lifecycle, event semantics or public API.

## 4. Public API

Add a separate module, fsresourcetree.serialization, with two functions:

- filesystem_to_dict(resource: Directory | File | SymbolicLink, *, include_physical_profile: bool = False, max_depth: int | None = None) -> dict[str, object]
- filesystem_to_json(resource: Directory | File | SymbolicLink, *, include_physical_profile: bool = False, max_depth: int | None = None, indent: int | None = 2) -> str

Both functions accept exactly one modeled resource as the document root. A File or SymbolicLink is a valid terminal root. The root is always included at depth zero.

filesystem_to_dict() is the canonical transformation. filesystem_to_json() delegates to it and uses the standard-library JSON encoder with deterministic key order and strict non-finite-number rejection. It must not implement a second traversal or field mapping.

Options:

- include_physical_profile=False: omit cached physical observations by default. If true, include a resource's existing cached PhysicalProfile only when one is present; absence of a cached profile is represented by omission of that field, not by a fabricated profile.
- max_depth=None: include the full modeled subtree. A non-negative integer limits child edges below the supplied root. Zero includes only the root. Booleans are invalid despite being Python integers.
- indent=2: JSON text indentation. None produces compact JSON. Reject negative or non-integer values; booleans are invalid. Mapping output is independent of indentation.

No aliases are added to generic resource objects. Export remains an explicit operation in a filesystem-specific module.

## 5. Document envelope

Version 1 has exactly this top-level structure:

    {
      "schema": "fsresourcetree.filesystem-resource-tree",
      "schema_version": 1,
      "root": {
        "type": "directory",
        "uid": "resource-uid",
        "name": "example",
        "children": [],
        "children_truncated": false
      }
    }

The schema identifier is a stable literal. schema_version is a positive integer and is incremented only for incompatible structural or semantic changes. Additive optional fields may be introduced only if version-1 consumers are explicitly required to ignore unknown fields; that forward-compatibility rule is part of this contract.

Unknown schema identifiers or unsupported major versions must be rejected by any future importer. Version 1 defines no importer.

## 6. Resource records

All resource records contain:

- type: one of directory, file, symbolic_link;
- uid: the resource's existing UID, encoded as its canonical string form;
- name: the modeled resource name, not an absolute or logical path.

No path is synthesized. UID is model identity, not a physical inode/device identity.

### 6.1 Directory

A Directory record contains:

- children: an array of child resource records in the model's existing sibling order;
- children_truncated: boolean, true only when the export depth limit prevented one or more modeled children from being represented.

At a depth boundary, do not traverse or serialize descendants. If the Directory has at least one modeled child, emit an empty children array and children_truncated: true. If it has no children, emit children_truncated: false. Outside a depth boundary, serialize all children and set the marker false.

The marker describes omission caused by the export depth limit only. It does not imply that the physical directory contains no other entries, and it does not indicate whether a prior scan was complete.

### 6.2 File

A File record contains:

- extension: the modeled extension string, or null when no extension is modeled;
- filename: the exact result of the model's File.filename().

The extension is not inferred from content or the physical path during export. Preserve its modeled spelling; do not normalize case or add/remove dots beyond the File model's established representation.

### 6.3 SymbolicLink

A SymbolicLink record contains:

- target: the stored target string exactly as modeled.

The target is opaque text. It is never normalized, resolved, opened or traversed by serialization. It may be relative, absolute, dangling or platform-specific.

## 7. Optional cached PhysicalProfile

When include_physical_profile=True, include a physical_profile object on each resource whose model already contains a PhysicalProfile. Never call a provider to populate it. If no profile is cached, omit the field.

The object contains the complete version-1 PhysicalProfile field set:

- exists, observed_at, entry_type;
- size, allocated_size, preferred_io_block_size;
- last_access_time, last_modified_time, creation_time, metadata_change_time;
- permissions, owner_id, group_id, device_id, inode, link_count;
- native_attributes.

Rules:

1. Preserve every nullable field as JSON null. Do not drop null values from an existing profile.
2. Encode datetimes as ISO-8601 strings with their existing UTC offset. Validate every non-null datetime as timezone-aware; additionally require observed_at to have a zero UTC offset. Do not relabel naive timestamps as UTC.
3. Encode native_attributes as a JSON object from string keys to integer values. Reject duplicate keys, non-string keys, booleans and non-integer values. Emit keys in lexical order.
4. Preserve integer values exactly; reject booleans where an integer is expected.
5. Preserve exists=False as a valid negative observation; do not omit or rewrite the profile.
6. Do not serialize FilesystemProfile in version 1. It is acquired by a provider-backed directory query and is not an established per-resource cached observation.

Cached profiles are point-in-time observations, not live filesystem state. Their presence in the JSON document must never be described as proof that the resource still exists or retains those attributes.

## 8. Determinism and JSON value rules

- Directory children retain the exact model order; no implicit sorting or path-based ordering occurs.
- Object keys follow the schema order documented in this note. filesystem_to_json() preserves mapping insertion order (sort_keys=False); the canonical mapping constructs every object in schema order, including profile fields and lexically ordered native-attribute keys.
- Strings are passed to the standard JSON encoder; the exporter must not construct JSON through string concatenation.
- JSON text uses Unicode output (ensure_ascii=False) and rejects NaN and Infinity (allow_nan=False).
- Resource names, filenames and symbolic-link targets are data, never executable markup, shell syntax or JSON fragments.
- Version 1 contains no arbitrary metadata field. This avoids lossy or unsafe coercion of arbitrary Python objects.
- Unsupported resource subclasses, malformed child relationships, duplicate/cyclic hierarchy references or invalid profile values must raise explicit exceptions. No default=str, repr(), pickle, or silent omission of invalid values is permitted.
- Export must not return partial JSON if traversal or validation fails.

## 9. Traversal and depth semantics

- Include the supplied root at depth zero.
- Preserve deterministic depth-first preorder and each Directory's existing child order.
- Only Directory records have descendants.
- File and SymbolicLink records are terminal.
- A SymbolicLink's target is never interpreted as a child or traversal edge.
- max_depth is validated before traversal.
- At the depth boundary, inspect only whether the Directory's child collection is empty to set children_truncated; do not iterate the collection, validate child objects or visit those children.
- Use the existing validated hierarchy traversal contract or an equivalent iterative traversal that validates parent/child consistency, duplicate references and cycles.
- A malformed hierarchy error propagates; the exporter must not emit a document that appears complete.

## 10. Provider isolation and side effects

Instrumented tests must prove that export does not call:

- provider resolution or provider methods;
- scan(), profile(), filesystem_profile(), inspect(), exists() or access checks;
- filesystem enumeration, stat, open, read or write operations.

The exporter must not modify resource names, UIDs, metadata, physical-profile caches, children, parent links, tree indexes or physical filesystem state.

The JSON encoder only receives the mapping produced from model data. It must not invoke user-defined serialization hooks on arbitrary metadata because metadata is excluded from version 1.

## 11. Error contract

- Invalid root type: TypeError.
- Invalid max_depth or indent: TypeError for wrong type, ValueError for out-of-range values.
- Unsupported filesystem resource subclass or malformed hierarchy: propagate the existing model/traversal validation exception or raise a documented TypeError/ValueError; do not downgrade it to a warning.
- Invalid cached PhysicalProfile values: raise TypeError or ValueError identifying the invalid field.
- JSON encoding failure: propagate a clear serialization exception; never stringify an unsupported object to force success.

No broad exception handler is permitted around traversal or encoding.

## 12. Acceptance tests

1. Exact top-level schema identifier and version.
2. Directory, File and SymbolicLink records preserve type, UID and modeled name.
3. File extension and filename preserve model semantics, including no-extension and multi-dot filenames.
4. Symbolic-link target is preserved verbatim and never followed.
5. Nested children preserve sibling order and correct hierarchy.
6. File and SymbolicLink roots serialize as valid terminal roots.
7. Default export omits cached physical profiles and performs no provider calls.
8. Opt-in profile export includes every declared field, timestamps, native attributes and null values without refreshing caches.
9. Missing cached profiles remain omitted; an exists=False cached profile is retained.
10. Depth zero and positive depth limits produce exact truncation markers; no child below the limit is visited.
11. Deterministic mapping and JSON text across repeated exports of an unchanged model.
12. Adversarial names/targets (quotes, backslashes, newlines, control characters and Unicode) round-trip through json.loads() without structural injection.
13. Invalid depth, indentation, resource subclasses, malformed hierarchy and invalid cached profile values fail explicitly.
14. No mutation of model state, caches, indexes or physical filesystem state.
15. Existing generic resourcetree serialization output and contracts remain unchanged.
16. Linux/Windows CI matrix and real Termux/Python 3.14 test suite pass.

## 13. Implementation sequence

1. Review and accept the schema/API contract before code.
2. Implement the mapping exporter and focused schema tests.
3. Implement JSON text output as a thin deterministic wrapper over the mapping exporter.
4. Add adversarial input, malformed-model, depth-limit, cached-profile and provider-isolation tests.
5. Update README and architecture docs after implementation is validated.
6. Keep the implementation independent of generic serialization and do not introduce a runtime dependency.

This design note authorizes no implementation merge or release. The implementation must be reviewed separately.
