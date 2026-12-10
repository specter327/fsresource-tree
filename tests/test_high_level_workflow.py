from fsresourcetree import Directory, File, resource_from_path
from examples.high_level_workflow import analyze


def test_high_level_workflow_keeps_model_and_physical_stages_separate(tmp_path):
    (tmp_path / "notes.txt").write_text("fixture", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"not inspected by fsresourcetree")

    root = resource_from_path(tmp_path)
    assert isinstance(root, Directory)
    stale = File("stale", "txt", parent=root)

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
        provider = root.filesystem_provider

        def forbidden(*args, **kwargs):
            raise AssertionError("model-only query attempted physical I/O")

        original_exists = provider.exists
        original_scan = provider.scan_entries
        provider.exists = forbidden
        provider.scan_entries = forbidden
        try:
            from fsresourcetree import AllOf, FieldPredicate, query_resources

            model_only = query_resources(
                root,
                AllOf(
                    FieldPredicate("resource_type", "eq", "file"),
                    FieldPredicate("extension", "eq", "txt"),
                ),
            )
            assert model_only.matched == query_result.matched
        finally:
            provider.exists = original_exists
            provider.scan_entries = original_scan
    finally:
        root.close_provider()
