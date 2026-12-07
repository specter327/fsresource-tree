# Experiment: descriptor-bound `fchmodat2()`

**Status:** Native spike validated on Ubuntu x86_64; production implementation and regression coverage are included in dependent PR #57.
**Scope:** Native experiment and its results. The production implementation is in PR #57.
**Related:** `docs/design/posix-permissions-operation.md`, Phase 8.7.

## Objective

Establish whether the current GNU/Linux runtime can replace POSIX permission bits on the exact object held by an `O_PATH | O_NOFOLLOW` descriptor, using:

```c
fchmodat2(fd, "", mode, AT_EMPTY_PATH)
```

The test invokes `syscall(2)` through the process libc. The initial ABI allow-list is deliberately limited to `x86_64`, the architecture exercised by the current Ubuntu CI matrix; its Linux UAPI assigns syscall number 452. Other architectures, including `aarch64`, skip until separately verified in architecture-specific CI against their syscall table and calling convention. The test does not infer support from the kernel release string.

## Coverage

`tests/test_linux_fchmodat2_empty_path.py` covers:

- Descriptor-bound mode changes on regular files and directories.
- Mutation of a mode-000 file without opening its contents.
- `O_NOFOLLOW` descriptor identity for a symbolic link, leaving rejection to occur before any mutation call.
- Final-name replacement after descriptor acquisition, proving the detached original inode—not the replacement name—is modified.
- Runtime diagnostics: machine architecture, kernel release, libc identification and syscall number.

The native test skips when the architecture ABI is not allow-listed, `syscall(2)` is unavailable, or the runtime/kernel/filesystem rejects the required primitive. It does not fall back to `chmod(path)`, `fchmod()`, `/proc/self/fd`, or any other weaker mechanism.

## Decision gate

The implementation gate was satisfied for x86_64 by the following results:

1. Linux CI executed the native tests successfully on Ubuntu x86_64 / Python 3.11–3.13.
2. The user-run Termux validation confirmed the Android exclusion (6 skipped); it does not establish GNU/Linux device support.
3. The complete existing Termux test suite remained green (282 passed, 30 skipped).
4. The syscall allow-list remains x86_64-only; other architectures are excluded.

Android/Termux and Windows remain excluded. A skipped native test is not evidence of support.

## Termux validation (user-run)

On Android/Termux, the focused module reported **6 skipped**. This is the expected platform exclusion and does not exercise the syscall.

The earlier experiment-branch full suite reported **282 passed, 30 skipped, 27 pytest cleanup warnings**, with no test failures. The latest dependent implementation PR #57 was separately validated by the user: the focused `tests/test_set_permissions.py` reported **20 skipped** (expected on Android), and the full suite reported **282 passed, 63 skipped, 0 failed**, with 27 pytest cleanup warnings (`OSError: [Errno 39] Directory not empty`) in temporary directories used by readable-file-through-search tests. The cleanup warnings remain unexplained and are not counted as test failures.

GNU/Linux native validation completed successfully in GitHub Actions run #557 on Ubuntu x86_64 / Python 3.11–3.13. The dependent production implementation in PR #57 also passed its own Ubuntu/Windows CI matrix; this does not replace independent user-run GNU/Linux validation.


## GNU/Linux CI validation

GitHub Actions run **#557** executed the native experiment on `ubuntu-latest` / `x86_64` with Python 3.11, 3.12 and 3.13:

| Runtime | Result |
|---|---:|
| Ubuntu / Python 3.11 | 303 passed, 9 skipped |
| Ubuntu / Python 3.12 | 303 passed, 9 skipped |
| Ubuntu / Python 3.13 | 303 passed, 9 skipped |

All three Linux jobs completed successfully. The six tests in this experiment are included in the passing count (the suite total is six higher than the pre-experiment baseline); they did not skip on these runners. This establishes that the syscall path works on the CI Ubuntu `x86_64` runtime, including descriptor-bound file and directory mode changes and the final-name replacement test.

Windows jobs also completed successfully; this experiment is explicitly skipped there. Android/Termux validation remains as recorded above.


## Production implementation

PR #57 implements set_permissions() on top of the validated fchmodat2(fd, empty-path, mode, AT_EMPTY_PATH) primitive. It uses the provider's pinned root descriptor, no-follow parent traversal, an O_PATH | O_NOFOLLOW final descriptor, fstat() type validation, mount-scoped unsupported tracking, and cache invalidation after a native mutation attempt. It does not use path-based fallback.
