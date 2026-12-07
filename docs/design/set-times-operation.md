# Design: Explicit timestamp mutation with set_times()

**Status:** Design proposal; no runtime API or provider mutation is implemented.  
**Scope:** Phase 8.7 — first metadata-mutation increment  
**Related:** docs/design/explicit-filesystem-management-operations.md, docs/security-mutation.md, docs/providers.md

## 1. Decision summary

Introduce a narrowly scoped set_times() operation for an existing modeled File or Directory, subject to provider capability and a strict no-follow guarantee.

The public operation requires both access and modification timestamps. It does not accept None, does not mean “now”, and does not create an entry. Creation time/birth time is not writable through this API.

A provider may advertise set_times only when it can:
- confine the operation to the configured provider root;
- bind the mutation to the exact non-symlink filesystem object validated for the modeled resource;
- avoid following a final symbolic link or any symbolic-link/reparse-point parent;
- distinguish a definite pre-mutation failure from an outcome that may have changed physical state.

If the active runtime/provider cannot prove those guarantees, set_times() must raise UnsupportedOperationError. A path-based fallback is forbidden.

## 2. Why both timestamps are mandatory

Python's os.utime() accepts an access/modification pair. Passing None for either field means “use the current time”; it does not mean “leave unchanged”.

A one-field update implemented by first reading the other timestamp and then writing both would introduce a read-modify-write race: another process could change the supposedly preserved timestamp between the observation and mutation. It would also make the result depend on timestamp precision and filesystem rounding.

Therefore the initial API is:

    resource.set_times(
        access_time: datetime,
        modification_time: datetime,
    ) -> None

Both arguments are required keyword-only parameters. A later partial-update API would need a native primitive that truly updates one field without reading and rewriting the other; it must not be emulated by this operation.

## 3. Input contract

- Accept only datetime.datetime instances.
- Reject naive datetimes and values whose utcoffset() is None.
- Normalize both values to UTC before provider dispatch.
- Reject None, booleans, numeric timestamps, strings and implicit “current time” sentinels.
- Convert to integer nanoseconds using integer arithmetic from the UTC epoch; do not use floating-point datetime.timestamp() * 1e9.
- Python datetime carries microsecond resolution. The API therefore promises no more than microsecond input precision. Filesystems may store less precision; a later profile() may report rounded values.
- Reject values outside the representable range of the provider's native timestamp interface before mutation. Native range errors must not be silently clamped.
- No implicit timestamp rounding policy is added beyond the provider's documented native representation.

The API does not expose creation/birth time, POSIX ctime/metadata-change time, or Windows creation time as writable fields.

## 4. Resource and model semantics

- Accept only existing modeled File and Directory instances.
- Reject SymbolicLink and all unsupported/special physical entry types.
- The modeled resource must be bound to the provider through the existing resource/provider resolution mechanism.
- The physical entry must exist when the operation begins. Missing entries raise FileNotFoundError; no file or directory is created.
- A modeled resource whose physical entry has been replaced by a symbolic link, reparse point, or incompatible entry type is rejected.
- The provider root is a valid Directory target. Its pinned root identity must be used; it must not be reconstructed from an unchecked path.
- The operation changes physical metadata only. It does not change the resource name, UID, parent, children, metadata dictionary or model hierarchy.
- No recursive or bulk timestamp operation is included.

## 5. Security and provider requirements

### 5.1 Confinement

All target resolution must remain below the configured provider root. Parent components must be traversed without following symbolic links or reparse points. A resource outside the bound model/provider tree is rejected before native mutation.

### 5.2 Exact-object and no-follow guarantee

A descriptor-relative pathname alone is not sufficient to claim that the final object cannot be replaced between validation and mutation. Likewise, calling a no-follow timestamp primitive only guarantees that a symbolic-link target is not followed; if an attacker replaces the final entry with a link immediately before the call, the link entry itself could receive the timestamp update.

The provider must therefore bind validation and mutation to the same physical object using a native handle/descriptor strategy that:
1. refuses symbolic links/reparse points when acquiring the target;
2. verifies the opened object's identity and expected type against the validated entry;
3. applies timestamps to that same opened object, not by re-resolving an unchecked path;
4. cannot mutate a replacement entry after a concurrent rename/replacement.

If the platform/runtime cannot meet all four requirements, it must not advertise set_times. A pre-check followed by path-based os.utime(), even with follow_symlinks=False, is not sufficient to claim exact-object race resistance.

This descriptor strategy does not make the provider an OS sandbox. As documented by the existing provider security model, the configured root and traversed directories must be protected against hostile concurrent renames. If an already-opened target or ancestor is moved outside the configured root concurrently, the descriptor continues to refer to that same object; this operation does not prevent that rename. The guarantee is that a final-name replacement cannot redirect the timestamp update to a different object, not that the provider can prevent an external actor from relocating an opened object.

### 5.3 Current platform assessment

- **GNU/Linux — selected implementation target, conditional on runtime capability:** Linux `utimensat(2)` supports `AT_EMPTY_PATH` (since Linux 5.8). With an empty pathname, the call operates on the object referenced by `dirfd`, which may be an `O_PATH` descriptor. This is the selected implementation strategy because it can avoid opening file contents and re-resolving the final path. Support is not inferred from `sys.platform`: each provider instance may advertise `set_times` only after verifying the required libc entry point/ABI, kernel support, descriptor flags, timestamp representation and actual filesystem behavior. Unsupported combinations must omit the capability and raise `UnsupportedOperationError`; they must not fall back to pathname mutation.
- **Android/Termux — explicitly excluded from the initial implementation:** although Android uses the Linux kernel, the tested Termux environment returned `EINVAL` for both conventional-descriptor and `O_PATH` calls with `AT_EMPTY_PATH`. A pathname call succeeded but violates the exact-object race-resistance requirement. Do not advertise the capability on Android/Termux unless a separate investigation demonstrates a descriptor-bound implementation that passes the same acceptance tests.
  - Resolve parent directories from the provider's pinned root descriptor using the existing no-follow descriptor traversal (`_open_parent_fd(..., search_only=True)`).
  - Open the final component relative to that parent with `O_PATH | O_NOFOLLOW | O_CLOEXEC`; for the provider root, duplicate the already-pinned root descriptor.
  - Use `fstat()` on that descriptor to reject symbolic links/reparse points, special entries and a type inconsistent with the modeled File/Directory.
  - Invoke libc `utimensat(fd, "", timespec_pair, AT_EMPTY_PATH)` on the same descriptor. Do not call `os.utime(fd)` for an `O_PATH` descriptor: Python's fd form maps to the descriptor-based timestamp API and is not the `AT_EMPTY_PATH` operation.
  - Keep the descriptor open until the native call completes. Concurrent rename/replacement of the directory entry cannot redirect the operation to a replacement object because the call targets the opened object.
  - This is a **candidate, not yet an implementation guarantee**. The runtime must verify the libc symbol/ABI, `AT_EMPTY_PATH` support, `O_PATH`, timestamp range and actual filesystem behavior. Linux kernels older than 5.8, Android libc/runtime combinations that cannot invoke the primitive, and filesystems that reject it must report unsupported operation; no path-based fallback.
  - **Termux/Android diagnostic (2026-12-07):** the initial six-test spike ran on Android after the platform gate was corrected. The symlink-descriptor rejection test passed; the five tests that invoke `utimensat(AT_EMPTY_PATH)` returned `EINVAL` (`Invalid argument`). A follow-up diagnostic compared three calls against the same owned temporary file: (1) `utimensat(AT_FDCWD, path, times, 0)` succeeded and the timestamps matched; (2) `utimensat(fd, "", times, AT_EMPTY_PATH)` using a conventional readable descriptor returned `EINVAL`; and (3) the same empty-path call using an `O_PATH` descriptor also returned `EINVAL`. This establishes that pathname-based timestamp mutation works on the tested device/filesystem, but neither descriptor-bound form has been demonstrated to work. The successful pathname call is **not** an acceptable fallback because it does not bind validation and mutation to the same opened object and therefore cannot satisfy the exact-object race-resistance contract. Do not advertise `set_times` capability on this Termux/Android environment. The diagnostic does not isolate whether `EINVAL` originates from the kernel interface, Bionic ABI/wrapper, or filesystem; do not attribute it more narrowly without further evidence.
  - The provider's current root descriptor is already pinned. The final-component open must still validate the descriptor's `fstat()` type; if the descriptor refers to a symbolic link, reject it before the timestamp call.
- **Windows:** The current provider uses path-based operations and does not expose a handle-based, root-confined timestamp mutation contract. Windows support remains unsupported until a separate handle-based design can guarantee reparse-point rejection, object identity and confined mutation.
- **Other platforms/filesystems:** Unsupported unless the provider explicitly implements and tests the full contract.

No provider may silently downgrade to a path-based operation when descriptor/handle guarantees are unavailable.

## 6. Provider capability and operation flow

- Add the operation name set_times to ProviderCapabilities.operations only for provider instances that satisfy the complete contract on the active runtime.
- The operation service must call require_provider_operation(provider, "set_times") and reject providers that do not declare or implement it.
- Provider input should be the resource plus normalized integer nanosecond values (or an equally precise immutable internal value); timezone conversion belongs at the public API boundary.
- The provider performs existence/type/identity validation and mutation. The operation layer must not resolve a physical path and mutate it independently.
- Capability declaration must be computed from actual runtime support and the selected implementation, not merely from sys.platform.
- The provider method must not open or read file contents. If a proposed implementation requires content-read permission, reject that approach rather than making metadata mutation depend on file readability.

## 7. Cache and failure semantics

A successful mutation invalidates the target resource's cached PhysicalProfile. It must not refresh the profile implicitly. The next explicit profile() call remains the only way to obtain a new snapshot.

For failures:
- A validation or unsupported-capability failure before native mutation leaves model state and cached profile unchanged.
- A native failure for which the provider can guarantee no mutation leaves the cache unchanged.
- If the provider cannot determine whether the native mutation occurred, it must invalidate the cached profile and raise an explicit error that marks the physical outcome as uncertain. It must not report ordinary definite failure while retaining stale cached metadata.
- No model hierarchy rollback is needed because the operation does not mutate the model.
- Do not claim transactional semantics beyond the native primitive's documented guarantee.

The implementation increment must define the concrete exception/result representation for an uncertain outcome before code is added. It must preserve the original native exception as its cause.

## 8. Acceptance tests

### Public API validation
- Both timestamps are required; omission of either is a TypeError.
- Naive datetimes and non-datetime values are rejected.
- Aware datetimes with positive/negative offsets normalize to the same UTC instant.
- Conversion uses integer arithmetic and does not lose microseconds through floating-point conversion.
- Out-of-range native timestamps are rejected without mutation.
- None and implicit-current-time behavior are not accepted.

### Provider behavior
- Existing regular File and Directory entries can be updated where the provider declares support.
- Missing entries, symbolic links, reparse points, special entries and wrong physical types are rejected.
- The provider root, nested directories and files are tested separately.
- Parent and final-component symlink substitution attempts cannot escape the provider root or mutate the link/its target.
- Concurrent rename/replacement tests prove the mutation applies only to the validated object or fails without modifying a replacement.
- Unsupported runtime/provider combinations raise UnsupportedOperationError; no path fallback occurs.
- File content is never opened/read, and the operation succeeds or fails independently of file-content readability where native metadata permissions allow.
- The resulting access/modification values are checked through a subsequent explicit profile(), allowing documented filesystem precision loss.

### Cache and failure behavior
- Successful mutation clears only the target's cached PhysicalProfile.
- Definite pre-mutation failure preserves the cached profile.
- Uncertain native outcome invalidates the cached profile and exposes uncertainty distinctly.
- No implicit profile refresh, model mutation, scan, traversal or monitor behavior is introduced.

### Regression and platform validation
- Existing create/delete/move/copy/profile/inspection/query/serialization behavior remains unchanged.
- Existing polling monitor implementation, lifecycle, polling interval, event model and public API remain unchanged.
- Linux CI must exercise the `O_PATH` + `utimensat(AT_EMPTY_PATH)` path, including files, nested directories, provider root, unreadable-but-owned files, symlink rejection and concurrent rename/replacement.
- Linux CI must assert capability absence when `AT_EMPTY_PATH`, the libc entry point or required descriptor flags are unavailable; verify there is no path-based fallback.
- Android/Termux must separately validate Bionic symbol/ABI availability, kernel support (including the pre-5.8 unsupported case where testable), and actual filesystem behavior on the user's device before advertising capability.
- Windows CI must assert capability absence until a separate handle-based implementation meets the same contract.
- Real Termux validation is required before advertising Linux/Termux support.

## 9. Non-goals

- No touch() alias.
- No single-field update or implicit “now” timestamp.
- No creation/birth-time mutation.
- No symlink timestamp mutation.
- No recursive/bulk timestamp changes.
- No content read/write/hash/stream APIs.
- No path-based fallback or weakened no-follow behavior.
- No polling monitor changes.
- No implementation authorization for permissions, ownership, ACLs, native attributes, or link creation.
