from __future__ import annotations

import pytest

from fsresourcetree import Directory, File, SymbolicLink
from fsresourcetree.query import FieldPredicate
from fsresourcetree.renderers import mermaid, text_tree


def make_hierarchy() -> Directory:
    root = Directory("root", uid="root")
    documents = Directory("documents", parent=root, uid="documents")
    File("design", extension="md", parent=documents, uid="design")
    File("notes", extension="txt", parent=root, uid="notes")
    SymbolicLink("shortcut", target="../outside", parent=root, uid="shortcut")
    return root


def test_text_tree_renders_types_and_hierarchy() -> None:
    rendered = text_tree(make_hierarchy(), show_type=True)
    assert rendered.splitlines() == [
        "[DIR] root",
        "├── [DIR] documents",
        "│   └── [FILE] design.md",
        "├── [FILE] notes.txt",
        "└── [LINK] shortcut -> ../outside",
    ]


def test_text_tree_supports_ascii_and_depth_limit() -> None:
    root = make_hierarchy()
    assert text_tree(root, style="ascii", max_depth=1).splitlines() == [
        "root",
        "|-- documents",
        "|-- notes.txt",
        "\\-- shortcut -> ../outside",
    ]
    assert text_tree(root, max_depth=0) == "root"


def test_text_tree_hides_root_without_losing_children() -> None:
    root = make_hierarchy()
    assert text_tree(root, show_root=False).splitlines() == [
        "├── documents",
        "│   └── design.md",
        "├── notes.txt",
        "└── shortcut -> ../outside",
    ]
    assert text_tree(File("single.txt"), show_root=False) == ""


def test_text_tree_escapes_terminal_control_characters() -> None:
    root = Directory("root\n\x1b[31m")
    File("bad\nname", parent=root)
    rendered = text_tree(root)
    assert "\\n" in rendered
    assert "\\x1b" in rendered
    assert "\x1b" not in rendered


def test_mermaid_uses_distinct_shapes_and_terminal_symlink() -> None:
    source = mermaid(make_hierarchy())
    assert source.startswith("flowchart TD")
    assert 'n726f6f74(["root"])' in source
    assert '["notes.txt"]' in source
    assert '[/"shortcut → ../outside"/]' in source
    assert "classDef directory" in source
    assert "classDef file" in source
    assert "classDef symbolic_link" in source
    assert source.count(" --> ") == 4


def test_mermaid_depth_and_query_filter_keep_ancestor_connectors() -> None:
    root = make_hierarchy()
    query = FieldPredicate("extension", "eq", "md")
    source = mermaid(root, query=query)
    assert '(["root"])' in source
    assert '(["documents"])' in source
    assert '["design.md"]' in source
    assert "notes.txt" not in source
    assert "shortcut" not in source

    shallow = mermaid(root, max_depth=1)
    assert "design.md" not in shallow


def test_query_unknown_policy_is_explicit() -> None:
    root = make_hierarchy()
    query = FieldPredicate("size", "gt", 0)
    assert mermaid(root, query=query, unknown="omit") == ""
    assert "root" in mermaid(root, query=query, unknown="include")
    with pytest.raises(ValueError, match="indeterminate"):
        mermaid(root, query=query, unknown="error")


@pytest.mark.parametrize("max_depth", [-1, True, 1.5])
def test_invalid_depth_is_rejected(max_depth) -> None:
    with pytest.raises(ValueError, match="max_depth"):
        mermaid(make_hierarchy(), max_depth=max_depth)

def test_mermaid_escapes_adversarial_labels() -> None:
    label = 'quote" slash' + chr(92) + " newline" + chr(10) + " control" + chr(27) + " #;|&<>"
    source = mermaid(Directory(label))
    for escaped in ("#quot;", "#92;", "#10;", "#27;", "#35;", "#59;", "#124;", "#amp;", "#lt;", "#gt;"):
        assert escaped in source
    assert chr(27) not in source
    assert chr(10) not in source.splitlines()[1]

def test_bounded_walk_does_not_validate_descendants_below_limit() -> None:
    from fsresourcetree.operations import walk

    root = Directory("root")
    nested = Directory("nested", parent=root)
    invalid_child = File("broken")
    nested._children.append(invalid_child)

    assert list(walk(root, max_depth=1)) == [root, nested]
    with pytest.raises(ValueError, match="inconsistent parent"):
        list(walk(root))


def test_bounded_query_evaluates_only_requested_depth() -> None:
    from fsresourcetree.query import query_resources

    root = make_hierarchy()
    result = query_resources(
        root, FieldPredicate("size", "gt", 0), max_depth=0
    )
    assert result.evaluated_count == 1
    assert result.indeterminate[0].resource is root

def test_scan_and_render_mermaid_example_cli(tmp_path) -> None:
    from pathlib import Path
    import subprocess
    import sys

    script = (
        Path(__file__).resolve().parents[1]
        / "examples"
        / "scan_and_render_mermaid.py"
    )
    output = tmp_path / "tree.mmd"
    completed = subprocess.run(
        [sys.executable, str(script), str(tmp_path), "--output", str(output)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert output.read_text(encoding="utf-8").startswith("flowchart TD")
    assert "completed=True" in completed.stderr
