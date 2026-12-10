# Design: In-memory resource queries and filtering

**Status:** Implemented on `feature/in-memory-resource-queries`; GitHub Actions passed 6/6 on the implementation commit, and Termux/Python 3.14 validation passed (282 passed, 24 skipped).  
**Scope:** Phase 8.5 — composable queries over an already-modeled filesystem hierarchy  
**Dependencies:** Existing filesystem traversal, `PhysicalProfile`, and resource inspection contracts  
**Related:** `docs/design/resource-inspection.md`, `docs/architecture.md`, historical PR #24 (format-based filtering proposal)

## 1. Problem

The current `find(resource, target)` operation performs one exact-name lookup and returns the first match. It does not provide a composable query contract for selecting resources by model properties, depth, filename patterns, or previously observed physical metadata.

The query API must make field selection, operators, composition, missing-data behavior, ordering and scope explicit. It must not blur the in-memory model with live filesystem state.

## 2. Goals

- Query a Directory subtree using the existing validated, deterministic depth-first preorder traversal.
- Support explicit predicates over resource identity/type, names, extensions/formats, logical depth and cached physical metadata.
- Compose predicates using AND and OR with deterministic three-valued evaluation.
- Distinguish a definite non-match from a predicate that cannot be evaluated because data is absent.
- Return matching resource references without mutating or cloning the source hierarchy.
- Keep the existing exact-name `find(resource, target)` behavior unchanged.
- Provide deterministic results in traversal order without filesystem I/O.

## 3. Non-goals

- No physical scan, profile, access check, inspection, stat call or provider resolution during query evaluation.
- No content reads, MIME sniffing, magic-byte detection, content hashing or format verification.
- No tree cloning, pruning, reconciliation, mutation, serialization or automatic cache population.
- No sorting, pagination, indexing, query planner, parallel evaluation or asynchronous execution in the first increment.
- No regular-expression engine or user-supplied executable callbacks.
- No changes to polling/monitor strategy, lifecycle, events or public API.
- No authorization or security decision based on cached permissions or ownership metadata.

## 4. Public API

Add an independent query expression model and one execution function:

```python
query = AllOf(
    FieldPredicate("resource_type", "eq", "file"),
    AnyOf(
        FieldPredicate("extension", "in", {".pdf", ".odt"}),
        FieldPredicate("name", "glob", "report-*"),
    ),
    FieldPredicate("size", "gte", 1024),
)

result = query_resources(directory, query)
for resource in result.matched:
    print(resource.name)
```

The public immutable, slotted types are:

- `FieldPredicate(field, operator, value)`: one validated leaf predicate.
- `AllOf(*predicates)`: logical conjunction; requires at least one child.
- `AnyOf(*predicates)`: logical disjunction; requires at least one child.
- `IndeterminateMatch(resource, fields)`: resource for which the full expression could not be decided, with the unavailable field names that affected the final result.
- `QueryResult(matched, indeterminate, evaluated_count)`: immutable execution result. `matched` preserves traversal order; `indeterminate` preserves traversal order. `not_matched_count` is derived as `evaluated_count - len(matched) - len(indeterminate)`.

The public operation is:

```python
query_resources(
    resource: Directory | File | SymbolicLink,
    expression: QueryExpression,
) -> QueryResult
```

The constructor contract is fixed: `AllOf` and `AnyOf` accept one or more positional child expressions. Do not overload `find()` with a second return type or change its existing exact-name contract.

## 5. Query scope and traversal

- The supplied resource is included in evaluation at depth 0.
- Descendants are visited in existing depth-first preorder, preserving sibling order.
- A File or SymbolicLink is a valid terminal query root.
- Directory descendants may include Directory, File and terminal SymbolicLink resources.
- The existing walker remains responsible for validating filesystem resource types, parent/child consistency, duplicate references and cycles.
- Depth is relative to the supplied query root, not the absolute hierarchy or physical path.
- A query is evaluated against the in-memory hierarchy as encountered. It does not claim an atomic snapshot if another thread mutates model objects concurrently.

## 6. Predicate fields

Fields are explicitly whitelisted. Arbitrary attribute traversal or Python `getattr` paths supplied by callers are forbidden.

### 6.1 Model fields

| Field | Applicable resources | Meaning |
|---|---|---|
| `resource_type` | all | Stable discriminator: `directory`, `file`, `symbolic_link` |
| `name` | all | Resource model name, without path components |
| `filename` | File | `File.filename()`, including modeled extension |
| `extension` | File | Modeled extension only |
| `format` | File | Extension-registry category; never content-derived |
| `depth` | all | Number of parent edges below the query root |

Name and filename matching is case-sensitive by default. Extension normalization is case-insensitive and accepts an optional leading dot. Format classification is a convenience based only on the modeled extension; it is not evidence that file contents conform to a format.

The implementation uses an immutable built-in extension registry with the primary categories `text`, `document`, `image`, `audio`, `video`, `archive` and `code`. The `document` query category is also an explicit umbrella alias for both `text` and `document`, so plain-text files remain primarily classified as `text` while matching broad document searches. `eq`, `ne` and `in` expand category aliases; existing string-matching operators continue to compare the primary category label. Unknown or absent extensions produce UNKNOWN for `format`. The registry is a convenience classification, not an authoritative MIME database; application-supplied registries are deferred.

### 6.2 Cached physical-profile fields

The following fields may be queried only from the resource's already-populated `physical_profile` snapshot:

- `size` and `allocated_size`;
- `last_access_time`, `last_modified_time`, `creation_time`, `metadata_change_time`;
- `permissions`;
- `owner_id` and `group_id`;
- `native_attributes`.

These fields are applicable only where the resource has a cached `PhysicalProfile`. No provider is resolved and no profile is acquired automatically.

`permissions` remains the provider's reported native integer. `has_bits` is supported only for this field; the query API does not reinterpret POSIX mode bits as Windows ACLs or claim cross-platform permission equivalence. Owner and group identifiers remain numeric provider values; no account-name lookup is performed. Native attributes are matched by `FieldPredicate("native_attributes", "contains", (key, integer_value))`, meaning an exact key/value pair.

Cached metadata remains a point-in-time observation. The profile's `observed_at` value is available to callers through the existing profile object; query evaluation does not refresh it or imply freshness.

## 7. Operators and validation

The initial operator set is deliberately finite:

- Equality: `eq`, `ne`.
- Ordered comparisons: `lt`, `lte`, `gt`, `gte` for compatible numeric or timestamp fields.
- Membership: `in`, for scalar fields against a finite collection.
- String matching: `contains`, `starts_with`, `ends_with`, `glob`.
- Native bit/attribute tests: `has_bits` for the native integer `permissions` field only, and exact `(key, integer_value)` matching for `native_attributes`.

Validation occurs when constructing the expression, before traversal:

- Unknown fields and unsupported field/operator combinations raise `ValueError`.
- Invalid field value types raise `TypeError`; booleans are not accepted as integers.
- Numeric metadata operands are non-negative integers; booleans are rejected.
- Timestamp operands must be timezone-aware datetimes and are normalized to UTC.
- `in` requires a non-empty finite collection of values valid for the field.
- Glob patterns use deterministic, case-sensitive matching against a single resource name/filename; path separators are not interpreted as traversal.
- Empty `AllOf` and `AnyOf` expressions are rejected. Nested expressions must contain only supported predicate nodes.
- No arbitrary callbacks, eval, regex compilation or dynamic attribute access are accepted.

For numeric ranges, callers compose `gte` and `lte` predicates with `AllOf`; no ambiguous inclusive/exclusive range shorthand is needed.

## 8. Three-valued evaluation

A leaf predicate evaluates to one of:

- **TRUE:** the field is available and the predicate matches.
- **FALSE:** the field is available and the predicate does not match.
- **UNKNOWN:** the field cannot be evaluated because its value is absent, not applicable to that resource type, or no cached physical profile/value exists.

UNKNOWN is not silently converted to FALSE. This matters for resources without cached physical metadata and for fields unsupported by a platform.

Composition follows three-valued logic:

| Expression | Result |
|---|---|
| `AllOf`: any FALSE child | FALSE |
| `AllOf`: all TRUE children | TRUE |
| `AllOf`: otherwise, at least one UNKNOWN | UNKNOWN |
| `AnyOf`: any TRUE child | TRUE |
| `AnyOf`: all FALSE children | FALSE |
| `AnyOf`: otherwise, at least one UNKNOWN | UNKNOWN |

When the final expression is UNKNOWN, `IndeterminateMatch.fields` contains the sorted, unique field names whose unknown values prevented a definite result. Unknown branches that do not affect the final result are not reported.

The result partitions every evaluated resource into exactly one of matched, definite non-match or indeterminate. A definite non-match is represented by the derived count, not retained as another resource tuple.

## 9. Execution and result guarantees

- Query construction validates the expression without touching resources or providers.
- Execution traverses the supplied model once and evaluates the expression in memory.
- No filesystem provider is resolved, even when physical-profile predicates are present.
- No call to `inspect_resource()`, `profile()`, `exists()`, access checks, `scan()` or filesystem enumeration is permitted.
- No resource metadata, physical-profile cache, tree index, parent/child relationship or filesystem entry is modified.
- Result tuples retain references to original resources; no clones are created.
- Result ordering is stable depth-first preorder.
- If traversal detects malformed hierarchy state, the existing traversal exception propagates. Query execution must not return a partial result disguised as complete.
- If a caller needs physical values that are not cached, they must explicitly populate or inspect them before constructing/running the query. The query itself remains model-only.

## 10. Security and platform considerations

- Query expressions are data, not executable code.
- Field names are resolved through a fixed registry; caller-provided attribute paths are prohibited.
- Glob matching is limited to a single resource name/filename, not an arbitrary filesystem path.
- Extension and format classification are hints only and must never be used as a content validation or execution-security boundary.
- Cached permissions are observations, not authorization decisions.
- Native permission and attribute semantics remain provider-specific; unsupported or absent values produce UNKNOWN rather than fabricated cross-platform interpretations.
- Symbolic links are included only as terminal modeled resources. Queries never follow their targets.
- Resource names, metadata values and native attributes are compared as data and are never interpreted as code or shell expressions.

## 11. Acceptance tests

Tests must cover:

1. Querying a root resource and descendants in deterministic preorder, including terminal File and SymbolicLink roots.
2. Exact resource-type, name, filename, extension, format and relative-depth predicates.
3. Numeric size/allocation comparisons and timestamp comparisons with timezone validation.
4. Permissions, numeric ownership and native-attribute predicates without cross-platform reinterpretation.
5. Case-sensitive name/glob behavior and case-insensitive extension normalization.
6. AND/OR nesting and the complete three-valued truth tables.
7. Missing cache, missing profile fields and inapplicable resource fields producing UNKNOWN, not FALSE.
8. Correct `IndeterminateMatch.fields` propagation through nested expressions.
9. Constructor validation for unknown fields, operators, types, empty expressions and invalid values.
10. Preservation of the existing `find(resource, target)` exact-name behavior.
11. Source hierarchy, resource identities, metadata, cache, indexes and physical filesystem remaining unchanged.
12. A provider spy proving that query construction and execution perform no provider calls.
13. Malformed hierarchy state propagating existing walker exceptions without returning partial results.
14. Packaging/import tests for all public query types and functions.

## 12. Deferred decisions

- Whether a later API should materialize a detached filtered hierarchy from a `QueryResult`; the first increment returns original resource references only.
- Whether callers need explicit negation, sorting, pagination, indexes or reusable compiled plans.
- Whether application-supplied format registries should be supported.
- Whether queries over multiple independent roots should accept `FSResourceTree` directly; the first increment targets one resource subtree.

These decisions must not weaken the initial contract or delay its testable implementation.
