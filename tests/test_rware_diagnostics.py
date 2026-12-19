from pathlib import Path
from types import SimpleNamespace

from fsresourcetree import resource_from_path

import fscryptography

from demos import rware


def test_describe_operation_error_includes_structured_context(tmp_path):
    source = tmp_path / "source.bin"
    destination = tmp_path / "destination.bin"
    cause = PermissionError(13, "permission denied", str(source))
    error = fscryptography.OperationError(
        "transformation failed",
        operation="encrypt",
        stage="read_source",
        path=source,
        source=source,
        destination=destination,
        errno=13,
        partial_effects=("temporary_created",),
        cleanup_error=OSError(5, "cleanup failed"),
    )
    error.__cause__ = cause

    description = rware.describe_operation_error(error)

    assert "OperationError" in description
    assert "operation='encrypt'" in description
    assert "stage='read_source'" in description
    assert "errno=13" in description
    assert "partial_effects=('temporary_created',)" in description
    assert "cleanup_error=" in description
    assert "cause=PermissionError" in description


def test_inspect_resource_access_reports_file_and_parent_observations(tmp_path):
    source = tmp_path / "document.txt"
    source.write_text("payload", encoding="utf-8")

    capability_root = resource_from_path(tmp_path)
    try:
        access_supported = (
            "access" in capability_root._require_provider().capabilities.operations
        )
    finally:
        capability_root.close_provider()

    expected_access_status = "available" if access_supported else "unsupported"
    file_observations = rware.inspect_resource_access(source)
    parent_observations = rware.inspect_resource_access(tmp_path)

    assert file_observations["existence"]["status"] == "available"
    assert file_observations["existence"]["value"] is True
    assert file_observations["readable"]["status"] == expected_access_status
    assert parent_observations["existence"]["status"] == "available"
    assert parent_observations["writable"]["status"] == expected_access_status
    assert parent_observations["executable"]["status"] == expected_access_status


def test_log_access_observations_writes_status_and_timestamp(tmp_path):
    logfile = tmp_path / "rware.log"
    observations = {
        "readable": {
            "status": "available",
            "value": True,
            "error_type": None,
            "error_message": None,
            "observed_at": "2026-12-18T00:00:00+00:00",
        }
    }

    rware.log_access_observations(logfile, Path("/tmp/document.txt"), observations)

    output = logfile.read_text(encoding="utf-8")
    assert "capacidad=readable" in output
    assert "status=available" in output
    assert "value=True" in output
    assert "observed_at='2026-12-18T00:00:00+00:00'" in output



def test_evaluate_operation_requirements_distinguishes_ready_blocked_and_unknown():
    available = {
        "status": "available",
        "value": True,
        "error_type": None,
        "error_message": None,
        "observed_at": "2026-12-18T00:00:00+00:00",
    }
    denied = {**available, "value": False}
    unavailable = {
        "status": "unavailable",
        "value": None,
        "error_type": None,
        "error_message": None,
        "observed_at": None,
    }

    ready, ready_details = rware.evaluate_operation_requirements(
        {"readable": available},
        {"writable": available, "executable": available},
    )
    blocked, blocked_details = rware.evaluate_operation_requirements(
        {"readable": denied},
        {"writable": available, "executable": available},
    )
    unknown, unknown_details = rware.evaluate_operation_requirements(
        {"readable": unavailable},
        {"writable": available, "executable": available},
    )

    assert ready == "ready"
    assert set(ready_details.values()) == {"available"}
    assert blocked == "blocked"
    assert blocked_details["source_readable"] == "denied"
    assert unknown == "indeterminate"
    assert unknown_details["source_readable"] == "unknown"


def test_log_scan_result_separates_normal_skips_from_scan_errors(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    root = resource_from_path(target)
    logfile = tmp_path / "scan.log"
    scan_result = SimpleNamespace(
        directory=root,
        discovered=(),
        reused=(),
        skipped=(
            (str(target / "link"), "symbolic link"),
            (str(target / "denied"), "permission denied"),
        ),
        errors=(
            SimpleNamespace(
                path=str(target / "denied"),
                error_type="PermissionError",
                message="permission denied",
            ),
        ),
        mount_boundaries=(),
        examined_count=2,
        completed=False,
        elapsed_seconds=0.25,
    )

    rware.log_scan_result(
        logfile,
        target,
        [],
        [target],
        scan_result,
    )

    output = logfile.read_text(encoding="utf-8")
    assert "TOTAL_SKIPPED: 1" in output
    assert "TOTAL_SKIPPED_WITH_ERRORS: 2" in output
    assert "TOTAL_ERRORS: 1" in output
    assert "SCAN_COMPLETED: False" in output
    assert f"SKIPPED: PATH={target / 'link'} | REASON=symbolic link" in output
    assert f"SCAN_ERROR: PATH={target / 'denied'} | ERROR_TYPE=PermissionError" in output
    assert "SKIPPED: PATH=" + str(target / "denied") not in output
    root.close_provider()


def test_explore_target_details_preserves_scan_result(tmp_path):
    target = tmp_path / "target"
    nested = target / "nested"
    nested.mkdir(parents=True)
    file_path = nested / "payload.bin"
    file_path.write_bytes(b"payload")

    files, directories, scan_result, root = rware.explore_target_details(target)

    assert file_path in files
    assert nested in directories
    assert scan_result.examined_count >= 2
    assert scan_result.completed is True
    assert any(isinstance(item, type(root.children[0])) for item in scan_result.discovered)



def test_selection_log_records_selected_excluded_and_logfile_reasons(tmp_path):
    plain = tmp_path / "plain.txt"
    marked = tmp_path / "marked.txt.fscrypt"
    logfile = tmp_path / "rware.log"
    for path in (plain, marked, logfile):
        path.write_text("x", encoding="utf-8")

    candidates = [path for path in (plain, marked, logfile) if not rware.is_log_file(path, logfile)]
    resources, destinations = rware.select_resources(candidates, "encrypt")
    rware.log_selection_result(
        logfile, [plain, marked, logfile], resources, destinations,
        "encrypt", logfile,
    )

    output = logfile.read_text(encoding="utf-8")
    assert f"PATH={plain} | TYPE=FILE | DECISION=SELECTED | REASON=eligible" in output
    assert f"PATH={marked} | TYPE=FILE | DECISION=EXCLUDED | REASON=existing_encryption_marker" in output
    assert f"PATH={logfile} | TYPE=FILE | DECISION=EXCLUDED | REASON=operation_logfile" in output
    assert "TOTAL_FILES_IDENTIFIED: 3" in output
    assert "TOTAL_FILES_SELECTED: 1" in output
    assert "TOTAL_FILES_EXCLUDED: 2" in output


def test_exception_payload_preserves_structured_context_and_cause(tmp_path):
    source = tmp_path / "source.bin"
    destination = tmp_path / "destination.bin"
    cause = PermissionError(13, "permission denied", str(source))
    error = fscryptography.OperationError(
        "transformation failed",
        operation="encrypt",
        stage="read_source",
        path=source,
        source=source,
        destination=destination,
        errno=13,
        partial_effects=("temporary_created",),
        cleanup_error=OSError(5, "cleanup failed"),
    )
    error.__cause__ = cause

    payload = rware._exception_payload(error)

    assert payload["type"] == "OperationError"
    assert payload["operation"] == "encrypt"
    assert payload["stage"] == "read_source"
    assert payload["path"] == str(source)
    assert payload["source"] == str(source)
    assert payload["destination"] == str(destination)
    assert payload["errno"] == 13
    assert payload["partial_effects"] == ["temporary_created"]
    assert payload["cleanup_error"]["type"] == "OSError"
    assert payload["cause"]["type"] == "PermissionError"


def test_stage_end_logs_duration_field(tmp_path):
    logfile = tmp_path / "stage.log"
    started = rware._stage_start(logfile, "EXPLORATION")
    rware._stage_end(logfile, started)

    output = logfile.read_text(encoding="utf-8")
    assert "STAGE: EXPLORATION" in output
    assert "TIMESTAMP_START: " in output
    assert "TIMESTAMP_END: " in output
    assert "DURATION: " in output
