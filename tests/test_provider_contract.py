from datetime import datetime, timezone
from pathlib import Path

import pytest

from fsresourcetree import (
    Directory,
    File,
    FilesystemProvider,
    FilesystemProviderProtocol,
    PhysicalProfile,
    FinalEntryHandling,
    NamespaceAtomicity,
    ObjectIdentity,
    OperationGuarantees,
    PartialEffects,
    PathAnchoring,
    ProviderCapabilities,
    UnsupportedOperationError,
)
from fsresourcetree.operations import create, delete, exists, profile


class StructuralProvider:
    """Test provider that implements the contract without inheriting a base."""

    capabilities = ProviderCapabilities(
        platform="test",
        filesystem=None,
        path_anchoring=PathAnchoring.VALIDATED_PATH,
        operations=frozenset({"create", "exists", "delete", "delete_tree", "purge", "profile"}),
        metadata_fields=frozenset({"exists", "entry_type", "size"}),
        operation_guarantees={
            name: OperationGuarantees(path_anchoring=PathAnchoring.VALIDATED_PATH)
            for name in {"create", "exists", "delete", "delete_tree", "purge", "profile"}
        },
    )

    def __init__(self):
        self.created = []

    def create(self, resource):
        self.created.append(resource)
        return Path(resource.name)

    def exists(self, resource):
        return True

    def delete(self, resource):
        return True

    def delete_tree(self, resource):
        return True

    def purge(self, directory):
        return True

    def profile(self, resource):
        return PhysicalProfile(exists=True, observed_at=datetime.now(timezone.utc))


def test_local_provider_exposes_immutable_runtime_capabilities(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    logical_root = Directory("root")
    provider = FilesystemProvider(root, resource_root=logical_root)

    capabilities = provider.capabilities

    assert isinstance(provider, FilesystemProviderProtocol)
    assert capabilities.platform
    assert capabilities.filesystem is None
    assert capabilities.path_anchoring is provider.path_anchoring
    assert {"create", "exists", "delete", "delete_tree", "purge", "profile"} <= capabilities.operations
    assert {"exists", "entry_type", "size", "permissions"} <= capabilities.metadata_fields
    try:
        capabilities.platform = "changed"
    except (AttributeError, TypeError):
        pass
    else:
        raise AssertionError("provider capabilities must be immutable")


def test_operation_services_accept_structural_provider_implementations():
    provider = StructuralProvider()
    root = Directory("root")
    file = File("report", parent=root)

    assert isinstance(provider, FilesystemProviderProtocol)
    assert create(file, provider=provider) is True
    assert provider.created == [file]
    assert exists(file, provider=provider) is True
    assert profile(file, provider=provider).exists is True


def test_capabilities_freeze_mutable_inputs():
    operations = {"exists"}
    metadata_fields = {"size"}
    capabilities = ProviderCapabilities(
        platform="test",
        filesystem=None,
        path_anchoring=PathAnchoring.VALIDATED_PATH,
        operations=operations,
        metadata_fields=metadata_fields,
        operation_guarantees={
            "exists": OperationGuarantees(path_anchoring=PathAnchoring.VALIDATED_PATH)
        },
    )

    operations.add("delete")
    metadata_fields.add("permissions")

    assert capabilities.operations == frozenset({"exists"})
    assert capabilities.metadata_fields == frozenset({"size"})


def test_local_provider_identifies_termux_environment(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    monkeypatch.setenv("TERMUX_VERSION", "0.118.0")
    provider = FilesystemProvider(root, resource_root=Directory("root"))

    assert provider.capabilities.platform == "termux"


class CreateOnlyProvider:
    capabilities = ProviderCapabilities(
        platform="test",
        filesystem=None,
        path_anchoring=PathAnchoring.VALIDATED_PATH,
        operations=frozenset({"create"}),
        metadata_fields=frozenset(),
        operation_guarantees={
            "create": OperationGuarantees(path_anchoring=PathAnchoring.VALIDATED_PATH)
        },
    )

    def create(self, resource):
        return Path(resource.name)


def test_provider_protocol_does_not_require_unsupported_methods():
    provider = CreateOnlyProvider()
    file = File("report", parent=Directory("root"))

    assert create(file, provider=provider) is True
    try:
        delete(file, provider=provider)
    except UnsupportedOperationError as error:
        assert "delete" in str(error)
    else:
        raise AssertionError("unsupported provider operation must fail explicitly")


def test_directory_scan_observation_records_are_immutable_and_validated():
    from dataclasses import FrozenInstanceError
    from fsresourcetree.providers import (
        DirectoryEntryObservation, DirectoryScanObservation,
    )

    info = Path(".").stat()
    entry = DirectoryEntryObservation(name="entry", info=info, mount_id=9)
    observation = DirectoryScanObservation(parent_mount_id=7, entries=[entry])

    assert observation.entries == (entry,)
    assert observation.parent_mount_id == 7
    with pytest.raises(FrozenInstanceError):
        entry.mount_id = 10
    with pytest.raises(ValueError):
        DirectoryEntryObservation(name="entry", info=info, mount_id=-1)
    with pytest.raises(TypeError):
        DirectoryScanObservation(parent_mount_id=7, entries=[object()])


def test_path_anchoring_requires_a_typed_value():
    with pytest.raises(TypeError, match="PathAnchoring"):
        ProviderCapabilities(
            platform="test",
            filesystem=None,
            path_anchoring="descriptor_relative",
            operations=frozenset(),
            metadata_fields=frozenset(),
        )


def test_local_provider_reports_actual_path_anchoring(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    provider = FilesystemProvider(root, resource_root=Directory("root"))

    assert provider.path_anchoring in {
        PathAnchoring.DESCRIPTOR_RELATIVE,
        PathAnchoring.VALIDATED_PATH,
    }
    assert provider.capabilities.path_anchoring is provider.path_anchoring


def test_operation_guarantees_are_typed_immutable_and_scoped():
    guarantees = {
        "delete": OperationGuarantees(
            path_anchoring=PathAnchoring.DESCRIPTOR_RELATIVE,
            final_entry=FinalEntryHandling.NO_FOLLOW,
            object_identity=ObjectIdentity.PINNED_FOR_MUTATION,
            atomicity=NamespaceAtomicity.MULTI_STEP_NON_ATOMIC,
            partial_effects=PartialEffects.PARTIAL_EFFECTS_REPORTED_AND_PRESERVED,
        )
    }
    capabilities = ProviderCapabilities(
        platform="test",
        filesystem=None,
        path_anchoring=PathAnchoring.DESCRIPTOR_RELATIVE,
        operations={"delete"},
        metadata_fields=set(),
        operation_guarantees=guarantees,
    )

    guarantees.clear()
    assert set(capabilities.operation_guarantees) == {"delete"}
    assert capabilities.operation_guarantees["delete"].final_entry is FinalEntryHandling.NO_FOLLOW
    with pytest.raises(TypeError):
        capabilities.operation_guarantees["delete"] = OperationGuarantees(
            path_anchoring=PathAnchoring.VALIDATED_PATH
        )
    from dataclasses import FrozenInstanceError
    with pytest.raises(FrozenInstanceError):
        capabilities.operation_guarantees["delete"].final_entry = FinalEntryHandling.FOLLOW
    with pytest.raises(TypeError):
        OperationGuarantees(
            path_anchoring=PathAnchoring.DESCRIPTOR_RELATIVE,
            final_entry="no_follow",
        )


def test_operation_guarantees_must_reference_supported_operations():
    with pytest.raises(ValueError, match="not a supported operation"):
        ProviderCapabilities(
            platform="test",
            filesystem=None,
            path_anchoring=PathAnchoring.VALIDATED_PATH,
            operations={"exists"},
            metadata_fields=set(),
            operation_guarantees={
                "delete": OperationGuarantees(
                    path_anchoring=PathAnchoring.VALIDATED_PATH
                )
            },
        )


def test_local_provider_declares_operation_scoped_guarantees(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    provider = FilesystemProvider(root, resource_root=Directory("root"))

    capabilities = provider.capabilities
    guarantees = capabilities.operation_guarantees

    assert set(guarantees) == capabilities.operations
    assert guarantees["move"].path_anchoring is capabilities.path_anchoring
    assert guarantees["move"].final_entry is FinalEntryHandling.NO_FOLLOW
    assert guarantees["move"].object_identity is ObjectIdentity.PATH_LOOKUP_ONLY
    assert guarantees["copy_file"].final_entry is FinalEntryHandling.NO_FOLLOW
    assert guarantees["delete"].final_entry is FinalEntryHandling.NO_FOLLOW
    assert guarantees["delete_tree"].atomicity is NamespaceAtomicity.MULTI_STEP_NON_ATOMIC
    assert guarantees["purge"].atomicity is NamespaceAtomicity.MULTI_STEP_NON_ATOMIC

    if provider.path_anchoring is PathAnchoring.DESCRIPTOR_RELATIVE:
        assert guarantees["copy_file"].object_identity is ObjectIdentity.CREATION_TOKEN_FOR_ROLLBACK
        assert guarantees["create_exclusive"].object_identity is ObjectIdentity.CREATION_TOKEN_FOR_ROLLBACK
        assert guarantees["delete"].object_identity is ObjectIdentity.PINNED_FOR_MUTATION
        assert guarantees["purge"].partial_effects is PartialEffects.PARTIAL_EFFECTS_REPORTED_AND_PRESERVED
    else:
        assert guarantees["copy_file"].object_identity is ObjectIdentity.PATH_LOOKUP_ONLY
        assert guarantees["create_exclusive"].object_identity is ObjectIdentity.PATH_LOOKUP_ONLY
        assert guarantees["delete"].object_identity is ObjectIdentity.PATH_LOOKUP_ONLY
        assert guarantees["purge"].partial_effects is PartialEffects.PARTIAL_EFFECTS_POSSIBLE


def test_every_advertised_operation_requires_a_guarantee_record():
    with pytest.raises(ValueError, match="every supported operation requires"):
        ProviderCapabilities(
            platform="test",
            filesystem=None,
            path_anchoring=PathAnchoring.VALIDATED_PATH,
            operations={"exists"},
            metadata_fields=set(),
        )
