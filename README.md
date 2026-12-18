# fsresourcetree

**Filesystem specialization for [resourcetree](https://github.com/specter327/resourcetree).**

`fsresourcetree` maps filesystem concepts to the generic resource model. It does not redefine the foundational hierarchy and is not limited to an in-memory-only filesystem model.

## Model layers

```text
resourcetree
├── Resource
│   ├── Asset
│   └── Container
└── ResourceTree

fsresourcetree
├── File(Asset)
├── Directory(Container)
└── FSResourceTree(ResourceTree)
```

- `resourcetree` owns identity, metadata, parent/children relationships, generic traversal, indexing, composition and generic dict/JSON/XML serialization.
- `fsresourcetree` defines filesystem-specific `File`, `Directory` and `FSResourceTree` types, filesystem operations, and their specialized serialization.
- The resource hierarchy represents filesystem entries and can be used to operate on the corresponding physical filesystem.

## Virtual and physical state

The model and the real filesystem are separate sources of truth. A File or Directory may exist virtually without existing physically; a physical entry may exist without being materialized in the model. Properties such as `size`, timestamps, permissions and `exists` are physical observations that can change independently of the in-memory object.

`File.profile()` and `Directory.profile()` query provider-backed metadata and return an immutable `PhysicalProfile` snapshot. On eligible GNU/Linux providers, `File.set_times()` and `Directory.set_times()` update both access and modification timestamps through a descriptor-bound native operation. On validated GNU/Linux x86_64 providers, `File.set_permissions()` and `Directory.set_permissions()` replace the POSIX rwx permission bits through descriptor-bound `fchmodat2(AT_EMPTY_PATH)`. Android/Termux and Windows do not advertise either mutation capability. On validated GNU/Linux x86_64 providers, `File.set_ownership()` and `Directory.set_ownership()` update numeric UID/GID values through descriptor-bound `fchownat(AT_EMPTY_PATH)`; ownership changes may clear setuid/setgid bits and file capabilities. Android/Termux and Windows do not advertise these mutation capabilities. The default call does not mutate the resource; pass `update_cache=True` to store the snapshot as `resource.physical_profile`. A missing entry is represented by `exists=False`; permission and I/O failures remain exceptions. Every snapshot records its UTC observation time. A cached observation is never a guarantee that the physical entry has not changed since it was queried.

## Filesystem volume profile

A bound `Directory` can query the volume containing it with `directory.filesystem_profile()`. This returns an immutable `FilesystemProfile`, separate from the per-entry `PhysicalProfile`.

GNU/Linux and Termux use descriptor-anchored `fstatvfs()` statistics. Windows reports total capacity and free bytes through the validated directory path. Unsupported volume fields remain `None` and are listed independently in `ProviderCapabilities.filesystem_fields`. Filesystem format and mount point are not inferred. Volume statistics are point-in-time observations, not capacity reservations.

## Effective access checks

```python
from fsresourcetree import Directory, File, FilesystemProvider, readable, writable, executable

root = Directory("workspace")
report = File("report.txt", parent=root)

with FilesystemProvider("/srv/workspace", resource_root=root) as provider:
    can_read = report.readable()
    can_write = report.writable()
    can_execute = report.executable()

    # Module-level functions remain available for explicit dependency injection.
    assert readable(report, provider=provider) == can_read
```

The methods are available on both `File` and `Directory`; `is_readable()`, `is_writable()` and `is_executable()` are equivalent aliases. For directories, execute access means search/traversal permission. Checks use the current process identity. POSIX uses effective UID/GID checks where Python exposes them; Windows follows native `os.access()` semantics and is not a complete NTFS ACL evaluator. Arbitrary users/groups cannot be impersonated. A missing entry returns `False`; symbolic links/reparse points, invalid resource types and other I/O failures remain errors. Results are point-in-time observations, not authorization guarantees for later operations; the attempted operation remains authoritative. On POSIX, search-only directory descriptors (`O_PATH`/`O_SEARCH` where available) allow checks through known parent directories without requiring read permission on those directories. When the provider is descriptor-pinned but the runtime cannot perform descriptor-relative `os.access()` checks, it raises `UnsupportedOperationError` rather than falling back to a path-based check outside that descriptor boundary.

## Filesystem-specific JSON representation

The filesystem package provides a versioned JSON export that is separate from the generic `resourcetree` serializer. It represents one already-modeled subtree containing `Directory`, `File`, `SymbolicLink` and, when present, POSIX `SpecialEntry` resources:

```python
from fsresourcetree import (
    filesystem_to_dict,
    filesystem_to_json,
    resource_from_path,
)

root = resource_from_path("/srv/workspace")
document = filesystem_to_dict(root, max_depth=4)
json_text = filesystem_to_json(
    root,
    include_physical_profile=True,
    max_depth=4,
)
```

The document uses the schema identifier `fsresourcetree.filesystem-resource-tree`. Trees containing only `Directory`, `File` and `SymbolicLink` retain schema version `1`; a tree containing one or more `SpecialEntry` resources uses schema version `2`. Version 2 preserves the version-1 records and adds the special-entry kind plus device major/minor values for character and block devices. See [POSIX special filesystem entries](docs/special-entry.md). Both versions preserve resource UIDs, modeled names, child order, file extensions and symbolic-link targets. A depth limit marks directories whose modeled children were omitted; it does not imply that a physical scan was complete.

Cached `PhysicalProfile` snapshots are excluded by default. Set `include_physical_profile=True` to include existing snapshots without refreshing them. These values remain timestamped, point-in-time observations, not live filesystem state. Arbitrary resource metadata and `FilesystemProfile` are not part of either schema version.

Both functions are model-only: they do not resolve providers, scan directories, refresh caches, follow symbolic links, read file contents or mutate the model. `filesystem_to_json()` returns text; writing it to a file is the caller's responsibility. The versioned filesystem JSON envelope is export-only and intentionally defines no importer. Generic model dictionary reconstruction is a separate API and supports the modeled resource types, including `SpecialEntry`.

## Scope and non-goals

**`fsresourcetree` does not expose file-content reading or writing APIs.** Filesystem-level `copy()` remains in scope as an opaque provider operation: callers request a copy but never receive or manipulate the transferred bytes.

Filesystem manipulation is within the package's scope. Permitted operation categories include:

- Creating and deleting files and directories.
- Copying, moving and renaming files and directories.
- Checking whether paths and filesystem entries exist.
- Inspecting filesystem metadata, such as type, size, timestamps, permissions and ownership, where supported by the platform.
- Listing directory contents and materializing filesystem entries as `File` and `Directory` resources.
- Other filesystem-management operations that do not read or write file contents.

This defines the package boundary; it does **not** claim that every permitted operation is already implemented. The public physical-operation API includes `create()`, `exists()`, `delete()`, `copy()`, `move()`, `rename()`, GNU/Linux-only `set_times()`, and GNU/Linux x86_64-only `set_permissions()` and `set_ownership()` (including modeled recursive deletion and explicit `purge()`). These are available as provider-resolved resource instance methods where applicable and as module-level operations for explicit provider injection. Logical `path()`, `walk()`, `find()` and `query_resources()` operate on the in-memory model. Path materialization is provided by `validate_path()` and `resource_from_path()`. Physical discovery is available through `Directory.scan()` or the lower-level `operations.scan(directory, provider=...)`. Read-only inspection is available through `resource.inspect()` / `inspect_resource()`; metadata profiling is available through `resource.profile()` or the lower-level `profile(resource, provider=...)`.

The content boundary excludes APIs for reading, writing, appending, overwriting, streaming or hashing file contents. An opaque filesystem copy operation is a separate management operation explicitly permitted by the project: it transfers an entry without exposing its bytes to the caller or adding content-access methods to the resource model. Metadata profiling uses stat-style metadata only. Timestamp mutation is documented in [the set_times implementation contract](docs/set-times.md); POSIX permission mutation is documented in [the set_permissions contract](docs/set-permissions.md).

The generic `Asset.data` field inherited by `File` is an in-memory model payload only. It is not connected to physical file contents. Applications that need physical content I/O must do so independently, using Python's standard `open()` function and its file objects / I/O wrappers (`IOWrapper`). Those workflows are outside the responsibility of `fsresourcetree`.

## Providers and supported platforms

Filesystem-specific behavior belongs to providers rather than a forced uniform abstraction. Operation services consume the structural `FilesystemProviderProtocol`, whose minimal contract is an immutable `ProviderCapabilities` declaration. Each operation is checked independently against the provider's declared capabilities and callable method; unsupported requests raise `UnsupportedOperationError`. Providers need not implement unrelated operations. Capabilities report runtime platform, known filesystem format, the typed path-anchoring mechanism (`descriptor_relative` or `validated_path`), supported operations and metadata fields. Descriptor-relative anchoring is not a claim of immunity to hostile concurrent renames.

The runtime selector is `ProviderLoader`. It detects GNU/Linux, Termux or Windows and instantiates `LinuxProvider`, `TermuxProvider` or `WindowsProvider`; unsupported runtimes raise `UnsupportedPlatformError`. The platform classes currently share the audited `FilesystemProvider` implementation and apply explicit runtime guards. This avoids duplicating common filesystem behavior before a real platform-specific semantic difference requires it. Termux is identified separately but reuses POSIX primitives. The loader selects by operating-system runtime, never by filesystem format.

The required compatibility targets are:

- **GNU/Linux**
- **Termux**
- **Windows**

macOS is an extensibility target, not a current compatibility commitment. Operating systems and filesystem formats are different layers: a provider must expose the capabilities actually available on the mounted filesystem (for example, NTFS, FAT/exFAT or ext filesystems) rather than assuming one format per OS.

See [the architecture document](docs/architecture.md) for the virtual/physical state model, provider contract, explicit side effects, metadata, discovery, monitoring and current implementation status.

## Common high-level workflow

For the usual provider-bound workflow, materialize an existing directory, scan it, query the in-memory model, inspect only selected resources, and compare the model with the physical directory when needed:

```python
from fsresourcetree import (
    AllOf, FieldPredicate, Directory, query_resources, resource_from_path,
)

root = resource_from_path("/srv/workspace")
if not isinstance(root, Directory):
    raise TypeError("expected a directory")

try:
    scan_result = root.scan(recursive=True, on_error="skip")
    if not scan_result.completed:
        print("Discovery diagnostics:", scan_result.errors, scan_result.skipped)

    matches = query_resources(
        root,
        AllOf(
            FieldPredicate("resource_type", "eq", "file"),
            FieldPredicate("extension", "eq", "txt"),
        ),
    )
    for resource in matches.matched:
        inspection = resource.inspect()
        print(resource.path(), inspection.existence.status)

    comparison = root.compare(on_error="skip")
    print("Comparison complete:", comparison.completed)
finally:
    root.close_provider()
```

The stages have different semantics: `scan()` performs a live no-follow observation and additively materializes entries; `query_resources()` is model-only and uses cached data only; `inspect()` and `compare()` perform live read-only observations. None of these stages prunes the model or mutates physical entries. Reconciliation and physical management remain separate explicit decisions. See [the runnable high-level workflow](examples/high_level_workflow.py).

## Input paths, names and resource objects

Filesystem paths and names are accepted as input data, but the library's working model is made of `File` and `Directory` objects. Hierarchy management, traversal, search and tree registration operate on resource objects; path strings are inputs to filesystem operations, not substitutes for resources.

When an existing path is supplied for materialization, validate its actual filesystem entry type before constructing the model. `validate_path()` returns the matching resource class and can enforce an expected type; `resource_from_path()` performs that validation and materializes the corresponding object:

```python
from fsresourcetree import Directory, File, resource_from_path, validate_path

root = resource_from_path("/srv/workspace")
assert isinstance(root, Directory)

report = resource_from_path("/srv/workspace/report.txt", parent=root)
assert isinstance(report, File)

assert validate_path("/srv/workspace", expected_type=Directory) is Directory
assert validate_path("/srv/workspace/report.txt", expected_type=File) is File
```

Path materialization inspects the entry itself with `lstat`: symbolic links, Windows reparse points and special entries (sockets, devices, FIFOs, etc.) are rejected rather than silently classified as their targets. A path ending in `..` is also rejected because it identifies a navigation operation, not a named resource. The resulting object stores its logical name and filesystem-specific attributes, not the input path. Materialization itself creates only the resource object; separate filesystem-management operations may create, remove, copy, move or otherwise modify physical entries, subject to the file-content I/O restriction above.

A name alone does not reveal whether a physical entry is a file or directory. For name-only construction, the caller explicitly chooses the model type:

```python
directory = Directory("documents")
file = File("report", extension="txt", parent=directory)
```

This distinction is intentional: paths are inputs to validation and filesystem operations, names initialize model objects, and resource objects are the library's working unit.

### Physical copy, move and rename

For resources associated with a provider-bound Directory, instance methods are the ergonomic interface. They resolve the provider from the resource or its nearest ancestor:

```python
report.rename("annual-report")
report.move(archive_directory)
duplicate = report.copy(backup_directory, new_name="report-backup")
```

The module-level functions remain available when explicit dependency injection is required:

```python
from fsresourcetree import copy, move, rename

rename(report, "annual-report", provider=provider)
move(report, archive_directory, provider=provider)
duplicate = copy(report, backup_directory, provider=provider, new_name="report-backup")
```

Both interfaces execute the same provider-backed operations and retain the same operation-specific guarantees and failure behavior. Move and rename preserve the resource UID and update the in-memory parent/name after the physical operation succeeds. Copy creates new resource identities. Directory copies reproduce the modeled subtree only; run `scan()` first if the model must reflect all physical descendants. Existing copy targets are refused rather than intentionally overwritten. File data is transferred internally by the provider; no bytes are returned and no file-content accessor is added. The local provider copies regular files and creates directories exclusively. Cross-volume moves are not converted into copy-and-delete operations. Source and destination must resolve to the same filesystem provider. The current implementation does not promise an atomic transaction against hostile concurrent filesystem mutation; Windows remains path-based, and POSIX descriptor-relative operations still have the provider's documented concurrent-rename limitations.

### Resource instance methods

Physical providers are bound once to a physical Directory root. Instance methods resolve the provider from the resource itself or its nearest ancestor; callers do not pass it to every operation. The simplest setup is to materialize an existing directory as a root:

```python
from fsresourcetree import File, resource_from_path

root = resource_from_path("/srv/workspace")  # ProviderLoader selects the runtime provider
report = File("report", extension="txt", parent=root)

report.create()
assert report.exists()
report.rename("annual-report")
backup = report.copy(root, new_name="backup")
backup.delete()

root.scan(recursive=True)
root.close_provider()  # release the pinned root descriptor
```

For a model built manually, configure the provider once at its root:

```python
from fsresourcetree import Directory, File, ProviderLoader

root = Directory("workspace")
ProviderLoader.load("/srv/workspace", resource_root=root)
report = File("report", extension="txt", parent=root)

try:
    report.create()
finally:
    root.close_provider()
```

Available on both `File` and `Directory`: `create()`, `exists()`, `delete()`, `rename()`, `move()`, `copy()`, and `profile()`. `Directory` additionally exposes `scan()` and `purge()`. The provider is bound to the root, inherited by descendants, and unbound when the provider is closed; call `root.close_provider()` to release it. A resource without a configured provider raises `ProviderNotConfiguredError`; an unsupported runtime platform raises `UnsupportedPlatformError`. Neither condition is silently ignored. Module-level operation functions continue to accept an explicit provider for dependency injection.

Physical `delete()` and `purge()` do not detach the resource from the in-memory hierarchy. This preserves the distinction between the model and physical state.

### Directory monitoring

Monitoring is opt-in and uses a background polling thread. It compares physical metadata snapshots and dispatches `FilesystemChangeEvent` objects to listeners registered on a `Directory`. It does not read file contents.

```python
from fsresourcetree import FilesystemChangeType, resource_from_path

root = resource_from_path("/srv/workspace")

def on_change(event):
    if event.change_type is FilesystemChangeType.CREATED:
        print("Created:", event.resource.path())
    elif event.change_type is FilesystemChangeType.DELETED:
        print("Deleted:", event.resource.path())
    elif event.change_type is FilesystemChangeType.MODIFIED:
        print("Metadata changed:", event.resource.path())
    elif event.change_type is FilesystemChangeType.MOVED:
        print("Moved:", event.previous_path, "->", event.current_path)

root.add_listener(on_change)
try:
    root.enable_monitor(interval=2.0, recursive=True)
    # Keep the application running while monitoring is required.
finally:
    root.disable_monitor()
    root.close_provider()
```

The API exposes `add_listener(callback)`, `remove_listener(callback)`, `monitor_enabled`, `enable_monitor(interval=..., recursive=True)` and `disable_monitor(timeout=None)`. The monitor resolves the provider already bound to the directory; it does not accept a second provider argument. A provider cannot be closed while any monitor using that provider is active.

Callbacks execute on the monitor's background thread and should return quickly. Listener exceptions are logged and isolated. The initial scan establishes a baseline and emits no historical creation events. Polling errors are logged and polling continues.

Events are point-in-time metadata observations, not an atomic event journal. A modeled resource renamed or moved through this library emits `MOVED` while retaining its UID; the event includes `previous_path` and `current_path` as logical hierarchy paths with file extensions preserved. A physical type replacement (file to directory or directory to file) retires the stale model object and emits deletion/creation events for the old/new resources. If a replaced directory subtree contains independently enabled monitors, those workers are stopped before the stale subtree is detached. External rename/move operations that are not performed through the model may appear as deletion at the old path plus creation at the new path. Changes that occur and revert between polls can be missed; same-size content changes that preserve observable metadata cannot be detected. Access-time-only changes are ignored. Polling cost grows with the number of modeled resources and scan frequency; recursive monitoring should be limited to relevant subtrees. Native OS notification backends are not implemented.


## Scan a directory and generate Mermaid

A physical scan and a Mermaid rendering are two separate steps:

1. `resource_from_path()` materializes the selected directory and binds its runtime provider.
2. `Directory.scan()` explicitly enumerates physical descendants into the in-memory resource model.
3. `mermaid()` renders that model. Rendering itself performs no filesystem I/O.

Run the included example from the repository root:

```bash
python examples/scan_and_render_mermaid.py /path/to/directory
python examples/scan_and_render_mermaid.py /path/to/directory --output directory.mmd
python examples/scan_and_render_mermaid.py /path/to/directory --max-depth 3
python examples/scan_and_render_mermaid.py /path/to/directory --include-symlinks
```

The default scan is recursive and skips symbolic links. `--include-symlinks` materializes links as terminal nodes; it never follows their targets. `--shallow` scans only immediate children. `--max-depth` bounds the rendered model depth (root = depth zero). Open the generated `.mmd` source in a Mermaid-compatible Markdown viewer or editor to display the diagram.

The equivalent Python workflow is:

```python
from fsresourcetree import Directory, resource_from_path
from fsresourcetree.renderers import mermaid, text_tree

root = resource_from_path("/path/to/directory")
assert isinstance(root, Directory)

with root.filesystem_provider:
    scan_result = root.scan(
        recursive=True,
        symlink_policy="accept",  # optional; links remain terminal
    )

diagram_source = mermaid(root, max_depth=4)
print(diagram_source)

print(text_tree(root, show_type=True, style="unicode"))
```

The scan result reports discovered/reused resources, skipped entries, errors and completion state. A scan with `on_error="skip"` can be incomplete; the example marks its Mermaid output with a warning comment and exits unsuccessfully. Text and Mermaid renderers support in-memory query filtering through the existing `FieldPredicate`, `AllOf` and `AnyOf` expressions. Unknown query results are handled explicitly with `unknown="omit"` (default), `"include"` or `"error"`.

## Search by semantic file category

After explicitly scanning a directory, query its modeled resources by a semantic category. Classification uses only each modeled file extension; it never opens or inspects file contents.

```python
from fsresourcetree import (
    AllOf,
    FieldPredicate,
    query_resources,
    resource_from_path,
)

root = resource_from_path("/srv/workspace")
root.scan(recursive=True)

documents = query_resources(
    root,
    AllOf(
        FieldPredicate("resource_type", "eq", "file"),
        FieldPredicate("format", "eq", "document"),
    ),
).matched

audio = query_resources(
    root,
    FieldPredicate("format", "eq", "audio"),
).matched

videos = query_resources(
    root,
    FieldPredicate("format", "eq", "video"),
).matched
```

The built-in taxonomy has six primary categories: `document`, `image`, `audio`, `video`, `archive` and `code`. `document` includes plain-text formats (`.txt`, `.md`, `.csv`), PDF and office formats (`.docx`, `.xlsx`, `.pptx`); there is no separate `text` category or category alias. Audio and video remain distinct: `.wav` and `.ogg` are audio, while `.mp4` is video. Unknown extensions remain indeterminate for format predicates rather than being treated as a definite non-match. Classification uses only the modeled extension; no MIME detection or content validation is performed.

## Find video files by extension

The `examples/find_videos.py` script explores a physical directory and lists
files whose extensions match a configurable video-extension set. It scans
recursively by default, then applies the extension filter to the in-memory
resource model; it does not open file contents or infer formats from file data.

```bash
python examples/find_videos.py /path/to/videos
python examples/find_videos.py /path/to/videos --extensions mp4,mkv,webm
python examples/find_videos.py /path/to/videos --shallow
python examples/find_videos.py /path/to/videos --include-symlinks
```

On Termux, shared storage may be exposed through the `~/storage/shared`
symbolic link. Following a root link is an explicit opt-in:

```bash
python examples/find_videos.py ~/storage/shared --follow-root-symlink
```

The option resolves the selected root to its canonical target before binding
the provider. It does not change the policy for symbolic links found below
that root. `--include-symlinks` materializes descendant links as terminal
entries; their targets are never traversed. `--extensions` accepts a
comma-separated, case-insensitive list; leading dots are optional. Matching
paths are printed to stdout and scan statistics to stderr.

## Generic core

The underlying classes can be imported directly from `resourcetree`:

```python
from resourcetree import Asset, Container, Resource, ResourceTree
```

## License and authorization

**Proprietary — all rights reserved.** Copyright (c) 2026 Specter327.

This repository is public for source-code visibility. Public availability does not grant permission to install, execute, deploy, integrate, modify, or redistribute the software. Except for the limited viewing and forking rights that GitHub grants under its Terms of Service for use within the GitHub platform, all rights are reserved. Any use outside those platform rights requires prior, express, written authorization from Specter327. See [LICENSE](LICENSE).

A GitHub fork is not a software-use license and does not authorize running or incorporating the software outside the GitHub Service. The project is not offered for unrestricted use under an open-source license.

## Installation

**Authorization required.** Installation and execution are permitted only for recipients who have prior, express, written authorization from Specter327. The command below is intended exclusively for authorized licensees; public source availability does not grant installation or use rights.

```bash
pip install fsresource-tree
```

Packages are published manually by the maintainer; this repository does not publish to PyPI automatically. The repository includes a complete, isolated end-to-end demonstration of the public API; run it from the repository root with:\n\n```bash\npython examples/complete_demo.py\n```\n\nThe demonstration creates its fixtures inside a temporary directory, exercises public scanning, model indexing, metadata, copy/move/rename, serialization, rendering and monitor lifecycle, then removes the temporary filesystem.


## Provider security limitations

On POSIX, descriptor-relative operations prevent symlink substitution, but they are not an atomic transaction against concurrent renames of already-opened directories. If an untrusted actor can rename a traversed descendant (for example, `root/a/b`) outside the configured root after it has been opened, later create, delete or purge operations may act through that descriptor on the moved tree. The configured root, its ancestors, and every traversed parent/descendant directory must therefore be protected against hostile concurrent renames or mutations. The provider is not an OS sandbox. On Windows, path-based validation checks existing components for symbolic links and reparse points before create, delete and purge I/O, but cannot prevent a hostile concurrent replacement after validation. Full Windows handle-relative operations remain outside the current security claim.


## Provider selection

For an existing physical directory, `resource_from_path()` automatically uses `ProviderLoader`. Manual roots can use the same loader explicitly:

```python
from fsresourcetree import Directory, ProviderLoader

root = Directory("workspace")
provider = ProviderLoader.load("/srv/workspace", resource_root=root)
print(provider.capabilities)
root.close_provider()
```

Use `ProviderLoader.provider_class("linux")` to inspect the registered implementation for a known runtime identifier, or `ProviderLoader.supported_platforms()` to list supported identifiers. The optional platform argument to `provider_class` is for class inspection; `load()` always detects the actual runtime. See [provider selection and extension](docs/providers.md) for lifecycle, compatibility and extension rules.
