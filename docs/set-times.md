# GNU/Linux descriptor-bound set_times implementation

## Public contract

The public operation set_times(resource, access_time, modification_time, provider=...) and the bound File.set_times(access_time, modification_time) / Directory.set_times(...) methods update both timestamps on one existing regular file or directory.

- Both values are mandatory timezone-aware datetime instances.
- Values are normalized to UTC and converted to integer nanoseconds without floating-point arithmetic.
- Symbolic links, reparse points, special entries, missing entries and modeled/physical type mismatches are rejected.
- No implicit creation, recursive updates, creation-time mutation or content access.
- A successful mutation invalidates the target's cached PhysicalProfile; no profile refresh occurs.
- A native mutation attempt that fails also invalidates the cache. Runtime-wide syscall absence disables the provider capability; filesystem/entry-specific rejection raises UnsupportedOperationError for that operation without disabling support for other mounts.

## Initial platform scope

The initial implementation is GNU/Linux only. It requires:

- Python runtime sys.platform == "linux", excluding Termux/Android.
- POSIX descriptor-relative open support, O_PATH, O_NOFOLLOW, and a pinned provider root descriptor.
- A 64-bit time_t / timespec ABI and an exported libc utimensat function.
- Kernel and filesystem support for AT_EMPTY_PATH.

The provider advertises set_times only when the runtime/native ABI prerequisites are present. Actual filesystem support is validated by the attempted operation. ENOSYS indicates that the native syscall is unavailable and disables the capability for that provider instance. EINVAL, EOPNOTSUPP and ENOTSUP may be specific to the target filesystem or entry; they raise UnsupportedOperationError for the current operation but do not disable the provider-wide capability. No path-based fallback is permitted.

Android/Termux remains excluded: the tested environment accepted pathname-based utimensat but returned EINVAL for both conventional-descriptor and O_PATH empty-path variants. Windows remains unsupported pending a separate handle-based design.

## Native operation

1. Resolve the resource's logical relative path beneath the provider root.
2. Duplicate the pinned root descriptor for the root resource, or open its parent chain with the existing no-follow, search-only descriptor traversal.
3. Open the final entry with O_PATH | O_NOFOLLOW | O_CLOEXEC (and O_DIRECTORY for a modeled Directory).
4. Validate the opened descriptor with fstat(); reject links, special entries and type mismatches.
5. Invoke libc utimensat(fd, "", timespec_pair, AT_EMPTY_PATH) on that same descriptor.
6. Close descriptors and invalidate the cached PhysicalProfile.

The operation does not open or read file contents. Descriptor pinning prevents final-name replacement from redirecting mutation to a replacement entry. It does not prevent hostile concurrent renames of already-opened ancestors/targets outside the configured root; the provider's existing root/ancestor protection assumptions continue to apply.

## Capability semantics

The capability is runtime- and provider-instance-specific. Runtime/native prerequisites are checked when the provider is initialized. ENOSYS establishes that the syscall is unavailable to the runtime and removes set_times from subsequent capability snapshots for that provider instance. EINVAL, EOPNOTSUPP and ENOTSUP do not establish global absence: they can reflect the target mount or entry, so they reject only the current operation and leave the provider capability advertised for other resources. Callers must handle UnsupportedOperationError even if the operation was initially advertised, because filesystem behavior may differ by mount or entry.

No changes are made to polling monitor behavior.
