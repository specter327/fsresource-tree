# Experiment: descriptor-bound `fchmodat2()`

**Status:** Native spike passes Ubuntu x86_64 CI; independent user-run GNU/Linux validation remains pending.
**Scope:** Tests only. No public API, provider method, capability or production behavior is changed.
**Related:** `docs/design/posix-permission-update.md`, Phase 8.7.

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

## Result and implementation boundary

The native acceptance tests passed on Ubuntu `x86_64` CI for Python 3.11, 3.12 and 3.13 (run #557). The implementation uses this validated ABI only: 64-bit process ABI, x86_64 syscall number 452, `fchmodat2` with `AT_EMPTY_PATH`, and no weaker fallback. Other architectures remain excluded until separately verified.

The production implementation is tracked separately in PR #60. Independent user-run GNU/Linux validation remains outstanding; the Termux run below validates only the explicit unsupported-platform gate. Android/Termux and Windows remain excluded. A skipped native test is not evidence of support.

## Termux validation (user-run)

On Android/Termux, the focused module reported **6 skipped**. This is the expected platform exclusion and does not exercise the syscall.

The full suite reported **282 passed, 30 skipped, 27 pytest cleanup warnings**, with no test failures. The warnings were `OSError: [Errno 39] Directory not empty` during pytest temporary-directory cleanup under Termux. They are recorded as environmental cleanup warnings; this result does not establish their root cause.

Ubuntu x86_64 native CI validation completed successfully (run #557). A separate user-run GNU/Linux validation has not been supplied; Termux/Android is intentionally excluded and its skipped tests do not count as native validation.


## GNU/Linux CI validation

GitHub Actions run **#557** executed the native experiment on `ubuntu-latest` / `x86_64` with Python 3.11, 3.12 and 3.13:

| Runtime | Result |
|---|---:|
| Ubuntu / Python 3.11 | 303 passed, 9 skipped |
| Ubuntu / Python 3.12 | 303 passed, 9 skipped |
| Ubuntu / Python 3.13 | 303 passed, 9 skipped |

All three Linux jobs completed successfully. The six tests in this experiment are included in the passing count (the suite total is six higher than the pre-experiment baseline); they did not skip on these runners. This establishes that the syscall path works on the CI Ubuntu `x86_64` runtime, including descriptor-bound file and directory mode changes and the final-name replacement test.

Windows jobs also completed successfully; this experiment is explicitly skipped there. Android/Termux validation remains as recorded above.
