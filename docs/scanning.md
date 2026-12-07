# Physical directory scanning

`scan()` discovers filesystem descendants and materializes them as `Directory` and `File` resources. It is an explicit physical observation; ordinary model traversal and search remain in-memory operations.

```python
from fsresourcetree import Directory, FilesystemProvider
from fsresourcetree.operations import scan

root = Directory("workspace")
with FilesystemProvider("/srv/workspace", resource_root=root) as provider:
    result = scan(root, provider=provider, recursive=True,
                  excluded_names={".git", "__pycache__"}, on_error="raise")

print(f"New resources: {result.count}")
print(f"Skipped entries: {len(result.skipped)}")
for boundary in result.mount_boundaries:
    print(boundary.directory.path(), boundary.parent_mount_id, boundary.child_mount_id)
```

## Semantics

- Scanning is additive. Existing model children are reused when names and physical entry types match.
- A model/physical type conflict raises `TypeError`; it is not silently replaced.
- The scan never removes stale model children and never deletes filesystem entries.
- `recursive=False` observes only direct children.
- `excluded_names` excludes matching entries and entire excluded subtrees.
- `exclude(name, is_directory)` supports a custom exclusion predicate.
- `on_error="raise"` propagates I/O and model conflicts. `"skip"` records `(path, reason)` pairs in `ScanResult.skipped`.
- Symbolic links, Windows reparse points and special entries are skipped. File contents are never opened or read.
- If the root belongs to an `FSResourceTree`, newly attached resources update the tree index through the normal hierarchy API.
- `ScanResult.mount_boundaries` reports accepted child directories whose descriptor-observed Linux/Termux mount ID differs from the enumerated parent directory's mount ID. The directory remains an ordinary `Directory` resource.
- Mount IDs are point-in-time identifiers scoped to the current mount namespace. They are not resource UIDs or durable identities. Missing IDs omit the relationship without failing discovery; Windows currently reports no mount boundaries.
- Boundary detection uses the parent enumeration descriptor and the no-follow child descriptor already used for identity verification. It does not infer boundaries from path prefixes, device IDs or filesystem-type changes.

## Security note

The provider validates the configured root and resource ancestry. Scanning uses no-follow metadata observations and revalidates each candidate before materialization. This is not an atomic snapshot against hostile concurrent filesystem mutations; the provider is not an OS sandbox.
