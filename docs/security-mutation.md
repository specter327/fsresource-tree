# Filesystem mutation race strategy

## Status

Implementation and design note for security audit issue #26. Linux/Android descriptor-relative `delete()`, `delete_tree()`, `purge()` and copy rollback now use the quarantine protocol described below. Windows remains path-based and does not provide identity-bound concurrent deletion or rollback.

## Threat model

The provider must protect against an unrelated process concurrently replacing an entry at a path used by an operation. Descriptor-relative traversal and no-follow flags provide confinement controls, but do not by themselves bind a later unlink/rmdir to the inode observed during preflight.

The provider is not an OS sandbox. A process with the same effective user identity and sufficient write access to the same directories may be able to interfere with private names, descriptors or quarantine entries. The library must not claim protection against a fully hostile same-privilege process. Ancestors and traversed directories must remain protected against hostile renames that move them outside the configured root.

## Non-negotiable deletion rule

A `stat(name)` followed by `unlink(name)` or `rmdir(name)` is not identity-safe. The entry can be replaced between the two syscalls. Comparing `st_dev`/`st_ino` immediately before deletion does not close this race.

Never describe such a check as an identity-bound deletion.

## Linux/Android strategy: quarantine, verify, remove

On Linux/Android filesystems that support `renameat2(RENAME_NOREPLACE)`, the provider applies this internal quarantine protocol:

1. Pin the containing directory with a descriptor and capture the candidate entry identity without following links.
2. Move the candidate name atomically to a fresh, operation-owned quarantine name using `renameat2(RENAME_NOREPLACE)`. Never use a replacing rename.
3. Inspect the quarantined entry and compare its identity and type with the originally captured entry.
4. If identity differs, attempt to restore it to the original name with no-replace semantics. If restoration conflicts, preserve the quarantined entry and report the recovery location; never delete it.
5. If identity matches, remove only the quarantined entry. Directory removal must remain non-recursive at this step; descendants are processed independently under pinned parent descriptors.
6. Any unsupported primitive, cross-device boundary, identity mismatch, or recovery conflict must fail explicitly. No path-based fallback may weaken the guarantee.

The quarantine namespace is operation-unique and resides in the same parent directory as the entry, avoiding cross-volume moves. Filesystems that reject the primitive fail explicitly. The namespace is not a defense against a fully hostile same-privilege actor with the ability to observe and manipulate directory entries.

The Linux/Android provider implements this protocol using `renameat2(RENAME_NOREPLACE)`. Quarantine names are random, same-directory names; the containing directory is held by descriptor. Creation-time and preflight descriptors pin inode identities so inode-number reuse cannot make a replacement appear identical. If a mismatch is found, restoration uses no-replace semantics. If restoration or final removal fails, the entry is preserved under its quarantine name or restored where possible, and the operation reports failure. This does not protect against a fully hostile same-privilege process that can observe and manipulate the quarantine namespace; that actor is outside the threat model.

## Recursive modeled deletion

- Preflight still verifies that the physical child-name set equals the modeled child-name set before mutation.
- Preflight is validation only; it does not grant authority to delete those names later.
- Each destructive step binds to the pinned identity observed during preflight through the quarantine protocol.
- If any child cannot be safely quarantined or verified, stop. Report partial progress; do not claim transactional rollback.
- Unknown physical entries remain a refusal condition.

## Explicit purge

- Purge may include unmodeled descendants, but only because it is an explicit operation.
- Traverse using pinned directory descriptors and no-follow metadata operations.
- Record identity and type for every discovered entry.
- Before removing an entry, pin its identity, use the quarantine protocol and verify the moved entry against the recorded identity.
- If the tree changes after preflight, fail safely and preserve mismatched entries. Purge is not an atomic transaction.

## Copy rollback

- A rollback must never call ordinary name-based `delete()` on a resource merely because the copy operation created that model node earlier.
- The copy operation must retain an internal physical identity token for every successfully created destination entry.
- Rollback may remove an entry only when the provider can verify that the entry being quarantined is the same identity recorded at creation.
- If the provider cannot provide this internal identity-bound cleanup primitive, rollback must preserve the destination entry and report incomplete cleanup. It must not guess.
- A failed file copy may leave a partial file. That is preferable to deleting an unrelated replacement.

## Platform contract

- Linux/Android: identity-bound deletion and rollback use `renameat2(RENAME_NOREPLACE)`. If libc or the filesystem does not support it, the operation fails explicitly without a name-based fallback.
- Other POSIX platforms: do not emulate with `stat` + `unlink`; report the stronger guarantee as unsupported until a suitable native primitive is designed and tested.
- Windows: current path-based provider does not offer identity-bound concurrent deletion. Keep this limitation explicit; a future implementation requires handle-relative/native Windows APIs and dedicated tests.
- No platform may silently downgrade an identity-bound operation to name-based deletion.

## Required regression tests

1. Replace a same-type file after preflight but before quarantine; verify the replacement survives and is restored or retained safely.
2. Replace a same-type directory after preflight; verify no unrelated descendants are removed.
3. Replace a nested child between traversal and removal; verify the replacement survives.
4. Force a name collision during recovery; verify the quarantined entry is preserved and the operation reports incomplete recovery.
5. Force a cross-device/unsupported rename; verify explicit failure and no unsafe fallback.
6. Fail directory copy after one or more children were created, replace one destination entry, then trigger rollback; verify the replacement survives.
7. Verify partial progress is accurately reported and no API claims all-or-nothing transaction semantics.

## Acceptance

The issue #26 deletion/rollback finding remains open until:
- regression tests cover file and directory replacement, quarantine recovery conflicts, unsupported primitives and rollback failure paths;
- unsupported platforms fail explicitly without weaker fallback;
- GNU/Linux and Windows CI pass; and
- Termux runtime behavior is validated on an Android device.

The provider's `delete_created()` and `commit_created()` hooks are internal implementation details used by copy orchestration; they do not add public resource content APIs or alter filesystem monitoring/polling.
