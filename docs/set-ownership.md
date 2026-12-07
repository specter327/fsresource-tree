# GNU/Linux descriptor-bound set_ownership

## Public API

- `File.set_ownership(uid, gid)`
- `Directory.set_ownership(uid, gid)`
- `fsresourcetree.set_ownership(resource, uid, gid, provider=...)`

The operation changes the numeric POSIX user ID, group ID, or both on one existing modeled regular file or directory. `None` means leave that identity component unchanged. At least one component must be specified.

Each non-`None` value must be an integer but not `bool`, in the inclusive range `0..4294967294`. The all-ones 32-bit value is reserved by the native ABI as the unchanged sentinel and is not accepted as a public ID. Account names and platform account objects are not resolved.

This is not a portable ownership abstraction, ACL editor, recursive operation, or bulk operation. It does not read file contents or mutate model identity/hierarchy.

## Platform scope and native strategy

The initial implementation is limited to GNU/Linux x86_64 with a 64-bit process ABI. Android/Termux, Windows, macOS and other architectures do not advertise this operation.

The provider calls libc `fchownat(fd, "", uid, gid, AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW)` using an `O_PATH | O_NOFOLLOW | O_CLOEXEC` descriptor for the final object; directories additionally require `O_DIRECTORY`. The descriptor is validated with `fstat()` and remains open through the native call.

There is no fallback to pathname-based `chown()`, `lchown()`, non-empty-path `fchownat()`, `/proc/self/fd`, or reopening by name. Missing native support raises `UnsupportedOperationError`.

## Authorization and native side effects

Capability advertisement means the descriptor-bound primitive and ABI are available. It does not promise that the current process is authorized to change a particular UID/GID or that a given mount accepts the operation.

On Linux, changing the owner requires effective `CAP_CHOWN`. An unprivileged owner may change the group only to a group of which that owner is a member. `EPERM` and `EACCES` remain explicit per-call permission failures; they are not treated as unsupported capability.

Ownership changes may clear set-user-ID/set-group-ID mode bits and file capabilities. The operation does not restore those bits or capabilities. It does not read or rewrite ACL entries.

## Capability and error behavior

- `ENOSYS`: disables the provider-wide capability because the native primitive is unavailable.
- `EOPNOTSUPP` / `ENOTSUP`: may be negative-cached only for the current mount when a reliable mount ID is available.
- `EINVAL`: ambiguous; it is not negative-cached.
- `EPERM`, `EACCES`, `EROFS`, missing-entry errors and type mismatches remain explicit.
- Other native errors propagate through the established provider error behavior.

The resource's cached `PhysicalProfile` is invalidated after every attempted native mutation, including a failed call, because one requested identity component may have changed before an error was reported. The profile is not implicitly refreshed.

## Security boundary

The provider uses its pinned root descriptor, no-follow parent traversal and a final descriptor bound to the target object. A final-name replacement cannot redirect the mutation to a replacement inode. This is not an OS sandbox and does not claim to prevent hostile concurrent ancestor renames beyond the provider's existing confinement guarantees.

Symbolic links, special entries, missing entries and modeled/physical type mismatches are rejected. The provider never follows a symbolic link.

## Validation

CI and maintainer validation results are recorded in the implementation pull request. Privilege-gated UID and combined UID/GID tests may skip when the runner lacks effective `CAP_CHOWN`; those skips are not evidence that privileged ownership changes passed. The unconditional current-group operation exercises the descriptor-bound call without requiring `CAP_CHOWN`.
