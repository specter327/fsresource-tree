# Design: Explicit POSIX permission updates

**Status:** Proposal; no permission-mutation API is implemented by this document.  
**Scope:** Phase 8.7 — second metadata-mutation increment, following `set_times()`.  
**Related:** `docs/design/explicit-filesystem-management-operations.md`, `docs/set-times.md`, `docs/providers.md`.

## 1. Purpose and boundary

Define one explicit operation for replacing POSIX permission bits on an existing modeled regular file or directory.

Proposed public API:

- `File.set_permissions(mode)`
- `Directory.set_permissions(mode)`
- `fsresourcetree.set_permissions(resource, mode, provider=...)`

The operation is POSIX-specific. It is not a portable permission abstraction and does not represent Windows ACLs, security descriptors, ownership, or native file attributes.

The operation must not:

- Create a missing entry, recurse, or change more than one directory entry.
- Follow symbolic links or accept a symbolic link as the target.
- Read or expose file contents.
- Resolve usernames/groups or change ownership.
- Read, replace, or promise preservation of ACLs.
- Change permissions implicitly during construction, scanning, traversal, rendering, serialization, or inspection.
- Modify the polling monitor.

## 2. Input contract

Accept one integer `mode` in the inclusive range `0o000` through `0o777`.

Validation rules:

- Require `type(mode) is int`; reject booleans even though `bool` subclasses `int`.
- Reject negative values and values above `0o777`.
- Interpret the value as the complete replacement rwx mode, not a mask or delta.
- Do not accept strings, symbolic chmod expressions, `None`, or platform-specific flag collections.
- The process umask does not apply to a permission change on an existing entry.

Only the owner/group/other rwx bits are accepted. Set-user-ID, set-group-ID and sticky bits are explicitly excluded from this initial increment.

## 3. Resource and provider contract

Only exact modeled `File` and `Directory` resources are accepted. The physical entry must exist and its no-follow type must match the modeled type. Reject symbolic links, special entries, missing entries, and type mismatches.

The operation must:

- Resolve the logical relative path beneath the configured provider root.
- Use `require_provider_operation(provider, "set_permissions")` and verify the callable provider operation.
- Require the provider to bind target validation and mutation to the same physical object.
- Reject providers that cannot provide the required no-follow and root-confinement guarantees.
- Invalidate the target's cached `PhysicalProfile` after a native mutation attempt, whether it succeeds or fails.
- Never refresh the profile implicitly.

The operation is single-entry only. No recursive mode and no bulk operation are included.

## 4. POSIX semantics and ACL interaction

The value replaces only the POSIX `st_mode` owner/group/other rwx bits (`0o777`). It is not a complete security policy.

On filesystems with POSIX ACLs, changing mode bits can update the ACL's group-class mask and thereby change effective permissions for named users or groups. The API cannot promise that an existing ACL remains semantically unchanged. It must document this side effect and must not silently expose ACL editing or ACL preservation as part of this operation.

On filesystems without POSIX mode semantics, or where the native provider cannot guarantee the operation, raise `UnsupportedOperationError`. Do not emulate permissions using read-only flags, Windows attributes, or ACL modifications.

Windows remains unsupported. A future Windows permission API, if justified, must be designed separately around security descriptors/ACLs and must not be named or documented as POSIX chmod.

## 5. GNU/Linux descriptor-bound strategy

The preferred GNU/Linux strategy is an `O_PATH | O_NOFOLLOW | O_CLOEXEC` descriptor for the exact final entry, followed by `fstat()` validation and a descriptor-bound native permission syscall.

An ordinary `fchmod()` on an `O_PATH` descriptor is not valid. Opening the final file with `O_RDONLY` is not an acceptable general fallback because a caller may own a mode-000 file without having read permission. A pathname-based `chmod()` or `fchmodat()` fallback is prohibited because it can re-resolve a replaced final name or follow a link.

The implementation investigation must verify the availability and ABI of `fchmodat2` with `AT_EMPTY_PATH` (or an equally strong native primitive) on the actual runtime/kernel. The acceptance contract is:

1. Traverse parent components from the pinned provider root using the existing descriptor-anchored, no-follow search-only traversal.
2. Open the final component with `O_PATH | O_NOFOLLOW | O_CLOEXEC`; include `O_DIRECTORY` for a modeled Directory.
3. Use `fstat()` on that descriptor and reject a symlink, special entry, missing entry, or modeled/physical type mismatch.
4. Invoke the verified descriptor-bound native primitive against the same descriptor and an empty path with `AT_EMPTY_PATH`.
5. Keep the descriptor open through the syscall, then close it and invalidate the cached profile.

The native strategy must be tested for both regular files and directories, including a file whose mode is `000` and cannot be opened for reading. A final-name replacement after descriptor acquisition must not redirect the mutation to the replacement entry.

If the runtime, libc/syscall ABI, kernel, or filesystem cannot satisfy this strategy, reject the operation explicitly. No path-based fallback is permitted. Runtime platform labels alone are not sufficient evidence of capability.

## 6. Error and capability semantics

The operation is advertised only when the provider can establish the required runtime/native prerequisites. Actual filesystem support remains per-operation and can differ across mounts.

Initial error policy to validate during implementation:

- `ENOSYS`: the required native syscall is unavailable; disable the provider-wide capability for that provider instance.
- `EOPNOTSUPP` / `ENOTSUP`: report `UnsupportedOperationError` for the current operation. If a reliable mount ID is available, negative caching may be scoped to that mount only; never disable all mounts because one mount rejects the operation.
- `EINVAL`: report the current operation failure without negative caching; the cause may be an unsupported flag, ABI mismatch, or target-specific condition.
- `EPERM` / `EACCES`: preserve the permission failure distinctly; do not translate it into unsupported capability.
- Missing entry and physical-type mismatch: preserve their specific error semantics.
- Other native errors: propagate through the package's established provider error mapping without disguising them as success.

A failed syscall must not mutate the model's logical hierarchy. Since the native outcome may be uncertain for some errors, invalidate the cached physical profile after every attempted native mutation.

## 7. Platform scope

- GNU/Linux: candidate initial implementation only after the descriptor-bound native strategy passes acceptance tests on supported CI runtimes.
- Android/Termux: unsupported until a real Termux runtime independently passes the same descriptor-bound tests. Do not infer support from `sys.platform`, `platform.system()`, or the presence of POSIX constants.
- Windows: unsupported; no ACL or security-descriptor mapping.
- macOS and other POSIX systems: deferred until a separate native strategy and platform test matrix are specified.

## 8. Acceptance tests

The implementation PR must cover:

- Exact accepted range and rejection of booleans, non-integers, negative and oversized values.
- Exact `File` and `Directory` acceptance; rejection of subclasses if the package's exact-type contract requires it.
- Missing entry, symlink, special entry and modeled/physical type mismatch rejection.
- Descriptor-bound update for regular files and directories.
- Successful update of a mode-000 file without opening it for reading.
- Final-name replacement after descriptor acquisition does not redirect mutation.
- Root confinement and no-follow parent traversal.
- Permission-denied behavior remains distinguishable from unsupported operation.
- Mount-scoped unsupported behavior and conservative handling of ambiguous `EINVAL`.
- Cache invalidation after success and failed native attempts; no implicit profile refresh.
- Provider capability gating on GNU/Linux, Windows, and Termux/Android.
- No content access, recursion, model mutation, or polling-monitor behavior change.

## 9. Explicit non-goals

- Windows ACL/security-descriptor mutation.
- Ownership changes (`chown`).
- ACL read/write/preservation APIs.
- Native attributes or immutable flags.
- Recursive or bulk permission changes.
- Symbolic-link permission changes.
- Symbolic chmod parsing or permission-delta operations.
- Any file-content API.
