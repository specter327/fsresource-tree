from fsresourcetree import Directory, File, filesystem_to_json, resource_from_path
from fsresourcetree.renderers import text_tree
from examples.high_level_workflow import analyze


def test_high_level_workflow_keeps_model_and_physical_stages_separate(tmp_path):
    (tmp_path / "notes.txt").write_text("fixture", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"not inspected by fsresourcetree")
    physical_before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    root = resource_from_path(tmp_path)
    assert isinstance(root, Directory)
    stale = File("stale", "bin", parent=root)

    try:
        scan_result, tree, query_result, inspections, comparison = analyze(root)

        assert scan_result.completed is True
        assert scan_result.count == 2
        assert stale in root.children  # scan is additive; it does not prune.
        assert len(tree) == 4  # root, stale model entry and two discovered files.

        assert [resource.filename() for resource in query_result.matched] == ["notes.txt"]
        assert query_result.indeterminate == ()
        assert len(inspections) == 1
        assert inspections[0].resource is query_result.matched[0]
        assert inspections[0].existence.status == "available"
        assert inspections[0].existence.value is True
        assert inspections[0].physical_profile.status == "available"
        assert inspections[0].resource.physical_profile is None  # no implicit cache update.

        assert comparison.completed is True
        assert comparison.unobserved == (stale,)
        assert comparison.unmodeled == ()
        assert comparison.type_conflicts == ()

        # Querying the resulting model is independent of the bound provider.
        def forbidden(*args, **kwargs):
            raise AssertionError("model-only query attempted provider resolution")

        from fsresourcetree import AllOf, FieldPredicate, query_resources

        original_require = Directory._require_provider
        Directory._require_provider = forbidden
        try:
            model_only = query_resources(
                root,
                AllOf(
                    FieldPredicate("resource_type", "eq", "file"),
                    FieldPredicate("extension", "eq", "txt"),
                ),
            )
            assert model_only.matched == query_result.matched
            assert "notes.txt" in text_tree(root)
            serialized = filesystem_to_json(root)
            assert '"notes.txt"' in serialized
        finally:
            Directory._require_provider = original_require
    finally:
        root.close_provider()

    assert root.filesystem_provider is None
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == physical_before
