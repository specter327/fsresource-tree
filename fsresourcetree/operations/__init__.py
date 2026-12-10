"""Operations over filesystem resource models.

Traversal, queries and logical path calculation are model-only. Most low-level
provider-backed operations accept an explicit provider for dependency injection;
resource instance methods and selected orchestration/inspection operations resolve
the provider from the bound Directory context.
"""

from .access import executable, readable, writable
from .ancestors import ancestors
from .create import create
from .delete import delete
from .exists import exists
from .path import path
from .profile import profile
from .set_times import set_times
from .set_permissions import set_permissions
from .set_ownership import set_ownership
from .hard_links import HardLinkGroup, hard_link_groups
from .filesystem_profile import filesystem_profile
from .relocate import copy, move, rename
from .search import find
from .scan import MountBoundary, ScanEntryError, ScanResult, scan
from .reconcile import ReconciliationError, ReconciliationResult, reconcile
from .compare import (
    ComparisonError, ComparisonResult, ComparisonTypeConflict,
    PhysicalEntryObservation, compare,
)
from .monitor import FilesystemChangeEvent, FilesystemChangeType, PollingMonitor
from ..inspection import Observation, ResourceInspection, inspect_resource
from ..query import (
    AllOf, AnyOf, FieldPredicate, IndeterminateMatch, QueryExpression,
    QueryResult, query_resources,
)
from .walker import walk

__all__ = [
    "ancestors", "executable", "copy", "create", "delete", "exists", "find",
    "move", "path", "profile", "set_times", "set_permissions", "set_ownership", "hard_link_groups", "HardLinkGroup",
    "filesystem_profile", "readable", "rename", "scan", "ScanResult",
    "ScanEntryError", "MountBoundary", "compare", "ComparisonError",
    "ComparisonResult", "ComparisonTypeConflict", "PhysicalEntryObservation",
    "FilesystemChangeEvent", "FilesystemChangeType", "PollingMonitor",
    "reconcile", "ReconciliationResult", "ReconciliationError",
    "walk", "writable", "Observation", "ResourceInspection", "inspect_resource",
    "FieldPredicate", "AllOf", "AnyOf", "QueryExpression", "QueryResult",
    "IndeterminateMatch", "query_resources",
]
