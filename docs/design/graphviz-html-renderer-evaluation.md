# Evaluation: Graphviz/DOT and standalone HTML renderers

**Status:** Evaluated; implementation deferred.  
**Scope:** Phase 8.6.4 — evaluate additional tree/resource representations  
**Related:** `docs/design/tree-resource-representations.md`, `docs/design/filesystem-json-representation.md`, PR #46, PR #47 and PR #48

## 1. Decision

Do not add Graphviz/DOT or standalone HTML renderers in the current expansion.

The existing representation set covers the demonstrated use cases:

| Representation | Primary use | Output |
|---|---|---|
| Text tree | Terminal inspection, logs, copy/paste | Plain text |
| Mermaid | Documentation and Markdown-compatible diagrams | Mermaid source |
| Filesystem JSON | Programmatic interchange and downstream tooling | Versioned structured data |

DOT and HTML are technically feasible, but no current consumer requirement demonstrates enough incremental value to justify another public API, escaping contract, test matrix and maintenance surface.

This is a deferral, not a claim that either format is unsuitable. Re-evaluate only when a concrete use case meets the triggers in section 5.

## 2. Graphviz/DOT

### Potential distinct value

- Offline graph layout using the Graphviz toolchain.
- Multiple layout engines and layout controls beyond Mermaid's flowchart layout.
- Direct integration with tools that consume DOT.
- Export to SVG, PDF and raster formats through an external Graphviz installation.
- Potentially more suitable for very large graphs or non-tree relationships if the model later supports them.

### Overlap and cost

- Current resource relationships are a hierarchy; text and Mermaid already represent parent-child structure.
- The library should return source, not install or execute Graphviz.
- A DOT exporter would add a separate grammar and escaping contract, stable identifier requirements, tests for hostile labels, output compatibility tests and documentation.
- Layout and image generation would remain external responsibilities.
- JSON already provides a structured interchange point for downstream tools, including applications that can generate DOT themselves.

### Decision

Defer DOT. Do not add a dependency, subprocess integration, renderer API or output-file helper.

Reconsider if a consumer explicitly requires DOT input, Graphviz layout controls, or offline SVG/PDF generation from the filesystem model and cannot reasonably consume the JSON or Mermaid output.

If reconsidered, the exporter must return DOT source only, use stable UID-derived identifiers, encode labels according to the selected DOT grammar, preserve resource types and hierarchy, keep symbolic links terminal, and never execute Graphviz or write files.

## 3. Standalone HTML

### Potential distinct value

- Offline browsing of a large resource hierarchy.
- Collapsible branches and interactive navigation.
- A richer resource detail view, including explicitly selected cached observations.
- A portable report that can be opened without a Mermaid host.

### Overlap and cost

- Static text, Mermaid and JSON already cover readable, diagrammatic and machine-readable representations.
- Collapsible navigation requires either browser-native disclosure elements or client-side behavior.
- A robust interactive view creates accessibility, keyboard-navigation, DOM-size, browser-compatibility and security obligations.
- Embedding resource data in HTML introduces context-sensitive escaping requirements beyond ordinary HTML text escaping.
- A self-contained HTML artifact is larger and more complex than the current source representations.

### Decision

Defer HTML. Do not add a template engine, JavaScript runtime, CSS framework, browser dependency or file-writing API.

Reconsider if users need a self-contained offline report with collapsible navigation or resource-detail panels and the requirements cannot be met adequately by text/Mermaid plus JSON.

If reconsidered, prefer semantic static HTML and native disclosure elements before adding JavaScript. Require self-contained output, deterministic markup, no network requests, no external assets, strict context-aware escaping, no script execution of resource-derived data, and explicit accessibility tests. Cached physical observations must be clearly timestamped and identified as snapshots.

## 4. Shared constraints if either format is reconsidered

Any future renderer must:

- Accept an already-modeled resource, not a filesystem path.
- Preserve deterministic resource order and stable identity.
- Respect depth limits and in-memory query filtering only if those options are explicitly included in its contract.
- Treat symbolic links as terminal resources; never resolve their targets.
- Perform no provider calls, scans, metadata refresh, content reads or filesystem mutations.
- Leave the resource model and all caches unchanged.
- Treat names, symbolic-link targets and metadata as untrusted input.
- Fail explicitly on malformed hierarchies or unsupported values; never return partial output as complete.
- Keep the generic `resourcetree` serialization contract unchanged.
- Avoid mandatory runtime dependencies.

No renderer may imply that cached observations are live physical state.

## 5. Re-evaluation triggers

Reopen this decision only when at least one of the following is recorded as a concrete requirement:

1. A downstream tool or user workflow requires DOT as an input format.
2. A demonstrated layout or scale limitation cannot be addressed by Mermaid or JSON consumers.
3. An offline HTML report is required for a defined operational workflow.
4. A consumer requires collapsible navigation or resource-detail interaction in a portable artifact.
5. A measurable usability or performance test demonstrates a material gap in the existing representations.

Before implementation, record the target consumer, required interaction/output, acceptance criteria, expected hierarchy size, security model and maintenance owner.

## 6. Roadmap outcome

The evaluation item in Phase 8.6 is complete. Neither renderer is approved for implementation at this time. The text-tree, Mermaid and versioned filesystem JSON deliverables remain independently reviewable through PRs #46, #47 and #48; this evaluation does not authorize merging those PRs or changing their scope.
