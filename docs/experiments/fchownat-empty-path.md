# Experiment: descriptor-bound fchownat with AT_EMPTY_PATH

**Status:** Native experiment; no production ownership API is implemented.  
**Scope:** Phase 8.7 — candidate primitive for `set_ownership(uid, gid)`.  
**Test module:** `tests/test_linux_fchownat_empty_path.py`.

## Objective

Verify that libc `fchownat(fd, "", uid, gid, AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW)` can change ownership through the exact object referenced by an `O_PATH | O_NOFOLLOW | O_CLOEXEC` descriptor, without reopening a final pathname or reading file contents.

This is an isolated native test. It does not import the package's production provider and does not implement or advertise a public capability.

## ABI and privilege model

The experiment passes Linux `uid_t` and `gid_t` values as 32-bit unsigned integers. The all-ones value (`2^32 - 1`) is reserved by the native API to mean "leave unchanged"; it is not a valid public identifier. The largest numeric value representable by the proposed public contract is therefore `2^32 - 2`.

Linux authorization is separate from syscall availability:

- Changing an owner requires effective `CAP_CHOWN`.
- An unprivileged file owner may change the group only to a group of which that owner is a member.
- Lack of privilege must remain an explicit per-call permission failure, not an unsupported-capability result.

The test suite detects effective `CAP_CHOWN` from `/proc/self/status`. Tests requiring that capability skip when it is absent. The baseline test re-applies the current group ID, which is permitted to the file owner and exercises the descriptor-bound call without requiring `CAP_CHOWN`.

## Descriptor strategy

1. Open the final file or directory with `O_PATH | O_NOFOLLOW | O_CLOEXEC`; include `O_DIRECTORY` for a directory.
2. Validate the opened object using `fstat()`.
3. Invoke libc `fchownat()` with an empty path and `AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW`.
4. Keep the descriptor open for the complete operation.

The tests cover regular files and directories, current-group updates, capability-gated UID and combined UID/GID changes, symlink identification before mutation, final-name replacement when privilege permits, and runtime diagnostics.

## Platform scope

GNU/Linux only. Android/Termux and Windows are excluded. The initial CI target is Ubuntu x86_64; no other architecture is claimed.

## Interpretation

A passing baseline establishes that the current Ubuntu CI runtime can invoke the descriptor-bound primitive for a permitted group operation. It does not establish authority to change arbitrary owners/groups. Privilege-gated skips are not evidence that privileged ownership changes passed.

No pathname fallback, `/proc/self/fd` indirection, `O_RDONLY` workaround, account-name lookup, recursive behavior, ACL editing, or production implementation is included.

## Validation

Results are recorded after the CI matrix and the maintainer's independent GNU/Linux/Termux validation. A skipped native test is not evidence of support.
