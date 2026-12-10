#!/usr/bin/env python3
"""Concise, provider-resolved workflow over an existing filesystem directory.

Usage:
    python examples/high_level_workflow.py /path/to/directory

The example observes filesystem entries and builds an in-memory model. It does
not read file contents, reconcile stale model entries, or mutate the filesystem.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from fsresourcetree import (
    AllOf,
    Directory,
    FSResourceTree,
    FieldPredicate,
    QueryResult,
    ResourceInspection,
    ScanResult,
    ComparisonResult,
    query_resources,
    resource_from_path,
)
from fsresourcetree.renderers import text_tree


def analyze(
    root: Directory,
) -> tuple[
    ScanResult,
    FSResourceTree,
    QueryResult,
    tuple[ResourceInspection, ...],
    ComparisonResult,
]:
    """Run discovery, model query, selected inspection and read-only comparison."""
    scan_result = root.scan(recursive=True, on_error="skip")

    # Indexing and querying are model-only. Query classification uses modeled
    # names/extensions and does not call the provider or inspect file contents.
    tree = FSResourceTree(roots=[root], name="filesystem-workflow")
    query_result = query_resources(
        root,
        AllOf(
            FieldPredicate("resource_type", "eq", "file"),
            FieldPredicate("extension", "eq", "txt"),
        ),
    )

    # Inspection is a live, read-only physical observation. It does not update
    # resource.physical_profile; each observation has an explicit status.
    inspections = tuple(resource.inspect() for resource in query_result.matched)

    # Comparison is also a live observation, but it neither scans nor mutates.
    comparison = root.compare(on_error="skip")
    return scan_result, tree, query_result, inspections, comparison


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="existing directory to inspect")
    args = parser.parse_args()

    root = resource_from_path(args.directory)
    if not isinstance(root, Directory):
        raise TypeError("the selected path must be a directory")

    try:
        scan_result, tree, query_result, inspections, comparison = analyze(root)

        print(f"Root: {root.path()}")
        print(
            f"Discovery: {scan_result.count} new, "
            f"{len(scan_result.reused)} reused, "
            f"{len(scan_result.skipped)} skipped, "
            f"{len(scan_result.errors)} errors, "
            f"completed={scan_result.completed}"
        )
        print(f"Indexed model resources: {len(tree)}")
        print("\nModel:")
        print(text_tree(root))

        print(f"\nTXT files matched: {len(query_result.matched)}")
        print(f"Indeterminate query results: {len(query_result.indeterminate)}")
        for inspection in inspections:
            profile = inspection.physical_profile
            profile_summary = (
                f"size={profile.value.size}"
                if profile.status == "available"
                else profile.status
            )
            print(
                f"  {inspection.resource.path()}: "
                f"exists={inspection.existence.status}, {profile_summary}"
            )

        print(
            f"\nRead-only comparison: completed={comparison.completed}, "
            f"unmodeled={len(comparison.unmodeled)}, "
            f"unobserved={len(comparison.unobserved)}, "
            f"type_conflicts={len(comparison.type_conflicts)}, "
            f"errors={len(comparison.errors)}"
        )
        print(
            "\nNo reconciliation or physical management operation was requested. "
            "Review comparison results before explicitly calling reconcile()."
        )
    finally:
        # Closing releases the provider and unbinds it from the root.
        root.close_provider()


if __name__ == "__main__":
    main()
