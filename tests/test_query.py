from datetime import datetime, timezone

import pytest

from fsresourcetree import Directory, File, PhysicalProfile, SymbolicLink
from fsresourcetree.query import (
    AllOf,
    AnyOf,
    FieldPredicate,
    IndeterminateMatch,
    QueryResult,
    query_resources,
)


def _profile(**values):
    return PhysicalProfile(
        exists=True,
        observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        **values,
    )


def test_query_returns_depth_first_preorder_and_includes_root():
    root = Directory("root")
    first = Directory("first", parent=root)
    File("report", "pdf", parent=first)
    second = Directory("second", parent=root)
    File("notes", "txt", parent=second)

    result = query_resources(root, FieldPredicate("depth", "gte", 0))

    assert [resource.name for resource in result.matched] == [
        "root", "first", "report", "second", "notes"
    ]
    assert result.evaluated_count == 5
    assert result.not_matched_count == 0


def test_query_supports_terminal_file_and_symbolic_link_roots():
    file = File("report", "PDF")
    link = SymbolicLink("shortcut", "target")

    assert query_resources(file, FieldPredicate("filename", "eq", "report.PDF")).matched == (file,)
    assert query_resources(link, FieldPredicate("resource_type", "eq", "symbolic_link")).matched == (link,)


def test_query_supports_file_names_extensions_and_format_categories():
    root = Directory("root")
    pdf = File("Report", "PDF", parent=root)
    document_text = File("notes", "txt", parent=root)
    File("image", "unknown", parent=root)

    result = query_resources(
        root,
        AnyOf(
            FieldPredicate("extension", "eq", ".pdf"),
            FieldPredicate("format", "eq", "document"),
        ),
    )

    assert result.matched == (pdf, document_text)
    assert result.indeterminate == (
        IndeterminateMatch(root, ("extension", "format")),
        IndeterminateMatch(next(node for node in root.children if node.name == "image"), ("format",)),
    )


def test_query_supports_string_glob_and_membership_operators():
    root = Directory("root")
    alpha = File("alpha-report", "txt", parent=root)
    File("beta-report", "txt", parent=root)

    result = query_resources(
        root,
        AllOf(
            FieldPredicate("name", "glob", "alpha-*"),
            FieldPredicate("extension", "in", {".TXT", "md"}),
        ),
    )

    assert result.matched == (alpha,)


def test_query_supports_cached_numeric_and_timestamp_metadata():
    root = Directory("root")
    small = File("small", "bin", parent=root)
    large = File("large", "bin", parent=root)
    small._physical_profile = _profile(size=10, allocated_size=16)
    large._physical_profile = _profile(size=2048, allocated_size=4096)

    result = query_resources(
        root,
        AllOf(
            FieldPredicate("size", "gte", 1024),
            FieldPredicate("allocated_size", "gte", 2048),
        ),
    )

    assert result.matched == (large,)
    assert result.indeterminate == (IndeterminateMatch(root, ("allocated_size", "size")),)


def test_query_supports_permissions_bits_ownership_and_native_attributes():
    root = Directory("root")
    item = File("script", "sh", parent=root)
    item._physical_profile = _profile(
        permissions=0o755,
        owner_id=1000,
        group_id=1001,
        native_attributes=(("st_flags", 3),),
    )

    expression = AllOf(
        FieldPredicate("permissions", "has_bits", 0o100),
        FieldPredicate("owner_id", "eq", 1000),
        FieldPredicate("native_attributes", "contains", ("st_flags", 3)),
    )

    assert query_resources(root, expression).matched == (item,)


def test_missing_or_inapplicable_physical_values_are_unknown():
    root = Directory("root")
    file = File("plain", "txt", parent=root)
    directory = Directory("folder", parent=root)

    result = query_resources(root, FieldPredicate("size", "gt", 0))

    assert result.matched == ()
    assert result.evaluated_count == 3
    assert result.indeterminate == (
        IndeterminateMatch(root, ("size",)),
        IndeterminateMatch(file, ("size",)),
        IndeterminateMatch(directory, ("size",)),
    )
    assert result.not_matched_count == 0


def test_three_valued_logic_discards_irrelevant_unknown_branches():
    root = Directory("root")
    file = File("small", "txt", parent=root)
    file._physical_profile = _profile(size=1)

    # FALSE AND UNKNOWN is FALSE; TRUE OR UNKNOWN is TRUE.
    false_and_unknown = AllOf(
        FieldPredicate("name", "eq", "not-root"),
        FieldPredicate("size", "gt", 0),
    )
    true_or_unknown = AnyOf(
        FieldPredicate("resource_type", "eq", "directory"),
        FieldPredicate("size", "gt", 0),
    )

    assert query_resources(root, false_and_unknown).not_matched_count == 2
    assert query_resources(root, true_or_unknown).matched == (root, file)


def test_unknown_fields_are_propagated_only_when_the_final_result_is_unknown():
    root = Directory("root")
    file = File("item", "txt", parent=root)

    result = query_resources(
        root,
        AllOf(
            FieldPredicate("size", "gt", 0),
            AnyOf(
                FieldPredicate("owner_id", "eq", 10),
                FieldPredicate("group_id", "eq", 10),
            ),
        ),
    )

    assert result.indeterminate[0].fields == ("group_id", "owner_id", "size")
    assert result.indeterminate[1].fields == ("group_id", "owner_id", "size")


@pytest.mark.parametrize(
    ("field", "operator", "value", "error"),
    [
        ("unknown", "eq", 1, ValueError),
        ("size", "matches", 1, ValueError),
        ("size", "contains", 1, ValueError),
        ("name", "gte", "x", ValueError),
        ("permissions", "has_bits", True, TypeError),
        ("size", "eq", True, TypeError),
        ("last_modified_time", "eq", datetime(2026, 1, 1), ValueError),
        ("format", "eq", "application/pdf", ValueError),
        ("native_attributes", "contains", ("", 1), TypeError),
    ],
)
def test_predicate_rejects_invalid_field_operator_and_value(field, operator, value, error):
    with pytest.raises(error):
        FieldPredicate(field, operator, value)


def test_logical_expressions_reject_empty_or_invalid_children():
    with pytest.raises(ValueError):
        AllOf()
    with pytest.raises(ValueError):
        AnyOf()
    with pytest.raises(TypeError):
        AllOf(object())


def test_query_rejects_invalid_roots_and_expressions():
    with pytest.raises(TypeError):
        query_resources(object(), FieldPredicate("name", "eq", "x"))
    with pytest.raises(TypeError):
        query_resources(Directory("root"), object())


def test_query_does_not_call_providers_or_inspection(monkeypatch):
    root = Directory("root")
    File("item", "txt", parent=root)

    def forbidden(*args, **kwargs):
        raise AssertionError("query attempted a provider-backed operation")

    monkeypatch.setattr(Directory, "_require_provider", forbidden)
    monkeypatch.setattr(File, "_require_provider", forbidden)
    monkeypatch.setattr(Directory, "profile", forbidden)
    monkeypatch.setattr(File, "profile", forbidden)
    monkeypatch.setattr(Directory, "inspect", forbidden)
    monkeypatch.setattr(File, "inspect", forbidden)

    result = query_resources(root, FieldPredicate("name", "eq", "item"))

    assert len(result.matched) == 1


def test_query_does_not_mutate_model_or_cached_profiles():
    root = Directory("root")
    item = File("item", "txt", parent=root)
    profile = _profile(size=7)
    item._physical_profile = profile
    children_before = tuple(root.children)
    parent_before = item.parent
    metadata_before = dict(item.metadata)

    query_resources(root, FieldPredicate("size", "eq", 7))

    assert tuple(root.children) == children_before
    assert item.parent is parent_before
    assert item.metadata == metadata_before
    assert item.physical_profile is profile


def test_malformed_hierarchy_errors_propagate_without_partial_result():
    root = Directory("root")
    child = File("child", parent=root)
    root._children.append(child)

    with pytest.raises(ValueError, match="duplicate child"):
        query_resources(root, FieldPredicate("name", "eq", "root"))


def test_query_result_is_immutable_and_counts_definite_non_matches():
    root = Directory("root")
    File("other", parent=root)

    result = query_resources(root, FieldPredicate("name", "eq", "root"))

    assert isinstance(result, QueryResult)
    assert result.matched == (root,)
    assert result.not_matched_count == 1
    with pytest.raises(AttributeError):
        result.evaluated_count = 10


def test_three_valued_truth_tables_for_all_of_and_any_of():
    root = Directory("root")
    cases = {
        "tt": (1, 7),
        "tf": (1, 8),
        "tu": (1, None),
        "ft": (2, 7),
        "ff": (2, 8),
        "fu": (2, None),
        "ut": (None, 7),
        "uf": (None, 8),
        "uu": (None, None),
    }
    resources = {}
    for name, (size, owner) in cases.items():
        item = File(name, parent=root)
        item._physical_profile = _profile(size=size, owner_id=owner)
        resources[name] = item

    size_is_one = FieldPredicate("size", "eq", 1)
    owner_is_seven = FieldPredicate("owner_id", "eq", 7)
    conjunction = query_resources(root, AllOf(size_is_one, owner_is_seven))
    disjunction = query_resources(root, AnyOf(size_is_one, owner_is_seven))

    def statuses(result):
        found = {item.name: "true" for item in result.matched}
        found.update({item.resource.name: "unknown" for item in result.indeterminate})
        for name in resources:
            found.setdefault(name, "false")
        return found

    assert {name: statuses(conjunction)[name] for name in cases} == {
        "tt": "true", "tf": "false", "tu": "unknown",
        "ft": "false", "ff": "false", "fu": "false",
        "ut": "unknown", "uf": "false", "uu": "unknown",
    }
    assert {name: statuses(disjunction)[name] for name in cases} == {
        "tt": "true", "tf": "true", "tu": "true",
        "ft": "true", "ff": "false", "fu": "unknown",
        "ut": "true", "uf": "unknown", "uu": "unknown",
    }


def test_query_compares_aware_timestamps_after_utc_normalization():
    root = Directory("root")
    earlier = File("earlier", parent=root)
    later = File("later", parent=root)
    earlier._physical_profile = _profile(
        last_modified_time=datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    later._physical_profile = _profile(
        last_modified_time=datetime(2026, 1, 3, tzinfo=timezone.utc)
    )

    result = query_resources(
        root,
        FieldPredicate(
            "last_modified_time",
            "gte",
            datetime(2026, 1, 2, 1, tzinfo=timezone.utc),
        ),
    )

    assert result.matched == (later,)
    assert result.indeterminate == (IndeterminateMatch(root, ("last_modified_time",)),)


def test_deeply_nested_query_expressions_are_evaluated_iteratively():
    root = Directory("root")
    expression = FieldPredicate("name", "eq", "root")
    for _ in range(1500):
        expression = AllOf(expression)

    assert query_resources(root, expression).matched == (root,)


@pytest.mark.parametrize(
    ("extension", "category"),
    [
        ("TXT", "document"), ("markdown", "document"), ("tsv", "document"),
        ("pdf", "document"), ("docx", "document"), ("xlsx", "document"),
        ("epub", "document"), ("mobi", "document"),
        ("heic", "image"), ("avif", "image"),
        ("opus", "audio"), ("midi", "audio"),
        ("m2ts", "video"), ("ogv", "video"),
        ("zst", "archive"), ("txz", "archive"),
        ("swift", "code"), ("lua", "code"), ("ts", "code"),
    ],
)
def test_query_recognizes_six_category_extension_taxonomy(extension, category):
    root = Directory("root")
    item = File("item", extension, parent=root)

    result = query_resources(root, FieldPredicate("format", "eq", category))

    assert result.matched == (item,)
    assert result.indeterminate == (IndeterminateMatch(root, ("format",)),)


def test_document_category_includes_plain_text_and_office_formats():
    root = Directory("root")
    plain_text = File("notes", "txt", parent=root)
    markdown = File("readme", "md", parent=root)
    pdf = File("report", "pdf", parent=root)
    spreadsheet = File("budget", "xlsx", parent=root)
    image = File("cover", "png", parent=root)

    documents = query_resources(root, FieldPredicate("format", "eq", "document"))
    not_documents = query_resources(root, FieldPredicate("format", "ne", "document"))

    assert documents.matched == (plain_text, markdown, pdf, spreadsheet)
    assert not_documents.matched == (image,)


def test_format_membership_uses_primary_categories_and_keeps_audio_video_distinct():
    root = Directory("root")
    plain_text = File("notes", "txt", parent=root)
    pdf = File("report", "pdf", parent=root)
    image = File("cover", "jpg", parent=root)
    audio_wav = File("sound", "wav", parent=root)
    audio_ogg = File("voice", "ogg", parent=root)
    video = File("clip", "mp4", parent=root)

    result = query_resources(
        root,
        FieldPredicate("format", "in", {"document", "image", "audio"}),
    )

    assert result.matched == (plain_text, pdf, image, audio_wav, audio_ogg)
    assert video not in result.matched


@pytest.mark.parametrize(
    ("operator", "pattern"),
    [
        ("contains", "doc"),
        ("starts_with", "doc"),
        ("ends_with", "ment"),
        ("glob", "doc*"),
    ],
)
def test_format_string_matching_uses_category_label(operator, pattern):
    root = Directory("root")
    plain_text = File("notes", "txt", parent=root)
    office_document = File("report", "docx", parent=root)
    image = File("cover", "png", parent=root)

    result = query_resources(root, FieldPredicate("format", operator, pattern))

    assert result.matched == (plain_text, office_document)
    assert image not in result.matched


@pytest.mark.parametrize("category", ["", "text", "program", "application/pdf", "unknown-category"])
def test_format_predicate_rejects_unknown_categories(category):
    with pytest.raises(ValueError, match="format category"):
        FieldPredicate("format", "eq", category)
