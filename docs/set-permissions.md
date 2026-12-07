# GNU/Linux descriptor-bound set_permissions

## Public API

- `File.set_permissions(mode)`
- `Directory.set_permissions(mode)`
- `fsresourcetree.set_permissions(resource, mode, provider=...)`

The operation replaces the POSIX owner/group/other rwx bits on one existing regular file or directory. The value must be an integer but not `bool`, in the inclusive range `0o000..0o777`. Special bits, file-type bits, negative values and values outside that range are rejected before native mutation.

This is not an ACL editing API. On filesystems with POSIX ACLs, native chmod semantics may update the ACL mask and change effective named-user/group permissions. The operation is not recursive and does not create missing entries.

## Platform scope

The initial implementation is limited to GNU/Linux x86_64 with a 64-bit ABI, descriptor-relative provider root and an available `libc.syscall`. The Linux x86_64 syscall number for `fchmodat2` is allow-listed as 452. Other architectures, Android/Termux and Windows do not advertise the operation.

The operation uses `fchmodat2(fd, empty-path, mode, AT_EMPTY_PATH)` on the same `O_PATH | O_NOFOLLOW` descriptor validated with `fstat()`. Directory resources additionally require `O_DIRECTORY`. The final object is never reopened by pathname.

There is no fallback to `chmod(path)`, `fchmodat()`, `/proc/self/fd`, or an `O_RDONLY` descriptor with `fchmod()`. Missing native support raises `UnsupportedOperationError`.

## Capability and error behavior

- `ENOSYS`: disables the provider-wide capability.
- `EOPNOTSUPP` / `ENOTSUP`: rejects the current mount; the negative result is cached only when a mount ID is known.
- `EINVAL`: ambiguous; it is not cached.
- `EACCES`, `EPERM`, `EROFS`, missing entries and type mismatches remain explicit errors.

The resource's cached `PhysicalProfile` is invalidated after success and after a native mutation attempt that fails. It is not implicitly refreshed.

## Security and scope

The pinned provider root descriptor, no-follow parent traversal and final descriptor prevent final-name replacement from redirecting the mutation to another inode. This is not an OS sandbox and does not claim to prevent hostile concurrent ancestor renames beyond the provider's existing confinement guarantees.

The operation does not mutate ACL entries directly, ownership, timestamps, creation time, file contents, hierarchy, resource identity or polling-monitor behavior.
