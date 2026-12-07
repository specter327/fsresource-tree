from dataclasses import FrozenInstanceError
from datetime import timezone

import pytest

from fsresourcetree import Directory, File, FilesystemProvider
from fsresourcetree.exceptions import UnsupportedOperationError
from fsresourcetree.profile import PhysicalProfile


def _fixture(tmp_path, *, directory=False):
    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    if directory:
        target = physical / "folder"
        target.mkdir()
        resource = Directory("folder", parent=root)
    else:
        target = physical / "item"
        target.touch()
        resource = File("item", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    return physical, root, resource, provider


def test_inspect_file_reports_all_observations_without_cache_mutation(tmp_path):
    _, _, resource, provider = _fixture(tmp_path)

    result = resource.inspect()

    assert result.resource is resource
    assert result.resource_type == "file"
    assert result.existence.status == "available"
    assert result.existence.value is True
    assert result.physical_profile.status == "available"
    assert isinstance(result.physical_profile.value, PhysicalProfile)
    assert result.physical_profile.value.exists is True
    for observation in (
        result.existence, result.physical_profile,
        result.readable, result.writable, result.executable,
    ):
        assert observation.observed_at.tzinfo == timezone.utc
    assert resource.physical_profile is None
    assert result.readable.status in {"available", "unsupported"}
    assert result.writable.status in {"available", "unsupported"}
    assert result.executable.status in {"available", "unsupported"}


def test_inspect_directory_reports_directory_type(tmp_path):
    _, _, resource, provider = _fixture(tmp_path, directory=True)

    result = resource.inspect()

    assert result.resource_type == "directory"
    assert result.physical_profile.value.entry_type == "directory"


def test_inspect_missing_resource_does_not_attempt_dependent_observations(tmp_path, monkeypatch):
    physical, root, _, provider = _fixture(tmp_path)
    resource = File("missing", parent=root)
    calls = []
    monkeypatch.setattr(provider, "profile", lambda resource: calls.append("profile"))
    monkeypatch.setattr(provider, "access", lambda resource, mode: calls.append("access"))

    result = resource.inspect()

    assert result.existence.status == "available"
    assert result.existence.value is False
    for observation in (result.physical_profile, result.readable, result.writable, result.executable):
        assert observation.status == "unavailable"
        assert observation.value is None
        assert observation.observed_at is None
    assert calls == []


def test_inspect_records_independent_operational_errors_and_continues(tmp_path, monkeypatch):
    _, _, resource, provider = _fixture(tmp_path)
    original_profile = provider.profile
    original_access = provider.access
    calls = []

    def profile(target):
        calls.append("profile")
        raise PermissionError("profile denied")

    def access(target, mode):
        calls.append(mode)
        if mode == 2:
            raise OSError("write check failed")
        return True

    monkeypatch.setattr(provider, "profile", profile)
    monkeypatch.setattr(provider, "access", access)

    result = resource.inspect()

    assert result.physical_profile.status == "error"
    assert result.physical_profile.error_type == "PermissionError"
    assert result.physical_profile.error_message == "profile denied"
    assert result.readable.status == "available"
    assert result.writable.status == "error"
    assert result.executable.status == "available"
    assert len(calls) == 4


def test_inspect_false_access_is_an_available_observation(tmp_path, monkeypatch):
    _, _, resource, provider = _fixture(tmp_path)
    monkeypatch.setattr(provider, "access", lambda target, mode: False)

    result = resource.inspect()

    assert result.readable.status == "available"
    assert result.readable.value is False
    assert result.writable.value is False
    assert result.executable.value is False


def test_inspect_marks_unsupported_provider_operations(tmp_path, monkeypatch):
    _, _, resource, provider = _fixture(tmp_path)
    capabilities = provider.capabilities
    from dataclasses import replace
    monkeypatch.setattr(
        provider, "capabilities",
        replace(capabilities, operations=capabilities.operations - {"access"}),
    )

    result = resource.inspect()

    for observation in (result.readable, result.writable, result.executable):
        assert observation.status == "unsupported"
        assert observation.value is None
        assert observation.observed_at is None


def test_inspection_records_are_immutable_and_validate_states(tmp_path):
    from fsresourcetree.inspection import Observation

    observation = Observation(status="available", value=False)
    assert observation.value is False
    with pytest.raises(FrozenInstanceError):
        observation.status = "error"
    with pytest.raises(ValueError):
        Observation(status="error", value=False)
    with pytest.raises(ValueError):
        Observation(status="available", value=True, observed_at=__import__("datetime").datetime.now())


def test_inspect_rejects_symbolic_link_and_unbound_resource(tmp_path):
    from fsresourcetree import SymbolicLink
    from fsresourcetree.exceptions import ProviderNotConfiguredError

    root = Directory("root")
    item = File("item", parent=root)
    with pytest.raises(ProviderNotConfiguredError):
        item.inspect()
    link = SymbolicLink("link", "target", parent=root)
    with pytest.raises(TypeError):
        link.inspect()
