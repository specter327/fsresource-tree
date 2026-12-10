import json
from datetime import datetime, timedelta, timezone

import pytest

from fsresourcetree import (
    Directory,
    File,
    SCHEMA_ID,
    SCHEMA_VERSION,
    SymbolicLink,
    filesystem_to_dict,
    filesystem_to_json,
)
from fsresourcetree.profile import PhysicalProfile


def _tree():
    root = Directory("root")
    folder = Directory("nested", parent=root)
    File("report", extension="PDF", parent=root)
    File("archive.tar", extension="gz", parent=folder)
    File("README", parent=folder)
    SymbolicLink("shortcut", "../target", parent=root)
    return root, folder


def test_mapping_exports_versioned_schema_and_resource_fields():
    root, folder = _tree()
    document = filesystem_to_dict(root)

    assert list(document) == ["schema", "schema_version", "root"]
    assert document["schema"] == SCHEMA_ID
    assert document["schema_version"] == SCHEMA_VERSION == 1

    record = document["root"]
    assert record["type"] == "directory"
    assert record["uid"] == root.uid
    assert record["name"] == "root"
    assert record["children_truncated"] is False
    assert [child["name"] for child in record["children"]] == [
        "nested", "report", "shortcut"
    ]

    nested = record["children"][0]
    assert nested["uid"] == folder.uid
    assert [child["filename"] for child in nested["children"]] == [
        "archive.tar.gz", "README"
    ]
    assert nested["children"][0]["extension"] == "gz"
    assert nested["children"][1]["extension"] is None
    assert record["children"][1]["filename"] == "report.PDF"
    assert record["children"][2]["target"] == "../target"


def test_file_and_symbolic_link_are_valid_document_roots():
    file = File("archive.tar", extension="gz")
    link = SymbolicLink("shortcut", "../target")

    file_record = filesystem_to_dict(file)["root"]
    link_record = filesystem_to_dict(link)["root"]

    assert file_record["filename"] == "archive.tar.gz"
    assert file_record["extension"] == "gz"
    assert link_record["type"] == "symbolic_link"
    assert link_record["target"] == "../target"


def test_depth_limit_marks_only_directories_with_omitted_children():
    root, _ = _tree()
    record = filesystem_to_dict(root, max_depth=0)["root"]

    assert record["children"] == []
    assert record["children_truncated"] is True

    empty_record = filesystem_to_dict(Directory("empty"), max_depth=0)["root"]
    assert empty_record["children"] == []
    assert empty_record["children_truncated"] is False


def test_positive_depth_limit_preserves_boundary_nodes():
    root, _ = _tree()
    record = filesystem_to_dict(root, max_depth=1)["root"]

    assert [child["name"] for child in record["children"]] == [
        "nested", "report", "shortcut"
    ]
    nested = record["children"][0]
    assert nested["children"] == []
    assert nested["children_truncated"] is True
    assert record["children"][1]["filename"] == "report.PDF"
    assert "children_truncated" not in record["children"][1]


def test_depth_boundary_does_not_iterate_child_objects(monkeypatch):
    root = Directory("root")
    child = Directory("child", parent=root)

    class ExplosiveChildren:
        def __iter__(self):
            raise AssertionError("boundary child was inspected")

        def __len__(self):
            return 1

    monkeypatch.setattr(
        Directory,
        "children",
        property(lambda self: ExplosiveChildren() if self is child else [child]),
    )

    record = filesystem_to_dict(root, max_depth=0)["root"]
    assert record["children"] == []
    assert record["children_truncated"] is True


def test_json_is_deterministic_unicode_and_round_trips_adversarial_strings():
    root = Directory('root "quoted"\\name\n雪')
    File('clip "one"\\two\n雪', extension="MP4", parent=root)
    SymbolicLink("link", 'target "quoted"\\line\n雪', parent=root)

    first = filesystem_to_json(root)
    assert first == filesystem_to_json(root)
    assert "雪" in first
    assert json.loads(first) == filesystem_to_dict(root)


def test_compact_json_uses_no_indentation():
    result = filesystem_to_json(File("movie", extension="mp4"), indent=None)
    assert "\n" not in result
    assert json.loads(result)["root"]["filename"] == "movie.mp4"


def test_cached_physical_profile_is_opt_in_and_preserves_nulls():
    resource = File("movie", extension="mp4")
    observed = datetime(2026, 12, 7, tzinfo=timezone.utc)
    resource._physical_profile = PhysicalProfile(
        exists=False,
        observed_at=observed,
        entry_type=None,
        size=None,
        native_attributes=(("zeta", 2), ("alpha", 1)),
    )

    assert "physical_profile" not in filesystem_to_dict(resource)["root"]
    exported = filesystem_to_dict(
        resource, include_physical_profile=True
    )["root"]["physical_profile"]

    assert list(exported) == [
        "exists", "observed_at", "entry_type", "size", "allocated_size",
        "preferred_io_block_size", "last_access_time", "last_modified_time",
        "creation_time", "metadata_change_time", "permissions", "owner_id",
        "group_id", "device_id", "inode", "link_count", "native_attributes",
    ]
    assert exported["exists"] is False
    assert exported["observed_at"] == observed.isoformat()
    assert exported["size"] is None
    assert exported["native_attributes"] == {"alpha": 1, "zeta": 2}


def test_cached_profile_rejects_duplicate_native_attribute_keys():
    resource = File("movie", extension="mp4")
    resource._physical_profile = PhysicalProfile(
        exists=True,
        observed_at=datetime.now(timezone.utc),
        native_attributes=(("flag", 1), ("flag", 2)),
    )
    with pytest.raises(ValueError, match="duplicate"):
        filesystem_to_dict(resource, include_physical_profile=True)


def test_cached_profile_rejects_boolean_integer_values():
    resource = File("movie", extension="mp4")
    resource._physical_profile = PhysicalProfile(
        exists=True,
        observed_at=datetime.now(timezone.utc),
        size=True,
    )
    with pytest.raises(TypeError, match="size"):
        filesystem_to_dict(resource, include_physical_profile=True)


def test_cached_profile_observation_timestamp_must_be_utc():
    resource = File("movie", extension="mp4")
    resource._physical_profile = PhysicalProfile(
        exists=True,
        observed_at=datetime.now(timezone(timedelta(hours=1))),
    )
    with pytest.raises(ValueError, match="must be UTC"):
        filesystem_to_dict(resource, include_physical_profile=True)


def test_cached_profile_requires_observation_timestamp():
    resource = File("movie", extension="mp4")
    resource._physical_profile = PhysicalProfile(
        exists=True,
        observed_at=None,
    )
    with pytest.raises(ValueError, match="observed_at is required"):
        filesystem_to_dict(resource, include_physical_profile=True)


def test_export_is_model_only_and_does_not_require_provider(monkeypatch):
    root, _ = _tree()

    def forbidden(*args, **kwargs):
        raise AssertionError("physical filesystem operation must not be called")

    monkeypatch.setattr(Directory, "scan", forbidden)
    monkeypatch.setattr(Directory, "profile", forbidden)
    monkeypatch.setattr(Directory, "filesystem_profile", forbidden)
    monkeypatch.setattr(File, "profile", forbidden)
    monkeypatch.setattr(Directory, "compare", forbidden)

    filesystem_to_dict(root)
    filesystem_to_json(root)


@pytest.mark.parametrize("value", [-1, True, 1.5, "1"])
def test_invalid_max_depth_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        filesystem_to_dict(Directory("root"), max_depth=value)


@pytest.mark.parametrize("value", [-1, True, 1.5, "2"])
def test_invalid_indent_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        filesystem_to_json(File("item"), indent=value)


def test_invalid_options_and_unsupported_subclasses_are_rejected():
    class SpecializedFile(File):
        pass

    with pytest.raises(TypeError, match="include_physical_profile"):
        filesystem_to_dict(Directory("root"), include_physical_profile=1)
    with pytest.raises(TypeError, match="Directory, File or SymbolicLink"):
        filesystem_to_dict(SpecializedFile("item"))


def test_generic_serialization_is_unchanged_by_filesystem_export():
    root, _ = _tree()
    before = root.to_dict()
    filesystem_to_dict(root)
    assert root.to_dict() == before



@pytest.mark.parametrize(
    "field",
    [
        "last_access_time",
        "last_modified_time",
        "creation_time",
        "metadata_change_time",
    ],
)
def test_cached_profile_rejects_naive_optional_datetimes(field):
    resource = File("movie", extension="mp4")
    values = {
        "exists": True,
        "observed_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
        field: datetime(2026, 12, 7),
    }
    resource._physical_profile = PhysicalProfile(**values)

    with pytest.raises(ValueError, match=f"{field} must be timezone-aware"):
        filesystem_to_dict(resource, include_physical_profile=True)


@pytest.mark.parametrize(
    ("field", "value", "error", "message"),
    [
        ("entry_type", 7, TypeError, "entry_type"),
        ("exists", 1, TypeError, "exists"),
        ("size", 1.5, TypeError, "size"),
        ("allocated_size", True, TypeError, "allocated_size"),
        ("preferred_io_block_size", "4096", TypeError, "preferred_io_block_size"),
        ("permissions", False, TypeError, "permissions"),
        ("owner_id", 1.5, TypeError, "owner_id"),
        ("group_id", True, TypeError, "group_id"),
        ("device_id", "1", TypeError, "device_id"),
        ("inode", False, TypeError, "inode"),
        ("link_count", 2.5, TypeError, "link_count"),
        ("native_attributes", ["flag", 1], TypeError, "native_attributes"),
    ],
)
def test_cached_profile_rejects_invalid_field_types(field, value, error, message):
    resource = File("movie", extension="mp4")
    values = {
        "exists": True,
        "observed_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
    }
    values[field] = value
    resource._physical_profile = PhysicalProfile(**values)

    with pytest.raises(error, match=message):
        filesystem_to_dict(resource, include_physical_profile=True)


@pytest.mark.parametrize(
    "native_attributes",
    [
        (("flag", True),),
        (("flag", 1.5),),
        ((1, 1),),
        (("flag", 1, "extra"),),
    ],
)
def test_cached_profile_rejects_invalid_native_attribute_entries(native_attributes):
    resource = File("movie", extension="mp4")
    resource._physical_profile = PhysicalProfile(
        exists=True,
        observed_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
        native_attributes=native_attributes,
    )

    with pytest.raises(TypeError, match="native_attributes"):
        filesystem_to_dict(resource, include_physical_profile=True)


def test_export_rejects_duplicate_child_references(monkeypatch):
    root = Directory("root")
    child = Directory("child", parent=root)
    monkeypatch.setattr(Directory, "children", property(
        lambda self: [child, child] if self is root else []
    ))

    with pytest.raises(ValueError, match="duplicate child reference"):
        filesystem_to_dict(root)


def test_export_rejects_parent_child_mismatch(monkeypatch):
    root = Directory("root")
    child = Directory("child")
    monkeypatch.setattr(Directory, "children", property(
        lambda self: [child] if self is root else []
    ))

    with pytest.raises(ValueError, match="inconsistent parent/child"):
        filesystem_to_dict(root)


def test_export_rejects_cycles(monkeypatch):
    root = Directory("root")
    child = Directory("child")
    children = {id(root): [child], id(child): [root]}
    parents = {id(root): child, id(child): root}

    monkeypatch.setattr(
        Directory, "children", property(lambda self: children[id(self)])
    )
    monkeypatch.setattr(
        Directory, "parent", property(lambda self: parents[id(self)])
    )

    with pytest.raises(ValueError, match="cycle or duplicate reference"):
        filesystem_to_dict(root)
