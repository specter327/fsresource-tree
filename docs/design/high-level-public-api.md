# Design: High-level public API

**Status:** Accepted; the initial high-level workflow increment is implemented and integrated in PRs #79 and #80. No new runtime facade or public signature was needed.
**Scope:** Phase 8.9 — high-level, ergonomic public API.
**Related:** `docs/architecture.md`, `docs/TODO.md`, `docs/design/resource-inspection.md`, `docs/design/in-memory-resource-queries.md`, `docs/design/read-only-tree-comparison.md`, `docs/design/explicit-model-reconciliation.md`, `docs/design/provider-capability-evolution.md`.

## 1. Problem statement

The package already exposes most of the required operations. The ergonomic gap is not a lack of another facade around every function; it is that users must understand several overlapping layers and know which calls are model-only, which observe the physical filesystem, and which mutate it.

Existing entry points include:

- `resource_from_path()` and `validate_path()` for path validation and materialization;
- `Directory.scan()`, `walk()`, and `query_resources()` for discovery and model traversal/query;
- `inspect_resource()` and resource inspection methods for live observations;
- `Directory.compare()` and `Directory.reconcile()` for physical/model comparison and explicit model reconciliation;
- resource instance methods and operation functions for explicit physical management;
- `FSResourceTree` for indexing a model forest.

The design must make these workflows easier to discover without creating a second, inconsistent operation framework.

## 2. Goals

1. Establish a small canonical workflow for the common case: bind a physical directory, discover descendants, query the resulting model, inspect selected resources, compare/reconcile explicitly, and perform explicit management.
2. Make the boundary between model-only work, live physical observation, model mutation and physical mutation visible in names, documentation and result types.
3. Reuse existing result objects wherever they already provide the required information.
4. Resolve a provider once through the bound Directory root for instance-oriented workflows; do not require a provider argument on every resource operation.
5. Preserve module-level provider injection where it is useful for tests, custom providers and advanced composition.
6. Ensure incomplete discovery, skipped entries, unsupported observations, partial effects and operational failures remain observable.
7. Keep the public surface small and consistent across GNU/Linux, Termux and Windows without claiming identical capabilities.

## 3. Non-goals

- No direct physical file-content read, write, append, overwrite, stream, hash or MIME-sniffing API.
- No implicit physical mutation during construction, scanning, traversal, query, inspection, comparison or serialization.
- No implicit model pruning during scan or comparison.
- No physical deletion during reconciliation.
- No new provider-selection mechanism or provider argument on every instance method.
- No generic `resourcetree` changes in this phase.
- No redesign or extension of polling behavior, lifecycle, event semantics or monitor API.
- No promise of atomic multi-step operations or a transaction spanning model and filesystem state.
- No broad rename/deprecation of existing public functions or methods in the first increment.

## 4. Design decision: no second workspace/session object

The existing provider-bound `Directory` already serves as the physical context and lifecycle owner for a directory subtree. Its descendants resolve operations through the nearest bound root, and `close_provider()` releases the provider context. `FSResourceTree` is a model index and can contain one or more Directory roots; it is not currently a physical provider/session owner.

Adding a `FilesystemWorkspace`, `FilesystemSession` or similar object would duplicate:
- the root Directory and its provider binding;
- provider lifecycle and close semantics;
- the optional FSResourceTree index;
- resource traversal and operation dispatch.

That duplication would create ambiguous ownership (which object closes the provider?), multiple ways to access the same resource, and pressure to move existing semantics into a wrapper. The first increment therefore keeps `Directory` as the canonical bound root and `FSResourceTree` as an optional model index. Reconsider a separate orchestration object only if a demonstrated workflow requires ownership that cannot be expressed by these existing types.

## 5. Canonical workflow and API roles

### 5.1 Bind a physical root

Canonical:

```python
from fsresourcetree import Directory, resource_from_path

root = resource_from_path("/srv/workspace")
assert isinstance(root, Directory)
```

This validates/materializes the selected existing entry and binds the runtime-selected provider. It does not recursively scan descendants.

For manually constructed models, retain the existing explicit provider-binding path. Do not add an ambiguous constructor that sometimes accepts a path and sometimes a model Directory.

### 5.2 Discover physical descendants

Canonical:

```python
scan_result = root.scan(recursive=True)
if not scan_result.completed:
    # Inspect scan_result.errors and scan_result.skipped.
    ...
```

`scan()` is a physical observation plus additive model materialization. It is not a model-only traversal and never prunes existing model children. Keep `ScanResult` as the authoritative report: discovered/reused resources, skipped entries, mount boundaries, errors, examined count, completion state and elapsed time.

Do not introduce `root.discover()` as a synonym for `root.scan()`. If a future higher-level operation combines scan with indexing or reporting, its name must describe that additional behavior and its result must retain the original `ScanResult`.

### 5.3 Traverse and query the model

Canonical:
- `root.walk(...)` for hierarchy traversal;
- `query_resources(root, expression, ...)` for composable in-memory filtering;
- `text_tree(root, ...)`, `mermaid(root, ...)` and filesystem JSON export for model representations.

These operations must remain provider-free and must not refresh cached profiles. Query results retain three-valued semantics for unavailable cached observations.

The design does not add `Directory.find()`, `Directory.filter()`, or category-specific convenience methods. They would duplicate the composable query API and create an unbounded family of aliases.

### 5.4 Inspect live physical state

Canonical:
- `resource.inspect()` / `inspect_resource(resource, ...)` for one resource;
- `resource.profile(update_cache=False)` for a physical metadata profile;
- `root.filesystem_profile()` for volume-level observations.

Inspection results must continue to distinguish available, unsupported, unavailable and operational-error states. A convenience method must not collapse those states into `None`, `False` or fabricated values.

The first increment should audit naming and documentation so the live-I/O boundary is explicit. It should not add a recursive bulk-inspection API until a concrete consumer demonstrates the need and defines per-resource partial-failure semantics.

### 5.5 Compare and reconcile

Canonical:
- `root.compare()` is read-only physical/model comparison;
- `root.reconcile(..., apply=False)` previews model detachments;
- `root.reconcile(..., apply=True)` explicitly applies the selected model-only detachment policy after fresh comparison.

Keep comparison and reconciliation separate. Do not add a `sync()` operation: the term obscures directionality and could imply physical writes or bidirectional convergence.

### 5.6 Explicit physical management

Use the existing resource instance methods when a provider-bound root is available:

```python
report.rename("annual-report")
report.move(archive_directory)
backup = report.copy(root, new_name="report-backup")
backup.delete()
```

Use module-level functions with an explicit provider for dependency injection and advanced provider composition. Physical operations must continue to document their individual guarantees and partial effects. `delete()` and `purge()` remain distinct; neither silently detaches the in-memory resource.

## 6. Result, error and lifecycle conventions

### 6.1 Reuse existing typed results

Do not wrap every result in a generic `OperationResult[T]`. Existing result records carry domain-specific semantics and should remain the source of truth:

| Workflow | Canonical result |
|---|---|
| Discovery | `ScanResult` |
| Inspection | `ResourceInspection` |
| Comparison | `ComparisonResult` |
| Reconciliation | `ReconciliationResult` |
| Query | `QueryResult` |
| Physical management | Existing operation return value / documented exception contract |

A generic envelope would either duplicate fields or erase important distinctions such as skipped versus errored entries, unsupported versus unavailable observations, and partial physical effects.

If a future composite workflow is approved, its result should contain the exact underlying typed results rather than flattening them. It must expose which stages ran, which did not run, and why.

### 6.2 Exceptions versus reported errors

Retain the existing operation-specific contract:
- validation/programmer errors raise immediately;
- default fail-fast physical operations raise their documented exception;
- explicitly selected skip/continue policies return structured diagnostics and mark completion accurately;
- unsupported capabilities raise `UnsupportedOperationError` (or the established typed unsupported observation where the operation is observational);
- partial physical effects are never represented as total success.

Do not add a catch-all mode that converts every exception into a warning. Do not silently continue after an error unless the operation explicitly supports that policy.

### 6.3 Four semantic categories

Every public entry point and example should identify which category it belongs to:

1. **Model-only:** hierarchy, traversal, query, rendering and serialization. No provider calls.
2. **Physical observation:** profile, inspect, filesystem profile and compare. These read metadata/namespace through the provider and do not intentionally mutate the physical filesystem.
3. **Model mutation:** attach/detach/rename/reparent in the in-memory model, including explicit reconciliation. No physical mutation unless a separately named physical operation is invoked.
4. **Physical mutation:** create, copy, move, rename, delete, purge, set-times, set-permissions and set-ownership. Provider-backed effects with operation-specific guarantees.

**Composite boundary:** `scan()` spans physical observation and model mutation: it enumerates the physical namespace, then additively materializes discovered entries in the model. It is not model-only, does not prune existing children, and does not mutate physical entries. `resource_from_path()` likewise observes/materializes the selected entry and may establish the root provider binding. Such composite entry points must document each stage and retain a result that exposes discovery outcomes and diagnostics.

### 6.4 Provider lifecycle

- `resource_from_path()` owns the default provider selection for a physical root.
- The root Directory owns the provider binding and pinned resources.
- Descendant instance methods resolve the provider from their resource context.
- Closing the provider remains explicit through the existing context-manager/close API.
- A provider cannot be closed while a dependent monitor is active.
- No global implicit provider, environment variable, hidden singleton or per-operation provider argument is introduced.

## 7. Public API consistency audit

Before implementation, audit the current exported names and docs against these rules:

- Path inputs are accepted only by path-validation/materialization APIs and provider operations that explicitly require paths; resource objects remain the working unit.
- Instance methods are the ergonomic default for a provider-bound resource. Module-level functions remain the injectable lower-level surface.
- Model-only functions do not accept a provider.
- Observation methods do not mutate caches unless an explicit `update_cache=True` option says so.
- Physical mutations are explicit verbs and preserve each operation's typed guarantee/partial-effect contract.
- Policy options are keyword-only, have safe defaults and reject unknown values.
- Avoid near-synonyms (`scan`/`discover`, `query`/`find`/`filter`, `compare`/`diff`, `reconcile`/`sync`) unless semantics are materially distinct.
- Public return types are documented and stable; no boolean-only result where partial effects or diagnostics are possible.
- Examples close provider resources deterministically, preferably with the existing context-manager contract.

The audit must produce a table of actual inconsistencies and proposed fixes. Documentation-only inconsistencies can be corrected without changing runtime behavior. Any runtime rename, signature change or deprecation requires a separate compatibility proposal and approval.

## 7.1 Findings from the initial public API audit

The following facts were verified against the current implementation and documentation:

| Area | Verified contract / inconsistency | Disposition in this increment |
|---|---|---|
| Root binding | `resource_from_path()` automatically selects and binds a provider when materializing a root `Directory`. A child resource materialized with `parent=` inherits its provider through its ancestor. A manually constructed root requires one explicit provider binding. | Documented in the canonical workflow; no runtime change. |
| Provider ownership | The provider is bound to the root Directory, resolved by descendants through their nearest ancestor, and closed/unbound by `close_provider()`. The provider context manager also closes it on exit. Active monitors prevent closure. | Retain existing ownership/lifecycle; examples close in `finally`. |
| Instance versus module operations | Resource instance methods resolve the provider. Most low-level physical operation functions accept an explicit provider. `inspect_resource()`, `compare()` and `reconcile()` can resolve from the bound resource context. | README now distinguishes the two interfaces. |
| Operations package description | The `fsresourcetree.operations` package docstring incorrectly stated that all physical operations require an explicit provider. | Corrected to describe low-level injection and provider-resolved instance/orchestration operations. |
| Copy/move/rename documentation | The README said all three require an explicit provider, contradicting the implemented `File`/`Directory` instance methods. | Corrected and added parallel examples for both interfaces. |
| Common workflow | The README described individual features but lacked a concise canonical sequence connecting bind, scan, query, inspect and compare. | Added a concise workflow and a runnable example. |
| Result semantics | Discovery, query, inspection and comparison already have distinct typed result records. Query is model-only; inspection and comparison are live observations; scan is additive model materialization. | Reuse existing records; no generic envelope. |
| Cache semantics | `inspect()` does not update `physical_profile`; `profile(update_cache=False)` is the explicit default. Queries read only already-cached profiles. | Demonstrated and covered by a regression test. |
| Public export surface | `FilesystemProvider` is not a top-level export; the supported public setup path is `ProviderLoader.load(..., resource_root=root)`, while provider implementations/protocols have their own exported names. | Corrected the README's manual-binding example to use `ProviderLoader` and close the root provider deterministically. |
| File used as a root | `resource_from_path(file_path)` can materialize a `File`, but provider binding is restricted to a `Directory` root; physical instance operations on that standalone File therefore have no provider context. | Document this as a current boundary; do not invent implicit parent roots or change provider ownership in this increment. A provider-bound file-root workflow would need a separate design. |

The implementation audit also confirms that the package has no need for a new facade class for the common workflow. A bound root Directory plus existing operation/result APIs is sufficient.

## 7.2 Changes made from the audit

- Updated the README's operation summary to include `set_ownership()`, distinguish instance methods from provider-injected module functions, and describe `Directory.scan()`, inspection and profile entry points accurately.
- Corrected the operations package docstring so it no longer claims that every physical operation requires an explicit provider.
- Added a canonical README workflow and `examples/high_level_workflow.py`.
- Added `tests/test_high_level_workflow.py` to exercise the complete sequence, additive scan semantics, provider-free querying, typed observation results, comparison and the no-implicit-cache-update contract.
- No runtime implementation, public signature, provider capability, monitor lifecycle or physical operation semantics changed.

## 8. Candidate first implementation increment

The first implementation should be deliberately small and evidence-driven:

1. Audit the actual public API, exports, instance methods, provider lifecycle and README examples against Section 7.
2. Fix documentation and examples that imply inconsistent provider passing, lifecycle handling or semantic categories.
3. Add a single end-to-end "common workflow" example that demonstrates bind → scan → query → inspect → compare, with explicit optional reconcile and management stages kept separate.
4. Add tests that assert the example's model-only stages do not call the provider, scan remains additive, inspection does not update caches implicitly, and physical management is never triggered by query/render/export.
5. Add convenience API only if the audit identifies a repeated multi-step workflow that cannot be expressed clearly with the current Directory/resource methods. Each such addition needs a separate small design delta and a concrete user-facing benefit.

No new facade class, universal result wrapper, recursive bulk inspection API, sync operation or alias family is justified by the current API inventory.

## 9. Acceptance criteria

1. README and API reference identify one canonical path for each common workflow.
2. Provider ownership and lifecycle are unambiguous for path-bound and manually constructed roots.
3. Every public operation is classified as model-only, physical observation, model mutation or physical mutation.
4. Existing typed result objects and operation-specific errors remain intact.
5. Partial results, skips, unsupported capabilities and partial effects remain observable.
6. No model-only API invokes a provider or refreshes physical caches.
7. Scan remains additive and no-follow; reconciliation remains explicit and model-only.
8. No content access, MIME sniffing, hidden I/O, implicit mutation or weaker security guarantee is introduced.
9. GNU/Linux, Windows and Termux validation confirms no platform-specific contract is misrepresented.
10. Polling monitor implementation and behavior remain unchanged.

## 10. Implementation sequence

1. Complete the public API/export/instance-method/lifecycle audit.
2. Record concrete inconsistencies and decide which are documentation-only.
3. Update canonical workflow documentation and examples.
4. Add end-to-end regression tests for semantic boundaries and provider lifecycle.
5. Propose any genuinely necessary runtime convenience separately, with its own tests and review.
6. Validate Linux/Windows CI and real Termux.
7. Update the roadmap only for work actually implemented and validated.

This design intentionally prefers a coherent, documented use of the existing API over adding a broad wrapper layer. The first increment is complete; any future runtime API change, signature change or deprecation requires a separate design and review.
