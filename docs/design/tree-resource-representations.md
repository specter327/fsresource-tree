# Design: Tree and filesystem resource representations

**Status:** Design proposal; no implementation changes are included in this increment.  
**Scope:** Phase 8.6 — tree and resource representations  
**Dependencies:** Existing filesystem resource model, validated walker, cached `PhysicalProfile`, `FilesystemProfile`, `SymbolicLink`, and in-memory query API  
**Related:** `docs/architecture.md`, `docs/design/resource-inspection.md`, `docs/design/in-memory-resource-queries.md`

## 1. Problem

The package currently exposes a small Mermaid renderer for Directory/File hierarchies. It does not provide a configurable text-tree representation, complete resource-type styling, bounded rendering, a safe label-escaping contract, or a filesystem-specific structured export.

The generic `resourcetree` serializer owns the generic resource model contract. Filesystem-specific metadata and relationships must not be added to that generic serializer or made dependent on filesystem I/O.

## 2. Goals

- Provide deterministic, configurable textual rendering of an already-modeled filesystem hierarchy.
- Extend Mermaid output to represent Directory, File and SymbolicLink distinctly, with bounded depth, optional filtering and safe labels.
- Define a versioned filesystem-specific JSON representation for filesystem resource identity, hierarchy, symbolic-link targets and explicitly selected cached observations.
- Keep every renderer and exporter pure with respect to the model and physical filesystem.
- Preserve generic `resourcetree` dict/JSON/XML serialization and existing public APIs.
- Evaluate Graphviz/DOT and standalone HTML against concrete use cases before committing to public APIs or dependencies.

## 3. Non-goals

- No physical directory enumeration, provider resolution, `scan()`, `profile()`, `inspect()`, access checks or filesystem statistics during rendering/export.
- No file-content reads, content sniffing, MIME detection, hashing or content validation.
- No mutation, cache refresh, reconciliation, cloning or pruning.
- No changes to polling/monitor strategy, lifecycle, events or public API.
- No requirement that every renderer support every presentation option identically.
- No mandatory third-party runtime dependency for text, Mermaid or JSON output.
- No claim that a rendered or exported cached observation is current physical state.

## 4. Shared renderer contract

All renderers accept modeled resources, not filesystem paths. The supplied root is included unless an explicit option says otherwise. Traversal uses the existing validated walker and preserves its deterministic depth-first preorder and sibling order.

Renderers and exporters:

- Must not resolve or call a provider.
- Must not call `scan()`, `profile()`, `inspect()`, `exists()`, access checks or other provider-backed operations.
- Must not mutate resource names, metadata, children, parent links, physical profiles or caches.
- Must not follow symbolic-link targets.
- Must not imply that cached physical observations are live state.
- Must propagate malformed-hierarchy traversal errors; partial output must not be presented as complete.
- Must have explicit behavior for terminal roots, empty directories, depth limits and unsupported resource types.

The existing `mermaid(resource)` call remains valid. New options are keyword-only and default to behavior that is deterministic and safe. Any intentional output change to the existing Mermaid format must be covered by tests and documented.

## 5. Configurable text-tree renderer

Add a dependency-free text renderer for Directory, File and SymbolicLink resources. The proposed public entry point is `text_tree(resource, ...)`; final naming and option grouping are subject to implementation review.

Proposed options:

- `max_depth: int | None`: maximum number of child edges below the supplied root; zero renders only the root. Negative values are rejected.
- `show_root: bool`: whether the supplied root label is included. The traversal origin remains the supplied resource either way.
- `style: "unicode" | "ascii"`: branch glyph set, with deterministic ASCII fallback.
- `show_type: bool`: include an explicit resource-type marker.
- `show_uid: bool`: include the stable model UID.
- `query: QueryExpression | None`: optional in-memory filter using the existing query expression model.
- `unknown: "omit" | "include" | "error"`: explicit handling of indeterminate query results. If filtering is enabled, matching nodes and the ancestors required to preserve their visible hierarchy are rendered; ancestor inclusion does not imply that those ancestors matched.

The renderer must not invent physical paths. Labels are derived from modeled names; File labels use the modeled filename/extension. Symbolic links show their stored target as data and remain terminal. Names and targets are treated as untrusted text and must not be interpreted as terminal control sequences. The renderer should escape or visibly encode control characters (including newline, carriage return, tab, ESC and other non-printing characters) so a resource name cannot forge additional tree lines or terminal styling.

Sibling order is the model's existing order; no implicit sorting is performed. The output is a string and does not write to stdout or a file.

## 6. Mermaid renderer

Retain the existing `mermaid()` export and add explicit resource-aware output.

Requirements:

- Use stable, syntax-safe node identifiers derived from resource UIDs, never names.
- Render Directory, File and SymbolicLink with distinct Mermaid node shapes or classes and deterministic class definitions.
- Represent parent-child relationships as directed edges. A symbolic link is a terminal resource node; its target string is a label/property only and never becomes a traversed edge.
- Escape labels according to Mermaid's quoted-label grammar. Escaping only double quotes is insufficient. At minimum handle backslashes, quotes, line breaks, carriage returns, control characters and Mermaid-sensitive delimiters; tests must include adversarial labels.
- Support `max_depth` with the same root-relative definition as the text renderer.
- Support optional `QueryExpression` filtering and the same explicit indeterminate policy. Preserve ancestor connectors for included descendants without marking ancestors as matches.
- Preserve deterministic declaration and edge order and avoid duplicate node declarations.
- Return source text only; do not invoke Mermaid CLI, browser rendering, network resources or external services.

Mermaid syntax and escaping are version-sensitive. The implementation should target documented Mermaid flowchart syntax and test source-level escaping; it must not claim to validate rendering in every Mermaid host.

## 7. Filesystem-specific JSON representation

Add a separate, versioned filesystem representation; do not extend or alter the generic `resourcetree` serializer.

The proposed schema is a JSON object with:

- A schema identifier and explicit schema version.
- A root resource record.
- Nested child records preserving model order and parent-child structure.
- A stable resource-type discriminator (`directory`, `file`, `symbolic_link`).
- Resource UID and modeled name.
- File extension/filename fields where applicable.
- Symbolic-link target where applicable, preserved as an opaque string.
- Optional cached `PhysicalProfile` data only when the caller explicitly requests it.
- Optional cached `FilesystemProfile` data only when explicitly requested and only where the supplied root has an already cached/available snapshot under a defined contract.

Physical observations must include their observation timestamp and preserve unavailable/unsupported values without fabricating them. They must be labeled as cached observations, not current facts. No profile refresh is permitted.

The schema must define:

- Stable field names, types, nullability and omission rules.
- Timestamp encoding (UTC ISO-8601).
- Native attribute encoding without lossy stringification.
- How unknown provider-specific values are represented. If a value cannot be represented losslessly in JSON, export must fail explicitly or use a documented typed encoding; silently converting arbitrary objects with `str()` is forbidden.
- Whether resource metadata is included, and if so, its supported JSON value domain and failure behavior.
- Deterministic key ordering and resource ordering.
- Maximum-depth behavior and whether truncated children are represented by an explicit truncation marker.
- Strict separation between model fields and cached physical observations.

The exporter returns JSON-compatible data or serialized JSON according to the final API decision. It does not read or write files. File output, if ever needed, belongs to the caller.

## 8. Graphviz/DOT and standalone HTML evaluation

These are evaluation items, not automatic commitments to new dependencies or public APIs.

### Graphviz/DOT

Evaluate whether DOT provides a distinct benefit over Mermaid for large graphs, offline tooling, graph layout or downstream Graphviz integration. If implemented, the exporter should return DOT source only, use stable identifiers, escape labels according to DOT grammar, preserve resource types and never execute Graphviz or write files. A Graphviz package/binary must not become a mandatory dependency.

### Standalone HTML

Evaluate whether static HTML provides a distinct benefit for offline browsing, collapsible hierarchies or richer resource metadata. If implemented, it must be self-contained and deterministic, with no external scripts, fonts, stylesheets, network requests or automatic filesystem access. All resource-derived text must be HTML-escaped; untrusted values must never enter script contexts or executable attributes. Prefer static markup and CSS. Any interactive behavior requires a separate security review and explicit design.

A renderer is justified only when its output format or interaction model provides value not already covered by text or Mermaid. Avoid implementing multiple near-identical formats merely for feature count.

## 9. Proposed API boundary

Candidate API surface, subject to implementation review:

- `text_tree(resource, *, max_depth=None, show_root=True, style="unicode", show_type=False, show_uid=False, query=None, unknown="omit") -> str`
- `mermaid(resource, *, max_depth=None, query=None, unknown="omit") -> str`
- A separate filesystem export function with explicit options for cached physical observations and depth. Its final name and whether it returns a mapping or JSON text must be settled before implementation.

Do not add generic serialization methods to `Resource`, `Asset`, `Container` or `ResourceTree` for filesystem-specific data. Do not overload generic `to_dict()`, `to_json()` or `to_xml()` semantics.

## 10. Acceptance tests

1. Text rendering covers Directory, File, SymbolicLink, empty directories, terminal roots and stable sibling order.
2. Unicode and ASCII output are deterministic and root/depth options have exact, tested semantics.
3. Resource labels and symbolic-link targets containing control characters cannot inject extra lines or terminal escape sequences.
4. Mermaid output uses stable IDs, distinct resource styling, directed hierarchy edges and no target-following edge for symbolic links.
5. Mermaid labels safely encode quotes, backslashes, newlines, carriage returns, control characters and syntax-sensitive content.
6. Depth limits are root-relative, include the root at depth zero and never traverse beyond the requested bound.
7. Query filtering is model-only, preserves required ancestor connectors, and has explicit UNKNOWN handling.
8. Filesystem JSON schema is versioned, deterministic, preserves resource types/UIDs/order/relationships and represents symbolic-link targets without following them.
9. Cached physical observations are omitted by default, included only by explicit option and retain their observation timestamps and unavailable values.
10. Unsupported JSON values fail explicitly or use the specified typed encoding; no lossy fallback serialization occurs.
11. Every renderer/exporter leaves model relationships, metadata and caches unchanged.
12. Provider methods, scan/profile/inspect/access operations are instrumented to fail if called during rendering/export.
13. Malformed hierarchy errors propagate; no partial result is returned as complete.
14. Existing generic serialization and existing public APIs retain their current contracts.
15. The full Linux/Windows CI matrix and real Termux suite pass. Platform-specific tests must distinguish supported guarantees from explicit skips.

## 11. Implementation sequence

1. Implement and test the configurable text renderer and harden the existing Mermaid renderer.
2. Implement and test the versioned filesystem JSON representation independently of generic serialization.
3. Evaluate DOT and standalone HTML; implement only formats with a demonstrated distinct use case and a reviewed security contract.
4. Update README and architecture documentation with exact API and schema guarantees after implementation is accepted.

No implementation, release, merge or existing PR state change is authorized by this design note.
