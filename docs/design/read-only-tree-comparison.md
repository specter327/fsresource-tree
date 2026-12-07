# Design: Read-only physical/model tree comparison

**Status:** Implemented in PR #40; GitHub Actions passed on Ubuntu/Windows with Python 3.11–3.13; real Termux validation pending.  
**Scope:** Phase 8.4 — read-only comparison of physical directory entries and modeled children  
**Related:** `docs/design/discovery-result-accounting.md`, `docs/design/mount-boundary-scan.md`, `docs/design/windows-reparse-point-taxonomy.md`, `docs/architecture.md`

## 1. Problem

`scan()` is intentionally additive: it materializes newly observed entries and reuses matching resources, but it does not report model children that were not encountered physically. Callers therefore cannot ask whether a modeled directory currently agrees with the physical entries beneath it without invoking a mutating discovery operation and implementing their own comparison.

A comparison operation must provide this observation without changing either side. It must not call `scan()`: scan attaches newly discovered resources and can update the mounted tree index.

## 2. Goals

- Compare the immediate physical entries of a selected modeled `Directory` with its currently attached model children.
- Report physical entries that have no corresponding model child.
- Report model children that were not observed in the physical enumeration.
- Report same-name entries whose physical and modeled resource types conflict.
- Report enumeration and entry-inspection errors separately from differences.
- Preserve opaque information for symbolic links, Windows reparse points and unsupported special entries without following or opening their targets.
- Return immutable diagnostic data with examined count, completion state and monotonic elapsed duration.
- Use the configured provider and its existing root-confinement guarantees.
- Keep comparison observational: no resource construction, attachment, detachment, rename, cache update, index mutation or physical filesystem mutation.

## 3. Non-goals

- No automatic materialization or repair of missing model resources.
- No detachment or deletion of stale model resources or physical entries.
- No reconciliation, synchronization, conflict resolution or preview of destructive actions.
- No content inspection, hashing or file-content access.
- No metadata-difference audit in the first increment; this design compares entry presence and resource type only.
- No hard-link grouping or inode-based matching.
- No descendant symlink/reparse traversal.
- No changes to polling strategy, monitor lifecycle, event semantics or public monitor API.
- No atomic snapshot guarantee. Concurrent filesystem changes may produce a mixed point-in-time observation.
- No additional provider calls solely to enrich the report.

## 4. Proposed public operation

Add a distinct operation in the operations layer, tentatively:

```python
compare(directory: Directory, *, on_error: Literal["raise", "skip"] = "raise") -> ComparisonResult
```

Expose it as `Directory.compare(...)` if consistent with the existing resource-operation façade. The exact public naming and placement should be confirmed during implementation review; this design fixes the semantics, not the final spelling.

The first increment is deliberately **shallow**: it compares only the immediate physical entries of the selected directory against that Directory's immediate modeled children. Recursive comparison is deferred until the shallow contract is validated. This avoids introducing implicit traversal rules for excluded entries, nested mount boundaries and partially observed descendant directories.

The operation requires the Directory to be bound to its configured provider, just as other physical observations do. It must validate provider capability and root ancestry using the existing provider contract. An unsupported provider operation must fail explicitly; no path-based fallback may weaken confinement.

## 5. Result model

Return an immutable `ComparisonResult` containing:

- `directory`: the exact Directory object compared;
- `unmodeled`: immutable records for physical entries with no same-name model child;
- `unobserved`: exact model child objects for which no same-name physical entry was observed;
- `type_conflicts`: immutable records pairing a physical entry observation with the same-name model child when their resource types are incompatible;
- `errors`: immutable structured observation errors;
- `examined_count`: number of physical entry observations evaluated;
- `completed`: false if one or more operational errors were skipped; true if enumeration completed without operational errors;
- `elapsed_seconds`: finite, non-negative duration measured using `time.monotonic()`.

Names above are conceptual contract names; implementation may choose consistent project naming before the API is committed. All result collections must be tuples. The result must not retain open descriptors, provider objects, traceback objects or mutable native stat structures.

### 5.1 Physical entry record

The physical-side record must preserve at least:

- logical diagnostic path and entry name;
- normalized observation category: directory, regular file, symbolic link, reparse point, unsupported special entry, or unknown;
- native reparse tag when the provider's no-follow stat observation supplies one;
- optional parent/child mount IDs when already available from the same provider enumeration observation.

The record is descriptive data, not a handle or authority for later operations. Do not open FIFO, socket, block-device or character-device entries to classify them. Do not resolve symbolic-link or reparse targets.

### 5.2 Structured errors

Each error records the logical diagnostic path, native exception class name and message. Under `on_error="skip"`, preserve any successful observations and set `completed=False`. Under `on_error="raise"`, propagate the original exception and return no partial result.

An enumeration failure means the comparison cannot establish which physical entries were absent from the model. Do not classify unobserved model children as stale when the directory enumeration itself failed. The result must either mark the affected comparison scope as indeterminate or, preferably for the shallow first increment, return no `unobserved` conclusions for that directory and record the enumeration error. Entry-local failures similarly make the result incomplete; do not infer absence for an entry whose classification failed.

## 6. Matching and classification semantics

### 6.1 Name matching

The first increment uses exact Python string equality of the entry name and model child's name. It performs no case folding, locale transformation, Unicode normalization, path-prefix comparison or provider-independent canonicalization.

This is intentionally conservative: the comparator must not invent filesystem equivalence rules. It must document that case-insensitive or normalization-insensitive filesystems can expose names whose native equivalence is not represented by exact string equality. A future provider-level name-equivalence contract may address that separately; it must not be inferred from the operating system name alone.

Each physical name and each model child name participates in at most one match. If the model permits duplicate child names, comparison must report an explicit model ambiguity rather than selecting an arbitrary child. If the current model contract already prohibits duplicates, enforce that invariant through existing validation and test it here.

### 6.2 Type compatibility

Compare resource categories, not inode identity:

| Physical observation | Compatible modeled resource |
|---|---|
| Directory | `Directory` |
| Regular file | `File` |
| Symbolic link | `SymbolicLink` |
| Windows reparse point other than a recognized symbolic link | No current resource type; report as an unmodeled physical entry or unsupported physical category |
| Unsupported special entry | No current resource type; report as an unmodeled physical entry or unsupported physical category |
| Unknown / inconsistent observation | Report an observation error or explicit unknown category; never coerce to File or Directory |

A same-name incompatible pair is a type conflict, not two independent missing/unmodeled results. It must appear exactly once in `type_conflicts`.

The comparator does not verify that a same-name, same-type physical entry is the same underlying object as the model resource. Inode/file identity is not a portable matching key, hard links intentionally retain distinct names, and current Windows identity guarantees differ. The report therefore means **name-and-type agreement at observation time**, not object identity or content equality.

Symbolic links are classified from no-follow observations and never traversed. Windows reparse points retain the existing fail-closed taxonomy: recognized symbolic-link tags are symbolic links only when the no-follow mode agrees; mount-point and other reparse tags remain non-followed, non-materializable categories. Missing or inconsistent tags are not guessed into a resource type.

### 6.3 Mount boundaries

Where the provider's existing enumeration observation already contains descriptor-anchored parent/child mount IDs, preserve them in the physical entry record or a related immutable observation. Do not reopen the child or call `filesystem_profile()` to obtain them.

A mount boundary does not itself create a type conflict: the child remains a Directory. The first increment reports the boundary as metadata on the physical observation only. It does not cross the boundary because comparison is shallow.

## 7. Error and completion semantics

- `on_error="raise"`: propagate the original provider/inspection exception; no result is returned.
- `on_error="skip"`: retain successful physical observations, record structured errors and set `completed=False`.
- Policy-independent unsupported entry categories are reported as physical observations, not operational errors.
- A directory enumeration failure invalidates all absence conclusions for that directory. In particular, do not populate `unobserved` from an incomplete enumeration.
- An entry-local inspection error invalidates absence conclusions for that entry's name if the name is known; record it as indeterminate rather than unmodeled or unobserved.
- `completed=True` means the requested shallow observation finished without operational errors. It does not mean the filesystem was atomically snapshotted or that every entry maps to a supported model type.

## 8. Provider and implementation constraints

- Reuse the existing provider's no-follow directory enumeration observations where their contract is sufficient.
- The comparison path must not call `scan()`, `resource_from_path()`, resource constructors, `attach()`, `detach()`, index registration, profile cache updates or any mutation API.
- Do not add a second path-based enumerator.
- Do not make extra filesystem queries for inode identity, file contents, timestamps or permissions.
- If the current `scan_entries()` transport record does not expose enough information to represent all physical categories, extend that immutable provider observation contract additively and test all providers. Do not create resources just to reuse scan's classifier.
- Keep POSIX descriptor-relative enumeration and its existing confinement/identity verification.
- Keep Windows path-based limitations explicit; no claim of race resistance or handle-relative guarantees may be added.
- The operation must not claim an atomic snapshot. Concurrent creation, deletion, rename or type replacement can occur during enumeration.
- Provider unsupported behavior must be explicit through existing capability/error mechanisms; never silently fall back to an unsafe path operation.

## 9. Security and side-effect guarantees

The comparator is read-only with respect to both the physical filesystem and the resource model. Its only effects are provider observation calls and allocation of immutable result values.

It must not:
- create, open for content, truncate, rename, move, copy, delete or chmod filesystem entries;
- follow symbolic links, junctions, mount-point reparse points or unknown reparse points;
- open special files in a way that can block or trigger device behavior;
- attach/detach/rename resources or update a tree index;
- refresh resource metadata caches;
- stop, start, reconfigure or otherwise interact with monitors;
- remove stale model children or attempt to repair discrepancies.

The report's paths and names are diagnostic only. They must not be treated as authorization for a later mutation. Any future mutation API must revalidate identity and confinement through the provider at the time of the operation and receive a separate security design.

## 10. Acceptance tests

1. An empty physical directory and empty model produce an empty, complete result.
2. A physical entry without a model child appears once in `unmodeled`.
3. A model child without a physical entry appears once in `unobserved` after a complete enumeration.
4. Same-name compatible Directory, File and accepted SymbolicLink pairs are treated as matched.
5. Same-name incompatible types appear once in `type_conflicts`, not in either missing collection.
6. Exact name matching is deterministic; no case folding or Unicode normalization occurs.
7. Duplicate model names, if constructible, produce an explicit ambiguity result/error and never arbitrary matching.
8. FIFO, socket and device entries are classified without opening them.
9. Symbolic links and all reparse points are inspected no-follow; no target is traversed.
10. Recognized Windows reparse tags, unknown tags and missing/inconsistent tags follow the documented taxonomy.
11. Mount-boundary metadata is reused from the same provider observation; no extra descriptor/path query is made.
12. An enumeration error under `on_error="skip"` sets `completed=False` and produces no stale/unobserved conclusions for the incompletely enumerated directory.
13. An entry-local error is represented as indeterminate and does not create a false missing-entry conclusion.
14. `on_error="raise"` propagates the original exception.
15. The operation does not change physical directory contents, model children, resource UIDs, tree indexes, metadata caches or monitor state.
16. No provider content-read API is invoked and no special file is opened.
17. Concurrent filesystem changes are documented as best-effort observations; tests do not assert snapshot isolation.
18. Existing scan, confinement, special-entry, reparse-point, mount-boundary and monitor tests retain their behavior.
19. Validate Linux, Windows and real Termux; unsupported capabilities fail explicitly.

## 11. Deferred decisions

The following are explicitly outside this increment:

- recursive comparison and traversal policy across nested mount boundaries;
- provider-native case/Unicode name equivalence;
- metadata/value comparison for matched entries;
- physical identity verification and hard-link-aware comparison;
- reconciliation, automatic repair, detachment or pruning;
- physical deletion or any other mutation based on the report.

Any of these requires a separate design amendment and review. In particular, no mutation or pruning implementation is authorized by this document.
