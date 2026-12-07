# GNU/Linux descriptor-bound set_ownership

## Public API

- `File.set_ownership(uid, gid)`
- `Directory.set_ownership(uid, gid)`
- `fsresourcetree.set_ownership(resource, uid, gid, provider=...)`

Both IDs are numeric Linux UID/GID values. Each may be `None` to preserve that component; at least one must be specified. Booleans, strings, floats, negative values, and values greater than `4294967294` are rejected. The all-ones 32-bit value is reserved by the native ABI as the unchanged sentinel and is not accepted as a public ID. User and group names are never resolved.

The operation changes one existing modeled regular file or directory. It is not recursive, does not follow symbolic links, and does not mutate special entries or missing resources.

## Native implementation and platform scope

The initial implementation is limited to GNU/Linux x86_64 with a 64-bit process ABI, a descriptor-relative provider root, `O_PATH`, and libc `fchownat`. It uses `fchownat(fd, "", uid, gid, AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW)` against the exact `O_PATH | O_NOFOLLOW | O_CLOEXEC` descriptor validated with `fstat()`. Directory resources also require `O_DIRECTORY`.

There is no fallback to pathname-based `chown()`/`lchown()`, a non-empty `fchownat()` path, `/proc/self/fd`, or reopening the target. Android/Termux, Windows, macOS, other architectures, and 32-bit processes do not advertise this capability.

## Privileges and native side effects

Capability advertisement means the primitive is available; it does not grant permission to change ownership.

- Changing the owning UID requires effective `CAP_CHOWN`.
- Without `CAP_CHOWN`, a file owner may change the group only to a group of which that owner is a member.
- `EPERM` and `EACCES` remain explicit per-call permission failures.
- A successful ownership change may clear set-user-ID/set-group-ID mode bits and remove file capabilities. The operation does not restore them.
- This is not a POSIX ACL editing or preservation API.

## Error and cache behavior

- `ENOSYS`: disables the provider-wide capability.
- `EOPNOTSUPP` / `ENOTSUP`: rejection is cached only for the exact mount when a reliable mount ID is available.
- `EINVAL`: ambiguous; it is not negative-cached.
- `EPERM`, `EACCES`, `EROFS`, missing entries, and type mismatches remain explicit failures.

The resource's cached `PhysicalProfile` is invalidated after every native mutation attempt, including failed attempts. It is never refreshed implicitly.

## Validation

The isolated native experiment is documented in `docs/experiments/fchownat-empty-path.md`. The implementation tests exercise the provider capability, file and directory group updates, validation, no-follow behavior, final-name replacement when `CAP_CHOWN` is available, mount-scoped rejection, runtime-level `ENOSYS`, permission failures, and cache invalidation.

GitHub Actions run [#602](https://github.com/specter327/fsresource-tree/actions/runs/47796227502) completed all seven jobs successfully:

| Platform | Runtime | Result |
|---|---|---:|
| Ubuntu x86_64 | Python 3.11 | 360 passed, 15 skipped |
| Ubuntu x86_64 | Python 3.12 | 360 passed, 15 skipped |
| Ubuntu x86_64 | Python 3.13 | 360 passed, 15 skipped |
| Windows | Python 3.11 | 262 passed, 113 skipped |
| Windows | Python 3.12 | 262 passed, 112 skipped |
| Windows | Python 3.13 | 262 passed, 112 skipped |

The privileged Ubuntu job in the same run verified effective `CAP_CHOWN` and executed the three privileged cases (UID-only, combined UID/GID, and final-name replacement): **3 passed**. The regular Ubuntu matrix also passed the unprivileged current-group update. The Termux test simulates the `TERMUX_VERSION` marker on Linux and verifies capability exclusion; real-device Termux execution remains a separate validation step.
