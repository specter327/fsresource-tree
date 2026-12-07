# Design: Discovery result accounting and explicit model comparison

**Status:** Implemented for scan-result accounting; read-only comparison and mutation design remain deferred.  
**Scope:** Phase 8.4 — discovery results and explicit reconciliation  
**Related:** `docs/design/mount-boundary-scan.md`, `docs/architecture.md`, `docs/TODO.md`

## 1. Problem

The current `scan()` operation is additive and safe by default, but its result does not fully describe what happened during discovery.

Today, `ScanResult.discovered` contains resources newly attached to the model during this call. Existing matching resources are reused but are not reported separately. `ScanResult.skipped` contains both policy skips and, when `on_error="skip"`, some operational failures encoded as untyped `(path, reason)` pairs. The result also lacks examined-entry counts, type breakdowns, duration, and an explicit indication that a scan returned after recoverable errors.

This makes it difficult for callers to distinguish a clean complete scan from a partial observation, or to present reliable discovery summaries without reimplementing scanner logic.

## 2. Goals

- Report newly materialized resources separately from matching resources reused from the model.
- Distinguish policy/type skips from per-entry and directory-enumeration errors.
- Report deterministic counts for examined entries and resource outcomes.
- Report elapsed duration using a monotonic clock.
- Explicitly indicate whether the scan completed without skipped operational errors.
- Preserve additive scan semantics and existing resource identity/reuse behavior.
- Keep result records immutable and independent of serialization or live filesystem state.

## 3. Non-goals

- No automatic pruning, detachment, deletion, or mutation of stale model resources.
- No change to recursive traversal, exclusion callbacks, symlink/reparse policy, mount-boundary detection, provider confinement, or error policy defaults.
- No polling strategy, lifecycle, event, or monitoring changes.
- No filesystem content access.
- No atomic snapshot guarantee; concurrent filesystem changes remain observable as best-effort point-in-time enumeration.
- No implicit second scan to compute statistics or compare model state.

## 4. Proposed result contract

Keep `ScanResult.directory`, `discovered`, `skipped`, `mount_boundaries`, and `count` available with their existing meanings.

Add the following immutable result data:

### 4.1 Reused resources

Add `reused: tuple[Directory | File | SymbolicLink, ...]`.

A resource is included exactly once when this scan observes a matching physical entry and reuses the already-attached model resource. Reused resources are not included in `discovered`. This preserves the current meaning of `discovered` and `count` (newly materialized resources only).

A resource already present in the model but not encountered during this scan is not included in either tuple.

### 4.2 Typed entry errors

Add an immutable `ScanEntryError` record with:
- `path: str` — provider-resolved diagnostic path for the entry or directory whose enumeration failed;
- `error_type: str` — native exception class name;
- `message: str` — exception message.

Add `errors: tuple[ScanEntryError, ...]` to `ScanResult`.

Keep `skipped` as the existing tuple-of-pairs compatibility surface. Policy skips remain represented there. Under `on_error="skip"`, operational failures continue to appear in `skipped` for compatibility and are additionally represented in `errors` with structured fields. New code should use `errors` to distinguish operational failures. Under `on_error="raise"`, the original exception continues to propagate; no partial result is returned.

Errors are observations, not exceptions retained for later re-raising. The scanner must not expose traceback objects or provider-internal objects in the result.

### 4.3 Counts and completion

Add:
- `examined_count: int` — number of physical directory-entry observations yielded to the scanner and evaluated, including entries later excluded or skipped; does not include a directory whose enumeration failed before entries were yielded.
- `completed: bool` — false if one or more directory-enumeration or entry-processing operational errors were recorded under `on_error="skip"`; true when traversal completed without such errors. Policy exclusions, unsupported entry types, and intentionally skipped links do not make the scan incomplete.
- `elapsed_seconds: float` — elapsed wall-independent duration measured with `time.monotonic()`; finite and non-negative.

Keep `count` as the number of newly materialized resources, equivalent to `len(discovered)`. Do not redefine it to include reused resources or skipped entries.

Do not add redundant mutable counters to the result. Resource counts by type can be derived from the immutable `discovered` and `reused` tuples. If profiling later demonstrates that repeated derivation is a material cost, reconsider a compact immutable summary separately.

## 5. Classification rules

For every physical entry observation:
1. Increment `examined_count` once before applying exclusions or type policies.
2. If excluded by name/callback, append one policy reason to `skipped`; do not create a resource.
3. If it is a symbolic link/reparse point rejected by policy, append one policy reason to `skipped`.
4. If it is an unsupported special entry, append one policy reason to `skipped`.
5. If a matching model child of the expected type exists, append that exact object once to `reused`.
6. If no matching child exists and materialization succeeds, append the new object once to `discovered`.
7. If processing raises an operational error and `on_error="skip"`, append the compatibility `skipped` pair and one `ScanEntryError`; set `completed=False`.
8. A model/physical type conflict remains an error, not a skip classification. It propagates under `on_error="raise"` and is recorded as a per-entry error under `on_error="skip"`, consistent with the existing catch boundary.

For directory enumeration failures under `on_error="skip"`, record the directory path and error in the same structured `errors` tuple, retain the existing `skipped` pair, and set `completed=False`.

A scan that completes with policy skips only is still `completed=True`: it completed according to the requested policy, even though not every physical entry became a resource.

## 6. Separate comparison operation

A future comparison API must be distinct from `scan()`. It should report differences between:
- physical entries observed under a selected directory; and
- model children currently attached beneath the corresponding Directory.

The comparison operation must not attach, detach, rename, delete, or mutate resources. Its output should be an immutable report that distinguishes at least:
- physical entries absent from the model;
- model children not observed physically;
- matching entries with a type conflict;
- entries that could not be inspected.

This design does not prescribe the public name or exact matching representation yet. Before implementation, a separate design increment must define path/name normalization, case sensitivity, identity limitations, symlink/reparse treatment, mount boundaries, partial errors, and whether recursive comparison is supported. It must not be implemented by calling `scan()`, because `scan()` mutates the model by materializing newly discovered resources.

## 7. Reconciliation and pruning are deferred

Any future operation that applies comparison results is a separate explicit mutation API and requires a separate design and review.

At minimum, that design must specify:
- preview/report-only mode as the default;
- an explicit policy selecting which stale model resources may be detached;
- whether physical deletion is categorically excluded or separately opted into;
- behavior for descendants, mounted trees, symbolic links and reparse points;
- partial failure and recovery semantics;
- protection against acting on resources that changed after comparison;
- identity and race guarantees for each provider;
- tests proving that an ordinary scan or comparison never prunes or deletes anything.

No reconciliation or pruning implementation is authorized by this design.

## 8. Compatibility and security

- Existing `scan()` parameters and defaults remain unchanged.
- Existing `ScanResult.discovered`, `skipped`, `mount_boundaries`, and `count` semantics remain unchanged.
- New dataclass fields must have defaults so direct construction using the existing positional fields remains valid.
- `ScanResult`, `ScanEntryError`, and all nested collections remain immutable.
- Paths are diagnostic strings only; they are never reused as authority for a later provider operation.
- The provider remains responsible for root confinement and descriptor/path race guarantees.
- No new provider capability is required for result accounting.
- The scan must not reopen entries or perform extra filesystem queries solely to populate the new result fields.

## 9. Acceptance tests

1. First scan reports newly created File/Directory/SymbolicLink resources in `discovered`; `reused` is empty.
2. Repeated scan reports the same model objects in `reused`, with `discovered` empty and `count == 0`.
3. Existing stale model children absent from the physical enumeration remain attached and are not reported as reused.
4. Each physical entry observation increments `examined_count` exactly once, including excluded and unsupported entries.
5. Directory enumeration failures under `on_error="skip"` produce both the legacy `skipped` pair and one structured error.
6. Entry-processing failures under `on_error="skip"` produce both representations and set `completed=False`.
7. Policy skips alone do not set `completed=False`.
8. `on_error="raise"` preserves exception propagation and does not return a partial `ScanResult`.
9. `elapsed_seconds` is finite and non-negative and uses a monotonic clock.
10. Counts by resource type derived from `discovered` and `reused` agree with the actual tuples.
11. Mount-boundary records continue to refer to the same discovered or reused Directory object.
12. Existing scan, confinement, special-entry, Windows reparse-point, and monitor tests retain their behavior.
13. A comparison report is read-only and does not change model children or physical entries.
14. No scan or comparison test observes implicit detach, deletion, or pruning.

## 10. Implementation sequence

1. Add immutable `ScanEntryError` and additive `ScanResult` fields with compatibility defaults.
2. Update the scanner to track reused objects, examined entries, structured errors, completion, and monotonic duration without extra provider calls.
3. Add focused unit tests for result accounting and compatibility.
4. Add a separate design note for read-only physical/model comparison before implementing that API.
5. Defer mutation/reconciliation design until the read-only comparison contract is reviewed.
6. Run the complete Ubuntu/Windows CI matrix and real Termux test suite.

The scan-result accounting portion is implemented. Read-only comparison remains a separate future design; reconciliation/pruning remains unauthorized and deferred.
