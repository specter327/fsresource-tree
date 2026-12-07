# Design: Explicit POSIX ownership updates

**Status:** Proposal; no ownership-mutation API is implemented by this document.  
**Scope:** Phase 8.7 — next metadata-mutation increment after `set_times()` and `set_permissions()`.  
**Related:** `docs/design/posix-permission-update.md`, `docs/set-times.md`, `docs/set-permissions.md`, `docs/providers.md`.

## 1. Purpose and boundary

Define one explicit operation for changing the numeric POSIX user ID and/or group ID of one existing modeled regular file or directory.

Proposed public API:

- `File.set_ownership(uid, gid)`
- `Directory.set_ownership(uid, gid)`
- `fsresourcetree.set_ownership(resource, uid, gid, provider=None)`

The operation is POSIX-specific. It is not a portable ownership abstraction and does not resolve account names, change ACL entries, or represent Windows security descriptors.

The operation must not:

- Create a missing entry, recurse, or mutate more than one physical object.
- Follow or mutate symbolic links.
- Read or expose file contents.
- Resolve usernames or group names through NSS, passwd, group, or platform-specific account databases.
- Change timestamps, resource identity, hierarchy, or polling-monitor behavior intentionally.
- Modify ownership implicitly during construction, scanning, traversal, rendering, serialization, inspection, copy, move, or model updates.

## 2. Public input contract

The operation accepts two arguments:

- `uid`: a numeric Linux user ID or `None`.
- `gid`: a numeric Linux group ID or `None`.

Validation:

- Each non-`None` value must be an integer; reject booleans.
- Values must fit the Linux `uid_t`/`gid_t` value range and must not equal the all-ones `-1` sentinel.
- At least one of `uid` or `gid` must be non-`None`.
- `None` means leave that identity component unchanged.
- Do not accept names, strings, floats, negative values, symbolic expressions, or platform-specific account objects.
- Do not expose the native `-1` sentinel as a public input value.

The initial Linux ABI contract uses 32-bit unsigned `uid_t` and `gid_t`; the maximum accepted numeric ID is therefore `2^32 - 2`. The implementation must verify the ctypes/native ABI assumptions rather than silently truncate values.

This is replacement semantics for the specified identity components, not a relative or inherited change.

## 3. Resource and provider contract

Only existing modeled `File` and `Directory` resources are accepted. The physical entry must exist and its no-follow type must match the modeled type. Reject symbolic links, special entries, missing entries, and modeled/physical type mismatches.

The provider must:

- Resolve the resource beneath its configured, pinned root.
- Use the existing provider capability contract for `set_ownership`.
- Bind final-object validation and mutation to the same physical object.
- Use no-follow parent traversal and reject providers that cannot meet the required confinement guarantees.
- Keep the final descriptor open through validation and the native ownership syscall.
- Invalidate the target's cached `PhysicalProfile` after every attempted native mutation, whether it succeeds or fails.
- Never refresh the profile implicitly.

The operation is single-object only. Recursive ownership changes, bulk selection, and policy-driven tree ownership are excluded.

## 4. GNU/Linux descriptor-bound strategy

The candidate native primitive is libc `fchownat(dirfd, "", uid, gid, AT_EMPTY_PATH)`, operating on an `O_PATH | O_NOFOLLOW | O_CLOEXEC` descriptor for the exact final entry.

The implementation investigation must establish the actual runtime, libc and kernel requirements for empty-path descriptor operation. The documented Linux ownership rules are distinct from descriptor lookup: changing the owner requires `CAP_CHOWN`; an unprivileged file owner may change the group only to a group of which that owner is a member. A successful symbol lookup alone is not evidence that the operation is usable.

Required sequence:

1. Traverse parent components from the pinned provider root using the existing descriptor-anchored, no-follow traversal.
2. Open the final component with `O_PATH | O_NOFOLLOW | O_CLOEXEC`; include `O_DIRECTORY` for a modeled Directory.
3. Validate the same descriptor with `fstat()`; reject symlink, special entry, missing entry, and modeled/physical type mismatch.
4. Invoke the validated descriptor-bound ownership primitive on that same descriptor. Map `None` to the native unchanged-ID sentinel only at the syscall boundary.
5. Keep the descriptor open through the syscall, close it, and invalidate the cached physical profile.

No pathname-based `chown()`, `lchown()`, `fchownat()` with a non-empty path, `/proc/self/fd` indirection, or reopen-by-name fallback is permitted. If the required descriptor-bound primitive is unavailable, reject the operation explicitly.

The native experiment must test regular files and directories, UID-only changes, GID-only changes, combined changes, unchanged-ID sentinels, final-name replacement after descriptor acquisition, and the actual privilege/error behavior on the supported CI runtime.

## 5. Native side effects and POSIX semantics

Ownership changes are security-sensitive and may have native side effects beyond the requested UID/GID pair:

- Linux may clear the set-user-ID and set-group-ID mode bits when ownership changes. This behavior must be documented; the API must not promise to preserve those bits.
- Linux may remove file capabilities when ownership changes. The operation must document this security consequence and must not claim capability preservation.
- Changing the owning UID/GID does not constitute an ACL editing API. Existing POSIX ACL semantics remain those of the underlying filesystem/kernel; no ACL entries are read, rewritten, or promised to remain semantically equivalent.
- Ownership changes do not recursively change descendants and do not alter the model's parent/child relationships.

The operation must not silently reapply permission bits or file capabilities after chown. Such follow-up mutation would broaden the operation and could restore privileges that the kernel intentionally removed.

## 6. Capability, privilege and error behavior

The provider advertises `set_ownership` only when the descriptor-bound native primitive and required ABI are available. Capability advertisement does not imply that the current process has permission to change a particular owner/group or that every mount supports the operation.

- `EPERM` and `EACCES`: preserve as explicit permission/privilege failures; never translate them into unsupported capability.
- `EROFS`: preserve read-only filesystem failure.
- `ENOSYS`: disable provider-wide capability only when it establishes that the required native primitive is absent.
- `EOPNOTSUPP` / `ENOTSUP`: may be negative-cached only for the current mount when a reliable mount ID is known; never disable all mounts due to one mount.
- `EINVAL`: ambiguous; do not negative-cache.
- Missing entry and physical-type mismatch: preserve their specific error semantics.
- Other native failures: propagate through the package's established provider error mapping without disguising them as success.

The provider capability describes availability of the descriptor-bound primitive, not the caller's authority. Changing a file's owner requires `CAP_CHOWN`; changing its group is allowed to the owner only when the target group is one of the owner's groups, unless the caller has `CAP_CHOWN`. These authorization failures must remain explicit per-call errors. Do not probe privilege by performing a mutation.

## 7. Platform scope

- GNU/Linux x86_64 with a 64-bit process ABI: candidate initial target, subject to native acceptance tests.
- Android/Termux: unsupported until the same descriptor-bound contract is independently validated on a real Termux runtime; do not infer support from platform constants or shared Linux ancestry.
- Windows: unsupported. No mapping to ACLs or security descriptors.
- macOS and other POSIX systems: deferred pending a separate native strategy and test matrix.

## 8. Acceptance tests

The implementation increment must cover:

- Validation of integer IDs, rejection of bool, names, negative and out-of-range IDs, and rejection when both values are `None`.
- `File` and `Directory` acceptance; missing, symlink, special-entry and modeled/physical type-mismatch rejection.
- UID-only, GID-only and combined ownership changes.
- Descriptor-bound operation on files and directories.
- Final-name replacement after descriptor acquisition does not redirect the mutation.
- Root confinement and no-follow parent traversal.
- Privilege failures remain distinct from unsupported-operation failures.
- `AT_EMPTY_PATH` runtime and privilege requirements are verified, not assumed.
- Mount-scoped unsupported behavior and conservative handling of ambiguous errors.
- PhysicalProfile cache invalidation after successful and failed native attempts; no implicit refresh.
- Capability gating on GNU/Linux, Windows and Termux/Android.
- Native setuid/setgid and file-capability side effects are documented and tested where the runner permits.
- No content access, recursion, account-name lookup, model mutation, or polling-monitor behavior change.

## 9. Explicit non-goals

- Windows ACL/security-descriptor changes.
- Username/group-name resolution or account enumeration.
- POSIX ACL editing or preservation.
- Recursive or bulk ownership changes.
- Symbolic-link ownership changes.
- Reapplication of special mode bits or file capabilities.
- Native attributes, immutable flags, or other metadata mutations.
- Any file-content API.
