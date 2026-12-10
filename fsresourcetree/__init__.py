"""Filesystem specialization built on top of the generic resourcetree core."""

from . import operations, renderers
from .operations import (
    FilesystemChangeEvent, FilesystemChangeType, PollingMonitor,
    MountBoundary, ScanEntryError, ScanResult, copy, executable, move, readable,
    rename, scan, reconcile, ReconciliationResult, ReconciliationError, set_times, set_permissions, set_ownership, writable, ComparisonError, ComparisonResult,
    ComparisonTypeConflict, PhysicalEntryObservation, compare,
    Observation, ResourceInspection, inspect_resource,
    AllOf, AnyOf, FieldPredicate, IndeterminateMatch, QueryExpression,
    QueryResult, query_resources,
)
from resourcetree import Resource
from .core.directory import Directory
from .core.file import File
from .core.symbolic_link import SymbolicLink
from .core.special_entry import SpecialEntry, SpecialEntryKind
from .core.tree import FSResourceTree
from .factory import FilesystemResourceType, resource_from_path, validate_path
from .providers import (
    FilesystemProvider, FilesystemProviderProtocol, FinalEntryHandling,
    NamespaceAtomicity, ObjectIdentity, OperationGuarantees, PartialEffects,
    PathAnchoring, ProviderCapabilities, LinuxProvider, TermuxProvider,
    WindowsProvider, ProviderLoader,
    detect_runtime_platform,
)
from .profile import FilesystemProfile, PhysicalFileIdentity, PhysicalProfile
from .serialization import SCHEMA_ID, SCHEMA_VERSION, SPECIAL_ENTRY_SCHEMA_VERSION, filesystem_to_dict, filesystem_to_json
from .operations.hard_links import HardLinkGroup, hard_link_groups
from .exceptions import (
    InvalidParentError, ResourceAlreadyRegisteredError, UnsupportedOperationError,
    ProviderNotConfiguredError, UnsupportedPlatformError, ResourceNotFoundError,
    ResourceTreeError,
)

__version__ = "0.4.0"

__all__ = [
    "Resource", "File", "SymbolicLink", "SpecialEntry", "SpecialEntryKind", "Directory", "FSResourceTree",
    "FilesystemProvider", "LinuxProvider", "TermuxProvider", "WindowsProvider",
    "ProviderLoader", "detect_runtime_platform", "FilesystemProviderProtocol",
    "ProviderCapabilities", "PathAnchoring", "FinalEntryHandling",
    "ObjectIdentity", "NamespaceAtomicity", "PartialEffects", "OperationGuarantees",
    "PhysicalProfile", "PhysicalFileIdentity",
    "HardLinkGroup", "hard_link_groups", "FilesystemProfile",
    "FilesystemResourceType", "resource_from_path", "validate_path",
    "SCHEMA_ID", "SCHEMA_VERSION", "SPECIAL_ENTRY_SCHEMA_VERSION", "filesystem_to_dict", "filesystem_to_json",
    "operations", "scan", "compare", "reconcile", "ReconciliationResult", "ReconciliationError", "ComparisonResult", "ComparisonError",
    "ComparisonTypeConflict", "PhysicalEntryObservation", "readable", "writable",
    "executable", "copy", "move", "rename", "set_times", "set_permissions", "set_ownership", "ScanResult", "ScanEntryError",
    "MountBoundary", "FilesystemChangeEvent", "FilesystemChangeType",
    "Observation", "ResourceInspection", "inspect_resource",
    "PollingMonitor", "renderers", "ResourceTreeError", "ResourceNotFoundError",
    "ResourceAlreadyRegisteredError", "InvalidParentError",
    "UnsupportedOperationError", "ProviderNotConfiguredError",
    "UnsupportedPlatformError", "FieldPredicate", "AllOf", "AnyOf",
    "QueryExpression", "QueryResult", "IndeterminateMatch", "query_resources",
]
