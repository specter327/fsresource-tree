# Design: Explicit model reconciliation

**Status:** Proposed; documentation only. No implementation or public API change is authorized by this document.  
**Scope:** Phase 8.4 — explicit reconciliation of a physical directory observation with its modeled children  
**Related:** `docs/design/read-only-tree-comparison.md`, `docs/design/discovery-result-accounting.md`, `docs/architecture.md`

## 1. Problem

The filesystem model can become stale after external changes. `Directory.scan()` is intentionally additive, and `Directory.compare()` reports immediate physical/model differences without mutation. Callers currently have no dedicated, policy-driven operation for detaching stale model resources after reviewing those differences.

Reconciliation must not weaken the existing separation:

- scanning discovers and attaches; it never prunes;
- comparison observes and reports; it never mutates;
- reconciliation is a separate, explicitly requested model mutation;
- physical filesystem deletion is not part of reconciliation.

## 2. Goals

- Provide a preview-first report of model resources that could be detached based on a fresh shallow comparison.
- Require an explicit policy to select which discrepancy classes may cause detachment.
- Require a separate explicit apply decision before changing the model.
- Revalidate physical observations immediately before applying a previously requested reconciliation; never treat an earlier report or diagnostic path as authority.
- Preserve the physical filesystem exactly.
- Preserve resource object identity and descendant hierarchy for detached subtrees.
- Keep tree indexes and parent relationships consistent by using the model's public detach operation.
- Fail closed on incomplete observations, ambiguous model names, active monitors in affected subtrees, or model state that changed since candidate selection.
- Report partial model effects explicitly if a multi-resource detach cannot complete.

## 3. Non-goals

- No physical deletion, purge, rename, move, copy, creation or other filesystem mutation.
- No automatic call to `scan()` and no automatic materialization of unmodeled physical entries.
- No recursive physical comparison. The first increment is shallow and operates on one Directory's immediate children, matching `Directory.compare()`.
- No metadata, inode, hard-link, content or object-identity comparison.
- No symbolic-link, junction, mount-point or other reparse-target traversal.
- No provider capability or native filesystem operation is added.
- No change to `scan()`, `compare()`, polling strategy, monitor lifecycle, event semantics or monitor public API.
- No atomic snapshot or transaction guarantee.
- No concurrent model mutation guarantee; callers must serialize reconciliation with other model mutations.

## 4. Proposed public operation

Proposed convenience API:

```python
directory.reconcile(
    *,
    detach_unobserved: bool = False,
    detach_type_conflicts: bool = False,
    apply: bool = False,
    on_error: Literal["raise", "skip"] = "raise",
) -> ReconciliationResult
```

The operation may also be exposed in the operations layer as `reconcile(directory, ...)`. Provider resolution must follow the existing active-context/nearest-bound-root behavior; callers must not pass a provider argument.

All selection flags default to false and `apply` defaults to false. Thus the default call is observational and cannot detach anything. An apply request with no selected discrepancy class is invalid rather than a silent no-op.

The exact final naming may be adjusted during implementation review, but these safety semantics are fixed by this design.

## 5. Reconciliation policy

The first increment supports only two explicit model-detachment classes:

| Policy flag | Candidate source | Effect when applied |
|---|---|---|
| `detach_unobserved=True` | `ComparisonResult.unobserved` | Detach a modeled child for which a complete physical enumeration found no exact-name entry |
| `detach_type_conflicts=True` | `ComparisonResult.type_conflicts` | Detach the modeled side of a same-name physical/model type conflict |

The operation never selects a resource from `unmodeled`: physical entries absent from the model are not automatically materialized. A later, separately requested `scan()` may discover them.

A type-conflict detachment only removes the stale model object. It does not construct the replacement resource. The caller must explicitly invoke `scan()` afterward if materialization is desired.

The selected resource set is deduplicated by object identity and ordered deterministically by the model's child order. A directory candidate represents its complete modeled subtree; descendants are not individually detached.

## 6. Result model

Proposed immutable `ReconciliationResult` fields:

- `directory`: exact Directory selected by the caller;
- `comparison`: the fresh `ComparisonResult` used for this operation;
- `candidates`: ordered tuple of resources selected by the requested policy;
- `detached`: ordered tuple of exact resource objects successfully detached;
- `remaining`: ordered tuple of candidates not detached;
- `applied`: whether model mutation was requested;
- `completed`: false if observation or application encountered an operational failure or only partial detachment completed;
- `errors`: immutable structured errors containing diagnostic path, error class and message.

For preview (`apply=False`), `detached` and `remaining` are empty; `candidates` is the complete proposed action set. This prevents a preview from being mistaken for a partially applied operation. The report must explicitly identify preview versus applied execution.

For an apply request, the implementation must perform a new comparison immediately before mutation. The result's `comparison` is that revalidation comparison, not a previously cached preview. If the caller wants to compare a prior preview with a later apply, the two results remain separate observations and are not treated as a transaction.

All collections are tuples. Results contain no provider objects, open descriptors, traceback objects, mutable native stat structures or authority-bearing path handles.

## 7. Preconditions and fail-closed behavior

Before any detach:

1. Validate the Directory and policy argument types.
2. Resolve the provider from the Directory's bound context.
3. Run a fresh shallow `compare()` with the requested error policy.
4. Require `ComparisonResult.completed is True`. If comparison is incomplete, return an incomplete non-mutating result or raise according to the final error contract; never detach from uncertain absence conclusions.
5. Reject model ambiguity errors. An ambiguous exact-name mapping cannot select an arbitrary resource.
6. Recompute candidates from the fresh comparison; do not accept caller-supplied resource lists or paths.
7. Verify each candidate is still an immediate child of the selected Directory by object identity.
8. Reject candidates whose subtree contains an active polling monitor. The operation must not stop, reconfigure or otherwise modify monitors.
9. Before each detach, recheck the candidate's immediate parent and membership. If the model changed, stop and report the conflict rather than detaching a different object with the same name.

An apply request must not use a previous `ComparisonResult` as an input. Diagnostic paths and names are never reused to authorize detachment.

If the provider cannot complete a safe no-follow comparison, reconciliation fails closed. There is no path-based or weaker fallback.

## 8. Detachment and model-index semantics

Detachment changes only the in-memory resource model:

- The physical entry, if any, remains untouched.
- The detached resource retains its UID, metadata, children and object identity.
- The detached root's parent becomes `None`; descendants retain their internal parent relationships.
- The parent Directory no longer contains the detached root.
- Any mounted `FSResourceTree` index must no longer resolve detached subtree UIDs, while the detached objects remain usable as a standalone model subtree.
- The implementation must use the public parent/container detach operation (for example, `remove_child()`) rather than editing child collections or index internals directly.

Before implementation, verify the generic `resourcetree` detach contract for mounted trees and detached subtrees. If it cannot guarantee index consistency, stop and propose a separate generic-core contract; do not patch private index state inside fsresource-tree.

## 9. Monitors and concurrency

Reconciliation must not alter polling behavior or lifecycle. If a selected candidate Directory or any Directory descendant has an active monitor, the operation rejects the apply request before the first detach. It does not call `disable_monitor()`.

The model is not treated as transactionally synchronized. Callers must serialize reconciliation with concurrent attach/detach/rename/move operations and monitor start/stop operations. Revalidation narrows stale-observation windows but cannot provide atomicity against concurrent physical changes or model mutations after the check.

The physical filesystem may change immediately after comparison. Since reconciliation only detaches model objects and never performs a physical mutation, this does not redirect or delete a physical entry; it can still make the resulting model stale again. The result is a point-in-time decision, not a lasting consistency guarantee.

## 10. Partial failure

A sequence of multiple detach operations is not an atomic transaction.

- Complete all validation, candidate selection, monitor checks and parent-membership checks possible before the first detach.
- Detach candidates in deterministic model order.
- If a detach fails, stop immediately; do not continue with later candidates.
- Preserve already detached objects and report them in `detached`.
- Report the current and remaining candidates in `remaining`.
- Set `completed=False` and include a structured error.
- Never attempt to reattach automatically: rollback may itself fail or alter tree/index state.
- Never perform physical cleanup or deletion as compensation.

The implementation must document which detach failures can occur under the generic model API and test the exact partial-result contract.

## 11. Security and side-effect guarantees

The operation is a model mutation, not a filesystem mutation. It may perform provider-backed no-follow directory enumeration through `compare()`, but it must not:

- call `scan()` or materialize resources;
- create, open for content, read, write, truncate, hash, rename, move, copy, chmod, chown, timestamp-update or delete physical entries;
- follow symbolic links, junctions, mount-point reparse points or unknown reparse points;
- open FIFO, socket, block-device or character-device entries;
- use diagnostic paths as mutation authority;
- refresh `PhysicalProfile` or `FilesystemProfile` caches;
- change provider capabilities or provider lifecycle;
- start, stop or reconfigure monitors;
- implicitly detach any resource during construction, scanning, comparison, traversal or query execution.

Physical deletion remains the responsibility of the existing explicit `delete()` / `purge()` APIs, with their separate scope and guarantee contracts. Reconciliation must never call them.

## 12. Acceptance tests

1. Default call is preview-only and leaves parent children, UIDs, tree indexes and physical entries unchanged.
2. `detach_unobserved=False` never selects unobserved model children.
3. `detach_type_conflicts=False` never selects the modeled side of a type conflict.
4. Each policy flag selects only its documented comparison category.
5. Unmodeled physical entries are never materialized or modified.
6. Type-conflict detachment does not materialize the physical replacement; a later explicit scan does.
7. Apply always obtains a fresh comparison; a prior preview result cannot be supplied as authority.
8. Incomplete comparison and model ambiguity prevent all detachment.
9. A candidate no longer attached by object identity prevents detachment of any replacement with the same name.
10. Active monitors anywhere in a candidate Directory subtree prevent apply; monitor state and worker lifecycle remain unchanged.
11. Detached roots retain UID, metadata and descendant hierarchy; their parent is cleared.
12. Mounted FSResourceTree indexes no longer expose detached subtree UIDs; detached objects remain internally coherent.
13. Multiple candidates are processed deterministically; injected failure reports exact completed and remaining sets without automatic rollback.
14. Reconciliation never invokes physical delete/purge or any content-access API.
15. Physical entries and metadata remain unchanged by reconciliation.
16. Symbolic links, reparse points, special entries and mount boundaries retain comparison's no-follow behavior.
17. Existing scan, compare, provider-confinement, tree-index and monitor tests retain their behavior.
18. Validate GNU/Linux, Windows and real Termux. Unsupported provider observations fail explicitly.

## 13. Implementation sequence

1. Review the generic `resourcetree` detach/remove contract, including mounted-tree index behavior and subtree detachment.
2. Confirm whether the existing public container API is sufficient; if not, design the required generic-core change separately.
3. Implement immutable policy/result/error records and the preview-only operation.
4. Add apply semantics with fresh comparison, explicit policy, monitor refusal and identity-checked detachment.
5. Add deterministic partial-failure and mounted-index tests.
6. Run the full Ubuntu/Windows CI matrix and real Termux validation.
7. Update the roadmap only after implementation and validation are complete.

No implementation, generic-core modification, physical deletion, or merge is authorized by this design document.
