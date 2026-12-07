# GNU/Linux descriptor-bound set_permissions

## Public API

- `File.set_permissions(mode)`
- `Directory.set_permissions(mode)`
- `fsresourcetree.set_permissions(resource, mode, provider=...)`

The operation replaces the POSIX owner/group/other rwx bits on one existing regular file or directory. The value must be an integer but not `bool`, in the inclusive range `0o000..0o777`. Special bits, file-type bits, negative values and values outside that range are rejected before native mutation.

This is not an ACL editing API. On filesystems with POSIX ACLs, native chmod semantics may update the ACL mask and change effective named-user/group permissions. The operation is not recursive and does not create missing entries.

## Platform scope

The initial implementation is limited to GNU/Linux x86_64 with a 64-bit process ABI, descriptor-relative provider root and an available `libc.syscall`. The provider checks the process pointer width before advertising the capability; a 32-bit process on an x86_64 kernel remains unsupported. The Linux x86_64 syscall number for `fchmodat2` is allow-listed as 452. Other architectures, Android/Termux and Windows do not advertise the operation.

The operation uses `fchmodat2(fd, empty-path, mode, AT_EMPTY_PATH)` on the same `O_PATH | O_NOFOLLOW` descriptor validated with `fstat()`. Directory resources additionally require `O_DIRECTORY` when opening the final descriptor. The final object is never reopened by pathname.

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


## Validation

GitHub Actions run #565 completed all six Ubuntu/Windows jobs successfully:

| Platform | Runtime | Result |
|---|---|---:|
| Ubuntu x86_64 | Python 3.11 | 336 passed, 9 skipped |
| Ubuntu x86_64 | Python 3.12 | 336 passed, 9 skipped |
| Ubuntu x86_64 | Python 3.13 | 336 passed, 9 skipped |
| Windows | Python 3.11 | 262 passed, 83 skipped |
| Windows | Python 3.12 | 262 passed, 83 skipped |
| Windows | Python 3.13 | 262 passed, 83 skipped |

The native permission tests execute on the validated Ubuntu x86_64 runners and are intentionally skipped on Windows.

User-run Android/Termux validation (Python 3.14):

- Focused `tests/test_set_permissions.py`: **20 skipped**, as expected because Android does not advertise the GNU/Linux-only operation.
- Complete suite: **282 passed, 63 skipped, 0 failed**.
- Pytest emitted **27 cleanup warnings** with `OSError: [Errno 39] Directory not empty` while cleaning temporary directories for readable-file-through-search tests. Their cause remains undetermined; they are not test failures.

Termux results validate that the unsupported-platform behavior does not break the existing suite. They do not exercise the native syscall. Independent user-run validation on a GNU/Linux device remains outstanding.

A follow-up CI run after adding the explicit 64-bit process-ABI guard, the final-directory `O_DIRECTORY` flag, and its regression test completed successfully: GitHub Actions run #570, Ubuntu Python 3.11–3.13 **337 passed, 9 skipped** per job; Windows Python 3.11–3.13 **262 passed, 84 skipped** per job.
