# Design: POSIX permission-mode mutation

**Status:** Implemented in dependent PR #57; native x86_64 experiment and provider acceptance tests are included for review.
**Scope:** Phase 8.7 — second metadata-mutation increment, after `set_times()`.
**Related:** `docs/design/explicit-filesystem-management-operations.md`, `docs/design/set-times-operation.md`, `docs/providers.md`.

## 1. Goal

Define one explicit operation for replacing the POSIX rwx permission bits of an existing modeled regular `File` or `Directory`, without following a symbolic link or reopening the final pathname after the target has been pinned.

The proposed public API is:

- `File.set_permissions(mode)`
- `Directory.set_permissions(mode)`
- `fsresourcetree.set_permissions(resource, mode, provider=...)`

This is a POSIX mode operation, not a portable permissions or ACL abstraction.

## 2. Mode contract

- `mode` must be an integer but not `bool`.
- Accept only values in `0o000..0o777`; reject negative values and all bits outside `0o777`.
- The operation replaces the owner/group/other read, write and execute bits. It does not accept file-type bits or setuid, setgid and sticky bits in this first increment.
- The mode is applied to an existing modeled `File` or `Directory` only. No implicit creation, recursion, bulk mutation or symbolic-link mutation.
- The process umask does not filter a permission change on an existing object.
- The operation does not manage POSIX ACL entries. On filesystems with POSIX ACLs, chmod semantics may update the ACL mask and therefore affect effective named-user/group permissions; this is a native POSIX/filesystem consequence, not an ACL editing API.
- A successful syscall does not promise that every filesystem will preserve every requested bit identically. The observed result is available only through a subsequent explicit profile/inspection operation; no implicit refresh occurs.

## 3. Platform and native strategy

Initial implementation scope is GNU/Linux only. Termux/Android and Windows are excluded until independently validated.

The implemented initial exact-object strategy is:

1. Reuse the provider's pinned root descriptor and existing descriptor-relative, no-follow parent traversal.
2. Open the final component with `O_PATH | O_NOFOLLOW | O_CLOEXEC`, adding `O_DIRECTORY` for a modeled Directory.
3. Validate the descriptor with `fstat()`; reject symlinks, special entries and modeled/physical type mismatches.
4. Apply the requested mode to that same descriptor using `fchmodat2(fd, "", mode, AT_EMPTY_PATH)`.
5. Keep the descriptor open through the native call, then close it.

`AT_EMPTY_PATH` support for `fchmodat2()` requires Linux 6.6 or later. The provider advertises the operation only on GNU/Linux x86_64 when the runtime exposes `libc.syscall`, the 64-bit ABI is available, and the provider has a pinned descriptor root. The syscall number 452 is allow-listed only for x86_64; other architectures remain unsupported until independently validated. A libc wrapper or an explicitly supported syscall ABI may be used only after architecture-specific acceptance tests establish the call contract.

The following are prohibited fallbacks:

- `chmod(path, mode)` or `fchmodat(..., flags=0)` on the final pathname;
- `/proc/self/fd/<n>` path reconstruction;
- opening the file read-only and using `fchmod()` (this fails for unreadable files and is not the required O_PATH contract);
- following a symbolic link or retrying with weaker semantics.

If the descriptor-bound primitive or its ABI is unavailable, the provider must omit the operation capability and raise `UnsupportedOperationError`. Do not infer support from `sys.platform` or kernel version alone.

Descriptor pinning prevents final-name replacement from redirecting the mutation. It does not make the provider an OS sandbox or prevent hostile concurrent renames of already-opened ancestors/targets outside the root. Existing provider root/ancestor protection assumptions remain in force.

## 4. Provider and capability semantics

- Add a distinct provider operation named `set_permissions`; do not overload `set_times` or generic metadata setters.
- Resolve the provider from the bound resource root or accept the explicit provider using the existing operation contract.
- Require the operation through `require_provider_operation()` and verify that the declared callable exists.
- Advertise support only when the provider has descriptor-relative no-follow support, O_PATH and a validated `fchmodat2(AT_EMPTY_PATH)` invocation path.
- Runtime-wide absence such as `ENOSYS` may disable the capability for that provider instance.
- `EOPNOTSUPP`/`ENOTSUP` may be mount-specific and must not globally disable support for other mounts. A negative result may be cached only against a reliable mount identity.
- `EINVAL` is ambiguous and must not be cached as a global or mount-wide rejection without additional evidence.
- Permission denial (`EACCES`/`EPERM`), read-only filesystems (`EROFS`), missing entries and type mismatches remain explicit operation errors; do not translate them into unsupported capability.
- No capability boolean is added independently of the provider's operation declaration.

## 5. Cache and model behavior

- A successful physical mutation invalidates the target resource's cached `PhysicalProfile`; it does not refresh it.
- A native mutation attempt with an uncertain outcome also invalidates the cache.
- Validation failures that occur before the native mutation attempt do not mutate the model or invalidate an otherwise valid cache.
- The operation does not change resource UID, name, parent, hierarchy or provider binding.
- No polling monitor behavior, lifecycle, event contract or polling strategy changes.

## 6. Required acceptance tests before implementation

The isolated native experiment passed on Ubuntu x86_64 in GitHub Actions (Python 3.11–3.13); it is retained in the implementation branch as a regression test. The implementation also adds provider-level acceptance tests.

### Native syscall tests

- Confirm descriptor-bound mode changes on a regular file and directory using O_PATH descriptors and `AT_EMPTY_PATH`.
- Confirm a file with mode `0o000` can have its mode changed without opening or reading its contents.
- Confirm the final symlink itself is opened with `O_NOFOLLOW` and rejected before mutation.
- Replace the final pathname after opening the descriptor; verify the original opened object, not the replacement, receives the mode change.
- Verify the effective mode after mutation using `fstat()`.
- Verify invalid mode values, including booleans, negative integers, `0o1000`, `0o4000` and values above `0o777`, are rejected before the native call.
- Exercise capability gating for missing `fchmodat2`, missing `AT_EMPTY_PATH`, unsupported kernel/runtime ABI and Windows.
- Exercise mount-specific `EOPNOTSUPP` handling and non-caching of ambiguous `EINVAL`.
- Run on every supported architecture in CI; do not assume one syscall number or libc ABI is portable to all GNU/Linux architectures.

### Package tests

- Test File and Directory instance methods and the top-level operation.
- Test provider binding, explicit provider validation and unsupported-provider errors.
- Test cache invalidation after success and uncertain native failure; no implicit profile refresh.
- Test that unsupported, permission-denied and read-only-filesystem outcomes remain distinguishable.
- Run full Ubuntu/Windows CI and real Termux regression tests. Termux must confirm the operation remains unavailable until a separate descriptor-bound strategy is proven there.

## 7. Explicit non-goals

- Windows ACL/security-descriptor mutation.
- Android/Termux implementation in this increment.
- POSIX ACL entry editing.
- setuid, setgid or sticky-bit mutation.
- Ownership changes, timestamps, native attributes or link creation.
- Recursive or bulk permission changes.
- Path-based or procfs fallback.
- File-content access or changes to the polling monitor.

## 8. Decision gate

The implementation is limited to the validated Ubuntu x86_64 ABI. Do not expand the architecture allow-list until descriptor-bound acceptance tests pass on that architecture in CI. If the native interface cannot be called safely and consistently, retain this design and report the capability as unsupported rather than weakening the contract.
