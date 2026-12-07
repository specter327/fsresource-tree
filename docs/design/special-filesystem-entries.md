# Design: Special filesystem entries and physical identity

**Status:** POSIX hard-link identity and observed grouping, Linux/Termux mount-boundary observations, and Windows reparse-tag scan classification implemented and validated (PR #37); other resource extensions remain design-only  
**Scope:** Phase 8.3 of docs/TODO.md  
**Compatibility target:** GNU/Linux, Termux and Windows  
**Out of scope:** Content I/O, following links, polling changes, implicit filesystem mutation

## 1. Problem statement

The current model represents regular files, directories and symbolic links. The scanner intentionally skips other filesystem entry types. This is safe, but it leaves several distinct filesystem concepts unrepresented:

- Multiple directory entries can be hard links to one physical file object.
- A directory can be the root of a mounted filesystem.
- FIFOs, sockets and device nodes are neither regular files nor directories.
- Windows reparse points include more than symbolic links; junctions and volume mount points must not be misclassified as ordinary symbolic links.

These concepts must not be collapsed into a single generic "file" or "directory" classification. They also must not be represented by sharing one mutable resource object across multiple parents.

## 2. Core model distinction

The model must distinguish:

1. **Directory entry:** one name at one parent location in the filesystem namespace.
2. **Physical object:** the underlying filesystem object that one or more directory entries may reference.
3. **Relationship:** an observed association between directory entries and/or physical objects, such as hard-link identity or a mount boundary.

File and Directory continue to represent individual directory entries in the logical hierarchy. Two hard-link names therefore remain two distinct File resources with distinct UIDs and parents. They must not share one File instance or be represented as one child with multiple names.

A physical identity is an observation, not a durable resource UID. It may change after replacement, deletion/recreation, remounting, or provider/platform-specific identity reuse.

## 3. Hard-link identity

### 3.1 POSIX identity

On POSIX, (st_dev, st_ino) is the candidate identity key for grouping regular-file entries observed on the same provider/runtime. The pair is meaningful only within the filesystem namespace and observation context in which it was obtained. It is not globally unique, permanent, or suitable as a serialized resource UID.

st_nlink is the native link count. It indicates how many hard links the filesystem reports for the object, but it does not reveal their names and does not prove that every link is inside the scanned subtree.

The current PhysicalProfile.device_id, inode and link_count observations provide the raw inputs. Their presence alone does not imply that the package has discovered or materialized all links.

### 3.2 Windows identity

Do not infer hard-link identity from path strings, file size, timestamps, or other metadata. Windows support requires a documented native file identity obtained from a validated handle, with explicit volume scoping and handle lifetime semantics. Until that contract and implementation exist, Windows must not advertise hard-link grouping.

### 3.3 Relationship semantics

A future hard-link query may group only the File resources currently materialized and whose provider observations have matching supported physical identity. The result must be explicitly partial: it describes the model's observed entries, not every link on the volume.

Do not create a HardLink subclass for each alias. A hard link is another directory entry for the same regular-file object, not a distinct filesystem object type. Do not add a global hard-link registry or persistent identity index until invalidation, replacement, move, copy, serialization and stale-observation behavior are specified.

## 4. Mount-point semantics

A mount point is a directory entry at a filesystem mount boundary. It remains directory-like and may contain children; it is not a symbolic link and must not be followed as a link target.

Linux/Termux can identify a queried directory's mount using the descriptor-anchored mount-ID mechanism implemented for Phase 8.2. A future scan integration must compare the child directory's mount identity with its parent's identity, not infer mount boundaries from path prefixes or device IDs.

The mount identity and mount-point path are namespace-scoped, point-in-time observations. Procfs restrictions and mount topology races make this metadata optional. Failure to identify a mount must not break ordinary directory discovery.

Windows volume mount points and junctions are reparse-point variants. Python exposes their native reparse tag through the no-follow `stat_result.st_reparse_tag` field; scanner classification is implemented and validated in PR #37. Treating every reparse point as a symbolic link is incorrect. The `IO_REPARSE_TAG_MOUNT_POINT` tag does not distinguish junctions from volume mount points.

This design does not change the current scanner's traversal behavior. Any future option to stop, cross, or reject mount boundaries must be explicit and must preserve current behavior by default unless a separately reviewed compatibility change approves otherwise.

## 5. Special terminal entries

Named pipes/FIFOs, Unix-domain sockets, character devices and block devices are distinct entry types. They must never be opened as part of discovery or profiling: opening a FIFO can block, and opening device nodes can have external effects.

If these entries are represented in a later increment, they must be terminal model resources with type-specific immutable metadata only. They must not inherit regular-file content or copy semantics. Their creation and mutation operations remain unsupported unless a separate provider contract explicitly defines safe behavior.

The default scan behavior remains to skip unsupported special entries and report them in ScanResult.skipped. An explicit accept policy, if added, must be separately designed and must not weaken no-follow or provider-root confinement.

## 6. Reparse points and symbolic links

The existing SymbolicLink remains a terminal representation of an actual symbolic link and preserves its target without resolving it.

A Windows reparse point must not automatically become SymbolicLink. The provider must identify its native tag before selecting a resource representation. Unknown or unsupported reparse tags remain skipped or produce an explicit policy error; they are never silently coerced to File, Directory or SymbolicLink.

No descendant link-following behavior is introduced by this design.

## 7. Proposed implementation sequence

Keep the work incremental; each item requires its own tests and review:

1. **Hard-link observation contract — implemented:** `PhysicalFileIdentity` represents a provider-scoped POSIX `(st_dev, st_ino)` observation. `hard_link_groups(resources, provider=...)` groups only the supplied, already materialized `File` resources. The provider uses descriptor-relative no-follow stat; Windows does not advertise `file_identity`. Each call obtains fresh observations; no persistent index or volume-wide inventory is maintained.
2. **Mount-point scan classification:** use descriptor-anchored mount IDs on Linux/Termux to mark mount-boundary directories without changing default traversal. Define Windows reparse-tag handling separately.
3. **Special terminal entries:** add only the individual FIFO/socket/device representations that have a clear use case and safe metadata contract. Keep all such entries non-openable and non-copyable by default.
4. **Windows reparse-point taxonomy — implemented:** classify from Python's no-follow `st_reparse_tag`; only the symbolic-link tag uses `symlink_policy`, while mount-point and unknown tags remain skipped. Windows integration tests and the full CI matrix pass.

Do not combine all four increments into one implementation or capability flag.

## 8. Acceptance criteria

- Two POSIX hard-link names materialize as distinct File resources with distinct UIDs and parent relationships.
- Their supported physical identity observations match, while unrelated files do not group.
- A hard-link query never claims that the scan found every link; native st_nlink remains a count, not a discovered-name count.
- Replacing or recreating one pathname is reflected by the next query because identities are re-observed; returned groups remain point-in-time snapshots and can become stale immediately after return.
- Unsupported platforms do not fabricate identity or advertise the capability.
- Mount-point detection uses pinned descriptors and mount IDs; it does not use path-prefix or st_dev inference.
- Mount-point discovery failure remains optional and does not suppress successful ordinary directory scans.
- FIFOs and device nodes are never opened during scan/profile.
- Unknown Windows reparse tags are not classified as symbolic links.
- Serialization, hierarchy invariants, scan additive semantics, provider confinement and existing polling behavior remain unchanged unless a separate design explicitly approves a change.

## 9. Non-negotiable constraints

- No physical file-content read/write/append/overwrite/stream/hash APIs.
- No implicit filesystem mutation during construction, scanning, traversal, search or serialization.
- No following descendant symbolic links, junctions or mount points.
- No weakening of provider root confinement or no-follow behavior.
- No polling redesign or polling behavior changes.
- No fabricated cross-platform identity or metadata.
