# Provider selection and extension

## Current contract

Operation services depend on `FilesystemProviderProtocol`, a runtime-checkable structural protocol. It deliberately requires only a `capabilities` property. An implementation may support a subset of operations; each service validates the requested operation against both the declared capability and its callable method. Unsupported requests raise `UnsupportedOperationError`.

`ProviderCapabilities` is immutable and describes the configured instance:

- `platform`: runtime identifier (`linux`, `termux`, `win32`, or another explicitly implemented identifier).
- `filesystem`: known filesystem format, or `None` when it cannot be identified reliably.
- `path_anchoring`: a `PathAnchoring` enum identifying the configured path-resolution mechanism: `DESCRIPTOR_RELATIVE` for operations anchored to the pinned root/directory descriptors, or `VALIDATED_PATH` for operations using provider-validated paths. This describes the mechanism, not a blanket race-resistance guarantee.
- `operations`: supported physical operation names.
- `metadata_fields`: per-entry metadata fields actually exposed by the provider.
- `filesystem_fields`: volume-level fields actually exposed by the provider. This capability group is independent of per-entry metadata.
- `operation_guarantees`: immutable records keyed by exact provider operation names. Each record states its path-anchoring mechanism and only the final-entry, identity, atomicity and partial-effect dimensions that the provider can substantiate. The mapping is immutable and must contain exactly the operation names advertised in `operations`; missing and unsupported keys are rejected.

Operation guarantee records use the public enums `FinalEntryHandling`, `ObjectIdentity`, `NamespaceAtomicity` and `PartialEffects`, grouped in `OperationGuarantees`. The provider must declare the record for the exact operation it describes; guarantees are not inherited from another operation or inferred from the platform. A missing optional dimension means no claim is made. In particular, `PINNED_FOR_MUTATION` is distinct from `PATH_LOOKUP_ONLY`, and `SINGLE_NAMESPACE_TRANSITION` does not make a multi-step public operation transactional. Every provider, including structural third-party providers, must report one record for each advertised operation; a provider may advertise only a subset of operations. Non-mutating operations leave inapplicable dimensions unspecified.

Operating-system identity and filesystem format are separate. The loader does not infer ext4, NTFS, FAT or another format from the operating system.

## Runtime selection

`ProviderLoader.load(root, resource_root=directory)` detects the runtime and selects one of the registered providers:

| Runtime | Provider | Current backend |
|---|---|---|
| GNU/Linux | `LinuxProvider` | Shared POSIX descriptor-relative implementation |
| Termux | `TermuxProvider` | Shared POSIX implementation, reported as Termux |
| Windows | `WindowsProvider` | Shared Windows path-based implementation |

The provider classes are explicit guarded specializations, not claims that all three backends are already independently implemented. They reuse the existing `FilesystemProvider` code to avoid premature duplication. A future platform-specific implementation should be introduced when it needs materially different operations, guarantees, metadata or native APIs.

Unsupported runtime identifiers raise `UnsupportedPlatformError`. There is no silent fallback to another platform implementation. `ProviderLoader.provider_class(platform)` can inspect the class registered for a known identifier; its explicit argument does not force `load()` to impersonate a different runtime. `ProviderLoader.load()` always detects the actual runtime.

Top-level `resource_from_path(existing_directory)` delegates provider selection to the loader. Manually constructed roots can opt into the same behavior:

```python
from fsresourcetree import Directory, ProviderLoader

root = Directory("workspace")
provider = ProviderLoader.load("/srv/workspace", resource_root=root)

# Descendant resources resolve the provider through their root.
# Stop all monitors before closing the provider.
root.close_provider()
```

## Physical metadata profile

`PhysicalProfile` is an immutable point-in-time snapshot. In addition to logical `size`, the POSIX provider reports the following fields when the runtime exposes the corresponding stat attributes:

| Field | Meaning |
|---|---|
| `allocated_size` | `st_blocks * 512` bytes; physical allocation accounting, which may differ from logical size |
| `metadata_change_time` | UTC timestamp from `st_ctime`; metadata/status change time, not creation time |
| `preferred_io_block_size` | `st_blksize`; an I/O hint, not the filesystem allocation unit |

Each field is advertised independently in `ProviderCapabilities.metadata_fields` only when the POSIX stat result supports it. Unsupported values are `None`; zero remains a valid value. The current Windows provider does not synthesize these POSIX fields. Its existing native creation-time mapping is unchanged.

Profiling remains metadata-only, does not open file contents, and retains the existing explicit cache-update behavior. All values are advisory observations at the recorded timestamp.

## Filesystem volume profile

`Directory.filesystem_profile()` returns an immutable `FilesystemProfile` for the filesystem containing that directory. It is separate from `PhysicalProfile`, which describes one entry.

GNU/Linux and Termux obtain volume statistics through `fstatvfs()` on a directory descriptor opened through the provider's confined, no-follow traversal. Capacity and free-space byte counts use `f_frsize`; preferred I/O block size is reported separately from `f_bsize`. Free blocks and blocks available to an unprivileged process remain distinct.

Windows uses `shutil.disk_usage()` on the provider-validated directory path and reports only total capacity and free bytes. It does not fabricate POSIX block counts or a distinct available-space value.

`ProviderCapabilities.filesystem_fields` independently advertises supported volume fields. Filesystem format and mount point remain unavailable until a reliable native discovery contract is implemented. Values are point-in-time observations, not reservations or guarantees.

## Filesystem and volume profile

A bound `Directory` exposes `filesystem_profile()`, returning an immutable `FilesystemProfile` for the filesystem containing that exact directory. It is distinct from `PhysicalProfile`, which describes one entry.

| Field | Meaning |
|---|---|
| `capacity_bytes` | Total filesystem capacity |
| `free_bytes` | Bytes reported free by the filesystem |
| `available_bytes` | Bytes available to an unprivileged process when separately exposed |
| `total_blocks`, `free_blocks`, `available_blocks` | Native filesystem block counts |
| `fragment_size_bytes` | Fragment size used to convert native block counts to bytes |
| `preferred_io_block_size_bytes` | Preferred I/O size; not an allocation-unit claim |
| `device_id` | Device identity for the queried directory where available |
| `filesystem_type`, `mount_point` | Reserved for a future reliable native discovery implementation; currently `None` |

GNU/Linux and Termux use `fstatvfs()` on a directory descriptor opened through the provider's confined, no-follow traversal. Byte counts use `f_frsize`; `f_bsize` is kept separate as an I/O hint. This queries the filesystem containing the requested directory, including a nested mount point, and does not fall back to an absolute-path query.

Windows uses the provider's validated directory path and `shutil.disk_usage()`. Only total capacity, free bytes and device identity are reported; POSIX block metadata and a separate unprivileged-available value are not fabricated.

Volume fields are advertised independently in `ProviderCapabilities.filesystem_fields`. Unsupported values remain `None`; zero remains a valid observation. Statistics are point-in-time and do not reserve capacity or guarantee a later write.

## Extension rules

1. Keep generic model operations, traversal, search and reconciliation outside providers.
2. Keep the provider contract structural and capability-driven; do not require unrelated methods.
3. Add a new platform class only when its runtime or native behavior warrants one.
4. Reuse shared implementation for genuinely common semantics; override only the platform-specific behavior.
5. Report unsupported operations and metadata explicitly. Never emulate them with weaker guarantees without declaring the difference.
6. Do not infer filesystem format from `sys.platform`.
7. Preserve the configured root boundary, no-follow behavior and documented limits of each path-anchoring mechanism. Descriptor-relative operations do not prevent hostile concurrent renames of traversed directories.
8. Add platform-specific tests and CI coverage before claiming a new compatibility target.

## Current limitations

- Linux, Termux and Windows have explicit provider class identities and loader selection.
- Linux and Termux currently share POSIX descriptor-relative operations; Termux is distinguished by runtime detection and capability reporting.
- Windows currently reports `PathAnchoring.VALIDATED_PATH` and uses the shared path-based implementation with its documented TOCTOU limitations. GNU/Linux and Termux report `PathAnchoring.DESCRIPTOR_RELATIVE` when the runtime supports the pinned-descriptor backend; otherwise they report `VALIDATED_PATH`.
- Native OS change-notification backends, macOS support and independent per-platform backends are not implemented.
- The loader is runtime selection, not filesystem-format detection or a security sandbox.


### Linux and Termux mount identification

On runtimes where procfs exposes the required metadata, the provider correlates the queried directory descriptor's `mnt_id` from `/proc/self/fdinfo/<fd>` with the exact mount ID in `/proc/self/mountinfo`. It reports the kernel filesystem-type token and the mount point in the current process mount namespace. This is descriptor-correlated and distinguishes bind mounts that share a device.

The discovery fields are optional: inaccessible procfs, malformed or ambiguous records, detached mounts and mount-table races leave `filesystem_type` and `mount_point` as `None` without suppressing the successful descriptor-relative `fstatvfs()` statistics. Their capability names are advertised only when the provider can resolve the configured root descriptor at capability inspection time. Windows does not advertise or implement these fields.


## POSIX hard-link identity observations

On GNU/Linux and Termux, the provider advertises the `file_identity` operation only when descriptor-relative POSIX stat is available. It observes a regular file's `(st_dev, st_ino)` pair through the configured root using no-follow, descriptor-relative lookup. Known entries can be inspected through search-only parent directories; directory-listing permission is not required. It does not open or read file contents. Windows does not advertise this operation.

The public `hard_link_groups(resources, provider=...)` query accepts an explicit iterable of already materialized `File` resources and returns only groups containing at least two supplied resources with matching identities. It rejects duplicate resource objects and non-File values, propagates missing-entry errors, preserves `IsADirectoryError` for directories, and raises `UnsupportedOperationError` for other non-regular entries such as FIFOs. It does not search the volume, discover unmodeled names, or interpret `st_nlink` as a count of names found by the model.

Each query obtains fresh observations. The identity pair and returned groups are point-in-time, provider-scoped observations; they are not durable resource identifiers, are not persisted, and may become stale after filesystem mutation. Separate hard-link names remain separate `File` resources with independent UIDs and parent relationships.
