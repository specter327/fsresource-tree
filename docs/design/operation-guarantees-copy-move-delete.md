# Design: operation guarantees for copy, move and delete

**Status:** Design decisions resolved; typed guarantee records are implemented separately in PR #68. Provider validation remains pending.  
**Scope:** Phase 8.8 — operation-specific provider guarantees  
**Base:** `main` after PR #66 (`PathAnchoring`)  
**Related:** `docs/design/provider-capability-evolution.md`, `docs/security-mutation.md`, `docs/providers.md`, `fsresourcetree/operations/relocate.py`, `fsresourcetree/operations/delete.py`

## 1. Purpose

Define the observable guarantees and limits of the existing `copy()`, `move()` and `delete()` operations before adding operation-specific capability records to `ProviderCapabilities`.

This is a contract design, not an implementation change. It does not authorize new behavior, a provider fallback, a change to public method signatures, or a stronger claim than the current backend can prove.

The design separates:

- the provider's path-resolution mechanism (`PathAnchoring`);
- operation-specific final-entry handling;
- object-identity binding;
- namespace atomicity;
- partial effects after failure.

These dimensions are independent. Descriptor-relative anchoring alone does not make an operation identity-safe or transactional.

The review of the current implementation resolves the initial open questions as follows:

1. `move` retains `PATH_LOOKUP_ONLY` for source identity. The POSIX implementation performs a no-follow metadata lookup and then invokes the no-replace rename by source name; it does not pin the source object across that boundary. No stronger identity claim is permitted.
2. `SINGLE_NAMESPACE_TRANSITION` describes only the native namespace primitive, never the complete public operation. The public `move` also updates the in-memory hierarchy, and copy/delete may comprise multiple entry operations.
3. Final-entry no-follow policy is distinct from race-bound no-follow enforcement. Descriptor-relative primitives and validated-path checks must be described separately; a prior path validation cannot close a concurrent replacement race.

## 2. Scope and terminology

### 2.1 Included operations

| Public operation | Provider operations involved | Meaning |
|---|---|---|
| `copy(resource, destination, new_name=None)` | `exists`, `create_exclusive`, `copy_file`, internal `delete_created` / `commit_created` hooks when available | Copy one modeled File or the modeled Directory subtree; copied resources receive fresh UIDs. |
| `move(resource, destination, new_name=None)` | `move` | Move or rename one modeled File or Directory; UID and modeled descendants are preserved. |
| `delete(resource, recursive_children=False, purge=False)` | `delete`, `delete_tree`, or `purge` | Delete one entry, the modeled subtree, or (only with explicit `purge=True`) all physical descendants. |

`rename()` delegates to `move()`; it inherits the same physical guarantees and limitations.

### 2.2 Terms

- **Entry:** one directory name and the filesystem object currently reached through that name without following a symbolic link.
- **Pinned identity:** an open handle/descriptor or an internal creation token that identifies one particular filesystem object for the relevant operation step.
- **No-replace:** the destination name must not be replaced if it already exists at the point the native operation enforces that condition.
- **Atomic namespace change:** observers see the relevant single namespace transition as one indivisible operation. This does not imply a multi-step transaction, crash durability, or atomicity of file contents.
- **Partial effect:** a physical or modeled change that may remain after the public operation raises an exception or returns an unsuccessful result.
- **Modeled subtree:** resources reachable through the in-memory Directory children. It is not necessarily the complete physical subtree.

## 3. Threat model and invariants

The provider is a confined filesystem-management layer, not an OS sandbox.

1. All operations remain confined beneath the configured provider root according to the selected `PathAnchoring` mechanism.
2. Descriptor-relative mode does not protect against hostile concurrent renames of traversed ancestor directories that move them outside the configured root. Such ancestors must remain protected by the surrounding environment.
3. A same-privilege process with sufficient write access may interfere with names and private quarantine entries. The library does not claim protection against a fully hostile same-privilege actor.
4. Final symbolic links are never followed implicitly. Existing scanner/model policy continues to reject or omit symlinks and unsupported special entries; this design does not add symlink resources or change scanner classification.
5. The provider must not replace an existing destination as a fallback for unsupported no-replace primitives.
6. Cross-volume moves are not emulated by copy-and-delete.
7. No operation exposes file bytes. Opaque provider-level copy remains the only permitted content transfer and must not add content accessors or read/write/stream/hash APIs.
8. No operation may silently claim rollback, transactionality, or object identity based only on a prior `stat()` or path validation.

## 4. Proposed guarantee vocabulary

The following closed values are a semantic proposal. Exact Python enum names and the public record layout are implementation decisions for a later reviewed increment.

### 4.1 Path anchoring

Reuse `PathAnchoring`:

- `DESCRIPTOR_RELATIVE`: the operation resolves names relative to pinned root/parent descriptors where the implementation supports it.
- `VALIDATED_PATH`: the operation uses provider-validated paths and remains subject to path-based TOCTOU limitations.

This describes the mechanism used by that operation. It is not a generic race-resistance score.

### 4.2 Final-entry handling

- `NO_FOLLOW`: the operation's intended final-entry semantics are to act on the directory entry itself and never intentionally dereference a symbolic link.
- `FOLLOW`: explicitly dereference the final entry. None of the three operations in this initial contract advertises this.
- `NOT_APPLICABLE`: the operation does not resolve a final entry in this sense.

`NO_FOLLOW` is a semantic policy, not by itself a race-resistance guarantee. On descriptor-relative backends, the relevant native open/stat/unlink/rename steps must use no-follow or entry-name semantics as appropriate. On validated-path backends, no-follow checks are subject to TOCTOU replacement between validation and the operation. Such a backend must not advertise race-bound no-follow enforcement. If an operation's native primitive would dereference the final entry and cannot prevent that behavior, the provider must reject it rather than silently follow a link.

### 4.3 Object identity

- `PINNED_FOR_MUTATION`: the destructive step is bound to the same object identity captured for that step (for example, quarantine, verify and remove).
- `CREATION_TOKEN_FOR_ROLLBACK`: cleanup is bound to the exact destination object created by this copy attempt.
- `PATH_LOOKUP_ONLY`: the operation ultimately acts on the object found at a name; prior metadata checks do not pin that identity.
- `NOT_APPLICABLE`: no object identity claim is meaningful.

These values are not interchangeable. In particular, `PATH_LOOKUP_ONLY` must never be described as identity-bound.

### 4.4 Atomicity

- `SINGLE_NAMESPACE_TRANSITION`: one native namespace operation is atomic for the specific entry/name transition.
- `MULTI_STEP_NON_ATOMIC`: the public operation consists of multiple physical or model steps and is not an all-or-nothing transaction.
- `NOT_GUARANTEED`: the backend makes no atomicity guarantee for the operation.
- `NOT_APPLICABLE`: the dimension does not apply.

Atomic namespace changes do not imply crash durability or transactional behavior across multiple entries.

### 4.5 Partial effects

- `NO_PHYSICAL_EFFECT_ON_REPORTED_FAILURE`: under the documented native primitive, a reported failure leaves the operation's physical namespace unchanged.
- `PARTIAL_EFFECTS_POSSIBLE`: some physical changes may remain when the operation fails.
- `PARTIAL_EFFECTS_REPORTED_AND_PRESERVED`: the operation may stop after progress; completed changes and recovery artifacts are preserved/reported rather than destructively guessed away.
- `NOT_APPLICABLE`: no physical mutation is performed.

A guarantee record may omit dimensions that do not apply. It must not fill missing values with optimistic defaults.

## 5. Operation contracts

### 5.1 Copy

#### Preconditions and scope

- Source and destination belong to the same ResourceTree and provider.
- The destination is a modeled Directory; the target name is one valid path component.
- The destination name must not already exist in the model or physical filesystem.
- A File copy copies one opaque physical file. A Directory copy reproduces only its modeled subtree; unmodeled physical descendants are not discovered or copied.
- A fresh resource identity is allocated for every copied node.
- Source and destination entries are handled without following symbolic links. A source that is missing, replaced by an unsupported entry type, or otherwise unsuitable fails explicitly.

#### Physical behavior

Copy is a multi-step operation:

1. Validate the source and destination and confirm the source exists.
2. Add the cloned subtree to the in-memory destination model.
3. Create destination directories exclusively.
4. Copy each modeled file through the provider's opaque copy primitive.
5. Commit provider-owned creation tokens after all physical steps succeed.
6. If a step fails, attempt identity-bound rollback in reverse creation order. Remove the provisional clone from the in-memory model.

The provider must create destination names exclusively. It must not truncate or replace a pre-existing destination.

A file copy may expose a partially populated destination file while the copy is in progress or after a failed copy. The public operation is not an atomic content replacement.

#### Identity and rollback

- Source identity is not promised to remain unchanged throughout a multi-entry copy unless a provider explicitly pins it for the relevant native copy step. A prior existence check is not an identity guarantee.
- A provider's internal creation token must bind rollback to the exact object created by this operation.
- Linux/Android descriptor-relative implementations use the documented quarantine/verify/remove protocol for identity-bound rollback where the required primitive is supported.
- If the provider cannot prove that a destination entry is the object created by this attempt, it must preserve that entry and report incomplete rollback. It must not delete by name on a guess.
- Windows currently does not provide identity-bound concurrent deletion/rollback. Incomplete cleanup is possible and must remain visible as an error.

#### Proposed classification

| Dimension | Contract |
|---|---|
| Path anchoring | Provider's configured mechanism; operation-scoped |
| Final-entry handling | `NO_FOLLOW` |
| Source identity | `PATH_LOOKUP_ONLY` unless a future provider explicitly pins it |
| Destination rollback identity | `CREATION_TOKEN_FOR_ROLLBACK` only where supported |
| Atomicity | `MULTI_STEP_NON_ATOMIC` |
| Partial effects | `PARTIAL_EFFECTS_REPORTED_AND_PRESERVED` |

Copy success means all modeled nodes were physically created and the provider committed its creation tokens. It does not mean a snapshot-consistent copy of a concurrently changing source tree.

### 5.2 Move and rename

#### Preconditions and scope

- Source and destination are resources bound to the same provider and ResourceTree.
- The source cannot be the filesystem root.
- A Directory cannot be moved into itself or one of its descendants.
- The destination name must not already exist in the modeled destination.
- Cross-volume moves are not emulated.
- The destination must not be replaced, including when it appears concurrently after model-level preflight.

#### Physical behavior

Move is one provider-level namespace operation followed by in-memory hierarchy/name updates.

- On the POSIX implementation, the intended native primitive is a same-filesystem no-replace rename. If the required no-replace primitive is unavailable or the move crosses a filesystem boundary, fail explicitly; do not fall back to replacing rename or copy-and-delete.
- The Windows implementation remains path-based and must be described with its narrower path/TOCTOU boundary. It must not be advertised as descriptor-relative or identity-bound.
- A successful same-filesystem native rename is a `SINGLE_NAMESPACE_TRANSITION` for the source/destination names. It does not make the subsequent in-memory model update part of the same transaction.
- The operation moves the selected entry; it does not recursively rewrite descendant physical contents.

#### Identity and failure boundary

- The current POSIX implementation obtains no-follow source metadata, then invokes `_rename_noreplace()` using the source name. It does not carry a pinned source descriptor into the rename. The Windows path-based implementation also does not pin source identity. Therefore source identity is `PATH_LOOKUP_ONLY` on both backends.
- The no-replace condition protects the destination name at the native operation's linearization point; it does not prove source identity.
- `NO_FOLLOW` means the move does not intentionally resolve a symlink target. POSIX rename moves a directory entry by name; validated-path backends retain their documented TOCTOU window between source validation and rename.
- If the physical rename succeeds but the subsequent model update fails, the physical namespace may already reflect the move while the model requires repair/reconciliation by the caller. The operation must not claim a transaction spanning physical and in-memory state.
- A native rename failure must not mutate the model hierarchy or resource name.

#### Proposed classification

| Dimension | Contract |
|---|---|
| Path anchoring | Provider's configured mechanism; operation-scoped |
| Final-entry handling | `NO_FOLLOW` |
| Object identity | `PATH_LOOKUP_ONLY` absent a proven pinned-source implementation |
| Atomicity | POSIX: `SINGLE_NAMESPACE_TRANSITION` for the successful same-filesystem no-replace rename only. Windows: `NOT_GUARANTEED` by this contract. Neither covers the later model update. |
| Partial effects | `PARTIAL_EFFECTS_POSSIBLE` across physical rename plus model update; a native rename failure before its namespace transition leaves the model unchanged and should leave the physical namespace unchanged. |

The guarantee record must not collapse the two failure boundaries into one boolean. A later implementation may need separate physical-operation and model-update semantics rather than one coarse partial-effects field.

### 5.3 Delete

#### Single-entry delete

- Delete operates on one modeled File or Directory entry.
- A Directory can be deleted non-recursively only when the underlying filesystem permits removal (normally, it must be empty).
- The final entry is never followed.
- Linux/Android uses the documented quarantine protocol: pin the parent, capture candidate identity, atomically move the name to a unique same-parent quarantine name with no-replace semantics, verify the quarantined identity/type, then remove only that verified entry.
- If identity differs, restore with no-replace semantics where possible. If restoration conflicts, preserve the quarantine entry and report its recovery location.
- Unsupported primitives fail explicitly; there is no `stat + unlink` fallback.
- Windows remains path-based and does not provide identity-bound concurrent deletion.

#### Modeled recursive deletion (`recursive_children=True`)

- The physical child-name set is preflighted against the modeled child-name set before mutation. Unknown physical children cause refusal before deletion begins.
- Preflight does not grant authority to delete names later. Every destructive step must bind to the identity observed for that step.
- Children are removed independently. If a child fails, stop and preserve/report already completed deletions and any recovery artifacts.
- This operation is not atomic and does not promise rollback of completed deletions.

#### Explicit purge (`purge=True`)

- Purge is a distinct, explicit destructive operation and may include unmodeled physical descendants.
- It traverses using pinned directory descriptors and no-follow metadata operations where available.
- Every entry is independently identity-checked through quarantine before removal on Linux/Android.
- A tree change, unsupported primitive, or removal error stops progress; already removed entries remain removed and preserved recovery entries remain recoverable.
- Purge is not an atomic transaction.

#### Proposed classification

| Delete mode | Final entry | Identity | Atomicity | Partial effects |
|---|---|---|---|---|
| Single entry, Linux/Android supported quarantine | `NO_FOLLOW` | `PINNED_FOR_MUTATION` | `SINGLE_NAMESPACE_TRANSITION` only for quarantine; full delete is multi-step | `PARTIAL_EFFECTS_REPORTED_AND_PRESERVED` |
| Single entry, Windows path backend | `NO_FOLLOW` | `PATH_LOOKUP_ONLY` | `NOT_GUARANTEED` | `PARTIAL_EFFECTS_POSSIBLE` |
| Modeled recursive delete | `NO_FOLLOW` | Per-entry pinned only where quarantine is supported | `MULTI_STEP_NON_ATOMIC` | `PARTIAL_EFFECTS_REPORTED_AND_PRESERVED` |
| Explicit purge | `NO_FOLLOW` | Per-entry pinned only where quarantine is supported | `MULTI_STEP_NON_ATOMIC` | `PARTIAL_EFFECTS_REPORTED_AND_PRESERVED` |

Do not advertise a single generic `delete` guarantee as if it covered `delete_tree` and `purge`; each provider operation needs its own record.

## 6. Initial provider guarantee matrix

This matrix records the conservative contract implied by the current architecture. It is not a statement that every platform currently advertises every operation.

| Provider operation | Path mechanism | Final entry | Identity | Atomicity | Partial effects |
|---|---|---|---|---|---|
| `copy_file` | Configured `PathAnchoring` | No-follow | Source: path lookup; destination: creation token for rollback where supported | Multi-step, non-atomic | Possible; preserve/report incomplete rollback |
| `create_exclusive` | Configured `PathAnchoring` | No-follow | Newly created object token where available | Single exclusive name creation | No created entry on primitive failure; later copy steps may still fail |
| `move` | Configured `PathAnchoring` | No-follow policy; validated-path backend retains TOCTOU exposure | `PATH_LOOKUP_ONLY` | POSIX: same-filesystem no-replace rename transition; Windows: not guaranteed here | Physical/model split can remain after physical success |
| `delete` | Configured `PathAnchoring` | No-follow | Linux/Android quarantine identity; Windows path lookup | Quarantine transition only; complete operation is not a transaction | Possible; preserve and report recovery artifacts |
| `delete_tree` | Configured `PathAnchoring` | No-follow per entry | Per-entry quarantine identity where supported | Multi-step, non-atomic | Completed deletions remain; stop on first unsafe failure |
| `purge` | Configured `PathAnchoring` | No-follow per entry | Per-entry quarantine identity where supported | Multi-step, non-atomic | Completed deletions remain; stop on first unsafe failure |

A typed capability model should attach records to the provider operation names, not only the public facade names. The public facade may orchestrate several provider operations and model mutations; its composite guarantees must be derived conservatively from all participating steps.

## 7. Failure and state-reporting requirements

The current public API returns booleans/resources or raises exceptions. This design does not introduce a new result type. Nevertheless, documentation and tests must distinguish these states:

1. **Rejected before mutation:** invalid model relationship, unsupported operation, missing source, existing destination, unsupported native primitive, or unknown physical child during preflight. No physical mutation should have occurred.
2. **Physical operation failed without mutation:** native no-replace rename/create failed before a namespace change.
3. **Partial physical progress:** one or more entries were created/deleted before a later step failed.
4. **Incomplete rollback/recovery:** an operation-created entry could not be safely removed, or a quarantined entry could not be restored. Preserve it and include the recovery name/location in the error.
5. **Physical success, model update failure:** physical namespace changed but the in-memory hierarchy/name update did not complete. Do not silently claim consistency.

Exceptions must retain the original operation failure as their cause when rollback/recovery also fails. Recovery errors must not mask the primary failure.

## 8. Required test matrix

Tests should assert externally observable outcomes, not only that a helper was called.

### 8.1 Copy

1. Copy a File to an absent destination; verify content equivalence through test fixtures without adding package content APIs, fresh UID, and unchanged source.
2. Copy a Directory with nested modeled files/directories; verify only modeled descendants are copied.
3. Verify unmodeled physical descendants are not copied.
4. Reject an existing destination, including a destination created after model preflight; verify it is never replaced.
5. Inject failure after one directory creation and after one file copy; verify rollback order and model detachment.
6. Replace a destination entry after creation but before rollback; verify rollback preserves the replacement.
7. Force rollback quarantine identity mismatch and restoration collision; verify the entry is preserved and recovery location is reported.
8. On a provider without identity-bound rollback, verify incomplete cleanup is explicit and no name-based deletion is attempted.
9. Verify no source symlink is followed and unsupported source types are rejected.
10. Verify copy never exposes bytes through its return value, exceptions, metadata, or new public methods.

### 8.2 Move and rename

1. Move a File and Directory within one filesystem; verify UID and descendant identities are preserved.
2. Rename within the same parent; verify only the modeled name changes after physical success.
3. Reject root move, self/descendant move, cross-tree/provider move, and modeled destination collision before mutation.
4. Create a physical destination concurrently after model preflight; verify no-replace behavior preserves it.
5. Force unsupported no-replace primitive and cross-volume destination; verify explicit failure and no fallback.
6. Replace the source entry after preflight; assert the documented conservative identity behavior and ensure no stronger identity claim is made.
7. Inject model-update failure after physical rename; verify the mismatch is surfaced and not reported as a successful transaction.
8. Verify final symbolic links are not followed.

### 8.3 Delete

1. Delete one File and one empty Directory; verify only the selected entry is removed.
2. Verify non-empty Directory deletion fails without recursively removing descendants.
3. Replace a same-type File after preflight but before quarantine; verify the replacement survives.
4. Replace a same-type Directory after preflight; verify unrelated descendants are not removed.
5. Replace a nested child between traversal and removal; verify the replacement survives.
6. Force quarantine-name collision, restoration collision, unsupported primitive and final-removal failure; verify explicit errors and preserved recovery entries.
7. For modeled recursive deletion, verify unknown physical children cause refusal before mutation.
8. Fail after one or more child deletions; verify partial progress is retained and reported.
9. For purge, verify unmodeled descendants are removed only under explicit purge and that a mid-tree failure stops safely.
10. On Windows, verify tests and documentation do not claim identity-bound concurrent deletion.

### 8.4 Capability contract

1. Each advertised operation has one immutable, validated guarantee record.
2. Guarantee records are scoped to exact provider operation names; no inference from platform or another operation.
3. Unknown enum values and malformed records fail explicitly.
4. Omitted dimensions remain omitted; no optimistic defaults are synthesized.
5. A structural provider can advertise a subset without implementing unrelated operations.
6. Existing `operations`, `metadata_fields` and `filesystem_fields` remain independent.
7. Capability inspection performs no filesystem mutation, descendant scan, file-content access or cache refresh.

### 8.5 Platform execution

- GNU/Linux CI: exercise descriptor-relative paths and quarantine semantics, including unsupported primitive paths.
- Windows CI: exercise validated-path semantics and explicit lack of identity-bound concurrent deletion/rollback.
- Termux/Android: execute the real quarantine, replacement and rollback tests on-device; skip only when the native primitive is genuinely unavailable, and record the reason.
- A skipped native test is not evidence that the capability is supported.

## 9. Implementation sequence

1. The current implementation review is complete: retain `PATH_LOOKUP_ONLY` for move source identity; distinguish native namespace atomicity from composite public-operation atomicity; and treat no-follow policy separately from race-bound enforcement.
2. Keep runtime changes in a separate implementation PR; typed guarantee records and local-provider declarations are tracked in PR #68.
3. Define immutable typed guarantee enums/records and attach them to exact provider operation names.
4. Declare Linux/Termux and Windows guarantees independently from actual implementation paths and native primitives.
5. Add focused contract tests, then provider-level race/replacement/failure tests.
6. Update `docs/providers.md`, `docs/architecture.md` and `docs/security-mutation.md` only where the final contract requires clarification.
7. Run the complete Ubuntu/Windows Python matrix and the full Termux suite.
8. Keep the implementation PR separate from this design PR. Do not merge either without review and explicit authorization.

## 10. Explicit non-goals

- No implementation changes in this design increment.
- No changes to public `copy`, `move`, `rename`, `delete` or `purge` signatures.
- No cross-volume move emulation.
- No symlink-following mode or scanner classification change.
- No direct file-content read/write/append/overwrite/stream/hash API.
- No cache-effect capability claims.
- No polling/monitor changes, lifecycle changes or native notification work.
- No Graphviz/HTML renderer, reconciliation/pruning feature or new provider backend.
- No claim of protection against hostile concurrent ancestor renames or a fully hostile same-privilege process.
