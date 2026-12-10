"""Composable in-memory queries over filesystem resource hierarchies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from types import MappingProxyType
from typing import TypeAlias

from .core.directory import Directory
from .core.file import File
from .core.symbolic_link import SymbolicLink
from .core.special_entry import SpecialEntry
from .operations.walker import walk
from .profile import PhysicalProfile


Resource = Directory | File | SymbolicLink | SpecialEntry
_OPERATORS = frozenset({
    "eq", "ne", "lt", "lte", "gt", "gte", "in",
    "contains", "starts_with", "ends_with", "glob", "has_bits",
})
_MODEL_FIELDS = frozenset({
    "resource_type", "name", "filename", "extension", "format", "depth",
})
_PHYSICAL_FIELDS = frozenset({
    "size", "allocated_size", "last_access_time", "last_modified_time",
    "creation_time", "metadata_change_time", "permissions", "owner_id",
    "group_id", "native_attributes",
})
_NUMERIC_FIELDS = frozenset({
    "size", "allocated_size", "permissions", "owner_id", "group_id", "depth",
})
_TIMESTAMP_FIELDS = frozenset({
    "last_access_time", "last_modified_time", "creation_time",
    "metadata_change_time",
})
_STRING_FIELDS = frozenset({
    "resource_type", "name", "filename", "extension", "format",
})
_FORMAT_GROUPS = (
    ("text", (
        "txt", "md", "markdown", "rst", "csv", "tsv", "log", "nfo", "tex", "org",
    )),
    ("document", (
        "pdf", "doc", "docx", "odt", "rtf", "xls", "xlsx", "ods",
        "ppt", "pptx", "odp", "epub", "mobi",
    )),
    ("image", (
        "png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "tif",
        "tiff", "ico", "heic", "heif", "avif",
    )),
    ("audio", (
        "mp3", "wav", "ogg", "flac", "m4a", "aac", "opus", "wma",
        "aiff", "aif", "mid", "midi", "amr",
    )),
    ("video", (
        "mp4", "mkv", "mov", "avi", "webm", "wmv", "m4v", "mpg",
        "mpeg", "3gp", "ogv", "m2ts",
    )),
    ("archive", (
        "zip", "tar", "gz", "bz2", "xz", "7z", "rar", "zst",
        "tgz", "tbz2", "txz",
    )),
    ("code", (
        "py", "pyi", "js", "ts", "jsx", "tsx", "java", "c", "h",
        "cpp", "hpp", "rs", "go", "sh", "bash", "html", "css",
        "json", "yaml", "yml", "toml", "xml", "sql", "php", "rb",
        "swift", "kt", "kts", "cs", "scala", "pl", "ex", "exs",
        "hs", "lua",
    )),
)


def _build_format_registry() -> dict[str, str]:
    registry: dict[str, str] = {}
    for category, extensions in _FORMAT_GROUPS:
        for extension in extensions:
            if extension in registry:
                raise RuntimeError(f"duplicate built-in format extension: {extension!r}")
            registry[extension] = category
    return registry


_FORMATS = MappingProxyType(_build_format_registry())
_FORMAT_CATEGORIES = frozenset(category for category, _ in _FORMAT_GROUPS)
_FORMAT_CATEGORY_EXPANSIONS = MappingProxyType({
    **{category: frozenset({category}) for category in _FORMAT_CATEGORIES},
    # Broad document searches include plain-text resources without changing
    # their narrower primary classification.
    "document": frozenset({"text", "document"}),
})



@dataclass(frozen=True, slots=True)
class FieldPredicate:
    """A validated comparison against one whitelisted resource field."""

    field: str
    operator: str
    value: object

    def __post_init__(self) -> None:
        if not isinstance(self.field, str) or self.field not in _MODEL_FIELDS | _PHYSICAL_FIELDS:
            raise ValueError(f"unsupported query field: {self.field!r}")
        if not isinstance(self.operator, str) or self.operator not in _OPERATORS:
            raise ValueError(f"unsupported query operator: {self.operator!r}")
        field, op, value = self.field, self.operator, self.value

        if op == "has_bits" and field != "permissions":
            raise ValueError("has_bits is supported only for permissions")
        if op in {"contains", "starts_with", "ends_with", "glob"} and field not in _STRING_FIELDS | {"native_attributes"}:
            raise ValueError(f"{op} is supported only for string fields")
        if op in {"lt", "lte", "gt", "gte"} and field not in _NUMERIC_FIELDS | _TIMESTAMP_FIELDS:
            raise ValueError(f"{op} is supported only for numeric and timestamp fields")
        if field == "native_attributes":
            if op != "contains":
                raise ValueError("native_attributes supports only exact contains matching")
            if (not isinstance(value, tuple) or len(value) != 2
                    or not isinstance(value[0], str) or not value[0]
                    or isinstance(value[1], bool) or not isinstance(value[1], int)):
                raise TypeError("native_attributes contains value must be (key: str, value: int)")
            return
        if op == "in":
            if field == "native_attributes":
                raise ValueError("native_attributes supports only exact contains matching")
            if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list, set, frozenset)):
                raise TypeError("in requires a finite collection of field values")
            if not value:
                raise ValueError("in requires at least one value")
            normalized = frozenset(_normalize_operand(field, item) for item in value)
            object.__setattr__(self, "value", normalized)
            return
        normalized = _normalize_operand(
            field,
            value,
            validate_format_category=not (
                field == "format"
                and op in {"contains", "starts_with", "ends_with", "glob"}
            ),
        )
        object.__setattr__(self, "value", normalized)


def _normalize_operand(
    field: str,
    value: object,
    *,
    validate_format_category: bool = True,
) -> object:
    if field in _NUMERIC_FIELDS:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field} query values must be integers")
        if value < 0:
            raise ValueError(f"{field} query values must be non-negative")
        return value
    if field in _TIMESTAMP_FIELDS:
        if not isinstance(value, datetime):
            raise TypeError(f"{field} query values must be datetimes")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{field} query datetimes must be timezone-aware")
        return value.astimezone(timezone.utc)
    if field in _STRING_FIELDS:
        if not isinstance(value, str):
            raise TypeError(f"{field} query values must be strings")
        if field == "extension":
            return value.removeprefix(".").casefold()
        if field == "format" and validate_format_category:
            if value not in _FORMAT_CATEGORY_EXPANSIONS:
                raise ValueError(f"unknown built-in format category: {value!r}")
        if field == "resource_type" and value not in {"directory", "file", "symbolic_link", "special_entry"}:
            raise ValueError(f"unknown resource type: {value!r}")
        return value
    raise ValueError(f"operator is not supported for field {field!r}")


@dataclass(frozen=True, slots=True, init=False)
class AllOf:
    """Logical conjunction of one or more query expressions."""

    predicates: tuple[QueryExpression, ...]

    def __init__(self, *predicates: QueryExpression) -> None:
        _validate_children(predicates)
        object.__setattr__(self, "predicates", tuple(predicates))


@dataclass(frozen=True, slots=True, init=False)
class AnyOf:
    """Logical disjunction of one or more query expressions."""

    predicates: tuple[QueryExpression, ...]

    def __init__(self, *predicates: QueryExpression) -> None:
        _validate_children(predicates)
        object.__setattr__(self, "predicates", tuple(predicates))


QueryExpression: TypeAlias = FieldPredicate | AllOf | AnyOf


def _validate_children(predicates: tuple[object, ...]) -> None:
    if not predicates:
        raise ValueError("logical query expressions require at least one predicate")
    if any(not isinstance(item, (FieldPredicate, AllOf, AnyOf)) for item in predicates):
        raise TypeError("query expressions may contain only FieldPredicate, AllOf or AnyOf")


@dataclass(frozen=True, slots=True)
class IndeterminateMatch:
    """A resource whose expression result is UNKNOWN."""

    resource: Resource
    fields: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.resource, (Directory, File, SymbolicLink, SpecialEntry)):
            raise TypeError("resource must be a filesystem resource")
        if not self.fields or any(not isinstance(field, str) for field in self.fields):
            raise ValueError("fields must contain at least one field name")
        object.__setattr__(self, "fields", tuple(sorted(set(self.fields))))


@dataclass(frozen=True, slots=True)
class QueryResult:
    """Immutable partition of resources evaluated by a query."""

    matched: tuple[Resource, ...]
    indeterminate: tuple[IndeterminateMatch, ...]
    evaluated_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.matched, tuple) or not isinstance(self.indeterminate, tuple):
            raise TypeError("query result collections must be tuples")
        if isinstance(self.evaluated_count, bool) or not isinstance(self.evaluated_count, int):
            raise TypeError("evaluated_count must be an integer")
        if self.evaluated_count < len(self.matched) + len(self.indeterminate):
            raise ValueError("query result counts cannot exceed evaluated_count")

    @property
    def not_matched_count(self) -> int:
        """Number of definite non-matches; resources are not retained."""
        return self.evaluated_count - len(self.matched) - len(self.indeterminate)


def _field_value(resource: Resource, field: str, depth: int):
    if field == "resource_type":
        return resource.TYPE
    if field == "name":
        return resource.name
    if field == "depth":
        return depth
    if field == "filename":
        return resource.filename() if isinstance(resource, File) else _UNKNOWN
    if field == "extension":
        if not isinstance(resource, File):
            return _UNKNOWN
        return resource.extension.removeprefix(".").casefold() if resource.extension else _UNKNOWN
    if field == "format":
        if not isinstance(resource, File) or not resource.extension:
            return _UNKNOWN
        return _FORMATS.get(resource.extension.removeprefix(".").casefold(), _UNKNOWN)

    profile = getattr(resource, "physical_profile", None)
    if not isinstance(profile, PhysicalProfile) or not profile.exists:
        return _UNKNOWN
    if field == "native_attributes":
        return profile.native_attributes
    value = getattr(profile, field)
    return _UNKNOWN if value is None else value


class _Unknown:
    __slots__ = ()


_UNKNOWN = _Unknown()


def _evaluate_leaf(resource: Resource, predicate: FieldPredicate, depth: int):
    value = _field_value(resource, predicate.field, depth)
    if value is _UNKNOWN:
        return None, frozenset({predicate.field})
    op, expected = predicate.operator, predicate.value
    if op == "eq":
        result = (
            value in _FORMAT_CATEGORY_EXPANSIONS[expected]
            if predicate.field == "format" else value == expected
        )
    elif op == "ne":
        result = (
            value not in _FORMAT_CATEGORY_EXPANSIONS[expected]
            if predicate.field == "format" else value != expected
        )
    elif op == "lt":
        result = value < expected
    elif op == "lte":
        result = value <= expected
    elif op == "gt":
        result = value > expected
    elif op == "gte":
        result = value >= expected
    elif op == "in":
        result = (
            any(value in _FORMAT_CATEGORY_EXPANSIONS[item] for item in expected)
            if predicate.field == "format" else value in expected
        )
    elif op == "contains":
        result = expected in value if predicate.field != "native_attributes" else (expected[0], expected[1]) in value
    elif op == "starts_with":
        result = value.startswith(expected)
    elif op == "ends_with":
        result = value.endswith(expected)
    elif op == "glob":
        result = fnmatchcase(value, expected)
    elif op == "has_bits":
        result = value & expected == expected
    else:
        raise RuntimeError("validated query operator has no evaluator")
    return bool(result), frozenset()


def _combine(expression: AllOf | AnyOf, outcomes):
    if isinstance(expression, AllOf):
        if any(value is False for value, _ in outcomes):
            return False, frozenset()
        unknown = frozenset().union(*(fields for value, fields in outcomes if value is None))
        return (None, unknown) if unknown else (True, frozenset())
    if any(value is True for value, _ in outcomes):
        return True, frozenset()
    unknown = frozenset().union(*(fields for value, fields in outcomes if value is None))
    return (None, unknown) if unknown else (False, frozenset())


def _evaluate(resource: Resource, expression: QueryExpression, depth: int):
    """Evaluate an expression iteratively to avoid recursion-depth failures."""
    stack = [(expression, False)]
    results = {}
    while stack:
        current, expanded = stack.pop()
        identity = id(current)
        if isinstance(current, FieldPredicate):
            results[identity] = _evaluate_leaf(resource, current, depth)
        elif not expanded:
            stack.append((current, True))
            stack.extend((child, False) for child in reversed(current.predicates))
        else:
            outcomes = [results[id(child)] for child in current.predicates]
            results[identity] = _combine(current, outcomes)
    return results[id(expression)]

def query_resources(
    resource: Resource,
    expression: QueryExpression,
    *,
    max_depth: int | None = None,
) -> QueryResult:
    """Evaluate an expression over a modeled subtree without provider access.

    The root is included at depth zero. Descendants retain the existing
    walker's depth-first preorder. Physical fields are read only from an
    existing cached PhysicalProfile; absent or inapplicable values are UNKNOWN.
    """
    if not isinstance(resource, (Directory, File, SymbolicLink, SpecialEntry)):
        raise TypeError("resource must be a Directory, File, SymbolicLink or SpecialEntry")
    if not isinstance(expression, (FieldPredicate, AllOf, AnyOf)):
        raise TypeError("expression must be a FieldPredicate, AllOf or AnyOf")
    if max_depth is not None and (
        isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0
    ):
        raise ValueError("max_depth must be a non-negative integer or None")

    matched: list[Resource] = []
    indeterminate: list[IndeterminateMatch] = []
    evaluated = 0
    depths = {id(resource): 0}
    for node in walk(resource, max_depth=max_depth):
        evaluated += 1
        if node is resource:
            depth = 0
        else:
            parent_depth = depths.get(id(node.parent))
            if parent_depth is None:
                raise ValueError("walk yielded a resource outside the query root")
            depth = parent_depth + 1
        depths[id(node)] = depth
        outcome, fields = _evaluate(node, expression, depth)
        if outcome is True:
            matched.append(node)
        elif outcome is None:
            indeterminate.append(IndeterminateMatch(node, tuple(fields)))
    return QueryResult(tuple(matched), tuple(indeterminate), evaluated)


__all__ = [
    "FieldPredicate", "AllOf", "AnyOf", "IndeterminateMatch",
    "QueryResult", "QueryExpression", "query_resources",
]
