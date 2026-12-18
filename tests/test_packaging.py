from importlib import import_module, metadata

import fsresourcetree as fs


def test_distribution_version_matches_package_version():
    assert metadata.version("fs-resource-tree") == fs.__version__


def test_distribution_declares_the_supported_core_dependency():
    requirements = metadata.requires("fs-resource-tree") or []
    core_requirements = [requirement for requirement in requirements if ";" not in requirement]
    web_requirements = {
        requirement
        for requirement in requirements
        if '; extra == "web"' in requirement
    }

    assert core_requirements == ["resourcetree>=0.5.0"]
    assert web_requirements == {
        'starlette>=0.37; extra == "web"',
        'uvicorn>=0.30; extra == "web"',
    }


def test_public_exports_are_importable():
    expected = {
        "Resource", "File", "Directory", "SymbolicLink", "SpecialEntry", "SpecialEntryKind", "FSResourceTree",
        "FilesystemProvider", "LinuxProvider", "TermuxProvider", "WindowsProvider",
        "ProviderLoader", "detect_runtime_platform", "FilesystemProviderProtocol",
        "ProviderCapabilities", "PathAnchoring", "FinalEntryHandling", "ObjectIdentity",
        "NamespaceAtomicity", "PartialEffects", "OperationGuarantees",
        "PhysicalProfile", "PhysicalFileIdentity",
        "HardLinkGroup", "hard_link_groups", "FilesystemProfile",
        "FilesystemResourceType", "resource_from_path", "validate_path", "scan",
        "compare", "ComparisonResult", "ComparisonError", "ComparisonTypeConflict",
        "reconcile", "ReconciliationResult", "ReconciliationError",
        "PhysicalEntryObservation", "readable", "writable", "executable",
        "ScanResult", "ScanEntryError", "MountBoundary", "FilesystemChangeEvent",
        "FilesystemChangeType", "PollingMonitor", "copy", "move", "rename",
        "operations", "renderers", "set_times", "set_permissions", "set_ownership", "ResourceTreeError", "ResourceNotFoundError",
        "ResourceAlreadyRegisteredError", "InvalidParentError",
        "UnsupportedOperationError", "ProviderNotConfiguredError",
        "UnsupportedPlatformError", "Observation", "ResourceInspection",
        "inspect_resource", "FieldPredicate", "AllOf", "AnyOf",
        "QueryExpression", "QueryResult", "IndeterminateMatch", "query_resources",
        "SCHEMA_ID", "SCHEMA_VERSION", "SPECIAL_ENTRY_SCHEMA_VERSION", "filesystem_to_dict", "filesystem_to_json",
    }
    assert set(fs.__all__) == expected
    for name in expected:
        assert getattr(fs, name) is not None


def test_runtime_subpackages_are_importable():
    for module in (
        "fsresourcetree.core", "fsresourcetree.operations",
        "fsresourcetree.operations.monitor", "fsresourcetree.operations.set_times", "fsresourcetree.operations.set_permissions", "fsresourcetree.operations.set_ownership", "fsresourcetree.operations.hard_links",
        "fsresourcetree.operations.compare", "fsresourcetree.operations.reconcile", "fsresourcetree.providers",
        "fsresourcetree.providers.contract", "fsresourcetree.providers.local",
        "fsresourcetree.providers.platforms", "fsresourcetree.providers.loader",
        "fsresourcetree.profile", "fsresourcetree.serialization", "fsresourcetree.factory",
        "fsresourcetree.renderers", "fsresourcetree.query",
    ):
        assert import_module(module) is not None


def test_generic_resource_tree_is_not_reexported_as_a_filesystem_alias():
    assert not hasattr(fs, "ResourceTree")
